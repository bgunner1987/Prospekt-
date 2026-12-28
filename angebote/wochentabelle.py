"""Wochentabelle: Angebote der ausgewählten Prospektseiten direkt aus der PDF-Textebene.

Läuft auf dem Pi unmittelbar nach der Seitenauswahl (Sekunden statt Stunden) und schreibt:
  zustand/angebotstabelle.json   alle Angebote mit Prüfungen, Gründen und Positionen
  zustand/angebotstabelle.csv    Tabelle für Tabellenkalkulation (Semikolon, UTF-8 mit BOM)
  zustand/angebotstabelle.html   Tabelle für die Weboberfläche (bestätigt / wahrscheinlich / unsicher getrennt)
und überträgt die Zeilen in die Angebotsdatenbank (Quelle 'prospekt_pdf').

Seiten ohne Textebene und Beschreibungen, deren Preis nur als Grafik gesetzt ist, werden als
'offen_fuer_bildpruefung' ausgewiesen; sie gehen an die Bildprüfung (OCR / Jetson).
"""
import csv
import html
import io
import json
import re
import time
from pathlib import Path

from .pdfleser import read_document, VERSION as READER


def _read(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def _atomic(path, data):
    path = Path(path)
    tmp = path.with_name('.' + path.name + '.neu')
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode())
    tmp.replace(path)


def euro(cents):
    return '' if cents is None else f'{cents / 100:.2f}'.replace('.', ',')


def rows(offer, page):
    """Eine Tabellenzeile je Artikel; ein Sammelangebot 'ab …' mit Einzelpreisen wird in seine Artikel aufgelöst."""
    base = {'haendler': page['retailer'], 'seite': page['pdf_page_1based'], 'gueltig_von': page.get('valid_from'),
            'gueltig_bis': page.get('valid_to'), 'prospekt_pdf': page.get('pdf_sha256'), 'quelle_url': page.get('source_url'),
            'pdf_path': page.get('pdf_path')}
    variants = offer.get('varianten') or []
    if variants and (len(variants) >= 2 or offer['preis_art'] == 'ab'):
        status = offer['status'] if 'ab_preis_passt_nicht_zu_varianten' not in offer['gruende'] else 'unsicher'
        return [dict(base, artikel=offer['name'], variante=v['variante'], beschreibung=offer['beschreibung'],
                     preis_cent=v['cents'], app_preis_cent=None, streichpreis_cent=v.get('uvp'), rabatt_prozent=None,
                     grundpreis=offer['grundpreis'], grundpreis_einheit=offer.get('grundpreis_einheit'),
                     status='wahrscheinlich' if status == 'bestaetigt' else status,  # Variantenpreis ohne eigene Rechenprobe
                     pruefungen=offer['pruefungen'] + ['preis_im_variantentext'], gruende=offer['gruende'],
                     preis_box=offer['preis_box'], text_box=offer['text_box']) for v in variants]
    return [dict(base, artikel=offer['name'], variante=None, beschreibung=offer['beschreibung'], preis_cent=offer['preis_cent'],
                 app_preis_cent=offer.get('app_preis_cent'), streichpreis_cent=offer.get('streichpreis_cent'),
                 rabatt_prozent=offer.get('rabatt_prozent'), grundpreis=offer['grundpreis'],
                 grundpreis_einheit=offer.get('grundpreis_einheit'), status=offer['status'],
                 pruefungen=offer['pruefungen'], gruende=offer['gruende'], preis_box=offer['preis_box'], text_box=offer['text_box'],
                 preis_art=offer['preis_art'], kandidaten=offer.get('kandidaten') or [], preis_kandidaten=offer.get('preis_kandidaten') or [])]


def build(state, fitz, progress=None):
    """Erzeugt die Wochentabelle aus selected-sources-plan.json. Liefert die Zusammenfassung (oder None)."""
    state = Path(state)
    plan = _read(state / 'selected-sources-plan.json', {}) or {}
    pages = [p for p in plan.get('pages', []) if p.get('pdf_path') and p.get('pdf_page_1based')]
    if not pages:
        return None
    by_pdf = {}
    for p in pages:
        by_pdf.setdefault(p['pdf_path'], []).append(p)
    table, open_items, page_info = [], [], []
    for path, own in by_pdf.items():
        try:
            doc = fitz.open(path)
        except Exception as exc:  # Prospekt fehlt: Seiten bleiben für die Bildprüfung offen
            open_items += [{'haendler': p['retailer'], 'seite': p['pdf_page_1based'], 'grund': 'PDF nicht lesbar: ' + str(exc)[:120]} for p in own]
            continue
        with doc:
            numbers = sorted({p['pdf_page_1based'] for p in own})
            textless = {n for n in numbers if len(doc[n - 1].get_text().strip()) < 50}
            result = read_document(doc, [n for n in numbers if n not in textless], own[0]['retailer'])
            for n in textless:
                open_items.append({'haendler': own[0]['retailer'], 'seite': n, 'grund': 'Seite ohne Textebene (reines Bild)'})
            meta = {p['pdf_page_1based']: p for p in own}
            for s in result['seiten']:
                page = meta[s['seite']]
                count = 0
                for offer in s['angebote']:
                    for r in rows(offer, page):
                        table.append(r)
                        count += 1
                for b in s['beschreibungen_ohne_preis']:
                    if b['mit_menge']:
                        open_items.append({'haendler': page['retailer'], 'seite': s['seite'], 'grund': 'Preis nicht in der Textebene (Grafik)',
                                           'beschreibung': b['text'], 'box': b['box']})
                page_info.append({'haendler': page['retailer'], 'seite': s['seite'], 'angebote': count})
        if progress:
            progress(f"Angebotstabelle · {own[0]['retailer']}: {sum(1 for r in table if r['haendler'] == own[0]['retailer'])} Artikel aus der Textebene")
    table.sort(key=lambda r: (r['haendler'], r['seite'], r['preis_box'][1] if r.get('preis_box') else 0))
    summary = {'version': READER, 'erstellt': time.time(), 'plan_id': plan.get('plan_id'), 'woche': plan.get('week'),
               'artikel': len(table), 'bestaetigt': sum(r['status'] == 'bestaetigt' for r in table),
               'wahrscheinlich': sum(r['status'] == 'wahrscheinlich' for r in table),
               'unsicher': sum(r['status'] == 'unsicher' for r in table), 'offen_fuer_bildpruefung': len(open_items),
               'bitte_pruefen': sum(tier(r) == 'pruefen' for r in table), 'ausgeblendet': sum(tier(r) == 'nein' for r in table),
               'seiten': page_info}
    write_outputs(state, {'zusammenfassung': summary, 'angebote': table, 'offen_fuer_bildpruefung': open_items})
    return summary


def write_outputs(state, data):
    """Schreibt JSON, CSV, HTML und überträgt in die Datenbank (auch nach der Bildprüfung)."""
    state = Path(state)
    summary, table, open_items = data['zusammenfassung'], data['angebote'], data.get('offen_fuer_bildpruefung', [])
    try:  # Suchbegriffe früherer Wochen (vom Rig) gelten weiter, auch wenn das Rig diese Woche aus ist
        from .rig import suchbegriffe_aus_cache
        suchbegriffe_aus_cache(state, table)
    except Exception:  # noqa: BLE001 – Zusatznutzen
        pass
    try:
        import datenbank
        datenbank.import_pdf_offers(state, [r for r in table if visible(r)], lauf=summary.get('plan_id'),
                                    seiten={(r['prospekt_pdf'], r['seite']) for r in table if r.get('prospekt_pdf')})
        summary.pop('datenbank_fehler', None)
    except Exception as exc:  # Datenbank ist Zusatznutzen; die Tabelle steht trotzdem
        summary['datenbank_fehler'] = str(exc)[:200]
    _atomic(state / 'angebotstabelle.json', json.dumps(data, ensure_ascii=False, indent=1))
    _atomic(state / 'angebotstabelle.csv', to_csv([r for r in table if visible(r)]))
    _atomic(state / 'angebotstabelle-alle.csv', to_csv(table))  # nur für Messung und Diagnose, nicht verlinkt
    _atomic(state / 'angebotstabelle.html', to_html(table, open_items, summary))
    try:  # Preisverlauf aus der Datenbank (Zusatznutzen; die Tabelle steht trotzdem)
        from .preisverlauf import schreiben
        schreiben(state)
        summary.pop('preisverlauf_fehler', None)
    except Exception as exc:  # noqa: BLE001
        summary['preisverlauf_fehler'] = str(exc)[:200]


def grundpreis_text(r):
    g = r.get('grundpreis') or []
    if not g:
        return ''
    lo, hi = g[0]
    return euro(round(lo * 100)) + ('' if abs(hi - lo) < 1e-9 else ' – ' + euro(round(hi * 100))) + ' €/' + (r.get('grundpreis_einheit') or 'kg')


def to_csv(table):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=';')
    w.writerow(['Händler', 'Seite', 'Artikel', 'Variante', 'Beschreibung', 'Preis €', 'App-/Kartenpreis €', 'Streichpreis/UVP €',
                'Rabatt %', 'Grundpreis', 'gültig von', 'gültig bis', 'Status', 'Prüfungen', 'Gründe für unsicher', 'Bildprüfung', 'Anzeige',
                'Suchbegriffe'])
    for r in table:
        w.writerow([r['haendler'], r['seite'], r['artikel'] + (' – bitte prüfen' if tier(r) == 'pruefen' else ''), r['variante'] or '', r['beschreibung'], euro(r['preis_cent']),
                    euro(r['app_preis_cent']), euro(r['streichpreis_cent']), r['rabatt_prozent'] or '', grundpreis_text(r),
                    r['gueltig_von'] or '', r['gueltig_bis'] or '', r['status'], ', '.join(r['pruefungen']), ', '.join(r['gruende']),
                    r.get('bildpruefung') or '', {'ja': 'verlässlich', 'pruefen': 'bitte prüfen', 'nein': 'ausgeblendet'}[tier(r)],
                    '|'.join(r.get('suchbegriffe') or [])])
    return '﻿' + buf.getvalue()


CHECKS = {'rechenprobe': 'Menge × Grundpreis = Preis', 'eindeutige_lage': 'eindeutige Lage', 'rabatt_passt': 'Rabatt passt',
          'preis_und_name_in_einer_zeile': 'Preis und Name in einer Zeile', 'ab_preis_gleich_guenstigster_variante': 'ab-Preis = günstigste Variante',
          'preis_im_variantentext': 'Preis im Variantentext', 'bildpruefung': 'Bildprüfung: Qwen und Gemma einig',
          'seitenblick': 'Seitenblick: ganze Seite, beide Modelle einig'}
REASONS = {'zuordnung_knapp': 'Zuordnung nicht eindeutig', 'rechenprobe_widerspricht': 'Grundpreis passt nicht',
           'rabatt_passt_nicht': 'Rabatt passt nicht', 'streichpreis_nicht_hoeher': 'Streichpreis nicht höher',
           'keine_beschreibung': 'keine Beschreibung gefunden', 'normalpreis_fehlt': 'nur App-/Kartenpreis gelesen',
           'variante_ueber_beschriftung': 'Variante aus Bildbeschriftung', 'app_hinweis_nicht_zugeordnet': 'App-Preis-Hinweis nicht zugeordnet', 'ab_preis_passt_nicht_zu_varianten': 'ab-Preis passt nicht zu Varianten',
           'bildpruefung_widerspricht': 'Bildprüfung widerspricht',
           'bildpruefung_anderer_artikel': 'Bildmodelle sehen einen anderen Artikel'}


HIDE_REASONS = {'keine_beschreibung', 'bildpruefung_anderer_artikel'}


def tier(r):
    """Drei Stufen der Anzeige (0.9.9, Wunsch: Zwischenstufe statt alles Unsichere auszublenden):
    'ja'      bestätigt oder wahrscheinlich – verlässlich;
    'pruefen' nicht bestätigt, aber nichts spricht klar dagegen – angezeigt mit „bitte prüfen“ hinter dem Artikel
              (Referenzmessung mit gemma4 + qwen3.5: 52 von 54 solcher Zeilen richtig);
    'nein'    vermutlich falsch – ausgeblendet: beide Bildmodelle wählen in beiden Reihenfolgen dieselbe andere
              Beschreibung (3 der 5 wirklich falschen Referenzzeilen, aber auch 8 richtige), oder kein Artikeltext."""
    if r['status'] in ('bestaetigt', 'wahrscheinlich'):
        return 'ja'
    if HIDE_REASONS & set(r.get('gruende') or []) or ohne_artikel(r.get('artikel') or ''):
        return 'nein'
    return 'pruefen'


FUELLWOERTER = re.compile(r'\b(je|ca|x|g|kg|mg|ml|cl|l|ltr|liter|cm|mm|m|st|stk|stück|set|dose|dosen|packung|packg|pckg|pack|'
                          r'beutel|btl|flasche|fl|becher|glas|rabatt|euro|eur|cent|oder|und|bzw|z|b|uvp|statt|nur|ab|bis|'
                          r'gültig|aktion|preis)\b', re.I)


def ohne_artikel(name):
    """Kein Artikelname erkannt: Nach Abzug von Zahlen, Einheiten, Verpackungs- und Rabattwörtern bleibt kein Wort
    übrig („1,00 € Rabatt2)“, „Ø: ca. 24 cm, ca. 7 L“, „4 x je 150-180-g-Dose (1 kg = 7.50)“). Solche Zeilen haben
    in der Tabelle keinen Nutzen und werden ausgeblendet (Prüfprotokoll: „kein Artikelname erkannt“)."""
    rest = FUELLWOERTER.sub(' ', re.sub(r'[\d.,%€Ø:=()\-–/*+]+', ' ', name))
    return not re.search(r'[A-Za-zÄÖÜäöüß]{2,}', rest)


def visible(r):
    return tier(r) != 'nein'


def to_html(table, open_items, summary):
    e = html.escape
    shown = [r for r in table if visible(r)]
    hidden = len(table) - len(shown)
    check = sum(tier(r) == 'pruefen' for r in shown)

    def row(r):
        name = e(r['artikel']) + (' <b class=p>· bitte prüfen</b>' if tier(r) == 'pruefen' else '') \
            + (f"<br><small>{e(r['variante'])}</small>" if r['variante'] else '')
        return (f"<tr><td>{e(r['haendler'])}</td><td>{name}"
                f"<br><small>{e(r['beschreibung'][:140])}</small>"
                + (f"<br><small class=s>Suchbegriffe: {e(', '.join(r['suchbegriffe']))}</small>" if r.get('suchbegriffe') else '')
                + f"</td><td class=n>{euro(r['preis_cent'])}</td>"
                f"<td class=n>{euro(r['app_preis_cent'])}</td><td class=n>{euro(r['streichpreis_cent'])}</td>"
                f"<td>{e(grundpreis_text(r))}</td><td><small>{e(str(r.get('gueltig_von') or ''))} – {e(str(r.get('gueltig_bis') or ''))}</small></td></tr>")
    head = ("<tr><th>Händler</th><th>Artikel</th><th>Preis €</th><th>App/Karte €</th><th>statt €</th>"
            "<th>Grundpreis</th><th>gültig</th></tr>")
    offen = [r for r in table if tier(r) != 'ja']

    def grund(r):
        g = [REASONS.get(x, x) for x in r.get('gruende') or []] or ['nicht bestätigt (keine Rechenprobe, Lage nicht eindeutig)']
        if ohne_artikel(r.get('artikel') or ''):
            g = ['kein Artikelname erkannt'] + g
        return '; '.join(g)
    debug = ''.join(
        f"<tr><td>{e(r['haendler'])} S.{e(str(r['seite']))}</td><td>{e(r['artikel'] or '(kein Artikeltext)')}"
        f"<br><small>{e((r.get('beschreibung') or '')[:100])}</small></td><td class=n>{euro(r['preis_cent'])}</td>"
        f"<td>{'<b class=p>bitte prüfen</b>' if tier(r) == 'pruefen' else 'ausgeblendet'}</td><td>{e(grund(r))}</td>"
        f"<td><small>{e(r.get('bildpruefung') or '–')}</small></td></tr>"
        for r in sorted(offen, key=lambda r: (tier(r) != 'nein', r['haendler'], r['seite'])))
    debug_block = (f"<details><summary>Warum nicht bestätigt? ({len(offen)} Zeilen: {hidden} ausgeblendet, {check} bitte prüfen)</summary>"
                   "<table><thead><tr><th>Händler</th><th>Artikel</th><th>Preis €</th><th>Anzeige</th><th>Grund</th>"
                   f"<th>Bildprüfung (Antworten der Modelle)</th></tr></thead><tbody>{debug}</tbody></table></details>") if offen else ''
    return f"""<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Angebote der Woche</title><style>body{{font:15px/1.45 system-ui;margin:16px;max-width:1200px}}table{{border-collapse:collapse;width:100%}}
th,td{{border-bottom:1px solid #ddd;padding:5px 6px;text-align:left;vertical-align:top}}th{{position:sticky;top:0;background:#f4f4f4}}
td.n{{text-align:right;white-space:nowrap}}small{{color:#555}}b.p{{color:#b45309;font-weight:600}}input{{font:inherit;padding:6px;width:100%;max-width:420px}}</style>
<h1>Angebote der Woche</h1>
<p>{len(shown)} Angebote aus den Prospekten: {len(shown) - check} verlässlich erkannt (Preis und Artikel unabhängig bestätigt
oder eindeutig zugeordnet), {check} mit <b class=p>bitte prüfen</b> markiert (nicht bestätigt, nach Messung meist trotzdem
richtig). {hidden} weitere Stellen sind vermutlich falsch und ausgeblendet. <a href="angebotstabelle.csv" download>Als CSV herunterladen</a>
· <a href="preisverlauf.html">Preisverlauf</a></p>
<p><input id=q placeholder="Suchen, z. B. Butter, Kaffee, REWE" oninput="for(const t of document.querySelectorAll('tbody tr'))t.hidden=!t.textContent.toLowerCase().includes(this.value.toLowerCase())"></p>
<table><thead>{head}</thead><tbody>{''.join(row(r) for r in shown)}</tbody></table>
<h2>Prüfprotokoll</h2>{debug_block}</html>"""
