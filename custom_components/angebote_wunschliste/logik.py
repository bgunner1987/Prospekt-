"""Abgleich Wunschliste ↔ Wochenangebote, ohne Home Assistant (in Tests direkt aufrufbar).

Regeln (aus der Einkaufsliste 0.2.0 übernommen, siehe wunschliste.py und abgleich.py):
  * Allgemeiner Wunsch ("Schokolade", "Käse") findet passende Angebote samt Unterarten und Wortbildung
    (Vollmilchschokolade, aber keine Schokoladenkekse). Spezieller Wunsch ("M&M's", "Ferrero Rocher") findet nur
    Angebote, in deren Artikelnamen genau das steht. "Handschuhe Aldi" sucht nur bei Aldi.
  * Nur Treffer im Artikelnamen (nicht im Kleingedruckten): Ungefragt soll nichts Falsches auf die Liste.
  * Auf der Einkaufsliste: "W: <Wunsch> / <Angebot Händler Preis>", "*" vor Bestpreisen. Nach Märkten (0.13.0):
    "301. W: <Wunsch> › <Angebot>", gruppiert unter Überschriften je Markt (siehe MAERKTE). Stammt das Angebot aus einer nicht
    bestätigten Zeile des Angebotsfinders („bitte prüfen“), steht "(unsicher)" dahinter.
  * Der Wunsch bleibt auf der Wunschliste. Abgehakt auf der Einkaufsliste = für diese Angebote erledigt; ein neues
    Angebot setzt ihn wieder darauf. Angebot vorbei: Eintrag verschwindet. Von Hand geändert: gehört euch.
"""  # noqa: RUF002

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
import datetime as dt
import re
from typing import Any

from . import abgleich, angebotsdatei, listeneintrag, wunschliste
from .wunschliste import Aktion

# max_gesamt: so lang wird ein Eintrag höchstens. Ein Eintrag mit 102 Zeichen ließ sich bei Cookidoo nicht speichern
# (Grenze nicht dokumentiert); was trotzdem abgelehnt wird, schreibt die Integration in einfacher Fassung (einfacher_text).
ANZEIGE: dict[str, Any] = {
    "trenner": " / ",
    "zwischen": " · ",
    "max_zeichen": 100,
    "app_preis": True,
    "max_gesamt": 100,
}
VORSCHAU_TAGE = 3


def angebote_lesen(
    raw: bytes, heute: dt.date
) -> tuple[list[angebotsdatei.Angebot], list[angebotsdatei.Angebot]]:
    """(alle, aktuell): alle Zeilen der Tabelle und die heute oder bald gültigen.

    Zeilen mit „bitte prüfen“ (Status unsicher) bleiben drin und werden im Text markiert.
    """
    alle = angebotsdatei.aus_bytes(raw)
    return alle, angebotsdatei.aktuelle(
        alle, heute, VORSCHAU_TAGE, status_ausschliessen=()
    )


def haendler_index(angebote: Iterable[angebotsdatei.Angebot]) -> dict[str, set[str]]:
    """Händlerwort -> Händler der Tabelle ('aldi' -> {'ALDI_NORD'})."""
    index: dict[str, set[str]] = {}
    for roh in {a.haendler for a in angebote} | set(abgleich.HAENDLER_NAMEN):
        for w in abgleich.haendler_woerter_von(roh, {}):
            index.setdefault(w, set()).add(roh)
    return index


def _woche(datum: dt.date | None) -> tuple[int, int] | None:
    """(Jahr, KW) eines Datums."""
    if not datum:
        return None
    jahr, woche, _tag = datum.isocalendar()
    return jahr, woche


def _je_einheit(a: angebotsdatei.Angebot) -> float | None:
    """Grundpreis in Cent mit App-Preis eingerechnet, oder None."""
    if not a.grundpreis_cent or not a.grundpreis_einheit or not a.preis_cent:
        return None
    return (
        a.grundpreis_cent
        * min(a.preis_cent, a.app_preis_cent or a.preis_cent)
        / a.preis_cent
    )


class Verlauf:
    """Frühere Angebote aus der Angebotsdatenbank des Pi (angebote.csv).

    Je Wunsch bzw. Eintrag dieselbe Suche wie für
    die aktuellen Angebote, Ergebnis je Suchtext zwischengespeichert.
    """

    def __init__(self, angebote: Iterable[angebotsdatei.Angebot]) -> None:
        """Nur Angebote mit Beginn zählen (sonst ist die Woche unbekannt)."""
        self.angebote = [a for a in angebote if a.gueltig_von]
        self._text: dict[int, Any] = {}
        self._suchen: dict[str, list[angebotsdatei.Angebot]] = {}

    def frueher(
        self, suche: abgleich.Suche, wb: abgleich.Woerterbuch
    ) -> list[angebotsdatei.Angebot]:
        """Frühere Angebote, die zu dieser Suche passen."""
        if suche.schluessel not in self._suchen:
            self._suchen[suche.schluessel] = [
                t.angebot
                for t in abgleich.treffer_finden(suche, self.angebote, wb, self._text)
                if t.staerke >= 2
            ]
        return self._suchen[suche.schluessel]

    @property
    def anzahl_suchen(self) -> int:
        """So viele Suchergebnisse sind zwischengespeichert."""
        return len(self._suchen)

    def texte_vergessen(self) -> None:
        """Textzwischenspeicher leeren (vor dem Aufheben).

        Er ist nach id() der Angebote geordnet; die ändern sich beim Laden.
        """
        self._text = {}


def ist_bestpreis(
    angebot: angebotsdatei.Angebot | None, frueher: Iterable[angebotsdatei.Angebot]
) -> bool:
    """„*“: So günstig wie in keiner früheren Woche für genau diesen Wunsch/Eintrag?

    Verglichen wird der Grundpreis (€/kg, €/l, App-Preis eingerechnet); haben weder das Angebot noch die früheren einen
    Grundpreis, der Preis. Ohne frühere Angebote kein Stern.
    """
    if angebot is None:
        return False
    # pylint: disable-next=home-assistant-enforce-naive-now  # läuft im Rechenprozess, ohne Home Assistant
    heute = dt.datetime.now().astimezone().date()
    woche = _woche(angebot.gueltig_von) or _woche(heute)
    vorher = [
        a for a in frueher if (w := _woche(a.gueltig_von)) and woche and w < woche
    ]
    if not vorher:
        return False
    eigen = _je_einheit(angebot)
    if eigen is not None:
        vgl = [
            preis
            for a in vorher
            if a.grundpreis_einheit == angebot.grundpreis_einheit
            and (preis := _je_einheit(a))
        ]
        return bool(vgl) and eigen <= min(vgl)
    if any(_je_einheit(a) for a in vorher):
        return False  # nicht vergleichbar (verschiedene Packungen)
    preis = min(angebot.preis_cent, angebot.app_preis_cent or angebot.preis_cent)
    return preis <= min(
        min(a.preis_cent, a.app_preis_cent or a.preis_cent) for a in vorher
    )


def wunsch_treffer(
    text: str,
    angebote: Iterable[angebotsdatei.Angebot],
    wb: abgleich.Woerterbuch,
    heute: dt.date,
    cache: dict[int, Any],
    index: dict[str, set[str]],
    verlauf: Verlauf | None = None,
) -> tuple[abgleich.Suche, list[abgleich.Vorschlag]]:
    """(suche, vorschläge) für einen Wunsch - nur starke Treffer (im Artikelnamen). Mit verlauf: Bestpreise markiert."""
    such_text, haendler = abgleich.haendler_aus_eintrag(text, set(index))
    if haendler:
        erlaubt = set().union(*(index[h] for h in haendler))
        angebote = [a for a in angebote if a.haendler in erlaubt]
    suche = abgleich.suche_bauen(such_text, wb)
    treffer = [
        t for t in abgleich.treffer_finden(suche, angebote, wb, cache) if t.staerke >= 2
    ]
    vorschlaege = abgleich.auswaehlen(suche, treffer, None, 5, heute)
    if verlauf is not None and vorschlaege:
        je = {t.angebot.schluessel: t.angebot for t in treffer}
        frueher = verlauf.frueher(suche, wb)
        for v in vorschlaege:
            v.bestpreis = ist_bestpreis(je.get(v.angebot_schluessel), frueher)
    return suche, vorschlaege


# Gänge im Supermarkt (Wunsch: Einkaufsliste in der Reihenfolge des Markts). Die Cookidoo-App sortiert „Zusätzliche
# Einkäufe“ nach Alphabet und Zahlen; deshalb steht die Nummer der Abteilung zweistellig mit Punkt vorn: „03. Butter“.
# Der Punkt unterscheidet sie von Mengen („10 Eier“).
ABTEILUNGEN = [
    ("obst_gemuese", "Obst & Gemüse"),
    ("backwaren", "Brot & Backwaren"),
    ("kuehlregal", "Kühlregal"),
    ("fleisch_fisch", "Fleisch, Wurst & Fisch"),
    ("vorrat", "Nudeln, Reis & Konserven"),
    ("backen_wuerzen", "Backen & Würzen"),
    ("fruehstueck", "Frühstück"),
    ("suesses", "Süßes & Knabbereien"),
    ("getraenke", "Getränke"),
    ("tiefkuehl", "Tiefkühl"),
    ("drogerie_haushalt", "Drogerie & Haushalt"),
    ("sonstiges", "Sonstiges"),
]
REIHENFOLGE_STANDARD = "\n".join(name for _, name in ABTEILUNGEN)
NUMMER = re.compile(
    r"^\d{2,3}\. "
)  # „03. Butter“ (Abteilung) oder „203. Butter“ (Markt 2, Abteilung 03)


def ohne_nummer(text: str | None) -> str:
    """Eintrag ohne vorangestellte Nummer."""
    return NUMMER.sub("", text or "", count=1)


def reihenfolge_lesen(text: str | None) -> list[str]:
    """Optionstext -> Schlüssel der Abteilungen in dieser Reihenfolge, fehlende hinten.

    Eine Abteilung je Zeile oder durch „;“ getrennt (Namen enthalten Kommas). Der Anfang eines Namens genügt („Fleisch“, „Tiefkühl“).
    """
    namen = {abgleich.flach(n): k for k, n in ABTEILUNGEN} | {
        abgleich.flach(k): k for k, _ in ABTEILUNGEN
    }
    out = []
    for teil in re.split(r"[\n;]+", text or ""):
        f = abgleich.flach(teil)
        k = namen.get(f) or next(
            (v for n, v in namen.items() if f and n.startswith(f)), None
        )
        if k and k not in out:
            out.append(k)
    return out + [k for k, _ in ABTEILUNGEN if k not in out]


class Sortierung:
    """Reihenfolge der Abteilungen und eigene Zuordnungen je Eintrag.

    Zuordnungen (Schlüssel: flacher Text vor dem ersten Komma, „badeschaum“): {schlüssel: {'abteilung', 'quelle': 'hand' | 'ki'}}. Beim Planen sammelt sie Einträge, die sonst unter
    Sonstiges landen (offen: für die KI), und Nummern, die jemand von Hand geändert hat (gelernt).
    """

    def __init__(
        self,
        reihenfolge: Iterable[str],
        zuordnungen: dict[str, dict[str, str]] | None = None,
    ) -> None:
        """Reihenfolge und bekannte Zuordnungen übernehmen."""
        self.reihenfolge = list(reihenfolge)
        self.zuordnungen = dict(zuordnungen or {})
        self.offen: dict[str, str] = {}
        self.gelernt: dict[str, dict[str, str]] = {}

    @staticmethod
    def schluessel(text: str | None) -> str:
        """Schlüssel eines Eintrags in den Zuordnungen."""
        return abgleich.flach(re.split(r",(?!\d)", ohne_nummer(text or ""))[0])

    def index_von(self, k: str) -> int:
        """Nummer der Abteilung (ab 1); unbekannte zählen zur letzten."""
        return (
            self.reihenfolge.index(k)
            if k in self.reihenfolge
            else len(self.reihenfolge) - 1
        ) + 1

    def nummer_von(self, k: str) -> str:
        """„03. “ für eine Abteilung."""
        return f"{self.index_von(k):02d}. "

    def abteilung_zu_nummer(self, text: str | None) -> str | None:
        """Abteilung zu der Nummer, mit der ein Text beginnt, oder None."""
        m = re.match(r"^(\d{2,3})\. ", text or "")
        i = (
            int(m.group(1)[-2:]) - 1 if m else -1
        )  # dreistellig: die letzten beiden Ziffern sind die Abteilung
        return self.reihenfolge[i] if 0 <= i < len(self.reihenfolge) else None

    def abteilung_von(
        self,
        text: str,
        suche: abgleich.Suche | None,
        wb: abgleich.Woerterbuch,
        angebote: Iterable[angebotsdatei.Angebot] = (),
    ) -> str:
        """Abteilung eines Eintrags.

        Von Hand korrigiert > Wörterbuch > KI > Suchbegriffe vom Rig > Sonstiges (dann merkt sie sich den Eintrag
        für die KI).
        """
        k = self.schluessel(text)
        z = self.zuordnungen.get(k) or {}
        if z.get("quelle") == "hand" and z.get("abteilung"):
            return z["abteilung"]
        ab = abteilung(suche, wb, (), nur_begriff=True) or z.get("abteilung")
        if ab is None:
            ab = abteilung(suche, wb, angebote) or "sonstiges"
            if ab == "sonstiges" and k and k not in self.zuordnungen:
                self.offen[k] = re.split(r",(?!\d)", ohne_nummer(text))[0].strip()
        return ab

    def vorsatz(
        self,
        text: str,
        suche: abgleich.Suche | None,
        wb: abgleich.Woerterbuch,
        angebote: Iterable[angebotsdatei.Angebot] = (),
    ) -> str:
        """„03. “ für einen Eintrag (siehe abteilung_von)."""
        return self.nummer_von(self.abteilung_von(text, suche, wb, angebote))

    def lernen(self, text: str, nummer_text: str) -> None:
        """Nummer von Hand geändert („12. Badeschaum“ -> „11. Badeschaum“): gilt künftig für diesen Eintrag."""
        k, ab = self.schluessel(text), self.abteilung_zu_nummer(nummer_text)
        if k and ab:
            self.zuordnungen[k] = self.gelernt[k] = {"abteilung": ab, "quelle": "hand"}


def abteilung(
    suche: abgleich.Suche | None,
    wb: abgleich.Woerterbuch,
    angebote: Iterable[angebotsdatei.Angebot] = (),
    nur_begriff: bool = False,
) -> str | None:
    """Abteilung eines Eintrags aus Wörterbuch und Angeboten.

    Begriff des Wörterbuchs (Butter -> Kühlregal), sonst die Suchbegriffe vom Rig der
    gefundenen Angebote (Duplo -> Schokolade -> Süßes), sonst Sonstiges (nur_begriff: dann None).
    """
    if suche and suche.begriff:
        b = next((x for x in wb.begriffe if x.name == suche.begriff), None)
        if b is not None and b.abteilung:
            return b.abteilung
    if nur_begriff:
        return None
    for a in angebote:
        for tag in getattr(a, "suchbegriffe", None) or []:
            name = abgleich._begriff_von(tag, wb)  # noqa: SLF001
            b = next((x for x in wb.begriffe if x.name == name), None) if name else None
            if b is not None and b.abteilung:
                return b.abteilung
    return "sonstiges"


def _sortierung(reihenfolge: Sortierung | Sequence[str] | None) -> Sortierung | None:
    """Liste der Abteilungen (ältere Aufrufer, Tests) oder Sortierung -> Sortierung; leer -> None (ohne Nummern)."""
    if not reihenfolge:
        return None
    return (
        reihenfolge if isinstance(reihenfolge, Sortierung) else Sortierung(reihenfolge)
    )


def nummer(
    text: str,
    suche: abgleich.Suche | None,
    wb: abgleich.Woerterbuch,
    angebote: Iterable[angebotsdatei.Angebot],
    sortierung: Sortierung | None,
) -> str:
    """„03. “ für einen Eintrag, ohne Sortierung leer."""
    return sortierung.vorsatz(text, suche, wb, angebote) if sortierung else ""


# Einkauf nach Märkten (0.13.0, Wunsch): Auf dem Dashboard wählt man die Märkte, die man anfahren will. Jeder Eintrag
# kommt in den günstigsten gewählten Markt; die Nummer vorn ist dreistellig: Markt (0 = egal wo) und Abteilung,
# „203. Brötchen“ = Edeka, Abteilung 03. Über jeder Gruppe steht eine Überschrift „200 —— EDEKA ——“. So sortieren
# Cookidoo und Home Assistant die Liste von selbst nach Markt und Gang. Gleich teuer in mehreren gewählten Märkten:
# der mit der kleineren Nummer, die anderen in Klammern („(auch Rewe)“). Preise stehen in diesem Modus nicht dabei.
MAERKTE = [
    ("aldi", "Aldi", 1),
    ("edeka", "Edeka", 2),
    ("rewe", "Rewe", 3),
    ("lidl", "Lidl", 4),
    ("penny", "Penny", 5),
    ("netto", "Netto", 6),
    ("kaufland", "Kaufland", 7),
    ("andere", "Andere Märkte", 8),
]
MARKT_NR = {k: n for k, _, n in MAERKTE}
MARKT_NAME = {k: name for k, name, _ in MAERKTE}
NR_MARKT = {n: k for k, _, n in MAERKTE}
ALLE_MAERKTE = frozenset(MARKT_NR)
EGAL_WO = "EGAL WO"
MARKT_TRENNER = (
    " › "  # trennt im Markt-Modus den Eintrag vom Angebot; schreibt nur die Integration
)
KOPF = re.compile(r"^(\d)00 —— ([^—]+) ——$")
KOPF_EINFACH = re.compile(
    r"^(\d)00 (?:"
    + "|".join(re.escape(n.upper()) for n in [EGAL_WO] + [n for _, n, _ in MAERKTE])
    + r")$"
)  # Ersatzfassung ohne Striche: „200 EDEKA“
DREI = re.compile(r"^(\d)(\d{2})\. ")
_AUCH = re.compile(
    r" \(auch (?:"
    + "|".join(re.escape(n) for _, n, _ in MAERKTE)
    + r")(?:, (?:"
    + "|".join(re.escape(n) for _, n, _ in MAERKTE)
    + r"))*\)$"
)


def markt_von(haendler_roh: str | None) -> str:
    """'ALDI_NORD' -> 'aldi', 'NETTO_MD' -> 'netto'; nicht aufgeführte Händler -> 'andere'."""
    f = abgleich.flach(abgleich.haendler_name(haendler_roh or "", None))
    return next(
        (k for k, _, _ in MAERKTE if k != "andere" and f.startswith(k)), "andere"
    )


def kopf_text(nr: int) -> str:
    """Überschrift eines Markts („200 —— EDEKA ——“)."""
    return f"{nr}00 —— {EGAL_WO if nr == 0 else MARKT_NAME[NR_MARKT[nr]].upper()} ——"


def kopf_nr(text: str | None) -> int | None:
    """Nummer der Überschrift (0 = egal wo, 1 = Aldi …) oder None, wenn der Text keine Überschrift ist."""
    m = KOPF.match(text or "") or KOPF_EINFACH.match(text or "")
    if not m:
        return None
    nr = int(m.group(1))
    return nr if nr == 0 or nr in NR_MARKT else None


def ohne_markt_zusatz(text: str | None) -> str:
    """Eigenen Zusatz des Markt-Modus abschneiden: „Kartoffeln › Deutschland bio (auch Edeka)“ -> „Kartoffeln“."""  # noqa: RUF002
    t = _AUCH.sub("", text or "")
    return t.split(MARKT_TRENNER, 1)[0] if MARKT_TRENNER in t else t


@dataclass
class MarktWahl:
    """Der günstigste gewählte Markt für einen Eintrag."""

    vorschlag: abgleich.Vorschlag
    markt: str  # Schlüssel aus MAERKTE
    auch: tuple[
        str, ...
    ] = ()  # weitere gewählte Märkte mit gleichem Preis (Namen, nach Nummer)


def markt_wahl(
    text: str,
    angebote: Iterable[angebotsdatei.Angebot],
    wb: abgleich.Woerterbuch,
    heute: dt.date,
    cache: dict[int, Any],
    index: dict[str, set[str]],
    verlauf: Verlauf | None,
    gewaehlt: Collection[str],
    gekauft: Collection[str] = (),
) -> tuple[abgleich.Suche, MarktWahl | None, list[angebotsdatei.Angebot]]:
    """(suche, wahl, angebote der besten Treffer aller Märkte) für einen Eintrag im Markt-Modus.

    wahl: günstigster der gewählten Märkte. Je Markt zählt dessen bester Vorschlag nach abgleich.auswaehlen; verglichen
    wird wie dort: vom Jetson bestätigte zuerst, heute gültige vor kommenden, dann der Grundpreis in der häufigsten
    Einheit (App-Preis eingerechnet), sonst der Preis. Gleich teuer: kleinere Marktnummer, die übrigen in auch.
    None ohne Angebot in den gewählten Märkten - oder wenn eines der Angebote schon gekauft ist (gekauft: abgehakte
    Wünsche; dann erst wieder mit neuen Angeboten).
    Die Abteilung richtet sich nach allen Treffern (unabhängig von der Auswahl), damit sie beim Umschalten gleich bleibt.
    """
    such_text, haendler = abgleich.haendler_aus_eintrag(text, set(index))
    if haendler:
        erlaubt = set().union(*(index[h] for h in haendler))
        angebote = [a for a in angebote if a.haendler in erlaubt]
    suche = abgleich.suche_bauen(such_text, wb)
    treffer = [
        t for t in abgleich.treffer_finden(suche, angebote, wb, cache) if t.staerke >= 2
    ]
    alle_besten = [t.angebot for t in treffer[:5]]
    if gekauft and any(t.angebot.schluessel in gekauft for t in treffer):
        return suche, None, alle_besten
    je_markt: dict[str, list[abgleich.Treffer]] = {}
    for t in treffer:
        m = markt_von(t.angebot.haendler)
        if m in gewaehlt:
            je_markt.setdefault(m, []).append(t)
    beste = []
    for m, ts in je_markt.items():
        vs = abgleich.auswaehlen(suche, ts, None, 1, heute)
        if vs:
            a = next(
                (
                    t.angebot
                    for t in ts
                    if t.angebot.schluessel == vs[0].angebot_schluessel
                ),
                None,
            )
            if a is not None:
                beste.append((m, vs[0], a))
    if not beste:
        return suche, None, alle_besten
    einheiten = [
        a.grundpreis_einheit
        for _, _, a in beste
        if a.grundpreis_cent and a.grundpreis_einheit
    ]
    haupt = max(set(einheiten), key=einheiten.count) if len(einheiten) >= 2 else None

    def rang(
        e: tuple[str, abgleich.Vorschlag, angebotsdatei.Angebot],
    ) -> tuple[int, int, int, int]:
        _, v, a = e
        je_einheit = _je_einheit(a) if haupt and a.grundpreis_einheit == haupt else None
        vgl = round(je_einheit) if je_einheit is not None else None
        return (
            0 if v.ki else 1,
            1 if (a.gueltig_von and a.gueltig_von > heute) else 0,
            0 if vgl is not None else 1,
            vgl
            if vgl is not None
            else min(a.preis_cent, a.app_preis_cent or a.preis_cent),
        )

    bester = min(rang(e) for e in beste)
    gleich = sorted(
        (e for e in beste if rang(e) == bester), key=lambda e: MARKT_NR[e[0]]
    )
    m, v, a = gleich[0]
    if verlauf is not None:
        v.bestpreis = ist_bestpreis(a, verlauf.frueher(suche, wb))
    return (
        suche,
        MarktWahl(v, m, tuple(MARKT_NAME[e[0]] for e in gleich[1:])),
        alle_besten,
    )


def markt_text(
    kopf: str, wahl: MarktWahl | None, heute: dt.date, max_gesamt: int = 100
) -> str:
    """„Kartoffeln“ + Wahl -> „Kartoffeln › Deutschland bio (auch Edeka)“, ohne Preis.

    Zu lang: erst ohne „(unsicher)“,
    dann ohne Angebotsname, dann ohne „(auch …)“; zur Not nur der Kopf.
    """  # noqa: RUF002
    if wahl is None:
        return kopf
    v = wahl.vorschlag
    kurz = (("*" if v.bestpreis else "") + v.kurz) if v.kurz else ""
    ab = ""
    if (
        v.gueltig_von and (v.gueltig_von - heute).days >= 2
    ):  # ab morgen (Sonntag: die neue Woche) zählt als gültig
        tage = (v.gueltig_von - heute).days
        ab = (
            f"ab {abgleich.WOCHENTAGE[v.gueltig_von.weekday()]}"
            if tage < 7
            else f"ab {v.gueltig_von:%d.%m.}"
        )
    unsicher = ("(unsicher)" if kurz else "unsicher") if v.status == "unsicher" else ""
    auch = f" (auch {', '.join(wahl.auch)})" if wahl.auch else ""
    for teile, mit_auch in (
        ([kurz, ab, unsicher], True),
        ([kurz, ab], True),
        ([ab], True),
        ([ab], False),
        ([], False),
    ):
        zusatz = " ".join(t for t in teile if t)
        text = (
            kopf
            + (MARKT_TRENNER + zusatz if zusatz else "")
            + (auch if mit_auch else "")
        )
        if len(text) <= max_gesamt:
            return text
    return kopf


def markt_nummer(wahl: MarktWahl | None, abteilung_index: int) -> str:
    """„203. “: Markt der Wahl (0 = egal wo) und Abteilung (1-12)."""
    return f"{(MARKT_NR[wahl.markt] if wahl else 0) * 100 + abteilung_index:03d}. "


def angebotswoche(angebote: Iterable[angebotsdatei.Angebot]) -> list[int] | None:
    """(Jahr, KW) der neuesten Angebote der Tabelle.

    Wechselt, wenn der Angebotsfinder die neuen Prospekte ausgewertet
    hat (sonntags). Dann gelten wieder alle Märkte.
    """
    daten = [a.gueltig_von for a in angebote if a.gueltig_von]
    return list(max(daten).isocalendar()[:2]) if daten else None


def koepfe_planen(
    einkauf_alle: list[dict[str, Any]],
    texte: Iterable[str | None],
    aktiv: bool,
    ersatz: dict[str, str] | None = None,
) -> list[Aktion]:
    """Überschriften je Markt planen.

    texte: Texte aller offenen Einträge nach dem Abgleich (ohne Überschriften).
    Gebraucht wird eine Überschrift je belegtem Markt und „egal wo“ - aber nur, wenn mindestens ein Markt belegt ist.
    Abgehakte Überschriften werden wieder geöffnet, doppelte und nicht mehr gebrauchte entfernt.
    Liefert Aktionen kopf_entfernen | kopf_aendern | kopf_oeffnen | kopf_hinzufuegen.
    """
    ersatz = ersatz or {}
    gruppen = {int(m.group(1)) for t in texte if (m := DREI.match(t or ""))}
    gewuenscht = gruppen if aktiv and any(g > 0 for g in gruppen) else set()
    aktionen, gesehen = [], set()
    koepfe = [(e, kopf_nr(e.get("summary"))) for e in einkauf_alle]
    koepfe = sorted(
        ((e, nr) for e, nr in koepfe if nr is not None),
        key=lambda x: x[0].get("status") != "needs_action",
    )
    for e, nr in koepfe:
        if nr in gewuenscht and nr not in gesehen:
            gesehen.add(nr)
            soll = kopf_text(nr)
            if e["summary"] not in (soll, ersatz.get(soll)):
                aktionen.append(
                    Aktion(
                        "kopf_aendern", "", text=soll, alt=e["summary"], uid=e["uid"]
                    )
                )
            if e.get("status", "needs_action") != "needs_action":
                aktionen.append(
                    Aktion("kopf_oeffnen", "", alt=e["summary"], uid=e["uid"])
                )
        else:
            aktionen.append(
                Aktion("kopf_entfernen", "", alt=e["summary"], uid=e["uid"])
            )
    aktionen.extend(
        Aktion("kopf_hinzufuegen", "", text=kopf_text(nr))
        for nr in sorted(gewuenscht - gesehen)
    )
    return aktionen


def endtexte(
    einkauf_offen: dict[str, dict[str, Any]], aktionen: Iterable[Aktion]
) -> list[str | None]:
    """Texte der offenen Einträge, wie sie nach den Aktionen dastehen (ohne Überschriften)."""
    texte = {
        u: e["summary"]
        for u, e in einkauf_offen.items()
        if kopf_nr(e.get("summary")) is None
    }
    neue = []
    for a in aktionen:
        if a.art in ("aendern", "ergaenzen") and a.uid in texte:
            texte[a.uid] = a.text
        elif a.art in ("entfernen", "kopie_entfernen"):
            if a.uid:
                texte.pop(a.uid, None)
        elif a.art in ("hinzufuegen", "zutat_hoch") and a.text:
            neue.append(a.text)
    return list(texte.values()) + neue


def haendler_namen(angebote: Iterable[angebotsdatei.Angebot]) -> set[str]:
    """Anzeigenamen aller Händler der Tabelle und aller bekannten."""
    return {abgleich.haendler_name(a.haendler, None) for a in angebote} | set(
        abgleich.HAENDLER_NAMEN.values()
    )


def planen(
    wuensche: list[dict[str, Any]],
    einkauf_offen: dict[str, dict[str, Any]],
    alle: list[angebotsdatei.Angebot],
    aktuell: list[angebotsdatei.Angebot],
    gedaechtnis: dict[str, dict[str, Any]],
    einst: dict[str, Any],
    heute: dt.date,
    wb: abgleich.Woerterbuch | None = None,
    originale: dict[str, str] | None = None,
    verlauf: Verlauf | None = None,
    reihenfolge: Sortierung | Sequence[str] | None = None,
    maerkte: Collection[str] | None = None,
) -> tuple[list[Aktion], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Liefert (aktionen, neues_gedaechtnis, übersicht) wie wunschliste.planen.

    wuensche:      offene Einträge der Wunschliste [{'uid', 'summary', ...}]
    einkauf_offen: {uid: eintrag} der offenen Einträge der Einkaufsliste
    einst:         {'praefix': 'Wunsch: ', 'max_vorschlaege': 2}
    maerkte:       gewählte Märkte (Schlüssel aus MAERKTE) für den Markt-Modus, sonst None
    """
    wb = wb or abgleich.Woerterbuch.laden()
    index = haendler_index(aktuell)
    cache: dict[int, Any] = {}
    wahlen = {}
    treffer_je: dict[str, tuple[abgleich.Suche | None, list[abgleich.Vorschlag]]]
    if maerkte is not None:
        for w in wuensche:
            # gekauft: wie in wunschliste.planen - abgehakt, gelöscht oder von Hand geändert gilt als erledigt
            z = gedaechtnis.get(w["uid"], {})
            gekauft = set(z.get("erledigt", []))
            item = einkauf_offen.get(z["uid"]) if z.get("uid") else None
            if z.get("uid") and (
                item is None or item["summary"] != z.get("geschrieben")
            ):
                gekauft |= set(z.get("angebote", []))
            suche, wahl, besten = markt_wahl(
                w["summary"],
                aktuell,
                wb,
                heute,
                cache,
                index,
                verlauf,
                maerkte,
                gekauft,
            )
            wahlen[w["uid"]] = (suche, wahl, besten)
        treffer_je = {
            u: (s, [wahl.vorschlag] if wahl else [])
            for u, (s, wahl, _) in wahlen.items()
        }
    else:
        treffer_je = {
            w["uid"]: wunsch_treffer(
                w["summary"], aktuell, wb, heute, cache, index, verlauf
            )
            for w in wuensche
        }
    praefix = einst.get("praefix", "W: ")
    originale = originale or {}
    normale = {
        abgleich.suche_bauen(
            abgleich.bereinigen(originale.get(e["uid"], e["summary"])), wb
        ).schluessel
        for e in einkauf_offen.values()
        if not wunschliste.ist_wunsch_eintrag(e, gedaechtnis, praefix)
        and kopf_nr(e["summary"]) is None
    }
    je = {a.schluessel: a for a in aktuell}
    sortierung = _sortierung(reihenfolge)
    wtext = {w["uid"]: w["summary"] for w in wuensche}
    nummern = (
        {
            uid: nummer(
                wtext.get(uid, ""),
                s,
                wb,
                [je[v.angebot_schluessel] for v in vs if v.angebot_schluessel in je],
                sortierung,
            )
            for uid, (s, vs) in treffer_je.items()
            if vs
        }
        if sortierung and maerkte is None
        else None
    )
    if sortierung:  # nur die Nummer eines W:-Eintrags von Hand geändert: lernen; der Eintrag bleibt bei der Wunschliste
        gedaechtnis = dict(gedaechtnis)
        for wuid, z in list(gedaechtnis.items()):
            item = einkauf_offen.get(z["uid"]) if z.get("uid") else None
            alt = z.get("geschrieben")
            if (
                item
                and alt
                and item["summary"] != alt
                and NUMMER.match(item["summary"])
                and ohne_nummer(item["summary"]) == ohne_nummer(alt)
            ):
                sortierung.lernen(
                    z.get("wunsch") or wtext.get(wuid, ""), item["summary"]
                )
                gedaechtnis[wuid] = dict(z, geschrieben=item["summary"])
                if nummern and wuid in nummern:
                    nummern[wuid] = sortierung.vorsatz(wtext.get(wuid, ""), None, wb)
    textbau = None
    if maerkte is not None:

        def textbau(wuid: str, kopf: str, offen: list[abgleich.Vorschlag]) -> str:
            suche, wahl, besten = wahlen[wuid]
            wahl = (
                wahl
                if wahl
                and offen
                and offen[0].angebot_schluessel == wahl.vorschlag.angebot_schluessel
                else None
            )
            ab = (
                sortierung.index_von(
                    sortierung.abteilung_von(wtext.get(wuid, ""), suche, wb, besten)
                )
                if sortierung
                else 0
            )
            return markt_text(
                markt_nummer(wahl, ab) + kopf, wahl, heute, ANZEIGE["max_gesamt"]
            )

    return wunschliste.planen(
        wuensche,
        treffer_je,
        einkauf_offen,
        gedaechtnis,
        einst,
        heute,
        {a.schluessel for a in alle},
        normale,
        nummern=nummern,
        textbau=textbau,
        **ANZEIGE,
    )


def einkauf_planen(
    einkauf_offen: dict[str, dict[str, Any]],
    alle: list[angebotsdatei.Angebot],
    aktuell: list[angebotsdatei.Angebot],
    gedaechtnis: dict[str, dict[str, Any]],
    wunsch_gedaechtnis: dict[str, dict[str, Any]],
    einst: dict[str, Any],
    heute: dt.date,
    wb: abgleich.Woerterbuch | None = None,
    verlauf: Verlauf | None = None,
    reihenfolge: Sortierung | Sequence[str] | None = None,
    maerkte: Collection[str] | None = None,
) -> tuple[
    list[Aktion], dict[str, dict[str, Any]], list[dict[str, Any]], dict[str, str]
]:
    """Normale Einträge der Einkaufsliste mit Angeboten ergänzen.

    „Butter“ -> „Butter / Kerrygold Penny 2,22“ (Einkaufsliste 0.2.0). Angebot vorbei: wieder „Butter“. Von Hand geändert: der neue Text gilt als Eintrag.
    Wunsch-Einträge („Wunsch: …“) bleiben außen vor. Text nach einem Komma ist eine Notiz, keine Suchbedingung
    („Kartoffeln, kleines Netz“ sucht Kartoffeln).

    gedaechtnis: {uid: {'original', 'geschrieben'}} aus dem letzten Lauf.
    Liefert (aktionen mit art 'ergaenzen', neues_gedaechtnis, übersicht, originale {uid: ursprünglicher Text}).
    """
    wb = wb or abgleich.Woerterbuch.laden()
    index = haendler_index(aktuell)
    namen = haendler_namen(alle)
    praefix = einst.get("praefix", "W: ")
    anzahl = int(einst.get("max_vorschlaege", 2))
    trenner, zwischen = ANZEIGE["trenner"], ANZEIGE["zwischen"]
    je = {a.schluessel: a for a in aktuell}
    sortierung = _sortierung(reihenfolge)
    cache: dict[int, Any] = {}
    aktionen: list[Aktion] = []
    neu: dict[str, dict[str, Any]] = {}
    uebersicht: list[dict[str, Any]] = []
    originale: dict[str, str] = {}
    for uid, e in einkauf_offen.items():
        if (
            wunschliste.ist_wunsch_eintrag(e, wunsch_gedaechtnis, praefix)
            or kopf_nr(e["summary"]) is not None
        ):
            continue  # Wünsche plant planen(), Überschriften koepfe_planen()
        summary = e["summary"]
        g = gedaechtnis.get(uid)
        if (
            g
            and sortierung
            and summary != g.get("geschrieben")
            and NUMMER.match(summary)
            and ohne_nummer(summary) == ohne_nummer(g.get("geschrieben"))
        ):
            sortierung.lernen(
                g.get("original", ""), summary
            )  # nur die Nummer von Hand geändert: Abteilung lernen
            g = dict(g, geschrieben=summary)
        if g and summary == g.get("geschrieben"):
            original = g.get("original", summary)
        else:  # Nummer und eigenen Zusatz abschneiden (auch nach Neustart oder Änderung von Hand; beide Formate)
            original = listeneintrag.ursprung(
                ohne_markt_zusatz(ohne_nummer(summary)),
                None,
                {},
                trenner,
                namen,
                zwischen,
            )
        originale[uid] = original
        such_text = re.split(r",(?!\d)", original)[0].strip() or original
        if maerkte is not None:
            suche, wahl, besten = markt_wahl(
                such_text, aktuell, wb, heute, cache, index, verlauf, maerkte
            )
            vorschlaege = [wahl.vorschlag] if wahl else []
            ab = (
                sortierung.index_von(
                    sortierung.abteilung_von(original, suche, wb, besten)
                )
                if sortierung
                else 0
            )
            nachher = markt_text(
                markt_nummer(wahl, ab) + original, wahl, heute, ANZEIGE["max_gesamt"]
            )
        else:
            suche, vorschlaege = wunsch_treffer(
                such_text, aktuell, wb, heute, cache, index, verlauf
            )
            vorn = nummer(
                original,
                suche,
                wb,
                [
                    je[v.angebot_schluessel]
                    for v in vorschlaege
                    if v.angebot_schluessel in je
                ],
                sortierung,
            )
            nachher = listeneintrag.text_mit_zusatz(
                vorn + original,
                vorschlaege[:anzahl],
                heute,
                trenner,
                zwischen,
                ANZEIGE["max_gesamt"],
                ANZEIGE["app_preis"],
            )
        if nachher != summary:
            aktionen.append(Aktion("ergaenzen", "", text=nachher, alt=summary, uid=uid))
        if nachher != original:
            neu[uid] = {"original": original, "geschrieben": nachher}
        if vorschlaege:
            uebersicht.append(
                {
                    "eintrag": original,
                    "text": nachher,
                    "angebote": [v.text(heute) for v in vorschlaege[:anzahl]],
                }
            )
    return aktionen, neu, uebersicht, originale


def zutaten_planen(
    zutaten: list[dict[str, Any]],
    einkauf_alle: dict[str, dict[str, Any]],
    originale: dict[str, str],
    gedaechtnis: dict[str, dict[str, Any]],
    alle: list[angebotsdatei.Angebot],
    aktuell: list[angebotsdatei.Angebot],
    einst: dict[str, Any],
    heute: dt.date,
    wb: abgleich.Woerterbuch | None = None,
    verlauf: Verlauf | None = None,
    reihenfolge: Sortierung | Sequence[str] | None = None,
    maerkte: Collection[str] | None = None,
) -> tuple[list[Aktion], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Rezeptzutaten (Cookidoo-Zutatenliste: nur abhaken möglich) im Angebot in die Einkaufsliste holen (0.4.0).

    Offene Zutat mit Angebot -> „Butter, 250 g / Kerrygold Penny 2,22“ in die Einkaufsliste (dort umbenennbar) und die
    Zutat abhaken, damit nichts doppelt dasteht. Danach ist es ein normaler Eintrag: Angebot vorbei -> „Butter, 250 g“,
    er bleibt auf der Einkaufsliste. Hakt jemand die Zutat in der App wieder auf, wird die unveränderte Kopie entfernt;
    löscht jemand die Kopie, kommt die Zutat zurück (aufgehakt). In beiden Fällen wird diese Zutat nicht erneut geholt.

    zutaten:      alle Einträge der Zutatenliste [{'uid', 'summary', 'description', 'status'}]
    einkauf_alle: {uid: eintrag} der Einkaufsliste, offen und erledigt (mit 'status')
    originale:    {uid: Text ohne Angebotszusatz} der offenen Einkaufslisten-Einträge (einkauf_planen)
    gedaechtnis:  {zutat_uid: {'eintrag', 'text', 'uid' (Kopie), 'zurueck', 'abhaken_offen'}}
    Liefert (aktionen, neues_gedaechtnis, übersicht).
    """
    wb = wb or abgleich.Woerterbuch.laden()
    index = haendler_index(aktuell)
    anzahl = int(einst.get("max_vorschlaege", 2))
    trenner, zwischen = ANZEIGE["trenner"], ANZEIGE["zwischen"]
    sortierung = _sortierung(reihenfolge)
    cache: dict[int, Any] = {}
    aktionen: list[Aktion] = []
    neu: dict[str, dict[str, Any]] = {}
    uebersicht: list[dict[str, Any]] = []
    for z in zutaten:
        zuid, name = z["uid"], (z.get("summary") or "").strip()
        offen = z.get("status", "needs_action") == "needs_action"
        m = gedaechtnis.get(zuid)
        if (
            m and not m.get("uid")
        ):  # uid der Kopie noch unbekannt (Liste hatte sie beim Anlegen noch nicht gemeldet)
            gefunden = next(
                (
                    u
                    for u, e in einkauf_alle.items()
                    if e.get("summary") == m.get("text")
                    or originale.get(u) == m.get("eintrag")
                ),
                None,
            )
            if gefunden:
                m = dict(m, uid=gefunden)
        if m and m.get("zurueck"):
            neu[zuid] = m
            continue
        if m:
            kopie = einkauf_alle.get(m["uid"]) if m.get("uid") else None
            if offen and m.get("abhaken_offen"):
                aktionen.append(
                    Aktion("zutat_abhaken", zuid, uid=zuid, alt=name)
                )  # letzter Versuch scheiterte
                neu[zuid] = dict(m, abhaken_offen=False)
            elif offen:  # in der App wieder aufgehakt: gehört wieder zum Rezept
                if (
                    kopie is not None
                    and kopie.get("status", "needs_action") == "needs_action"
                    and originale.get(kopie["uid"]) == m.get("eintrag")
                ):
                    aktionen.append(
                        Aktion(
                            "kopie_entfernen",
                            zuid,
                            uid=kopie["uid"],
                            alt=kopie["summary"],
                        )
                    )
                neu[zuid] = dict(m, zurueck=True)
            elif (
                m.get("uid") and kopie is None
            ):  # Kopie gelöscht (nicht abgehakt): Zutat zurück ins Rezept
                aktionen.append(Aktion("zutat_zurueck", zuid, uid=zuid, alt=name))
                neu[zuid] = dict(m, zurueck=True)
            else:
                neu[zuid] = m
            continue
        if not offen or not name:
            continue
        menge = (z.get("description") or "").strip()
        eintrag = name + (f", {menge}" if menge else "")
        if (
            maerkte is not None
        ):  # nur Angebote der gewählten Märkte holen eine Zutat hoch
            suche, wahl, besten = markt_wahl(
                name, aktuell, wb, heute, cache, index, verlauf, maerkte
            )
            if wahl is None:
                continue
            ab = (
                sortierung.index_von(sortierung.abteilung_von(name, suche, wb, besten))
                if sortierung
                else 0
            )
            text = markt_text(
                markt_nummer(wahl, ab) + eintrag, wahl, heute, ANZEIGE["max_gesamt"]
            )
        else:
            suche, vorschlaege = wunsch_treffer(
                name, aktuell, wb, heute, cache, index, verlauf
            )
            if not vorschlaege:
                continue
            je = {a.schluessel: a for a in aktuell}
            vorn = nummer(
                name,
                suche,
                wb,
                [
                    je[v.angebot_schluessel]
                    for v in vorschlaege
                    if v.angebot_schluessel in je
                ],
                sortierung,
            )
            text = listeneintrag.text_mit_zusatz(
                vorn + eintrag,
                vorschlaege[:anzahl],
                heute,
                trenner,
                zwischen,
                ANZEIGE["max_gesamt"],
                ANZEIGE["app_preis"],
            )
        aktionen.append(Aktion("zutat_hoch", zuid, text=text, uid=zuid, alt=name))
        neu[zuid] = {"eintrag": eintrag, "text": text, "uid": None}
        uebersicht.append({"zutat": eintrag, "text": text})
    return aktionen, neu, uebersicht


KI_JE_ANFRAGE = (
    10  # so viele neue Einträge fragt eine Anfrage an die KI-Aufgabe höchstens
)


def ki_anfrage(eintraege: Sequence[str], reihenfolge: Sequence[str]) -> dict[str, Any]:
    """Daten für ai_task.generate_data: je Eintrag ein Auswahlfeld e0, e1, … mit den Abteilungen als Optionen."""
    namen = dict(ABTEILUNGEN)
    liste = "\n".join(f"- {k}: {namen[k]}" for k in reihenfolge if k in namen)
    struktur = {
        f"e{i}": {
            "description": f"Abteilung für „{t}“",
            "required": True,
            "selector": {"select": {"options": [k for k in reihenfolge if k in namen]}},
        }
        for i, t in enumerate(eintraege)
    }
    anweisung = (
        "Ordne jeden Eintrag einer deutschen Einkaufsliste der Abteilung im Supermarkt zu, in der man ihn "
        "üblicherweise findet. Abteilungen:\n"
        + liste
        + "\n\nEinträge:\n"
        + "\n".join(f"e{i}: {t}" for i, t in enumerate(eintraege))
        + "\n\nPasst ein Eintrag in keine Abteilung (kein Supermarktartikel), wähle sonstiges."
    )
    return {
        "task_name": "Einkaufsliste: Abteilungen",
        "instructions": anweisung,
        "structure": struktur,
    }


def ki_antwort(eintraege: Sequence[str], daten: Any) -> dict[str, str]:
    """{eintrag: abteilung} aus der Antwort der KI-Aufgabe; Unbekanntes wird verworfen."""
    gueltig = {k for k, _ in ABTEILUNGEN}
    out = {}
    for i, t in enumerate(eintraege):
        ab = (daten or {}).get(f"e{i}") if isinstance(daten, dict) else None
        if isinstance(ab, str) and ab.strip() in gueltig:
            out[t] = ab.strip()
    return out


def einfacher_text(
    text: str | None, trenner: str = " / ", eigen: bool = True, max_gesamt: int = 60
) -> str:
    """Ersatzfassung, wenn die Liste einen Text ablehnt (Cookidoo: HTTP 4xx).

    eigen (W:-Eintrag, der Text stammt von uns): Kopf mit „%“ als „Prozent“ und ohne andere Sonderzeichen, dazu Händler
    und Preis des ersten Angebots; höchstens max_gesamt Zeichen.
    Sonst (der Eintrag gehört dem Benutzer, z. B. „Butter“ oder eine Rezeptzutat): nur der Kopf, ohne Angebotszusatz.
    Markt-Modus („301. Kartoffeln › Bio (auch Edeka)“, Überschrift „300 —— REWE ——“): ohne Angebot und Klammer, eine
    Überschrift ohne Striche („300 REWE“).
    """  # noqa: RUF002
    if (
        MARKT_TRENNER in (text or "")
        or kopf_nr(text) is not None
        or _AUCH.search(text or "")
    ):
        kopf = ohne_markt_zusatz(text)
        if not eigen and kopf_nr(text) is None:
            return kopf.strip()
        kopf = re.sub(r"\s*%", " Prozent", kopf)
        kopf = re.sub(r"[^\w\s.,:;!?&'()/+-]", " ", kopf)
        kopf = re.sub(r"\s+", " ", kopf).strip()
        if len(kopf) > max_gesamt:
            kopf = kopf[: max_gesamt + 1].rsplit(" ", 1)[0].rstrip(" ,.-/")
        return kopf
    kopf, _, zusatz = (text or "").partition(trenner)
    if not eigen:
        return kopf.strip()
    kopf = re.sub(r"\s*%", " Prozent", kopf)
    kopf = re.sub(r"[^\w\s.,:;!?&'()/+-]", " ", kopf)
    kopf = re.sub(r"\s+", " ", kopf).strip()
    if len(kopf) > max_gesamt:
        kopf = kopf[: max_gesamt + 1].rsplit(" ", 1)[0].rstrip(" ,.-/")
    m = re.search(r"([^\W\d_][\w-]*) (\d+,\d{2})", zusatz.split(" · ")[0])
    if m and len(kopf) + len(trenner) + len(m.group(0)) <= max_gesamt:
        return kopf + trenner + m.group(0)
    return kopf


def schreibfehler(exc: BaseException) -> tuple[str, str]:
    """(Ursachenkette als Text, art) für einen gescheiterten Schreibversuch auf eine To-do-Liste.

    Home Assistant meldet nur „Failed to save … to Cookidoo shopping list“; der Grund steckt in den verketteten Fehlern
    darunter (Cookidoo-Bibliothek, dann HTTP). art: 'abgelehnt' (HTTP 4xx: Text passt der Liste nicht), 'anmeldung'
    (Anmeldung abgelaufen) oder 'sonst' (Verbindung, Zeitüberschreitung, Serverfehler, unbekannt).
    """
    teile: list[str] = []
    art = "sonst"
    e: BaseException | None = exc
    gesehen: set[int] = set()
    while e is not None and id(e) not in gesehen and len(teile) < 6:
        gesehen.add(id(e))
        name, status = type(e).__name__, getattr(e, "status", None)
        teile.append(f"{name}: {e}" if str(e) else name)
        if "auth" in name.lower() or status in (401, 403):
            art = "anmeldung"
        elif (
            art == "sonst"
            and isinstance(status, int)
            and 400 <= status < 500
            and status not in (408, 429)
        ):
            art = "abgelehnt"
        e = (
            e.__cause__
            if e.__cause__ is not None
            else (None if e.__suppress_context__ else e.__context__)
        )
    return " ← ".join(teile), art
