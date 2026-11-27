"""Textebene des Original-PDFs als vorrangiger, aber selbst geprüfter Beleg.

Viele Wochenprospekte (REWE, PENNY, …) enthalten jeden Preis, Produktnamen und Grundpreis exakt als Text mit
Wortpositionen. OCR liest dieselben Stellen fehlerhaft ("11. -", "0,75' l"), und Aufschriften auf Produktfotos
("4in1 Persil DISCS") stehen gar nicht in der Textebene.

Die Textebene wird nicht blind geglaubt: Sie gilt auf einer Seite erst als *bestätigt*, wenn die unabhängige OCR an
mindestens MIN_PAIRS Preisstellen denselben Betrag an derselben Stelle liest und höchstens MAX_DISAGREE der
gemeinsamen Stellen abweichen. Erst dann gilt:

  P1  Preisstelle mit Textebenen-Lesung: Der Betrag der Textebene gilt; abweichende OCR-Lesungen derselben Stelle
      werden als Fehllesung verworfen (bleiben unter discarded_readings nachvollziehbar).
  P2  Reine OCR-Preisstelle auf einer Textzeile der Textebene, die dort keinen Betrag enthält: Fehllesung, verworfen.
  P3  Reine OCR-Preisstelle außerhalb jeder Textzeile, wenn die Textebene fast alle OCR-Preise der Seite enthält:
      Aufschrift auf einem Produktfoto, kein Angebotspreis (Rolle other).
  B1  Beschreibung ohne jede Textzeile der Textebene: Aufschrift auf Produktfoto/Verpackung, keine Beschreibung.
  B2  Beschreibung mit Textebene: Der exakte Text der Textebene ersetzt den OCR-Text (OCR-Text bleibt erhalten).

Eine nicht bestätigte Textebene (z. B. andere Druckfassung, verschobene Ebene) ändert nichts am OCR-Ergebnis.
"""
from collections import Counter
import re

from .common import area, center, intersection

MIN_PAIRS = 3
MAX_DISAGREE = .2
PHOTO_COVERAGE = .85
OCR = ('ppocr', 'tesseract')


def _inside(point, box, margin=0):
    return box[0] - margin <= point[0] <= box[2] + margin and box[1] - margin <= point[1] <= box[3] + margin


def _ocr_value(price):
    votes = Counter(r['value_cents'] for r in price['readings'] if r['engine'] in OCR and r.get('score', 0) >= .8)
    return votes.most_common(1)[0][0] if votes else None


def verify(prices):
    pairs = agree = 0
    for p in prices:
        native = {r['value_cents'] for r in p['readings'] if r['engine'] == 'pdf_text'}
        seen = _ocr_value(p)
        if not native or seen is None:
            continue
        pairs += 1
        agree += seen in native
    verified = pairs >= MIN_PAIRS and (pairs - agree) <= pairs * MAX_DISAGREE
    return {'verifiziert': verified, 'gemeinsame_preisstellen': pairs, 'uebereinstimmend': agree}


def apply_prices(prices, lines):
    """Wendet P1–P3 an. Liefert den Prüfbericht der Textebene dieser Seite."""
    native_lines = [l for l in lines if l.get('engine') == 'pdf_text']
    report = verify(prices) if native_lines else {'verifiziert': False, 'gemeinsame_preisstellen': 0, 'uebereinstimmend': 0}
    report.update(zeilen=len(native_lines), verworfen=[], foto_preise=[])
    if not report['verifiziert']:
        return report
    ocr_only = []
    for p in prices:
        if p.get('duplicate_of'):
            continue
        native = [r for r in p['readings'] if r['engine'] == 'pdf_text']
        if native:
            value = Counter(r['value_cents'] for r in native).most_common(1)[0][0]
            keep = [r for r in p['readings'] if r['value_cents'] == value]
            dropped = [r for r in p['readings'] if r['value_cents'] != value]
            if dropped:
                p['discarded_readings'] = dropped
                report['verworfen'].append({'price_id': p['id'], 'grund': 'abweichend_von_textebene',
                                            'gelesen': sorted({r['value_cents'] for r in dropped}), 'textebene': value})
            best = max((r for r in keep if r['engine'] == 'pdf_text'), key=lambda r: (r['form'] == 'decimal', r['score']))
            roles = [r['role'] for r in keep if r['role'] != 'unknown' and r['engine'] == 'pdf_text'] or \
                    [r['role'] for r in keep if r['role'] != 'unknown']
            p.update(readings=keep, value_cents=value, raw=best['raw'], form=best['form'], score=best['score'],
                     amount_confirmed=True, amount_conflict=False, amount_basis='verified_pdf_text_layer',
                     alternatives=[{'value_cents': value, 'strength': None}])
            if roles:
                p['role'] = Counter(roles).most_common(1)[0][0]
            continue
        ocr_only.append(p)
    with_native = sum(1 for p in prices if not p.get('duplicate_of') and any(r['engine'] == 'pdf_text' for r in p['readings']))
    coverage = with_native / max(1, with_native + len(ocr_only))
    report['textebene_preisabdeckung'] = round(coverage, 3)
    for p in ocr_only:
        b = p['box']
        hosts = [l for l in native_lines if intersection(l['box'], b) / max(1, area(b)) > .5]
        if hosts:
            p['duplicate_of'] = 'textebene:' + hosts[0]['id']
            p['flags'] = p.get('flags', []) + ['ocr_misread_not_a_price_in_text_layer']
            report['verworfen'].append({'price_id': p['id'], 'grund': 'kein_betrag_in_textebene', 'gelesen': [p['value_cents']],
                                        'textebene_zeile': hosts[0]['text'][:80]})
        elif coverage >= PHOTO_COVERAGE:
            p['role'] = 'other'
            p['flags'] = p.get('flags', []) + ['outside_verified_text_layer_photo_text']
            report['foto_preise'].append({'price_id': p['id'], 'gelesen': p['value_cents']})
    return report


def apply_descriptions(descriptions, ignored, lines, report):
    """Wendet B1/B2 an (nur bei bestätigter Textebene)."""
    if not report.get('verifiziert'):
        return descriptions
    native_lines = [l for l in lines if l.get('engine') == 'pdf_text' and re.search(r'[A-Za-zÄÖÜäöüß]{2,}', l['text'])]
    kept = []
    for d in descriptions:
        inside = [l for l in native_lines if _inside(center(l['box']), d['box'], 4)]
        if not inside:
            ignored.append({'id': d['id'], 'text': d['text'], 'reason': 'not_in_verified_text_layer_packaging_or_photo', 'box': d['box']})
            continue
        inside.sort(key=lambda l: (round(l['box'][1] / 8), l['box'][0]))
        d['ocr_text'] = d.get('ocr_text', d['text'])
        d['text'] = ' '.join(l['text'] for l in inside)
        d['text_basis'] = 'verified_pdf_text_layer'
        kept.append(d)
    report['beschreibungen_aus_textebene'] = len(kept)
    report['beschreibungen_verworfen'] = len(descriptions) - len(kept)
    return kept
