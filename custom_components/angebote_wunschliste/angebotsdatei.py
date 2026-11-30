"""Liest die Angebotstabelle(n) der Prospekterkennung – die einzige Schnittstelle zur Erkennung.

Unterstützt (an der Kopfzeile erkannt, Spaltenreihenfolge egal):
  * angebotstabelle.csv  (Wochentabelle aus der PDF-Textebene: Händler;Seite;Artikel;Variante;Beschreibung;Preis €;…)
  * angebote.csv         (Export der Angebotsdatenbank: woche;haendler;artikel;variante;menge;preis_eur;…)
  * jede andere CSV mit mindestens Händler, Artikel und Preis (Semikolon, Komma oder Tabulator).

Vertrag und Spalten: SCHNITTSTELLE.md. Fehlende optionale Spalten sind erlaubt.
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path


def _schluessel(text):
    t = unicodedata.normalize('NFKD', (text or '').casefold().replace('ß', 'ss'))
    t = ''.join(c for c in t if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]', '', t)


# Spaltenname (normalisiert) -> Feld. Neue Namen der Erkennung hier ergänzen.
SPALTEN = {
    'haendler': 'haendler', 'handler': 'haendler', 'markt': 'haendler', 'retailer': 'haendler', 'geschaeft': 'haendler',
    'artikel': 'artikel', 'name': 'artikel', 'produkt': 'artikel', 'bezeichnung': 'artikel',
    'variante': 'variante', 'sorte': 'variante',
    'beschreibung': 'beschreibung', 'details': 'beschreibung', 'text': 'beschreibung',
    'preis': 'preis', 'preiseur': 'preis', 'verkaufspreis': 'preis', 'preise': 'preis',
    'appkartenpreis': 'app_preis', 'apppreiseur': 'app_preis', 'apppreis': 'app_preis', 'kartenpreis': 'app_preis',
    'streichpreisuvp': 'streichpreis', 'streichpreiseur': 'streichpreis', 'streichpreis': 'streichpreis', 'uvp': 'streichpreis',
    'grundpreis': 'grundpreis', 'grundpreiseur': 'grundpreis_wert', 'grundpreiseinheit': 'grundpreis_einheit',
    'gultigvon': 'gueltig_von', 'gueltigvon': 'gueltig_von', 'gultigab': 'gueltig_von', 'gueltigab': 'gueltig_von',
    'gultigbis': 'gueltig_bis', 'gueltigbis': 'gueltig_bis',
    'status': 'status', 'menge': 'menge', 'seite': 'seite', 'prospektseite': 'seite', 'woche': 'woche',
    'quelle': 'quelle', 'rabatt': 'rabatt',
    # Vorschlag für die Erkennung (optional): allgemeine Einkaufsbegriffe je Angebot, z. B. "Butter|Brotaufstrich"
    'suchbegriffe': 'suchbegriffe', 'oberbegriffe': 'suchbegriffe', 'schlagworte': 'suchbegriffe', 'warengruppe': 'suchbegriffe',
}
PFLICHT = ('haendler', 'artikel', 'preis')
STATUS = {'bestatigt': 'bestaetigt', 'bestaetigt': 'bestaetigt', 'wahrscheinlich': 'wahrscheinlich',
          'unsicher': 'unsicher', 'offen': 'offen', '': 'offen'}
STATUS_RANG = {'bestaetigt': 3, 'wahrscheinlich': 2, 'offen': 1, 'unsicher': 0}


class DateiFehler(ValueError):
    pass


@dataclass
class Angebot:
    haendler: str
    artikel: str
    preis_cent: int
    variante: str = ''
    beschreibung: str = ''
    app_preis_cent: int | None = None
    streichpreis_cent: int | None = None
    grundpreis_cent: int | None = None
    grundpreis_einheit: str | None = None
    gueltig_von: datetime.date | None = None
    gueltig_bis: datetime.date | None = None
    status: str = 'offen'
    menge: str = ''
    seite: str = ''
    datei: str = ''
    suchbegriffe: list = field(default_factory=list)

    @property
    def schluessel(self):
        """Stabil über Läufe: gleicher Artikel, Preis und Zeitraum beim gleichen Händler."""
        raw = '|'.join([self.haendler, _schluessel(self.artikel), _schluessel(self.variante), str(self.preis_cent),
                        str(self.gueltig_bis or '')])
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    @property
    def text_schluessel(self):
        """Nur der Artikeltext (für KI-Antworten, die über Wochen gültig bleiben)."""
        return hashlib.sha1((_schluessel(self.artikel) + '|' + _schluessel(self.variante)).encode()).hexdigest()[:16]

    @property
    def anzeige_text(self):
        teile = [self.artikel]
        if self.variante:
            teile.append(self.variante)
        if self.beschreibung:
            teile.append(self.beschreibung[:120])
        return ' | '.join(teile)


def euro_cent(text):
    """'1,99' / '1.99' / '1,99 €' / '-.99' -> 199; leer/ungültig -> None."""
    if text is None:
        return None
    t = str(text).strip().replace('€', '').replace('EUR', '').strip()
    if not t:
        return None
    t = t.replace(' ', '')
    if re.fullmatch(r'-?\.\d{1,2}', t) or re.fullmatch(r'-[.,]\d{2}', t):
        t = '0' + t.lstrip('-')
    t = t.replace('-', '') if re.fullmatch(r'\d+[.,]-', t) else t
    if ',' in t and '.' in t:
        t = t.replace('.', '').replace(',', '.')
    else:
        t = t.replace(',', '.')
    try:
        value = float(t)
    except ValueError:
        return None
    if value < 0 or value > 100000:
        return None
    return int(round(value * 100))


GRUNDPREIS = re.compile(r'(\d+(?:[.,]\d+)?)\s*(?:[–-]\s*(\d+(?:[.,]\d+)?))?\s*(?:€|eur)?\s*/\s*(\d*\s*[a-zäöüß.]+)', re.I)


def grundpreis(text):
    """'7,96 €/kg' -> (796, 'kg'); '7,96 – 9,20 €/kg' -> (796, 'kg'); unbekannt -> (None, None)."""
    m = GRUNDPREIS.search(text or '')
    if not m:
        return None, None
    cents = euro_cent(m.group(1))
    unit = re.sub(r'\s+', ' ', m.group(3).strip().casefold().rstrip('.'))
    unit = {'liter': 'l', 'ltr': 'l', 'stk': 'stück', 'st': 'stück'}.get(unit, unit)
    return cents, unit


def datum(text):
    t = (text or '').strip()
    if not t:
        return None
    try:
        return datetime.date.fromisoformat(t[:10])
    except ValueError:
        pass
    m = re.fullmatch(r'(\d{1,2})\.(\d{1,2})\.(\d{2,4})?', t)
    if m:
        year = int(m.group(3)) if m.group(3) else datetime.date.today().year
        year += 2000 if year < 100 else 0
        try:
            return datetime.date(year, int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def wochen_ende(text):
    """'2026-KW48' -> Samstag dieser Woche (Prospektwochen enden samstags)."""
    m = re.fullmatch(r'(\d{4})-KW(\d{1,2})', (text or '').strip())
    if not m:
        return None
    try:
        return datetime.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 6)
    except ValueError:
        return None


def _zelle(value):
    value = (value or '').strip()
    # Die Datenbank schützt Zellen gegen Formel-Ausführung mit einem Apostroph; hier zurücknehmen.
    if value.startswith("'") and value[1:2] in ('=', '+', '-', '@'):
        value = value[1:]
    return value


def _dekodieren(raw):
    for enc in ('utf-8-sig', 'cp1252'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'replace')


def lesen(pfad):
    """Alle Angebote einer CSV-Datei. Wirft DateiFehler bei fehlenden Pflichtspalten."""
    pfad = Path(pfad).expanduser()
    return aus_bytes(pfad.read_bytes(), pfad.name)


PRUEFEN = re.compile(r'\s*[–-]\s*bitte prüfen\s*$', re.I)


def aus_bytes(raw, name='angebotstabelle.csv'):
    """Wie lesen(), aber aus dem Inhalt (Home Assistant holt die Tabelle per HTTP vom Pi).
    Angebotsfinder ab 0.9.9: „– bitte prüfen“ am Artikel wird entfernt, die Zeile behält Status 'unsicher'."""
    class _Name(str):
        @property
        def name(self):
            return str(self)
    pfad = _Name(name)
    text = _dekodieren(raw)
    if not text.strip():
        return []
    kopf = text.splitlines()[0]
    trenner = max((';', ',', '\t'), key=kopf.count)
    reader = csv.reader(io.StringIO(text), delimiter=trenner)
    spalten = next(reader)
    zuordnung = {}
    for i, name in enumerate(spalten):
        feld = SPALTEN.get(_schluessel(name))
        if feld and feld not in zuordnung:
            zuordnung[feld] = i
    fehlend = [f for f in PFLICHT if f not in zuordnung]
    if fehlend:
        raise DateiFehler(f'{pfad.name}: Spalte(n) {", ".join(fehlend)} fehlen (Kopfzeile: {kopf[:120]})')
    out = []
    for zeile in reader:
        if not any(z.strip() for z in zeile):
            continue
        get = lambda f: _zelle(zeile[zuordnung[f]]) if f in zuordnung and zuordnung[f] < len(zeile) else ''
        preis = euro_cent(get('preis'))
        artikel = PRUEFEN.sub('', get('artikel'))
        if preis is None or not artikel or artikel.startswith('(Preis ohne'):
            continue
        g_cent, g_einheit = grundpreis(get('grundpreis'))
        if g_cent is None and get('grundpreis_wert'):
            g_cent, g_einheit = euro_cent(get('grundpreis_wert')), (get('grundpreis_einheit') or None)
        bis = datum(get('gueltig_bis')) or wochen_ende(get('woche'))
        out.append(Angebot(
            haendler=get('haendler'), artikel=artikel, preis_cent=preis, variante=get('variante'),
            beschreibung=get('beschreibung'), app_preis_cent=euro_cent(get('app_preis')),
            streichpreis_cent=euro_cent(get('streichpreis')), grundpreis_cent=g_cent, grundpreis_einheit=g_einheit,
            gueltig_von=datum(get('gueltig_von')), gueltig_bis=bis,
            status=STATUS.get(_schluessel(get('status')), 'offen'), menge=get('menge'), seite=get('seite'),
            datei=pfad.name, suchbegriffe=[s.strip() for s in re.split(r'[|,]', get('suchbegriffe')) if s.strip()]))
    return out


def alle_lesen(pfade):
    """Mehrere Dateien zusammenführen. Doppelte Angebote (z. B. Wochentabelle und Datenbank-Export)
    zählen einmal; es gilt der Datensatz aus der zuerst genannten Datei. Liefert (angebote, bericht)."""
    gesehen, angebote, bericht = {}, [], []
    for pfad in pfade:
        p = Path(pfad).expanduser()
        if not p.is_file():
            bericht.append({'datei': str(p), 'status': 'fehlt'})
            continue
        try:
            zeilen = lesen(p)
        except (OSError, DateiFehler, csv.Error) as exc:
            bericht.append({'datei': str(p), 'status': 'fehler', 'fehler': str(exc)[:300]})
            continue
        neu = 0
        for a in zeilen:
            if a.schluessel in gesehen:
                continue
            gesehen[a.schluessel] = a
            angebote.append(a)
            neu += 1
        bericht.append({'datei': str(p), 'status': 'ok', 'zeilen': len(zeilen), 'neu': neu,
                        'geaendert': p.stat().st_mtime})
    return angebote, bericht


def aktuelle(angebote, heute=None, vorschau_tage=3, status_ausschliessen=('unsicher',), datei_alter=None):
    """Nur Angebote, die heute gelten oder in den nächsten Tagen beginnen.
    Ohne Gültigkeitsangabe zählt ein Angebot nur, wenn seine Datei höchstens 7 Tage alt ist."""
    heute = heute or datetime.date.today()
    grenze = heute + datetime.timedelta(days=vorschau_tage)
    out = []
    for a in angebote:
        if a.status in status_ausschliessen:
            continue
        if a.gueltig_bis and a.gueltig_bis < heute:
            continue
        if a.gueltig_von and a.gueltig_von > grenze:
            continue
        if not a.gueltig_bis and not a.gueltig_von and datei_alter is not None and datei_alter.get(a.datei, 0) > 7:
            continue
        out.append(a)
    return out
