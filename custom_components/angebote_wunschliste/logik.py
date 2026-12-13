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

# max_gesamt: so lang wird ein Eintrag höchstens. Ein Eintrag mit 102 Zeichen ließ sich bei Cookidoo nicht speichern
# (Grenze nicht dokumentiert); was trotzdem abgelehnt wird, schreibt die Integration in einfacher Fassung (einfacher_text).
ANZEIGE = {'trenner': ' / ', 'zwischen': ' · ', 'max_zeichen': 100, 'app_preis': True, 'max_gesamt': 100}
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
    sortierung = _sortierung(reihenfolge)
    wtext = {w['uid']: w['summary'] for w in wuensche}
    nummern = {uid: nummer(wtext.get(uid, ''), s, wb, [je[v.angebot_schluessel] for v in vs if v.angebot_schluessel in je],
                           sortierung) for uid, (s, vs) in treffer_je.items() if vs} if sortierung else None
    if sortierung:  # nur die Nummer eines W:-Eintrags von Hand geändert: lernen; der Eintrag bleibt bei der Wunschliste
        gedaechtnis = dict(gedaechtnis)
        for wuid, z in list(gedaechtnis.items()):
            item = einkauf_offen.get(z.get('uid')) if z.get('uid') else None
            alt = z.get('geschrieben')
            if item and alt and item['summary'] != alt and NUMMER.match(item['summary']) \
                    and ohne_nummer(item['summary']) == ohne_nummer(alt):
                sortierung.lernen(z.get('wunsch') or wtext.get(wuid, ''), item['summary'])
                gedaechtnis[wuid] = dict(z, geschrieben=item['summary'])
                if wuid in nummern:
                    nummern[wuid] = sortierung.vorsatz(wtext.get(wuid, ''), None, wb)
    return wunschliste.planen(wuensche, treffer_je, einkauf_offen, gedaechtnis, einst, heute, {a.schluessel for a in alle},
                              normale, nummern=nummern, **ANZEIGE)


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


class Sortierung:
    """Reihenfolge der Abteilungen und eigene Zuordnungen je Eintrag (Schlüssel: flacher Text vor dem ersten Komma,
    „badeschaum“): {schlüssel: {'abteilung', 'quelle': 'hand' | 'ki'}}. Beim Planen sammelt sie Einträge, die sonst unter
    Sonstiges landen (offen: für die KI), und Nummern, die jemand von Hand geändert hat (gelernt)."""

    def __init__(self, reihenfolge, zuordnungen=None):
        self.reihenfolge = list(reihenfolge)
        self.zuordnungen = dict(zuordnungen or {})
        self.offen, self.gelernt = {}, {}

    @staticmethod
    def schluessel(text):
        return abgleich.flach(re.split(r',(?!\d)', ohne_nummer(text or ''))[0])

    def nummer_von(self, k):
        return f'{(self.reihenfolge.index(k) if k in self.reihenfolge else len(self.reihenfolge) - 1) + 1:02d}. '

    def abteilung_zu_nummer(self, text):
        m = re.match(r'^(\d{2})\. ', text or '')
        i = int(m.group(1)) - 1 if m else -1
        return self.reihenfolge[i] if 0 <= i < len(self.reihenfolge) else None

    def vorsatz(self, text, suche, wb, angebote=()):
        """„03. “ für einen Eintrag: von Hand korrigiert > Wörterbuch > KI > Suchbegriffe vom Rig > Sonstiges (dann
        merkt sie sich den Eintrag für die KI)."""
        k = self.schluessel(text)
        z = self.zuordnungen.get(k) or {}
        if z.get('quelle') == 'hand' and z.get('abteilung'):
            return self.nummer_von(z['abteilung'])
        ab = abteilung(suche, wb, (), nur_begriff=True) or z.get('abteilung')
        if ab is None:
            ab = abteilung(suche, wb, angebote)
            if ab == 'sonstiges' and k and k not in self.zuordnungen:
                self.offen[k] = re.split(r',(?!\d)', ohne_nummer(text))[0].strip()
        return self.nummer_von(ab)

    def lernen(self, text, nummer_text):
        """Nummer von Hand geändert („12. Badeschaum“ -> „11. Badeschaum“): gilt künftig für diesen Eintrag."""
        k, ab = self.schluessel(text), self.abteilung_zu_nummer(nummer_text)
        if k and ab:
            self.zuordnungen[k] = self.gelernt[k] = {'abteilung': ab, 'quelle': 'hand'}


def abteilung(suche, wb, angebote=(), nur_begriff=False):
    """Abteilung eines Eintrags: Begriff des Wörterbuchs (Butter -> Kühlregal), sonst die Suchbegriffe vom Rig der
    gefundenen Angebote (Duplo -> Schokolade -> Süßes), sonst Sonstiges (nur_begriff: dann None)."""
    for name in [suche.begriff] if suche and suche.begriff else []:
        b = next((x for x in wb.begriffe if x.name == name), None)
        if b is not None and b.abteilung:
            return b.abteilung
    if nur_begriff:
        return None
    for a in angebote:
        for tag in getattr(a, 'suchbegriffe', None) or []:
            name = abgleich._begriff_von(tag, wb)
            b = next((x for x in wb.begriffe if x.name == name), None) if name else None
            if b is not None and b.abteilung:
                return b.abteilung
    return 'sonstiges'


def _sortierung(reihenfolge):
    """Liste der Abteilungen (ältere Aufrufer, Tests) oder Sortierung -> Sortierung; leer -> None (ohne Nummern)."""
    if not reihenfolge:
        return None
    return reihenfolge if isinstance(reihenfolge, Sortierung) else Sortierung(reihenfolge)


def nummer(text, suche, wb, angebote, sortierung):
    return sortierung.vorsatz(text, suche, wb, angebote) if sortierung else ''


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
    sortierung = _sortierung(reihenfolge)
    cache, aktionen, neu, uebersicht, originale = {}, [], {}, [], {}
    for uid, e in einkauf_offen.items():
        if wunschliste.ist_wunsch_eintrag(e, wunsch_gedaechtnis, praefix):
            continue
        summary = e['summary']
        g = gedaechtnis.get(uid)
        if g and sortierung and summary != g.get('geschrieben') and NUMMER.match(summary) \
                and ohne_nummer(summary) == ohne_nummer(g.get('geschrieben')):
            sortierung.lernen(g.get('original', ''), summary)  # nur die Nummer von Hand geändert: Abteilung lernen
            g = dict(g, geschrieben=summary)
        if g and summary == g.get('geschrieben'):
            original = g.get('original', summary)
        else:  # Abteilungsnummer und eigenen Zusatz abschneiden (auch nach Neustart oder Änderung von Hand)
            original = listeneintrag.ursprung(ohne_nummer(summary), None, {}, trenner, namen, zwischen)
        originale[uid] = original
        such_text = re.split(r',(?!\d)', original)[0].strip() or original
        suche, vorschlaege = wunsch_treffer(such_text, aktuell, wb, heute, cache, index, verlauf)
        vorn = nummer(original, suche, wb, [je[v.angebot_schluessel] for v in vorschlaege if v.angebot_schluessel in je],
                      sortierung)
        nachher = listeneintrag.text_mit_zusatz(vorn + original, vorschlaege[:anzahl], heute, trenner, zwischen,
                                                ANZEIGE['max_gesamt'], ANZEIGE['app_preis'])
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
    sortierung = _sortierung(reihenfolge)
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
        je = {a.schluessel: a for a in aktuell}
        vorn = nummer(name, suche, wb, [je[v.angebot_schluessel] for v in vorschlaege if v.angebot_schluessel in je],
                      sortierung)
        text = listeneintrag.text_mit_zusatz(vorn + eintrag, vorschlaege[:anzahl], heute, trenner, zwischen,
                                             ANZEIGE['max_gesamt'], ANZEIGE['app_preis'])
        aktionen.append(Aktion('zutat_hoch', zuid, text=text, uid=zuid, alt=name))
        neu[zuid] = {'eintrag': eintrag, 'text': text, 'uid': None}
        uebersicht.append({'zutat': eintrag, 'text': text})
    return aktionen, neu, uebersicht


KI_JE_ANFRAGE = 10  # so viele neue Einträge fragt eine Anfrage an die KI-Aufgabe höchstens


def ki_anfrage(eintraege, reihenfolge):
    """Daten für ai_task.generate_data: je Eintrag ein Auswahlfeld e0, e1, … mit den Abteilungen als Optionen."""
    namen = dict(ABTEILUNGEN)
    liste = '\n'.join(f'- {k}: {namen[k]}' for k in reihenfolge if k in namen)
    struktur = {f'e{i}': {'description': f'Abteilung für „{t}“', 'required': True,
                          'selector': {'select': {'options': [k for k in reihenfolge if k in namen]}}}
                for i, t in enumerate(eintraege)}
    anweisung = ('Ordne jeden Eintrag einer deutschen Einkaufsliste der Abteilung im Supermarkt zu, in der man ihn '
                 'üblicherweise findet. Abteilungen:\n' + liste + '\n\nEinträge:\n' +
                 '\n'.join(f'e{i}: {t}' for i, t in enumerate(eintraege)) +
                 '\n\nPasst ein Eintrag in keine Abteilung (kein Supermarktartikel), wähle sonstiges.')
    return {'task_name': 'Einkaufsliste: Abteilungen', 'instructions': anweisung, 'structure': struktur}


def ki_antwort(eintraege, daten):
    """{eintrag: abteilung} aus der Antwort der KI-Aufgabe; Unbekanntes wird verworfen."""
    gueltig = {k for k, _ in ABTEILUNGEN}
    out = {}
    for i, t in enumerate(eintraege):
        ab = (daten or {}).get(f'e{i}') if isinstance(daten, dict) else None
        if isinstance(ab, str) and ab.strip() in gueltig:
            out[t] = ab.strip()
    return out


def einfacher_text(text, trenner=' / ', eigen=True, max_gesamt=60):
    """Ersatzfassung, wenn die Liste einen Text ablehnt (Cookidoo: HTTP 4xx).

    eigen (W:-Eintrag, der Text stammt von uns): Kopf mit „%“ als „Prozent“ und ohne andere Sonderzeichen, dazu Händler
    und Preis des ersten Angebots; höchstens max_gesamt Zeichen.
    Sonst (der Eintrag gehört dem Benutzer, z. B. „Butter“ oder eine Rezeptzutat): nur der Kopf, ohne Angebotszusatz."""
    kopf, _, zusatz = (text or '').partition(trenner)
    if not eigen:
        return kopf.strip()
    kopf = re.sub(r'\s*%', ' Prozent', kopf)
    kopf = re.sub(r"[^\w\s.,:;!?&'()/+-]", ' ', kopf)
    kopf = re.sub(r'\s+', ' ', kopf).strip()
    if len(kopf) > max_gesamt:
        kopf = kopf[:max_gesamt + 1].rsplit(' ', 1)[0].rstrip(' ,.-/')
    m = re.search(r'([^\W\d_][\w-]*) (\d+,\d{2})', zusatz.split(' · ')[0])
    if m and len(kopf) + len(trenner) + len(m.group(0)) <= max_gesamt:
        return kopf + trenner + m.group(0)
    return kopf


def schreibfehler(exc):
    """(Ursachenkette als Text, art) für einen gescheiterten Schreibversuch auf eine To-do-Liste.

    Home Assistant meldet nur „Failed to save … to Cookidoo shopping list“; der Grund steckt in den verketteten Fehlern
    darunter (Cookidoo-Bibliothek, dann HTTP). art: 'abgelehnt' (HTTP 4xx: Text passt der Liste nicht), 'anmeldung'
    (Anmeldung abgelaufen) oder 'sonst' (Verbindung, Zeitüberschreitung, Serverfehler, unbekannt)."""
    teile, art, e, gesehen = [], 'sonst', exc, set()
    while e is not None and id(e) not in gesehen and len(teile) < 6:
        gesehen.add(id(e))
        name, status = type(e).__name__, getattr(e, 'status', None)
        teile.append(f'{name}: {e}' if str(e) else name)
        if 'auth' in name.lower() or status in (401, 403):
            art = 'anmeldung'
        elif art == 'sonst' and isinstance(status, int) and 400 <= status < 500 and status not in (408, 429):
            art = 'abgelehnt'
        e = e.__cause__ if e.__cause__ is not None else (None if e.__suppress_context__ else e.__context__)
    return ' ← '.join(teile), art
