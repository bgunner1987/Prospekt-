"""Wunschliste: Wünsche wandern auf die Einkaufsliste, sobald sie im Angebot sind.

Auf der Wunschliste (eigene To-do-Liste in Home Assistant, z. B. todo.wunschliste) steht etwa
"Ofenkäse", "M&M's" oder "Handschuhe Aldi". Ist ein Wunsch im Angebot, erscheint auf der Einkaufsliste:

    Wunsch: Ofenkäse / Rougette Lidl 2,49

Lebenslauf je Wunsch (gemerkt in zustand/wuensche.json, über die uid der Einträge):
  * Angebot da, noch nicht auf der Einkaufsliste  -> Eintrag hinzufügen
  * Angebot ändert sich (Preis, Händler)          -> eigenen Eintrag aktualisieren
  * Eintrag abgehakt (gekauft) oder gelöscht      -> für diese Angebote nicht wieder eintragen; erst ein neues Angebot
                                                     (z. B. nächste Woche) setzt den Wunsch erneut auf die Liste
  * Eintrag von Hand geändert                     -> gehört ab dann euch und wird nicht mehr angefasst
  * Angebot vorbei                                -> eigenen, unveränderten Eintrag entfernen
  * Wunsch von der Wunschliste gelöscht/abgehakt  -> eigenen, unveränderten Eintrag entfernen
  * Steht derselbe Artikel schon normal auf der Einkaufsliste, wird kein zweiter Eintrag angelegt.
Der Wunsch selbst bleibt auf der Wunschliste (Wünsche wiederholen sich). Kann die Wunschliste Beschreibungen,
steht dort, wo und bis wann es den Wunsch gerade gibt.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import abgleich, listeneintrag


@dataclass
class Aktion:
    art: str                       # hinzufuegen | aendern | entfernen | wunsch_beschreibung | ergaenzen (Einkaufsliste)
    wunsch_uid: str
    text: str | None = None        # neuer Text auf der Einkaufsliste
    alt: str | None = None         # bisheriger Text
    uid: str | None = None         # uid des Eintrags (Einkaufsliste bzw. Wunschliste)
    beschreibung: str | None = None


def _zeilen(vorschlaege, heute, anzahl=3):
    return [v.zeile(heute) for v in vorschlaege[:anzahl]]


def planen(wuensche, ergebnisse, einkauf_offen, gedaechtnis, einst, heute, aktuelle_schluessel,
           normale_schluessel=(), mit_beschreibung=False, wunsch_beschreibung=False, trenner=' / ', zwischen=' · ',
           max_zeichen=100, app_preis=True, nummern=None):
    """Liefert (aktionen, neues_gedaechtnis, uebersicht). Keine HA-Aufrufe; die führt der Aufrufer aus.

    wuensche:        offene Einträge der Wunschliste
    ergebnisse:      {wunsch_uid: (suche, vorschlaege)} – nur starke Treffer
    einkauf_offen:   {uid: eintrag} der offenen Einträge auf der Einkaufsliste
    gedaechtnis:     bisheriger Inhalt von wuensche.json
    aktuelle_schluessel: Schlüssel aller derzeit gültigen Angebote (abgehakte Angebote werden danach vergessen)
    normale_schluessel:  Suchschlüssel der normalen Einkaufslisten-Einträge (keine Doppelten)
    """
    praefix = einst.get('praefix', 'W: ')
    anzahl = int(einst.get('max_vorschlaege', 2))
    aktionen, neu, uebersicht = [], {}, []
    for w in wuensche:
        wuid, wunsch = w['uid'], w['summary'].strip()
        suche, vorschlaege = ergebnisse.get(wuid, (None, []))
        z = gedaechtnis.get(wuid, {})
        uid = z.get('uid')
        erledigt = set(z.get('erledigt', []))
        item = einkauf_offen.get(uid) if uid else None
        if uid and item is None:                                   # abgehakt oder gelöscht
            erledigt |= set(z.get('angebote', []))
            uid = None
        elif item is not None and item['summary'] != z.get('geschrieben'):   # von Hand geändert: gehört euch
            erledigt |= set(z.get('angebote', []))
            uid, item = None, None
        offen = [v for v in vorschlaege if v.angebot_schluessel not in erledigt]
        # steht der Artikel schon normal auf der Liste? (alle Wörter des Wunsches im Eintrag: "Ofenkäse für Samstag")
        wunsch_woerter = set(suche.schluessel.split()) if suche else set()
        doppelt = bool(wunsch_woerter) and any(wunsch_woerter <= set(n.split()) for n in normale_schluessel)
        geschrieben = None
        if offen and not doppelt:
            zusatz = abgleich.zusatztext(offen[:anzahl], heute, zwischen, max_zeichen, app_preis)
            text = listeneintrag.neuer_text((nummern or {}).get(wuid, '') + praefix + wunsch, zusatz, trenner)
            beschreibung = None
            if mit_beschreibung:
                beschreibung = listeneintrag.neue_beschreibung(None, _zeilen(offen, heute) + ['Von der Wunschliste. Abhaken = erledigt; '
                                                                                         'erscheint wieder beim nächsten Angebot.'], None)
            if item is None:
                vorhanden = next((u for u, e in einkauf_offen.items() if e['summary'] == text), None)
                if vorhanden:  # schon da (z. B. uid nach dem Hinzufügen nicht zuzuordnen): übernehmen statt verdoppeln
                    uid, item = vorhanden, einkauf_offen[vorhanden]
                else:
                    aktionen.append(Aktion('hinzufuegen', wuid, text=text, beschreibung=beschreibung))
            if item is not None and (item['summary'] != text or (mit_beschreibung and (item.get('description') or None) != beschreibung)):
                aktionen.append(Aktion('aendern', wuid, text=text, alt=item['summary'], uid=uid, beschreibung=beschreibung))
            geschrieben = text
            angebote = [v.angebot_schluessel for v in offen]
        else:
            if item is not None:
                aktionen.append(Aktion('entfernen', wuid, alt=item['summary'], uid=uid))
            uid, angebote = None, []
        if wunsch_beschreibung:
            zeilen = _zeilen(vorschlaege, heute)
            if zeilen and doppelt:
                zeilen.append('steht schon auf der Einkaufsliste')
            elif zeilen and not offen:
                zeilen.append('diese Angebote sind schon abgehakt')
            neu_b = listeneintrag.neue_beschreibung(w.get('description'), zeilen, None)
            if (w.get('description') or None) != (neu_b or None):
                aktionen.append(Aktion('wunsch_beschreibung', wuid, uid=wuid, beschreibung=neu_b))
        neu[wuid] = {'wunsch': wunsch, 'uid': uid, 'geschrieben': geschrieben,
                     'angebote': angebote, 'erledigt': sorted(k for k in erledigt if k in aktuelle_schluessel)}
        uebersicht.append({'wunsch': wunsch, 'auf_der_liste': geschrieben is not None, 'text': geschrieben,
                           'erledigt': bool(vorschlaege) and not offen, 'doppelt': doppelt,
                           'vorschlaege': [v.als_dict(heute) for v in vorschlaege[:anzahl]]})
    # Wünsche, die nicht mehr auf der Wunschliste stehen: eigenen Eintrag wegräumen
    for wuid, z in gedaechtnis.items():
        if wuid in neu:
            continue
        item = einkauf_offen.get(z.get('uid')) if z.get('uid') else None
        if item is not None and item['summary'] == z.get('geschrieben'):
            aktionen.append(Aktion('entfernen', wuid, alt=item['summary'], uid=z['uid']))
    return aktionen, neu, uebersicht


def ist_wunsch_eintrag(eintrag, gedaechtnis, praefix):
    """Gehört der Einkaufslisten-Eintrag zur Wunschliste? (dann ergänzt der normale Abgleich ihn nicht)"""
    if any(z.get('uid') == eintrag['uid'] for z in gedaechtnis.values()):
        return True
    return bool(praefix) and re.sub(r'^\d{2}\. ', '', eintrag['summary']).startswith(praefix.strip())
