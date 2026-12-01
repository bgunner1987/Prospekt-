"""Angebotsdatenbank (SQLite): alle Artikel mit Preisen für Suche, Speisepläne und Einkaufslisten.

Datei: <zustand>/angebote.db (bleibt über Läufe und Neuauswahlen erhalten).
Quellen: 'prospekt' (Erkennung aus Prospektseiten) und 'webseite' (strukturierte Angebotslisten
der Händler-Webseiten). Jeder Datensatz trägt seinen Status: 'bestaetigt' (alle Belegprüfungen
bestanden) oder 'offen' (Widerspruch oder unvollständige Belege) und einen Verweis auf die Belege.

Aufrufe:
  python3 datenbank.py --zustand ~/angebotsfinder-mehrseiten-060/zustand suche milch butter
  python3 datenbank.py --zustand ~/angebotsfinder-mehrseiten-060/zustand export angebote.csv
  python3 datenbank.py --zustand ~/angebotsfinder-mehrseiten-060/zustand statistik
"""
import argparse
import csv
import datetime
import hashlib
import io
import json
import re
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS angebote(
  id INTEGER PRIMARY KEY,
  schluessel TEXT UNIQUE,
  woche TEXT, haendler TEXT, gueltig_von TEXT, gueltig_bis TEXT,
  artikel TEXT, beschreibung TEXT, variante TEXT, menge TEXT,
  preis_cent INTEGER, app_preis_cent INTEGER, streichpreis_cent INTEGER, bonus_cent INTEGER,
  grundpreis_cent INTEGER, grundpreis_einheit TEXT,
  status TEXT, quelle TEXT, quelle_url TEXT, prospekt_pdf TEXT, prospekt_seite INTEGER,
  bild_box TEXT, bild_url TEXT, beleg TEXT, lauf TEXT, erfasst REAL, aktualisiert REAL);
CREATE INDEX IF NOT EXISTS i_artikel ON angebote(artikel);
CREATE INDEX IF NOT EXISTS i_woche ON angebote(woche, haendler);
CREATE TABLE IF NOT EXISTS meta(name TEXT PRIMARY KEY, wert TEXT);
"""
FIELDS = ('woche', 'haendler', 'gueltig_von', 'gueltig_bis', 'artikel', 'beschreibung', 'variante', 'menge',
          'preis_cent', 'app_preis_cent', 'streichpreis_cent', 'bonus_cent', 'grundpreis_cent', 'grundpreis_einheit',
          'status', 'quelle', 'quelle_url', 'prospekt_pdf', 'prospekt_seite', 'bild_box', 'bild_url', 'beleg', 'lauf')


def connect(state):
    db = sqlite3.connect(str(Path(state) / 'angebote.db'), timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.execute("INSERT OR REPLACE INTO meta VALUES('schema','angebote-1')")
    return db


def _key(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:32]


def iso_week(value=None):
    try:
        day = datetime.date.fromisoformat(value) if value else datetime.date.today()
    except ValueError:
        day = datetime.date.today()
    year, week, _ = day.isocalendar()
    return f'{year}-KW{week:02d}'


def upsert(db, record):
    record = dict(record)
    record.setdefault('schluessel', _key(record.get('quelle'), record.get('haendler'), record.get('prospekt_pdf'),
                                         record.get('prospekt_seite'), record.get('artikel'), record.get('variante'),
                                         record.get('quelle_url') if record.get('quelle') == 'webseite' else None))
    now = time.time()
    values = [record.get(f) for f in FIELDS]
    db.execute(f"""INSERT INTO angebote(schluessel,{','.join(FIELDS)},erfasst,aktualisiert)
                   VALUES(?,{','.join('?' * len(FIELDS))},?,?)
                   ON CONFLICT(schluessel) DO UPDATE SET {','.join(f'{f}=excluded.{f}' for f in FIELDS)},aktualisiert=excluded.aktualisiert""",
               [record['schluessel'], *values, now, now])


def _title(description):
    rows = description.get('reading_rows') or []
    if rows:
        return rows[0]['text'].strip()
    return description.get('text', '').split('  ')[0][:80]


def _quantity(description):
    q = (description.get('quantities') or [])
    if not q:
        return None
    return ' / '.join(f"{x['amount']} {x['unit']}" for x in q[:3])


def _unit_price(description):
    for u in description.get('unit_prices') or []:
        return int(round(float(u['per_unit_cents']))), u.get('unit')
    return None, None


def records_from_analysis(report, lauf=None):
    """Datensätze aus analysis.json: eine Zeile je Angebot bzw. je Variante, mit Belegverweisen."""
    out = []
    for page in report.get('pages', []):
        meta = page.get('metadata') or {}
        retailer = page.get('retailer') or meta.get('retailer')
        valid_from, valid_to = meta.get('valid_from'), meta.get('valid_to')
        base = {'woche': iso_week(valid_from), 'haendler': retailer, 'gueltig_von': valid_from, 'gueltig_bis': valid_to,
                'quelle': 'prospekt', 'quelle_url': meta.get('source_url'), 'prospekt_pdf': meta.get('original_pdf_sha256'),
                'prospekt_seite': page.get('printed_page'), 'lauf': lauf}
        descriptions = {d['id']: d for d in page.get('descriptions', [])}
        for row in page.get('rows', []):
            d = descriptions.get(row.get('description_id'), {})
            unit_cents, unit = _unit_price(d)
            common = dict(base, artikel=_title(d) or row.get('text', '')[:80], beschreibung=row.get('text'),
                          menge=_quantity(d), grundpreis_cent=unit_cents, grundpreis_einheit=unit,
                          bild_box=json.dumps(row.get('image_box')) if row.get('image_box') else None)
            group = row.get('variant_group')
            if group:
                for v in group['variants']:
                    out.append(dict(common, artikel=group['product_title'][:120] or common['artikel'], variante=v['label'],
                                    preis_cent=v['sale_price_cents'], streichpreis_cent=v.get('reference_price_cents'),
                                    status='bestaetigt' if v['status'] == 'auto_validated' else 'offen',
                                    beleg=json.dumps({'variante': v['id'], 'preise': v['sale_price_ids'] + v['reference_price_ids'],
                                                      'pruefungen': v.get('checks', [])}, ensure_ascii=False)))
                continue
            first = lambda key: (row.get(key) or [{}])[0].get('value_cents')
            sale, app = first('without_app'), first('with_app')
            if sale is None and app is None:
                continue
            out.append(dict(common, variante=None, preis_cent=sale if sale is not None else app, app_preis_cent=app if sale is not None else None,
                            streichpreis_cent=first('reference'), bonus_cent=first('bonus'),
                            status='bestaetigt' if row.get('status') == 'auto_validated' else 'offen',
                            beleg=json.dumps({'beschreibung': row.get('description_id'), 'preise': row.get('price_ids', []),
                                              'pruefungen': row.get('checks', [])}, ensure_ascii=False)))
        # Preise ohne zugeordnete Beschreibung bleiben sichtbar, aber offen.
        for pid in page.get('unlinked_prices', []):
            price = next((p for p in page.get('prices', []) if p['id'] == pid), None)
            if price and price.get('role') in ('sale_price', 'app_price'):
                out.append(dict(base, artikel='(Preis ohne erkannte Beschreibung)', variante=pid, preis_cent=price['value_cents'],
                                status='offen', beleg=json.dumps({'preis': pid, 'box': price['box']})))
    return out


def import_analysis(state, report, lauf=None):
    records = records_from_analysis(report, lauf)
    with connect(state) as db:
        # Erkennung desselben Laufs ersetzt ihren früheren Stand (Status kann sich ändern).
        if lauf:
            db.execute("DELETE FROM angebote WHERE quelle='prospekt' AND lauf=?", (lauf,))
        # Die neueste Auswertung einer Prospektseite ersetzt frühere (z. B. eines älteren Programmpakets),
        # sonst blieben dort anders gelesene Artikel als Doppel stehen.
        for page in {(r['prospekt_pdf'], r['prospekt_seite']) for r in records if r.get('prospekt_pdf') and r.get('prospekt_seite')}:
            db.execute("DELETE FROM angebote WHERE quelle='prospekt' AND prospekt_pdf=? AND prospekt_seite=?", page)
        # Seiten, die der PDF-Leser aus der exakten Textebene gelesen hat, bleiben bei dessen Ergebnis.
        covered = {(row[0], row[1]) for row in db.execute("SELECT DISTINCT prospekt_pdf, prospekt_seite FROM angebote WHERE quelle='prospekt_pdf'")}
        for r in records:
            if (r.get('prospekt_pdf'), r.get('prospekt_seite')) in covered:
                continue
            upsert(db, r)
    abgleich(state)
    export_csv(state)
    return len(records)


def import_pdf_offers(state, table, lauf=None, seiten=None):
    """Zeilen der Wochentabelle (PDF-Textebene) übernehmen. Sie ersetzen frühere Stände derselben Prospektseite.
    seiten: alle Seiten der Tabelle (auch solche, deren Zeilen inzwischen alle ausgeblendet sind)."""
    with connect(state) as db:
        pages = {(r['prospekt_pdf'], r['seite']) for r in table if r.get('prospekt_pdf')} | set(seiten or ())
        for page in pages:
            db.execute("DELETE FROM angebote WHERE quelle IN ('prospekt_pdf','prospekt') AND prospekt_pdf=? AND prospekt_seite=?", page)
        for r in table:
            g = r.get('grundpreis') or []
            upsert(db, {'woche': iso_week(r.get('gueltig_von')), 'haendler': r['haendler'], 'gueltig_von': r.get('gueltig_von'),
                        'gueltig_bis': r.get('gueltig_bis'), 'artikel': r['artikel'][:200], 'beschreibung': r['beschreibung'],
                        'variante': r.get('variante'), 'menge': None, 'preis_cent': r['preis_cent'], 'app_preis_cent': r.get('app_preis_cent'),
                        'streichpreis_cent': r.get('streichpreis_cent'), 'grundpreis_cent': round(g[0][0] * 100) if g else None,
                        'grundpreis_einheit': (r.get('grundpreis_einheit') or 'kg') if g else None,
                        'status': {'bestaetigt': 'bestaetigt', 'unsicher': 'pruefen'}.get(r['status'], 'offen'), 'quelle': 'prospekt_pdf',
                        'quelle_url': r.get('quelle_url'), 'prospekt_pdf': r.get('prospekt_pdf'), 'prospekt_seite': r['seite'],
                        'beleg': json.dumps({'pruefungen': r['pruefungen'], 'gruende': r['gruende'], 'preis_box': r.get('preis_box'),
                                             'text_box': r.get('text_box')}, ensure_ascii=False), 'lauf': lauf,
                        'schluessel': _key('prospekt_pdf', r['haendler'], r.get('prospekt_pdf'), r['seite'], r['artikel'],
                                           r.get('variante'), r['preis_cent'], (r.get('preis_box') or [None])[:2])})
    export_csv(state)
    return len(table)


def import_web_offers(state, retailer, offers, week=None, lauf=None):
    with connect(state) as db:
        for o in offers:
            upsert(db, {'woche': week or iso_week(o.get('gueltig_von')), 'haendler': retailer, 'gueltig_von': o.get('gueltig_von'),
                        'gueltig_bis': o.get('gueltig_bis'), 'artikel': o['artikel'], 'beschreibung': o.get('beschreibung'),
                        'variante': o.get('variante'), 'menge': o.get('menge'), 'preis_cent': o['preis_cent'],
                        'streichpreis_cent': o.get('streichpreis_cent'), 'app_preis_cent': o.get('app_preis_cent'),
                        'grundpreis_cent': o.get('grundpreis_cent'), 'grundpreis_einheit': o.get('grundpreis_einheit'),
                        'status': 'bestaetigt' if o.get('strukturiert') else 'offen', 'quelle': 'webseite',
                        'quelle_url': o.get('url'), 'bild_url': o.get('bild_url'), 'beleg': json.dumps(o.get('beleg', {}), ensure_ascii=False),
                        'lauf': lauf})
    export_csv(state)
    return len(offers)


def _tokens(text):
    import unicodedata
    value = unicodedata.normalize('NFKD', text or '').encode('ascii', 'ignore').decode().casefold()
    return {w for w in re.findall(r'[a-z]{3,}', value) if w not in ('und', 'oder', 'mit', 'versch', 'sorten', 'packung', 'beutel', 'stueck')}


def abgleich(state, woche=None):
    """Prospekt-Erkennung gegen Webseiten-Angebotsliste derselben Woche und desselben Händlers.

    Gleicher Preis + mindestens zwei gemeinsame Wörter (bzw. alle Wörter eines kurzen Namens)
    gilt als unabhängige Bestätigung. 'nur_web' zeigt mögliche Lücken der Prospekt-Erkennung.
    """
    with connect(state) as db:
        cols = {r[1] for r in db.execute('PRAGMA table_info(angebote)')}
        if 'abgleich' not in cols:
            db.execute('ALTER TABLE angebote ADD COLUMN abgleich TEXT')
        weeks = [woche] if woche else [r[0] for r in db.execute('SELECT DISTINCT woche FROM angebote')]
        result = {}
        for w in weeks:
            for (retailer,) in db.execute('SELECT DISTINCT haendler FROM angebote WHERE woche=?', (w,)).fetchall():
                flyer = db.execute("SELECT * FROM angebote WHERE woche=? AND haendler=? AND quelle='prospekt'", (w, retailer)).fetchall()
                web = db.execute("SELECT * FROM angebote WHERE woche=? AND haendler=? AND quelle='webseite'", (w, retailer)).fetchall()
                if not flyer or not web:
                    continue
                matched_web, matches = set(), 0
                for f in flyer:
                    ft = _tokens(f['artikel'] + ' ' + (f['variante'] or ''))
                    best = None
                    for x in web:
                        if x['preis_cent'] not in (f['preis_cent'], f['app_preis_cent']):
                            continue
                        common = ft & _tokens(x['artikel'])
                        if len(common) >= 2 or (common and len(common) == min(len(ft), len(_tokens(x['artikel'])))):
                            if best is None or len(common) > best[0]:
                                best = (len(common), x)
                    if best:
                        matches += 1
                        matched_web.add(best[1]['id'])
                        db.execute('UPDATE angebote SET abgleich=?, status=? WHERE id=?',
                                   (f"webseite:{best[1]['id']}", 'bestaetigt', f['id']))
                        db.execute('UPDATE angebote SET abgleich=? WHERE id=?', (f"prospekt:{f['id']}", best[1]['id']))
                only_web = [x['artikel'] for x in web if x['id'] not in matched_web]
                result[f'{w} {retailer}'] = {'prospekt': len(flyer), 'webseite': len(web), 'uebereinstimmend': matches,
                                             'nur_webseite': len(only_web), 'beispiele_nur_webseite': only_web[:10]}
    return result


def export_csv(state, target=None):
    with connect(state) as db:
        rows = db.execute("SELECT * FROM angebote ORDER BY woche DESC, haendler, artikel, variante").fetchall()
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, delimiter=';')
    columns = ['woche', 'haendler', 'artikel', 'variante', 'menge', 'preis_eur', 'app_preis_eur', 'streichpreis_eur',
               'grundpreis_eur', 'grundpreis_einheit', 'gueltig_von', 'gueltig_bis', 'status', 'quelle', 'prospekt_seite', 'quelle_url']
    writer.writerow(columns)
    euro = lambda c: '' if c is None else f'{c / 100:.2f}'.replace('.', ',')
    for r in rows:
        writer.writerow([r['woche'], r['haendler'], _safe(r['artikel']), _safe(r['variante'] or ''), r['menge'] or '', euro(r['preis_cent']),
                         euro(r['app_preis_cent']), euro(r['streichpreis_cent']), euro(r['grundpreis_cent']), r['grundpreis_einheit'] or '',
                         r['gueltig_von'] or '', r['gueltig_bis'] or '', r['status'], r['quelle'], r['prospekt_seite'] or '', r['quelle_url'] or ''])
    path = Path(target) if target else Path(state) / 'angebote.csv'
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(b'\xef\xbb\xbf' + stream.getvalue().encode())
    tmp.replace(path)
    return path


def _safe(value):
    value = str(value)
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value


def search(state, words, only_confirmed=False, current=True):
    """Angebote, deren Artikel/Beschreibung alle Suchwörter enthält; günstigster Grundpreis zuerst."""
    sql = 'SELECT * FROM angebote WHERE 1=1'
    args = []
    for w in words:
        sql += " AND (lower(artikel) LIKE ? OR lower(coalesce(beschreibung,'')) LIKE ?)"
        args += [f'%{w.lower()}%'] * 2
    if only_confirmed:
        sql += " AND status='bestaetigt'"
    if current:
        sql += " AND (gueltig_bis IS NULL OR gueltig_bis >= date('now'))"
    sql += ' ORDER BY coalesce(grundpreis_cent, preis_cent), preis_cent'
    with connect(state) as db:
        return [dict(r) for r in db.execute(sql, args).fetchall()]


def statistics(state):
    with connect(state) as db:
        return [dict(r) for r in db.execute(
            "SELECT woche, haendler, quelle, status, count(*) AS anzahl FROM angebote GROUP BY woche, haendler, quelle, status ORDER BY woche DESC, haendler").fetchall()]


def main():
    ap = argparse.ArgumentParser(description='Angebotsdatenbank abfragen')
    ap.add_argument('--zustand', required=True)
    ap.add_argument('aktion', choices=['suche', 'export', 'statistik', 'abgleich'])
    ap.add_argument('werte', nargs='*')
    ap.add_argument('--nur-bestaetigt', action='store_true')
    args = ap.parse_args()
    state = Path(args.zustand).expanduser()
    if args.aktion == 'suche':
        for r in search(state, args.werte, args.nur_bestaetigt):
            unit = f" ({r['grundpreis_cent'] / 100:.2f} €/{r['grundpreis_einheit']})" if r['grundpreis_cent'] else ''
            print(f"{r['haendler']:<10} {r['preis_cent'] / 100:>7.2f} €{unit}  {r['artikel']}"
                  f"{' · ' + r['variante'] if r['variante'] else ''}  [{r['status']}, {r['quelle']}, {r['gueltig_von'] or '?'}–{r['gueltig_bis'] or '?'}]")
    elif args.aktion == 'export':
        print(export_csv(state, args.werte[0] if args.werte else None))
    elif args.aktion == 'abgleich':
        for key, r in abgleich(state).items():
            print(f"{key}: Prospekt {r['prospekt']}, Webseite {r['webseite']}, übereinstimmend {r['uebereinstimmend']}, nur Webseite {r['nur_webseite']}")
            for name in r['beispiele_nur_webseite']:
                print(f"   nur Webseite: {name}")
    else:
        for r in statistics(state):
            print(f"{r['woche']} {r['haendler']:<10} {r['quelle']:<9} {r['status']:<11} {r['anzahl']}")


if __name__ == '__main__':
    main()
