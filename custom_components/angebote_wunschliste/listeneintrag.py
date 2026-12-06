"""Listeneinträge lesen und schreiben, ohne fremden Text zu zerstören.

Der Zusatz wird an den Eintrag angehängt: "Butter" -> "Butter / Kerrygold Penny 1,99".
Bei jedem Lauf wird der ursprüngliche Eintrag zurückgewonnen und der Zusatz neu berechnet; gibt es kein
Angebot mehr, steht wieder nur "Butter" da.

Ursprung eines Eintrags (in dieser Reihenfolge):
  1. Gedächtnis: steht genau der zuletzt von uns geschriebene Text da, gilt der gemerkte Ursprung.
  2. Erkennungsmuster: endet der Text auf " / <Vorschlag mit Händler und Preis>", ist das unser Zusatz
     (z. B. nach einem Neustart ohne Gedächtnis oder wenn die Liste den Eintrag kopiert hat).
  3. Sonst hat jemand den Eintrag neu geschrieben oder geändert: der ganze Text ist der Ursprung.

Beschreibung (nur wenn die Liste Beschreibungen unterstützt und es eingeschaltet ist): unser Teil steht hinter
einer Markierungszeile; Text davor gehört dem Benutzer und bleibt unverändert.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MARKE_BESCHREIBUNG = 'Angebote (automatisch):'
PREIS = re.compile(r'\d+,\d{2}')


def ist_unser_zusatz(text, haendler_namen, zwischen=' · '):
    """Besteht der Text genau aus Vorschlägen in unserem Format ('Kurzname Händler 1,99 (App 1,79) ab Mo', getrennt
    mit zwischen; der Kurzname fehlt bei speziellen Wünschen: 'Penny 1,99')? Freier Text des Benutzers ('bei Lidl 1,99 gesehen, lecker') zählt nicht."""
    if not text or not PREIS.search(text):
        return False
    namen = sorted({n for n in haendler_namen if n}, key=len, reverse=True)
    if not namen:
        return False
    vorschlag = re.compile(r'\*?(?:\S.{0,39}? )?(?:' + '|'.join(re.escape(n) for n in namen) + r') \d+,\d{2}'
                           r'(?: \(App \d+,\d{2}\))?(?: ab (?:Mo|Di|Mi|Do|Fr|Sa|So|\d{2}\.\d{2}\.))?', re.I)
    return all(vorschlag.fullmatch(teil.strip()) for teil in text.split(zwischen.strip()) if teil.strip()) \
        and any(teil.strip() for teil in text.split(zwischen.strip()))


def ursprung(summary, uid, gedaechtnis, trenner, haendler_namen, zwischen=' · '):
    """Ursprünglicher Eintrag ohne unseren Zusatz."""
    eintrag = gedaechtnis.get(uid) if uid else None
    if eintrag and summary == eintrag.get('geschrieben'):
        return eintrag.get('original', summary)
    # Von hinten abschneiden, solange der letzte Teil wie unser Zusatz aussieht – auch mehrfach, falls ein
    # ergänzter Eintrag kopiert und erneut ergänzt wurde: "Salz / Pfeffer / Bad Reichenhaller Rewe 0,79" -> "Salz / Pfeffer"
    text = summary
    while True:
        pos = text.rfind(trenner)
        if pos <= 0 or not ist_unser_zusatz(text[pos + len(trenner):], haendler_namen, zwischen):
            return text
        text = text[:pos].rstrip()


def neuer_text(original, zusatz, trenner, max_gesamt=255):
    if not zusatz:
        return original
    text = original + trenner + zusatz
    return text if len(text) <= max_gesamt else original


def beschreibung_trennen(beschreibung):
    """(Text des Benutzers, unser Teil)"""
    b = beschreibung or ''
    pos = b.find(MARKE_BESCHREIBUNG)
    if pos < 0:
        return b, ''
    return b[:pos].rstrip(), b[pos:]


def neue_beschreibung(alt, zeilen, stand):
    eigen, _ = beschreibung_trennen(alt)
    if not zeilen:
        return eigen or None
    unser = MARKE_BESCHREIBUNG + '\n' + '\n'.join('• ' + z for z in zeilen) + (f'\n{stand}' if stand else '')
    return (eigen + '\n\n' + unser) if eigen else unser


@dataclass
class Aenderung:
    uid: str
    vorher: str
    nachher: str
    original: str
    beschreibung_vorher: str | None = None
    beschreibung_nachher: str | None = None
    beschreibung_aendern: bool = False

    @property
    def name_aendern(self):
        return self.vorher != self.nachher

    @property
    def noetig(self):
        return self.name_aendern or self.beschreibung_aendern
