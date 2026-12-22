"""Fragen der Bildprüfung: Systemtexte, Frage, Antwortschema und Prüfung der Antwort.

Gemeinsam für den Jetson (zuordnung.py) und den Pi, der dieselben Fragen über HTTP an ein Rig mit mehreren
Grafikkarten stellt (angebote/rig.py). Bewusst ohne Abhängigkeiten.
"""
import json


def decode_reply(text):
    if not isinstance(text, str) or len(text) > 100000:
        raise ValueError('Antwort fehlt oder ist zu groß.')
    clean = text.strip()
    if clean.startswith('```'):
        clean = clean.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    result = json.loads(clean, parse_constant=lambda x: (_ for _ in ()).throw(ValueError('Keine endlichen Zahlen.')))
    if not isinstance(result, dict):
        raise ValueError('JSON-Objekt erwartet.')
    return result


SYSTEM = {
    'preis': ('You check one advertisement in a German supermarket flyer. In the image, exactly one PRICE is marked '
              'with a thick MAGENTA frame. Decide which of the listed product descriptions this price belongs to. '
              'In flyers a price belongs to the product description in the same box or tile, usually directly beside, '
              'above or below it, and not to a neighbouring product in another box. Picture labels and slogans are not '
              'product descriptions. Answer X if none of the listed descriptions belongs to the marked price or if you '
              'cannot tell. Return JSON only: {"answer": "<letter>"}'),
    'name': ('You check one advertisement in a German supermarket flyer. In the image, exactly one PRODUCT DESCRIPTION '
             'is marked with a thick MAGENTA frame. Decide which of the listed prices is the selling price of this '
             'product: the main price in the same box or tile. Crossed-out old prices, unit prices (per kg or litre) and '
             'prices of neighbouring products are not the answer. Answer X if none of the listed prices belongs to the '
             'marked product or if you cannot tell. Return JSON only: {"answer": "<letter>"}'),
    # Messlauf (0.9.3): freie Antworten, ausgewertet erst auf dem Pi bzw. offline
    'foto': ('Du siehst einen Ausschnitt aus einem deutschen Supermarkt-Prospekt. Aller gedruckte Werbetext ist weiß '
             'abgedeckt. Beschreibe das abgebildete Produkt: Marke, wenn sie auf der Verpackung lesbar ist, und die Art '
             'des Produkts (z. B. "Lindt Schokoladen-Weihnachtsmann", "Rindergulasch, rohes Fleisch", "Duftkerze im Glas"). '
             'Höchstens 10 Wörter, auf Deutsch. Erfinde nichts, was nicht zu sehen ist. Nur JSON: {"antwort": "..."}'),
    'lesen': ('Du siehst einen Ausschnitt aus einem deutschen Supermarkt-Prospekt. Genau ein Preis ist dick MAGENTA '
              'umrahmt. Lies den gedruckten Produktnamen, der zu diesem Preis gehört (die Artikelbeschreibung in derselben '
              'Kachel, meist direkt neben, über oder unter dem Preis, nicht die eines Nachbarprodukts). Gib Marke und '
              'Produktname genau so wieder, wie sie gedruckt sind, höchstens 12 Wörter. Nur JSON: {"antwort": "..."}'),
    # 0.9.32 Seitenblick (Messung): die ganze Seite, jeder große Preis nummeriert, jede Beschreibung mit Buchstaben
    'seite': ('You check a full page of a German supermarket flyer. Every large price on the page has a thick MAGENTA '
              'frame with a magenta tag "#n" (n = its number). Product descriptions have a thin BLUE frame with a blue '
              'letter tag. For every numbered price decide which product description it belongs to: the description in '
              'the same box or tile, usually directly beside, above or below the price, not a neighbouring product. '
              'Answer S if the numbered price is crossed out, an old or "instead of" price (statt, UVP) or otherwise not '
              'the selling price. Answer X if the price belongs to none of the lettered descriptions (the product is only '
              'shown in the picture, or the price is a unit price) or if you cannot tell. Several prices can belong to the '
              'same description (for example an app price and the normal price). Slogans, headlines and legal small print '
              'are not product descriptions. Return JSON only, one entry per price number: {"1": "<letter, S or X>", ...}'),
}
FREE = ('foto', 'lesen')
PAGE = ('seite',)


def question(q):
    if q.get('art') in PAGE:
        return ('Prices:\n' + '\n'.join(f"#{p['nr']}: {p['text']}" for p in q['preise'])
                + '\nDescriptions:\n' + '\n'.join(f"{o['key']}: {o['text']}" for o in q['optionen'])
                + '\nFor every price number give the letter of its description, S or X.')
    if q.get('art') in FREE:
        return 'Was zeigt das Foto?' if q['art'] == 'foto' else 'Welcher Produktname gehört zum magenta umrahmten Preis?'
    head = 'Which description belongs to the price in the magenta frame?' if q['art'] == 'preis' else \
        'Which price belongs to the product in the magenta frame?'
    lines = [f"{o['key']}: {o['text']}" for o in q['optionen']] + ['X: none of these / cannot tell']
    return head + '\nOptions:\n' + '\n'.join(lines) + '\nAnswer with the letter only.'


def schema(q):
    if q.get('art') in PAGE:
        allowed = [o['key'] for o in q['optionen']] + ['S', 'X']
        return {'type': 'object', 'properties': {p['nr']: {'type': 'string', 'enum': allowed} for p in q['preise']},
                'required': [p['nr'] for p in q['preise']], 'additionalProperties': False}
    if q.get('art') in FREE:
        return {'type': 'object', 'properties': {'antwort': {'type': 'string', 'maxLength': 160}}, 'required': ['antwort'],
                'additionalProperties': False}
    return {'type': 'object', 'properties': {'answer': {'type': 'string', 'enum': [o['key'] for o in q['optionen']] + ['X']}},
            'required': ['answer'], 'additionalProperties': False}


def parse(raw, q):
    value = decode_reply(raw)
    if q.get('art') in PAGE:
        allowed = {o['key'] for o in q['optionen']} | {'S', 'X'}
        if set(value) != {p['nr'] for p in q['preise']} or any(v not in allowed for v in value.values()):
            raise ValueError('Ungültige Seitenantwort')
        return {k: value[k] for k in (p['nr'] for p in q['preise'])}
    if q.get('art') in FREE:
        text = value.get('antwort')
        if set(value) != {'antwort'} or not isinstance(text, str) or not text.strip() or len(text) > 300:
            raise ValueError('Ungültige freie Antwort')
        return text.strip()
    answer = value.get('answer')
    if set(value) != {'answer'} or answer not in [o['key'] for o in q['optionen']] + ['X']:
        raise ValueError('Ungültige Auswahlantwort')
    return answer
