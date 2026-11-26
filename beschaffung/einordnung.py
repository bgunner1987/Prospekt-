"""Prospektart am Inhalt erkennen: normaler Wochenprospekt (wie die Zeitungsbeilage) oder Sonderprospekt.

Dateinamen und Adressen verraten die Art nicht zuverlässig (ein Reise-PDF kann
"leaflet_kw48.pdf" heißen). Entschieden wird deshalb am Text: Lebensmittelbegriffe und
Grundpreisangaben ("1 kg = 3.98") gegen Reise-, Tarif-, Mobilfunk- und Spielwarenbegriffe.
"""
import re

FOOD = re.compile(
    r'\b(?:milch|käse|kaese|butter|joghurt|quark|sahne|wurst|schinken|salami|fleisch|hähnchen|haehnchen|hack|rind|'
    r'schwein|lachs|fisch|garnelen|brot|brötchen|toast|mehl|zucker|nudeln?|spaghetti|reis|kartoffeln?|tomaten?|gurken?|'
    r'äpfel|aepfel|apfel|bananen?|orangen?|mandarinen?|trauben|zwiebeln?|möhren|karotten|paprika|salat|obst|gemüse|'
    r'kaffee|tee|saft|mineralwasser|limonade|cola|bier|wein|sekt|schokolade|chips|kekse|pizza|tiefkühl\w*|eier|margarine|'
    r'speiseöl|olivenöl|essig|ketchup|senf|suppe|müsli|cornflakes|frischkäse|mozzarella|gouda|camembert|würstchen|'
    r'aufschnitt|filet|steak|schnitzel|bratwurst|hackfleisch|geflügel|frisch|bio)\b', re.I)
UNIT_PRICE = re.compile(r'(?:\(\s*)?(?:1|100)\s*(?:kg|g|l|ml)\s*[=:]\s*(?:\d|-)|\bkg-preis\b|\bje\s+kg\b', re.I)
SPECIAL = re.compile(
    r'\b(?:reisen?|reiseziel\w*|hotels?|übernachtung\w*|uebernachtung\w*|flug|flüge|kreuzfahrt\w*|urlaub|rundreise|'
    r'halbpension|vollpension|all[- ]inclusive|p\.\s?p\.|pro person|doppelzimmer|anreise|tarif\w*|datenvolumen|flatrate|'
    r'sim-karte|mobilfunk\w*|smartphone|prepaid|lte|5g|spielzeug|spielwaren|ab \d+ jahren|lego|playmobil|puppe\w*|'
    r'fotobuch|fotoservice)\b', re.I)


def classify(texts):
    """Liefert {'art': 'wochenprospekt'|'sonderprospekt'|'unbekannt', 'lebensmittel', 'grundpreise', 'sonder'}."""
    text = ' '.join(t for t in texts if isinstance(t, str))
    food = len(FOOD.findall(text))
    units = len(UNIT_PRICE.findall(text))
    special = len(SPECIAL.findall(text))
    if special >= 5 and special > food + units:
        art = 'sonderprospekt'
    elif len(text.strip()) < 150:
        art = 'unbekannt'
    elif food >= 8 or units >= 3:
        art = 'wochenprospekt'
    else:
        art = 'unbekannt'
    return {'art': art, 'lebensmittel': food, 'grundpreise': units, 'sonder': special, 'zeichen': len(text.strip())}


def acceptable(info):
    """Wochenprospekt; oder reiner Bildprospekt ohne Textebene (Seiten werden dann per OCR geprüft)."""
    return info['art'] == 'wochenprospekt' or (info['art'] == 'unbekannt' and info.get('zeichen', 0) < 600)


def page_is_offer_page(text):
    """Seite eines Wochenprospekts mit Angeboten (nicht Reise-/Tarifseite)."""
    info = classify([text])
    return info['art'] != 'sonderprospekt', info
