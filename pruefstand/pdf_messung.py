"""Misst den PDF-Angebotsleser an einer von Hand geprüften Referenz echter Prospektseiten.

Aufruf: python3 pruefstand/pdf_messung.py <ordner-mit-pdfs> [referenz.json] [--json ausgabe.json] [--fehler]

Gezählt je Referenzangebot:
  richtig+bestätigt   Preis und Name stimmen, automatisch freigegeben
  richtig+unsicher    stimmt, wurde aber nicht freigegeben (geht an die Nachprüfung)
  feldfehler          Angebot gefunden, aber Streich- oder App-Preis falsch
  fehlend             nicht gefunden (davon 'grafik': Preis steht nicht in der Textebene)
Je ausgegebenem Angebot ohne Referenz:
  stiller Fehler      falsch, aber als bestätigt freigegeben  <- darf praktisch nie vorkommen
  falsch+wahrscheinlich  falsch, Zuordnung nur über die Lage (geht an die Bildprüfung)
  falsch+unsicher     falsch, aber nicht freigegeben
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def norm(text):
    return re.sub(r'\s+', ' ', re.sub(r'[*¹²³“„»«"]', '', text.casefold().replace('­', ''))).replace('- ', '-')


def rows_of(offer):
    """Sammelangebote mit Einzelpreisen werden in ihre Artikel aufgelöst."""
    variants = offer.get('varianten') or []
    if variants and (len(variants) >= 2 or offer['preis_art'] == 'ab'):
        out = []
        for v in variants:
            out.append(dict(offer, name=offer['name'] + ' ' + v['variante'], preis_cent=v['cents'], app_preis_cent=None,
                            streichpreis_cent=v.get('uvp'), varianten=[], aus_variante=True))
        return out
    return [offer]


def evaluate(pdf_dir, reference):
    import fitz
    from angebote.pdfleser import read_document
    by_doc = {}
    for page in reference['seiten']:
        name = page.get('datei') or reference['dateien'][page['haendler']]
        by_doc.setdefault((page['haendler'], name), []).append(page['seite'])
    results = {}
    for (retailer, name), numbers in by_doc.items():
        doc = fitz.open(Path(pdf_dir) / name)
        for p in read_document(doc, numbers, retailer)['seiten']:
            results.setdefault(retailer, {})[(name, p['seite'])] = p
    counts = dict(richtig_bestaetigt=0, richtig_wahrscheinlich=0, richtig_unsicher=0, feldfehler=0, fehlend=0, fehlend_grafik=0,
                  stiller_fehler=0, falsch_wahrscheinlich=0, falsch_unsicher=0, referenz=0, ausgabe_bestaetigt=0, ausgabe_wahrscheinlich=0)
    details = []
    for page in reference['seiten']:
        name = page.get('datei') or reference['dateien'][page['haendler']]
        out = [r for o in results[page['haendler']][(name, page['seite'])]['angebote'] for r in rows_of(o)]
        used = set()
        for ref in page['angebote']:
            if ref.get('sammel'):
                hit = [i for i, o in enumerate(out) if i not in used and o['preis_cent'] == ref['preis'] and norm(ref['name']) in norm(o['name'] + ' ' + o['beschreibung'])]
                if hit:
                    used.add(hit[0])
                continue
            counts['referenz'] += 1
            words = norm(ref['name']).split()
            best = None
            # Erst Treffer am Wortanfang ("gesalzen" -> "Gesalzen", nicht "Ungesalzen"), dann auch in Komposita
            # ("margarine" in "Pflanzenmargarine").
            for strict in (True, False):
                for i, o in enumerate(out):
                    if i in used:
                        continue
                    text = norm(o['name'] + ' ' + o['beschreibung'])
                    tokens = set(re.findall(r'[\wäöüß.,-]+', text))
                    found = (lambda w: re.search(r'(?<![a-zäöüß])' + re.escape(w), text) is not None) if strict else (lambda w: w in text)
                    if all((w in tokens) if len(w) <= 2 else found(w) for w in words) and ref['preis'] in (o['preis_cent'], o.get('app_preis_cent')):
                        best = i
                        break
                if best is not None:
                    break
            if best is None:
                key = 'fehlend_grafik' if ref.get('grafik') else 'fehlend'
                counts[key] += 1
                details.append({'art': key, 'haendler': page['haendler'], 'seite': page['seite'], 'referenz': ref})
                continue
            used.add(best)
            o = out[best]
            field = []
            if o['preis_cent'] != ref['preis']:
                field.append(f"preis {o['preis_cent']} statt {ref['preis']}")
            if ref.get('alt') and o.get('streichpreis_cent') not in (ref['alt'], None):
                field.append(f"streichpreis {o.get('streichpreis_cent')} statt {ref['alt']}")
            if (ref.get('app') or None) != (o.get('app_preis_cent') or None):
                field.append(f"app {o.get('app_preis_cent')} statt {ref.get('app')}")
            if field:
                counts['feldfehler'] += 1
                details.append({'art': 'feldfehler', 'haendler': page['haendler'], 'seite': page['seite'], 'referenz': ref,
                                'status': o['status'], 'fehler': field, 'name': o['name']})
            elif o['status'] == 'bestaetigt':
                counts['richtig_bestaetigt'] += 1
            elif o['status'] == 'wahrscheinlich':
                counts['richtig_wahrscheinlich'] += 1
            else:
                counts['richtig_unsicher'] += 1
                details.append({'art': 'richtig_unsicher', 'haendler': page['haendler'], 'seite': page['seite'],
                                'name': o['name'], 'preis': o['preis_cent'], 'gruende': o['gruende']})
        for i, o in enumerate(out):
            if o['status'] == 'bestaetigt':
                counts['ausgabe_bestaetigt'] += 1
            if o['status'] == 'wahrscheinlich':
                counts['ausgabe_wahrscheinlich'] += 1
            if i in used:
                continue
            key = {'bestaetigt': 'stiller_fehler', 'wahrscheinlich': 'falsch_wahrscheinlich'}.get(o['status'], 'falsch_unsicher')
            counts[key] += 1
            details.append({'art': key, 'haendler': page['haendler'], 'seite': page['seite'], 'name': o['name'][:80],
                            'preis': o['preis_cent'], 'pruefungen': o['pruefungen'], 'gruende': o['gruende']})
    found = counts['referenz'] - counts['fehlend'] - counts['fehlend_grafik']
    counts['vollstaendigkeit_prozent'] = round(100 * found / max(1, counts['referenz']), 1)
    counts['automatisch_bestaetigt_prozent'] = round(100 * counts['richtig_bestaetigt'] / max(1, counts['referenz']), 1)
    counts['fehlerquote_bestaetigte_prozent'] = round(100 * (counts['stiller_fehler'] + sum(1 for d in details if d['art'] == 'feldfehler' and d['status'] == 'bestaetigt'))
                                                      / max(1, counts['ausgabe_bestaetigt']), 2)
    return counts, details


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pdfs')
    ap.add_argument('referenz', nargs='?', default=str(Path(__file__).with_name('pdf_referenz.json')))
    ap.add_argument('--json')
    ap.add_argument('--fehler', action='store_true')
    args = ap.parse_args()
    reference = json.loads(Path(args.referenz).read_text())
    counts, details = evaluate(args.pdfs, reference)
    print(json.dumps(counts, ensure_ascii=False, indent=1))
    if args.fehler:
        for d in details:
            print(json.dumps(d, ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(json.dumps({'kennzahlen': counts, 'details': details}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
