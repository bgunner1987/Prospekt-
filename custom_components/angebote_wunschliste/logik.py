"""Abgleich Wunschliste ↔ Wochenangebote, ohne Home Assistant (in Tests direkt aufrufbar).

Regeln (aus der Einkaufsliste 0.2.0 übernommen, siehe wunschliste.py und abgleich.py):
  * Allgemeiner Wunsch ("Schokolade", "Käse") findet passende Angebote samt Unterarten und Wortbildung
    (Vollmilchschokolade, aber keine Schokoladenkekse). Spezieller Wunsch ("M&M's", "Ferrero Rocher") findet nur
    Angebote, in deren Artikelnamen genau das steht. "Handschuhe Aldi" sucht nur bei Aldi.
  * Nur Treffer im Artikelnamen (nicht im Kleingedruckten): Ungefragt soll nichts Falsches auf die Liste.
  * Auf der Einkaufsliste: "Wunsch: <Wunsch> / <Angebot Händler Preis>". Stammt das Angebot aus einer nicht
    bestätigten Zeile des Angebotsfinders („bitte prüfen“), steht "(unsicher)" dahinter.
  * Der Wunsch bleibt auf der Wunschliste. Abgehakt auf der Einkaufsliste = für diese Angebote erledigt; ein neues
    Angebot setzt ihn wieder darauf. Angebot vorbei: Eintrag verschwindet. Von Hand geändert: gehört euch.
"""
from __future__ import annotations

import re

from . import abgleich, angebotsdatei, listeneintrag, wunschliste
from .wunschliste import Aktion

ANZEIGE = {'trenner': ' / ', 'zwischen': ' · ', 'max_zeichen': 100, 'app_preis': True}
VORSCHAU_TAGE = 3


def angebote_lesen(raw: bytes, heute):
    """(alle, aktuell): alle Zeilen der Tabelle und die heute (oder in den nächsten Tagen) gültigen.
    Zeilen mit „bitte prüfen“ (Status unsicher) bleiben drin und werden im Text markiert."""
    alle = angebotsdatei.aus_bytes(raw)
    return alle, angebotsdatei.aktuelle(alle, heute, VORSCHAU_TAGE, status_ausschliessen=())


def haendler_index(angebote):
    """Händlerwort -> Händler der Tabelle ('aldi' -> {'ALDI_NORD'})."""
    index = {}
    for roh in {a.haendler for a in angebote} | set(abgleich.HAENDLER_NAMEN):
        for w in abgleich.haendler_woerter_von(roh, {}):
            index.setdefault(w, set()).add(roh)
    return index


def wunsch_treffer(text, angebote, wb, heute, cache, index):
    """(suche, vorschläge) für einen Wunsch – nur starke Treffer (im Artikelnamen)."""
    such_text, haendler = abgleich.haendler_aus_eintrag(text, set(index))
    if haendler:
        erlaubt = set().union(*(index[h] for h in haendler))
        angebote = [a for a in angebote if a.haendler in erlaubt]
    suche = abgleich.suche_bauen(such_text, wb)
    treffer = [t for t in abgleich.treffer_finden(suche, angebote, wb, cache) if t.staerke >= 2]
    return suche, abgleich.auswaehlen(suche, treffer, None, 5, heute)


def planen(wuensche, einkauf_offen, alle, aktuell, gedaechtnis, einst, heute, wb=None, originale=None):
    """Liefert (aktionen, neues_gedaechtnis, übersicht) wie wunschliste.planen.

    wuensche:      offene Einträge der Wunschliste [{'uid', 'summary', ...}]
    einkauf_offen: {uid: eintrag} der offenen Einträge der Einkaufsliste
    einst:         {'praefix': 'Wunsch: ', 'max_vorschlaege': 2}
    """
    wb = wb or abgleich.Woerterbuch.laden()
    index = haendler_index(aktuell)
    cache = {}
    treffer_je = {w['uid']: wunsch_treffer(w['summary'], aktuell, wb, heute, cache, index) for w in wuensche}
    praefix = einst.get('praefix', 'Wunsch: ')
    originale = originale or {}
    normale = {abgleich.suche_bauen(abgleich.bereinigen(originale.get(e['uid'], e['summary'])), wb).schluessel
               for e in einkauf_offen.values() if not wunschliste.ist_wunsch_eintrag(e, gedaechtnis, praefix)}
    return wunschliste.planen(wuensche, treffer_je, einkauf_offen, gedaechtnis, einst, heute, {a.schluessel for a in alle},
                              normale, mit_beschreibung=False, wunsch_beschreibung=False, **ANZEIGE)


def haendler_namen(angebote):
    return {abgleich.haendler_name(a.haendler, None) for a in angebote} | set(abgleich.HAENDLER_NAMEN.values())


def einkauf_planen(einkauf_offen, alle, aktuell, gedaechtnis, wunsch_gedaechtnis, einst, heute, wb=None):
    """Normale Einträge der Einkaufsliste mit Angeboten ergänzen: „Butter“ -> „Butter / Kerrygold Penny 2,22“
    (Einkaufsliste 0.2.0). Angebot vorbei: wieder „Butter“. Von Hand geändert: der neue Text gilt als Eintrag.
    Wunsch-Einträge („Wunsch: …“) bleiben außen vor. Text nach einem Komma ist eine Notiz, keine Suchbedingung
    („Kartoffeln, kleines Netz“ sucht Kartoffeln).

    gedaechtnis: {uid: {'original', 'geschrieben'}} aus dem letzten Lauf.
    Liefert (aktionen mit art 'ergaenzen', neues_gedaechtnis, übersicht, originale {uid: ursprünglicher Text})."""
    wb = wb or abgleich.Woerterbuch.laden()
    index = haendler_index(aktuell)
    namen = haendler_namen(alle)
    praefix = einst.get('praefix', 'Wunsch: ')
    anzahl = int(einst.get('max_vorschlaege', 2))
    trenner, zwischen = ANZEIGE['trenner'], ANZEIGE['zwischen']
    cache, aktionen, neu, uebersicht, originale = {}, [], {}, [], {}
    for uid, e in einkauf_offen.items():
        if wunschliste.ist_wunsch_eintrag(e, wunsch_gedaechtnis, praefix):
            continue
        summary = e['summary']
        original = listeneintrag.ursprung(summary, uid, gedaechtnis, trenner, namen, zwischen)
        originale[uid] = original
        such_text = re.split(r',(?!\d)', original)[0].strip() or original
        _, vorschlaege = wunsch_treffer(such_text, aktuell, wb, heute, cache, index)
        zusatz = abgleich.zusatztext(vorschlaege[:anzahl], heute, zwischen, ANZEIGE['max_zeichen'], ANZEIGE['app_preis'])
        nachher = listeneintrag.neuer_text(original, zusatz, trenner)
        if nachher != summary:
            aktionen.append(Aktion('ergaenzen', '', text=nachher, alt=summary, uid=uid))
        if nachher != original:
            neu[uid] = {'original': original, 'geschrieben': nachher}
        if vorschlaege:
            uebersicht.append({'eintrag': original, 'text': nachher,
                               'angebote': [v.text(heute) for v in vorschlaege[:anzahl]]})
    return aktionen, neu, uebersicht, originale
