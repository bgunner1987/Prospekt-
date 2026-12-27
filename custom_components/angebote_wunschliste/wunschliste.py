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
Der Wunsch selbst bleibt auf der Wunschliste (Wünsche wiederholen sich).
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass
import datetime as dt
import re
from typing import Any

from . import listeneintrag
from .abgleich import Suche, Vorschlag


@dataclass
class Aktion:
    """Eine Änderung auf der Einkaufs- oder Zutatenliste."""

    art: str  # hinzufuegen | aendern | entfernen | ergaenzen (Einkaufsliste) | zutat_…
    wunsch_uid: str
    text: str | None = None  # neuer Text auf der Einkaufsliste
    alt: str | None = None  # bisheriger Text
    uid: str | None = None  # uid des Eintrags (Einkaufsliste bzw. Wunschliste)


def planen(
    wuensche: list[dict[str, Any]],
    ergebnisse: dict[str, tuple[Suche | None, list[Vorschlag]]],
    einkauf_offen: dict[str, dict[str, Any]],
    gedaechtnis: dict[str, dict[str, Any]],
    einst: dict[str, Any],
    heute: dt.date,
    aktuelle_schluessel: Collection[str],
    normale_schluessel: Collection[str] = (),
    trenner: str = " / ",
    zwischen: str = " · ",
    max_zeichen: int = 100,
    app_preis: bool = True,
    nummern: dict[str, str] | None = None,
    max_gesamt: int = 100,
    textbau: Callable[[str, str, list[Vorschlag]], str] | None = None,
) -> tuple[list[Aktion], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Liefert (aktionen, neues_gedaechtnis, uebersicht). Keine HA-Aufrufe; die führt der Aufrufer aus.

    wuensche:        offene Einträge der Wunschliste
    ergebnisse:      {wunsch_uid: (suche, vorschlaege)} - nur starke Treffer
    einkauf_offen:   {uid: eintrag} der offenen Einträge auf der Einkaufsliste
    gedaechtnis:     bisheriger Inhalt von wuensche.json
    aktuelle_schluessel: Schlüssel aller derzeit gültigen Angebote (abgehakte Angebote werden danach vergessen)
    normale_schluessel:  Suchschlüssel der normalen Einkaufslisten-Einträge (keine Doppelten)
    textbau:         optional (wunsch_uid, kopf, offene_vorschläge) -> Text (Markt-Modus, 0.13.0)
    """
    praefix = einst.get("praefix", "W: ")
    anzahl = int(einst.get("max_vorschlaege", 2))
    aktionen, neu, uebersicht = [], {}, []
    for w in wuensche:
        wuid, wunsch = w["uid"], w["summary"].strip()
        suche, vorschlaege = ergebnisse.get(wuid, (None, []))
        z = gedaechtnis.get(wuid, {})
        uid = z.get("uid")
        erledigt = set(z.get("erledigt", []))
        item = einkauf_offen.get(uid) if uid else None
        if uid and item is None:  # abgehakt oder gelöscht
            erledigt |= set(z.get("angebote", []))
            uid = None
        elif item is not None and item["summary"] != z.get("geschrieben"):
            # von Hand geändert: gehört euch
            erledigt |= set(z.get("angebote", []))
            uid, item = None, None
        offen = [v for v in vorschlaege if v.angebot_schluessel not in erledigt]
        # steht der Artikel schon normal auf der Liste? (alle Wörter des Wunsches im Eintrag: "Ofenkäse für Samstag")
        wunsch_woerter = set(suche.schluessel.split()) if suche else set()
        doppelt = bool(wunsch_woerter) and any(
            wunsch_woerter <= set(n.split()) for n in normale_schluessel
        )
        geschrieben = None
        if offen and not doppelt:
            if textbau is not None:
                text = textbau(wuid, praefix + wunsch, offen[:anzahl])
            else:
                text = listeneintrag.text_mit_zusatz(
                    (nummern or {}).get(wuid, "") + praefix + wunsch,
                    offen[:anzahl],
                    heute,
                    trenner,
                    zwischen,
                    max_gesamt,
                    app_preis,
                )
            if item is None:
                vorhanden = next(
                    (u for u, e in einkauf_offen.items() if e["summary"] == text), None
                )
                if vorhanden:  # schon da (z. B. uid nach dem Hinzufügen nicht zuzuordnen): übernehmen statt verdoppeln
                    uid, item = vorhanden, einkauf_offen[vorhanden]
                else:
                    aktionen.append(Aktion("hinzufuegen", wuid, text=text))
            if item is not None and item["summary"] != text:
                aktionen.append(
                    Aktion("aendern", wuid, text=text, alt=item["summary"], uid=uid)
                )
            geschrieben = text
            angebote = [v.angebot_schluessel for v in offen]
        else:
            if item is not None:
                aktionen.append(Aktion("entfernen", wuid, alt=item["summary"], uid=uid))
            uid, angebote = None, []
        neu[wuid] = {
            "wunsch": wunsch,
            "uid": uid,
            "geschrieben": geschrieben,
            "angebote": angebote,
            "erledigt": sorted(k for k in erledigt if k in aktuelle_schluessel),
        }
        uebersicht.append(
            {
                "wunsch": wunsch,
                "auf_der_liste": geschrieben is not None,
                "text": geschrieben,
                "erledigt": bool(vorschlaege) and not offen,
                "doppelt": doppelt,
                "vorschlaege": [v.als_dict(heute) for v in vorschlaege[:anzahl]],
            }
        )
    # Wünsche, die nicht mehr auf der Wunschliste stehen: eigenen Eintrag wegräumen. Nicht, wenn ihn eben ein anderer
    # Wunsch mit demselben Text übernommen hat (Wunsch gelöscht und gleich wieder angelegt).
    uebernommen = {z["uid"] for z in neu.values() if z["uid"]}
    for wuid, z in gedaechtnis.items():
        if wuid in neu or z.get("uid") in uebernommen:
            continue
        item = einkauf_offen.get(z["uid"]) if z.get("uid") else None
        if item is not None and item["summary"] == z.get("geschrieben"):
            aktionen.append(
                Aktion("entfernen", wuid, alt=item["summary"], uid=z["uid"])
            )
    return aktionen, neu, uebersicht


def ist_wunsch_eintrag(
    eintrag: dict[str, Any], gedaechtnis: dict[str, dict[str, Any]], praefix: str
) -> bool:
    """Gehört der Einkaufslisten-Eintrag zur Wunschliste? (dann ergänzt der normale Abgleich ihn nicht)."""
    if any(z.get("uid") == eintrag["uid"] for z in gedaechtnis.values()):
        return True
    return bool(praefix) and re.sub(r"^\d{2,3}\. ", "", eintrag["summary"]).startswith(
        praefix.strip()
    )
