"""Abgleich Wunschliste ↔ Wochenangebote, ohne Home Assistant (in Tests direkt aufrufbar).

Regeln (aus der Einkaufsliste 0.2.0 übernommen, siehe wunschliste.py und abgleich.py):
  * Allgemeiner Wunsch ("Schokolade", "Käse") findet passende Angebote samt Unterarten und Wortbildung
    (Vollmilchschokolade, aber keine Schokoladenkekse). Spezieller Wunsch ("M&M's", "Ferrero Rocher") findet nur
    Angebote, in deren Artikelnamen genau das steht. "Handschuhe Aldi" sucht nur bei Aldi.
  * Nur Treffer im Artikelnamen (nicht im Kleingedruckten): Ungefragt soll nichts Falsches auf die Liste.
  * Auf der Einkaufsliste: "W: <Wunsch> / <Angebot Händler Preis>", "*" vor Bestpreisen. Stammt das Angebot aus einer nicht
    bestätigten Zeile des Angebotsfinders („bitte prüfen“), steht "(unsicher)" dahinter.
  * Der Wunsch bleibt auf der Wunschliste. Abgehakt auf der Einkaufsliste = für diese Angebote erledigt; ein neues
    Angebot setzt ihn wieder darauf. Angebot vorbei: Eintrag verschwindet. Von Hand geändert: gehört euch.
"""
from __future__ import annotations

import datetime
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


def _woche(datum):
    return tuple(datum.isocalendar()[:2]) if datum else None


def _je_einheit(a):
    """Grundpreis in Cent mit App-Preis eingerechnet, oder None."""
    if not a.grundpreis_cent or not a.grundpreis_einheit:
        return None
    return a.grundpreis_cent * min(a.preis_cent, a.app_preis_cent or a.preis_cent) / a.preis_cent


class Verlauf:
    """Frühere Angebote aus der Angebotsdatenbank des Pi (angebote.csv): je Wunsch bzw. Eintrag dieselbe Suche wie für
    die aktuellen Angebote, Ergebnis je Suchtext zwischengespeichert."""

    def __init__(self, angebote):
        self.angebote = [a for a in angebote if a.gueltig_von]
        self._text, self._suchen = {}, {}

    def frueher(self, suche, wb):
        if suche.schluessel not in self._suchen:
            self._suchen[suche.schluessel] = [t.angebot for t in abgleich.treffer_finden(suche, self.angebote, wb, self._text)
                                              if t.staerke >= 2]
        return self._suchen[suche.schluessel]


def ist_bestpreis(angebot, frueher):
    """„*“: So günstig wie in keiner früheren Woche für genau diesen Wunsch/Eintrag (seit Beginn der Datenbank).
    Verglichen wird der Grundpreis (€/kg, €/l, App-Preis eingerechnet); haben weder das Angebot noch die früheren einen
    Grundpreis, der Preis. Ohne frühere Angebote kein Stern."""
    if angebot is None:
        return False
    woche = _woche(angebot.gueltig_von) or _woche(datetime.date.today())
    vorher = [a for a in frueher if _woche(a.gueltig_von) < woche]
    if not vorher:
        return False
    eigen = _je_einheit(angebot)
    if eigen is not None:
        vgl = [_je_einheit(a) for a in vorher if a.grundpreis_einheit == angebot.grundpreis_einheit and _je_einheit(a)]
        return bool(vgl) and eigen <= min(vgl)
    if any(_je_einheit(a) for a in vorher):
        return False  # nicht vergleichbar (verschiedene Packungen)
    preis = min(angebot.preis_cent, angebot.app_preis_cent or angebot.preis_cent)
    return preis <= min(min(a.preis_cent, a.app_preis_cent or a.preis_cent) for a in vorher)


def wunsch_treffer(text, angebote, wb, heute, cache, index, verlauf=None):
    """(suche, vorschläge) für einen Wunsch – nur starke Treffer (im Artikelnamen). Mit verlauf: Bestpreise markiert."""
    such_text, haendler = abgleich.haendler_aus_eintrag(text, set(index))
    if haendler:
        erlaubt = set().union(*(index[h] for h in haendler))
        angebote = [a for a in angebote if a.haendler in erlaubt]
    suche = abgleich.suche_bauen(such_text, wb)
    treffer = [t for t in abgleich.treffer_finden(suche, angebote, wb, cache) if t.staerke >= 2]
    vorschlaege = abgleich.auswaehlen(suche, treffer, None, 5, heute)
    if verlauf is not None and vorschlaege:
        je = {t.angebot.schluessel: t.angebot for t in treffer}
        frueher = verlauf.frueher(suche, wb)
        for v in vorschlaege:
            v.bestpreis = ist_bestpreis(je.get(v.angebot_schluessel), frueher)
    return suche, vorschlaege


def planen(wuensche, einkauf_offen, alle, aktuell, gedaechtnis, einst, heute, wb=None, originale=None, verlauf=None,
           reihenfolge=None):
    """Liefert (aktionen, neues_gedaechtnis, übersicht) wie wunschliste.planen.

    wuensche:      offene Einträge der Wunschliste [{'uid', 'summary', ...}]
    einkauf_offen: {uid: eintrag} der offenen Einträge der Einkaufsliste
    einst:         {'praefix': 'Wunsch: ', 'max_vorschlaege': 2}
    """
    wb = wb or abgleich.Woerterbuch.laden()
    index = haendler_index(aktuell)
    cache = {}
    treffer_je = {w['uid']: wunsch_treffer(w['summary'], aktuell, wb, heute, cache, index, verlauf) for w in wuensche}
    praefix = einst.get('praefix', 'W: ')
    originale = originale or {}
    normale = {abgleich.suche_bauen(abgleich.bereinigen(originale.get(e['uid'], e['summary'])), wb).schluessel
               for e in einkauf_offen.values() if not wunschliste.ist_wunsch_eintrag(e, gedaechtnis, praefix)}
    je = {a.schluessel: a for a in aktuell}
    nummern = {uid: nummer(s, wb, [je[v.angebot_schluessel] for v in vs if v.angebot_schluessel in je], reihenfolge)
               for uid, (s, vs) in treffer_je.items()} if reihenfolge else None
    return wunschliste.planen(wuensche, treffer_je, einkauf_offen, gedaechtnis, einst, heute, {a.schluessel for a in alle},
                              normale, mit_beschreibung=False, wunsch_beschreibung=False, nummern=nummern, **ANZEIGE)


# Gänge im Supermarkt (Wunsch: Einkaufsliste in der Reihenfolge des Markts). Die Cookidoo-App sortiert „Zusätzliche
# Einkäufe“ nach Alphabet und Zahlen; deshalb steht die Nummer der Abteilung zweistellig mit Punkt vorn: „03. Butter“.
# Der Punkt unterscheidet sie von Mengen („10 Eier“).
ABTEILUNGEN = [('obst_gemuese', 'Obst & Gemüse'), ('backwaren', 'Brot & Backwaren'), ('kuehlregal', 'Kühlregal'),
               ('fleisch_fisch', 'Fleisch, Wurst & Fisch'), ('vorrat', 'Nudeln, Reis & Konserven'),
               ('backen_wuerzen', 'Backen & Würzen'), ('fruehstueck', 'Frühstück'), ('suesses', 'Süßes & Knabbereien'),
               ('getraenke', 'Getränke'), ('tiefkuehl', 'Tiefkühl'), ('drogerie_haushalt', 'Drogerie & Haushalt'),
               ('sonstiges', 'Sonstiges')]
REIHENFOLGE_STANDARD = '\n'.join(name for _, name in ABTEILUNGEN)
NUMMER = re.compile(r'^\d{2}\. ')


def ohne_nummer(text):
    return NUMMER.sub('', text or '', count=1)


def reihenfolge_lesen(text):
    """Optionstext (eine Abteilung je Zeile oder durch „;“ getrennt; Namen enthalten Kommas) -> Schlüssel in dieser
    Reihenfolge; fehlende hinten. Der Anfang eines Namens genügt („Fleisch“, „Tiefkühl“)."""
    namen = {abgleich.flach(n): k for k, n in ABTEILUNGEN} | {abgleich.flach(k): k for k, _ in ABTEILUNGEN}
    out = []
    for teil in re.split(r'[\n;]+', text or ''):
        f = abgleich.flach(teil)
        k = namen.get(f) or next((v for n, v in namen.items() if f and n.startswith(f)), None)
        if k and k not in out:
            out.append(k)
    return out + [k for k, _ in ABTEILUNGEN if k not in out]


def abteilung(suche, wb, angebote=()):
    """Abteilung eines Eintrags: Begriff des Wörterbuchs (Butter -> Kühlregal), sonst die Suchbegriffe vom Rig der
    gefundenen Angebote (Duplo -> Schokolade -> Süßes), sonst Sonstiges."""
    for name in [suche.begriff] if suche and suche.begriff else []:
        b = next((x for x in wb.begriffe if x.name == name), None)
        if b is not None and b.abteilung:
            return b.abteilung
    for a in angebote:
        for tag in getattr(a, 'suchbegriffe', None) or []:
            name = abgleich._begriff_von(tag, wb)
            b = next((x for x in wb.begriffe if x.name == name), None) if name else None
            if b is not None and b.abteilung:
                return b.abteilung
    return 'sonstiges'


def nummer(suche, wb, angebote, reihenfolge):
    if not reihenfolge:
        return ''
    k = abteilung(suche, wb, angebote)
    return f'{(reihenfolge.index(k) if k in reihenfolge else len(reihenfolge) - 1) + 1:02d}. '


def haendler_namen(angebote):
    return {abgleich.haendler_name(a.haendler, None) for a in angebote} | set(abgleich.HAENDLER_NAMEN.values())


def einkauf_planen(einkauf_offen, alle, aktuell, gedaechtnis, wunsch_gedaechtnis, einst, heute, wb=None, verlauf=None,
                   reihenfolge=None):
    """Normale Einträge der Einkaufsliste mit Angeboten ergänzen: „Butter“ -> „Butter / Kerrygold Penny 2,22“
    (Einkaufsliste 0.2.0). Angebot vorbei: wieder „Butter“. Von Hand geändert: der neue Text gilt als Eintrag.
    Wunsch-Einträge („Wunsch: …“) bleiben außen vor. Text nach einem Komma ist eine Notiz, keine Suchbedingung
    („Kartoffeln, kleines Netz“ sucht Kartoffeln).

    gedaechtnis: {uid: {'original', 'geschrieben'}} aus dem letzten Lauf.
    Liefert (aktionen mit art 'ergaenzen', neues_gedaechtnis, übersicht, originale {uid: ursprünglicher Text})."""
    wb = wb or abgleich.Woerterbuch.laden()
    index = haendler_index(aktuell)
    namen = haendler_namen(alle)
    praefix = einst.get('praefix', 'W: ')
    anzahl = int(einst.get('max_vorschlaege', 2))
    trenner, zwischen = ANZEIGE['trenner'], ANZEIGE['zwischen']
    je = {a.schluessel: a for a in aktuell}
    cache, aktionen, neu, uebersicht, originale = {}, [], {}, [], {}
    for uid, e in einkauf_offen.items():
        if wunschliste.ist_wunsch_eintrag(e, wunsch_gedaechtnis, praefix):
            continue
        summary = e['summary']
        g = gedaechtnis.get(uid)
        if g and summary == g.get('geschrieben'):
            original = g.get('original', summary)
        else:  # Abteilungsnummer und eigenen Zusatz abschneiden (auch nach Neustart oder Änderung von Hand)
            original = listeneintrag.ursprung(ohne_nummer(summary), None, {}, trenner, namen, zwischen)
        originale[uid] = original
        such_text = re.split(r',(?!\d)', original)[0].strip() or original
        suche, vorschlaege = wunsch_treffer(such_text, aktuell, wb, heute, cache, index, verlauf)
        zusatz = abgleich.zusatztext(vorschlaege[:anzahl], heute, zwischen, ANZEIGE['max_zeichen'], ANZEIGE['app_preis'])
        vorn = nummer(suche, wb, [je[v.angebot_schluessel] for v in vorschlaege if v.angebot_schluessel in je], reihenfolge)
        nachher = listeneintrag.neuer_text(vorn + original, zusatz, trenner)
        if nachher != summary:
            aktionen.append(Aktion('ergaenzen', '', text=nachher, alt=summary, uid=uid))
        if nachher != original:
            neu[uid] = {'original': original, 'geschrieben': nachher}
        if vorschlaege:
            uebersicht.append({'eintrag': original, 'text': nachher,
                               'angebote': [v.text(heute) for v in vorschlaege[:anzahl]]})
    return aktionen, neu, uebersicht, originale


def zutaten_planen(zutaten, einkauf_alle, originale, gedaechtnis, alle, aktuell, einst, heute, wb=None, verlauf=None,
                   reihenfolge=None):
    """Rezeptzutaten (Cookidoo-Zutatenliste: nur abhaken möglich) im Angebot in die Einkaufsliste holen (0.4.0).

    Offene Zutat mit Angebot -> „Butter, 250 g / Kerrygold Penny 2,22“ in die Einkaufsliste (dort umbenennbar) und die
    Zutat abhaken, damit nichts doppelt dasteht. Danach ist es ein normaler Eintrag: Angebot vorbei -> „Butter, 250 g“,
    er bleibt auf der Einkaufsliste. Hakt jemand die Zutat in der App wieder auf, wird die unveränderte Kopie entfernt;
    löscht jemand die Kopie, kommt die Zutat zurück (aufgehakt). In beiden Fällen wird diese Zutat nicht erneut geholt.

    zutaten:      alle Einträge der Zutatenliste [{'uid', 'summary', 'description', 'status'}]
    einkauf_alle: {uid: eintrag} der Einkaufsliste, offen und erledigt (mit 'status')
    originale:    {uid: Text ohne Angebotszusatz} der offenen Einkaufslisten-Einträge (einkauf_planen)
    gedaechtnis:  {zutat_uid: {'eintrag', 'text', 'uid' (Kopie), 'zurueck', 'abhaken_offen'}}
    Liefert (aktionen, neues_gedaechtnis, übersicht)."""
    wb = wb or abgleich.Woerterbuch.laden()
    index = haendler_index(aktuell)
    anzahl = int(einst.get('max_vorschlaege', 2))
    trenner, zwischen = ANZEIGE['trenner'], ANZEIGE['zwischen']
    cache, aktionen, neu, uebersicht = {}, [], {}, []
    for z in zutaten:
        zuid, name = z['uid'], (z.get('summary') or '').strip()
        offen = z.get('status', 'needs_action') == 'needs_action'
        m = gedaechtnis.get(zuid)
        if m and not m.get('uid'):  # uid der Kopie noch unbekannt (Liste hatte sie beim Anlegen noch nicht gemeldet)
            gefunden = next((u for u, e in einkauf_alle.items()
                             if e.get('summary') == m.get('text') or originale.get(u) == m.get('eintrag')), None)
            if gefunden:
                m = dict(m, uid=gefunden)
        if m and m.get('zurueck'):
            neu[zuid] = m
            continue
        if m:
            kopie = einkauf_alle.get(m.get('uid')) if m.get('uid') else None
            if offen and m.get('abhaken_offen'):
                aktionen.append(Aktion('zutat_abhaken', zuid, uid=zuid, alt=name))      # letzter Versuch scheiterte
                neu[zuid] = dict(m, abhaken_offen=False)
            elif offen:  # in der App wieder aufgehakt: gehört wieder zum Rezept
                if kopie is not None and kopie.get('status', 'needs_action') == 'needs_action' \
                        and originale.get(kopie['uid']) == m.get('eintrag'):
                    aktionen.append(Aktion('kopie_entfernen', zuid, uid=kopie['uid'], alt=kopie['summary']))
                neu[zuid] = dict(m, zurueck=True)
            elif m.get('uid') and kopie is None:  # Kopie gelöscht (nicht abgehakt): Zutat zurück ins Rezept
                aktionen.append(Aktion('zutat_zurueck', zuid, uid=zuid, alt=name))
                neu[zuid] = dict(m, zurueck=True)
            else:
                neu[zuid] = m
            continue
        if not offen or not name:
            continue
        suche, vorschlaege = wunsch_treffer(name, aktuell, wb, heute, cache, index, verlauf)
        if not vorschlaege:
            continue
        menge = (z.get('description') or '').strip()
        eintrag = name + (f', {menge}' if menge else '')
        zusatz = abgleich.zusatztext(vorschlaege[:anzahl], heute, zwischen, ANZEIGE['max_zeichen'], ANZEIGE['app_preis'])
        je = {a.schluessel: a for a in aktuell}
        vorn = nummer(suche, wb, [je[v.angebot_schluessel] for v in vorschlaege if v.angebot_schluessel in je], reihenfolge)
        text = listeneintrag.neuer_text(vorn + eintrag, zusatz, trenner)
        aktionen.append(Aktion('zutat_hoch', zuid, text=text, uid=zuid, alt=name))
        neu[zuid] = {'eintrag': eintrag, 'text': text, 'uid': None}
        uebersicht.append({'zutat': eintrag, 'text': text})
    return aktionen, neu, uebersicht
