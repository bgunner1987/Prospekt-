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

from . import abgleich, angebotsdatei, wunschliste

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


def planen(wuensche, einkauf_offen, alle, aktuell, gedaechtnis, einst, heute, wb=None):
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
    normale = {abgleich.suche_bauen(abgleich.bereinigen(e['summary']), wb).schluessel for e in einkauf_offen.values()
               if not wunschliste.ist_wunsch_eintrag(e, gedaechtnis, praefix)}
    return wunschliste.planen(wuensche, treffer_je, einkauf_offen, gedaechtnis, einst, heute, {a.schluessel for a in alle},
                              normale, mit_beschreibung=False, wunsch_beschreibung=False, **ANZEIGE)
