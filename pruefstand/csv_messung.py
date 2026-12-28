"""Misst eine Angebotstabelle (CSV vom Pi) an einer von Hand geprüften Referenz.

Aufruf: python3 pruefstand/csv_messung.py angebotstabelle.csv pruefstand/pdf_referenz_….json [--fehler]

Wie pdf_messung.py, aber auf der ausgelieferten Tabelle, also einschließlich der Bildprüfung auf dem Jetson.
Zusätzlich:
  bild_hochgestuft_richtig / _falsch   Zeilen, die nur durch die Bildprüfung 'bestaetigt' wurden (ohne Rechenprobe)
  bild_herabgestuft                    Zeilen mit Grund 'bildpruefung_widerspricht'
"""
import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pdf_messung import norm  # noqa: E402


def cents(text):
    text = (text or '').strip().replace('.', '').replace(',', '.')
    return int(round(float(text) * 100)) if text else None


def load(path):
    text = Path(path).read_text(encoding='utf-8-sig')
    rows = list(csv.DictReader(io.StringIO(text), delimiter=';'))
    out = []
    for r in rows:
        if not r.get('Händler'):
            continue
        out.append({'haendler': r['Händler'].upper(), 'seite': int(r['Seite']), 'text': ' '.join(r[k] or '' for k in ('Artikel', 'Variante', 'Beschreibung')),
                    'preis': cents(r['Preis €']), 'app': cents(r['App-/Kartenpreis €']), 'alt': cents(r['Streichpreis/UVP €']),
                    'status': r['Status'], 'pruefungen': [x.strip() for x in (r.get('Prüfungen') or '').split(',') if x.strip()],
                    'gruende': [x.strip() for x in (r.get('Gründe für unsicher') or '').split(',') if x.strip()],
                    'bild': r.get('Bildprüfung') or ''})
    return out


def found(ref, row, strict):
    text = norm(row['text'])
    tokens = set(re.findall(r'[\wäöüß.,-]+', text))
    hit = (lambda w: re.search(r'(?<![a-zäöüß])' + re.escape(w), text) is not None) if strict else (lambda w: w in text)
    return all((w in tokens) if len(w) <= 2 else hit(w) for w in norm(ref['name']).split()) and ref['preis'] in (row['preis'], row['app'])


def evaluate(rows, reference):
    counts = dict(referenz=0, richtig_bestaetigt=0, richtig_wahrscheinlich=0, richtig_unsicher=0, feldfehler=0, fehlend=0, fehlend_grafik=0,
                  stiller_fehler=0, falsch_wahrscheinlich=0, falsch_unsicher=0, bild_hochgestuft_richtig=0, bild_hochgestuft_falsch=0,
                  bild_herabgestuft_richtig=0, bild_herabgestuft_falsch=0, ausgabe_bestaetigt=0)
    details = []
    pages = {}
    for p in reference['seiten']:
        pages.setdefault((p['haendler'].upper(), p['seite']), []).extend(p['angebote'])
    by_page = {}
    for r in rows:
        by_page.setdefault((r['haendler'], r['seite']), []).append(r)
    by_image = lambda r: 'bildpruefung' in r['pruefungen'] and 'rechenprobe' not in r['pruefungen']
    for key, refs in pages.items():
        out = by_page.get(key, [])
        used = set()
        for ref in refs:
            if ref.get('sammel'):  # Sammelzeile ("Bratpfanne ab 7.99"): darf vorkommen, zählt nicht
                hit = next((i for i, o in enumerate(out) if i not in used and found(ref, o, False)), None)
                if hit is not None:
                    used.add(hit)
                continue
            counts['referenz'] += 1
            best = next((i for strict in (True, False) for i, o in enumerate(out) if i not in used and found(ref, o, strict)), None)
            if best is None:
                k = 'fehlend_grafik' if ref.get('grafik') else 'fehlend'
                counts[k] += 1
                details.append({'art': k, 'seite': key, 'referenz': ref})
                continue
            used.add(best)
            o = out[best]
            wrong = []
            if o['preis'] != ref['preis']:
                wrong.append(f"preis {o['preis']} statt {ref['preis']}")
            if ref.get('alt') and o['alt'] not in (ref['alt'], None):
                wrong.append(f"streichpreis {o['alt']} statt {ref['alt']}")
            if (ref.get('app') or None) != (o['app'] or None):
                wrong.append(f"app {o['app']} statt {ref.get('app')}")
            if wrong:
                counts['feldfehler'] += 1
                details.append({'art': 'feldfehler', 'seite': key, 'referenz': ref, 'status': o['status'], 'fehler': wrong})
                o['falsch'] = True
            else:
                counts['richtig_' + o['status']] += 1
                o['falsch'] = False
            if 'bildpruefung_widerspricht' in o['gruende']:
                counts['bild_herabgestuft_' + ('richtig' if o['falsch'] else 'falsch')] += 1
        for i, o in enumerate(out):
            if o['status'] == 'bestaetigt':
                counts['ausgabe_bestaetigt'] += 1
            if i not in used:
                o['falsch'] = True
                counts[{'bestaetigt': 'stiller_fehler', 'wahrscheinlich': 'falsch_wahrscheinlich'}.get(o['status'], 'falsch_unsicher')] += 1
                details.append({'art': 'falsch_' + o['status'], 'seite': key, 'text': o['text'][:90], 'preis': o['preis'], 'bild': o['bild']})
                if 'bildpruefung_widerspricht' in o['gruende']:
                    counts['bild_herabgestuft_richtig'] += 1
            if o['status'] == 'bestaetigt' and by_image(o):
                counts['bild_hochgestuft_' + ('falsch' if o['falsch'] else 'richtig')] += 1
                if o['falsch']:
                    details.append({'art': 'bild_hochgestuft_falsch', 'seite': key, 'text': o['text'][:90], 'preis': o['preis'], 'bild': o['bild']})
    wrong_confirmed = counts['stiller_fehler'] + sum(1 for d in details if d['art'] == 'feldfehler' and d['status'] == 'bestaetigt')
    counts['automatisch_bestaetigt_prozent'] = round(100 * counts['richtig_bestaetigt'] / max(1, counts['referenz']), 1)
    counts['fehlerquote_bestaetigte_prozent'] = round(100 * wrong_confirmed / max(1, counts['ausgabe_bestaetigt']), 2)
    return counts, details


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('csv')
    ap.add_argument('referenz')
    ap.add_argument('--fehler', action='store_true')
    args = ap.parse_args()
    counts, details = evaluate(load(args.csv), json.loads(Path(args.referenz).read_text()))
    print(json.dumps(counts, ensure_ascii=False, indent=1))
    if args.fehler:
        for d in details:
            print(json.dumps(d, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
