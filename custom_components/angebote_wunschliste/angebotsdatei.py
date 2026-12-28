"""Liest die Angebotstabelle(n) der Prospekterkennung - die einzige Schnittstelle zur Erkennung.

Unterstützt (an der Kopfzeile erkannt, Spaltenreihenfolge egal):
  * angebotstabelle.csv  (Wochentabelle aus der PDF-Textebene: Händler;Seite;Artikel;Variante;Beschreibung;Preis €;…)
  * angebote.csv         (Export der Angebotsdatenbank: woche;haendler;artikel;variante;menge;preis_eur;…)
  * jede andere CSV mit mindestens Händler, Artikel und Preis (Semikolon, Komma oder Tabulator).

Vertrag und Spalten: SCHNITTSTELLE.md. Fehlende optionale Spalten sind erlaubt.
"""

# Läuft auch auf dem Pi (angebote/einkauf) mit älterem Python: Typangaben dort nicht auswerten
from __future__ import annotations  # noqa: TID251

from collections.abc import Iterable, Sequence
import csv
from dataclasses import dataclass, field
import datetime as dt
import hashlib
import io
from pathlib import Path
import re
from typing import Any
import unicodedata


def _schluessel(text: str | None) -> str:
    """Text nur aus Kleinbuchstaben und Ziffern, ohne Akzente."""
    t = unicodedata.normalize("NFKD", (text or "").casefold().replace("ß", "ss"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", t)


# Spaltenname (normalisiert) -> Feld. Neue Namen der Erkennung hier ergänzen.
SPALTEN = {
    "haendler": "haendler",
    "handler": "haendler",
    "markt": "haendler",
    "retailer": "haendler",
    "geschaeft": "haendler",
    "artikel": "artikel",
    "name": "artikel",
    "produkt": "artikel",
    "bezeichnung": "artikel",
    "variante": "variante",
    "sorte": "variante",
    "beschreibung": "beschreibung",
    "details": "beschreibung",
    "text": "beschreibung",
    "preis": "preis",
    "preiseur": "preis",
    "verkaufspreis": "preis",
    "preise": "preis",
    "appkartenpreis": "app_preis",
    "apppreiseur": "app_preis",
    "apppreis": "app_preis",
    "kartenpreis": "app_preis",
    "streichpreisuvp": "streichpreis",
    "streichpreiseur": "streichpreis",
    "streichpreis": "streichpreis",
    "uvp": "streichpreis",
    "grundpreis": "grundpreis",
    "grundpreiseur": "grundpreis_wert",
    "grundpreiseinheit": "grundpreis_einheit",
    "gultigvon": "gueltig_von",
    "gueltigvon": "gueltig_von",
    "gultigab": "gueltig_von",
    "gueltigab": "gueltig_von",
    "gultigbis": "gueltig_bis",
    "gueltigbis": "gueltig_bis",
    "status": "status",
    "menge": "menge",
    "seite": "seite",
    "prospektseite": "seite",
    "woche": "woche",
    "quelle": "quelle",
    "rabatt": "rabatt",
    # Vorschlag für die Erkennung (optional): allgemeine Einkaufsbegriffe je Angebot, z. B. "Butter|Brotaufstrich"
    "suchbegriffe": "suchbegriffe",
    "oberbegriffe": "suchbegriffe",
    "schlagworte": "suchbegriffe",
    "warengruppe": "suchbegriffe",
}
PFLICHT = ("haendler", "artikel", "preis")
STATUS = {
    "bestatigt": "bestaetigt",
    "bestaetigt": "bestaetigt",
    "wahrscheinlich": "wahrscheinlich",
    "unsicher": "unsicher",
    "offen": "offen",
    "": "offen",
}
STATUS_RANG = {"bestaetigt": 3, "wahrscheinlich": 2, "offen": 1, "unsicher": 0}


class DateiFehler(ValueError):
    """Der Tabelle fehlen Pflichtspalten."""


@dataclass
class Angebot:
    """Ein Angebot aus der Tabelle."""

    haendler: str
    artikel: str
    preis_cent: int
    variante: str = ""
    beschreibung: str = ""
    app_preis_cent: int | None = None
    streichpreis_cent: int | None = None
    grundpreis_cent: int | None = None
    grundpreis_einheit: str | None = None
    gueltig_von: dt.date | None = None
    gueltig_bis: dt.date | None = None
    status: str = "offen"
    menge: str = ""
    seite: str = ""
    datei: str = ""
    suchbegriffe: list[str] = field(default_factory=list)

    @property
    def schluessel(self) -> str:
        """Stabil über Läufe: gleicher Artikel, Preis und Zeitraum beim gleichen Händler."""
        raw = "|".join(
            [
                self.haendler,
                _schluessel(self.artikel),
                _schluessel(self.variante),
                str(self.preis_cent),
                str(self.gueltig_bis or ""),
            ]
        )
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    @property
    def text_schluessel(self) -> str:
        """Nur der Artikeltext (für KI-Antworten, die über Wochen gültig bleiben)."""
        return hashlib.sha1(
            (_schluessel(self.artikel) + "|" + _schluessel(self.variante)).encode()
        ).hexdigest()[:16]

    @property
    def anzeige_text(self) -> str:
        """Artikel, Variante und Anfang der Beschreibung in einer Zeile."""
        teile = [self.artikel]
        if self.variante:
            teile.append(self.variante)
        if self.beschreibung:
            teile.append(self.beschreibung[:120])
        return " | ".join(teile)


def euro_cent(text: str | None) -> int | None:
    """'1,99' / '1.99' / '1,99 €' / '-.99' -> 199; leer/ungültig -> None."""
    if text is None:
        return None
    t = str(text).strip().replace("€", "").replace("EUR", "").strip()
    if not t:
        return None
    t = t.replace(" ", "")
    if re.fullmatch(r"-?\.\d{1,2}", t) or re.fullmatch(r"-[.,]\d{2}", t):
        t = "0" + t.lstrip("-")
    t = t.replace("-", "") if re.fullmatch(r"\d+[.,]-", t) else t
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", ".")
    try:
        value = float(t)
    except ValueError:
        return None
    if value < 0 or value > 100000:
        return None
    return round(value * 100)


GRUNDPREIS = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:[–-]\s*(\d+(?:[.,]\d+)?))?\s*(?:€|eur)?\s*/\s*(\d*\s*[a-zäöüß.]+)",
    re.IGNORECASE,
)


def grundpreis(text: str | None) -> tuple[int | None, str | None]:
    """'7,96 €/kg' -> (796, 'kg'); '7,96 - 9,20 €/kg' -> (796, 'kg'); unbekannt -> (None, None)."""
    m = GRUNDPREIS.search(text or "")
    if not m:
        return None, None
    cents = euro_cent(m.group(1))
    unit = re.sub(r"\s+", " ", m.group(3).strip().casefold().rstrip("."))
    unit = {"liter": "l", "ltr": "l", "stk": "stück", "st": "stück"}.get(unit, unit)
    return cents, unit


def _heute() -> dt.date:
    """Heutiges Datum in Ortszeit."""
    # pylint: disable-next=home-assistant-enforce-naive-now  # läuft auch auf dem Pi, ohne Home Assistant
    return dt.datetime.now().astimezone().date()


def datum(text: str | None) -> dt.date | None:
    """Datum aus „2026-11-23“ oder „23.11.2026“, sonst None."""
    t = (text or "").strip()
    if not t:
        return None
    try:
        return dt.date.fromisoformat(t[:10])
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})?", t)
    if m:
        year = int(m.group(3)) if m.group(3) else _heute().year
        year += 2000 if year < 100 else 0
        try:
            return dt.date(year, int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def wochen_ende(text: str | None) -> dt.date | None:
    """'2026-KW48' -> Samstag dieser Woche (Prospektwochen enden samstags)."""
    m = re.fullmatch(r"(\d{4})-KW(\d{1,2})", (text or "").strip())
    if not m:
        return None
    try:
        return dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 6)
    except ValueError:
        return None


def _zelle(value: str | None) -> str:
    """Zelle ohne Leerraum und ohne Schutz-Apostroph."""
    value = (value or "").strip()
    # Die Datenbank schützt Zellen gegen Formel-Ausführung mit einem Apostroph; hier zurücknehmen.
    if value.startswith("'") and value[1:2] in ("=", "+", "-", "@"):
        value = value[1:]
    return value


def _dekodieren(raw: bytes) -> str:
    """Bytes als Text: UTF-8, sonst Windows-1252."""
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def lesen(pfad: str | Path) -> list[Angebot]:
    """Alle Angebote einer CSV-Datei. Wirft DateiFehler bei fehlenden Pflichtspalten."""
    pfad = Path(pfad).expanduser()
    return aus_bytes(pfad.read_bytes(), pfad.name)


_PACKUNG = re.compile(
    r"(?<![\d.,x×-])(\d{1,4}(?:[.,]\d{1,3})?)[\s-]*(kg|g|ml|l|liter)\b", re.IGNORECASE
)


# Mehrere Größen oder ein Gerät („für ca. 500 ml Inhalt“, „Typ SKMB 1000“, „max. 2 l“)
_KEINE_PACKUNG = re.compile(
    r"\d\s*[x×]|\d\s*[-–/]\s*\d|\boder\b|\bca\.|\bmax\.|\bmodell\b|\btyp\b|\binhalt\b|passend|leistung|dose mit",
    re.IGNORECASE,
)


def grundpreis_berechnen(text: str, preis_cent: int) -> tuple[int | None, str | None]:
    """Grundpreis aus der Packungsgröße: („Rougette Ofenkäse 320 g“, 399) -> (1247, 'kg').

    Nur wenn genau eine Größe genannt ist und nichts dagegen spricht (Bereich „320 -400 g“, „2 x 100 g“, „oder“).
    """
    if preis_cent > 5000 or _KEINE_PACKUNG.search(text):
        return None, None
    groessen = {
        (m[1].replace(",", "."), m[2].casefold()) for m in _PACKUNG.finditer(text)
    }
    if len(groessen) != 1:
        return None, None
    zahl, einheit = groessen.pop()
    if einheit in ("g", "ml") and "." in zahl and len(zahl.split(".")[1]) == 3:
        zahl = zahl.replace(".", "")  # „1.170 ml“
    menge = float(zahl) / (1000 if einheit in ("g", "ml") else 1)
    if not 0.01 <= menge <= 50:
        return None, None
    return round(preis_cent / menge), "kg" if einheit in ("g", "kg") else "l"


PRUEFEN = re.compile(r"\s*[–-]\s*bitte prüfen\s*$", re.IGNORECASE)


def aus_bytes(raw: bytes, name: str = "angebotstabelle.csv") -> list[Angebot]:
    """Wie lesen(), aber aus dem Inhalt (Home Assistant holt die Tabelle per HTTP vom Pi).

    Angebotsfinder ab 0.9.9: „- bitte prüfen“ am Artikel wird entfernt, die Zeile behält Status 'unsicher'.
    """

    text = _dekodieren(raw)
    if not text.strip():
        return []
    kopf = text.splitlines()[0]
    trenner = max((";", ",", "\t"), key=kopf.count)
    reader = csv.reader(io.StringIO(text), delimiter=trenner)
    spalten = next(reader)
    zuordnung = {}
    for i, spalte in enumerate(spalten):
        feld = SPALTEN.get(_schluessel(spalte))
        if feld and feld not in zuordnung:
            zuordnung[feld] = i
    fehlend = [f for f in PFLICHT if f not in zuordnung]
    if fehlend:
        raise DateiFehler(
            f"{name}: Spalte(n) {', '.join(fehlend)} fehlen (Kopfzeile: {kopf[:120]})"
        )
    out = []
    for zeile in reader:
        if not any(z.strip() for z in zeile):
            continue

        def get(f: str, zeile: list[str] = zeile) -> str:
            return (
                _zelle(zeile[zuordnung[f]])
                if f in zuordnung and zuordnung[f] < len(zeile)
                else ""
            )

        preis = euro_cent(get("preis"))
        artikel = PRUEFEN.sub("", get("artikel"))
        if preis is None or not artikel or artikel.startswith("(Preis ohne"):
            continue
        g_cent, g_einheit = grundpreis(get("grundpreis"))
        if g_cent is None and get("grundpreis_wert"):
            g_cent, g_einheit = (
                euro_cent(get("grundpreis_wert")),
                (get("grundpreis_einheit") or None),
            )
        if g_cent is None:
            g_cent, g_einheit = grundpreis_berechnen(
                f"{artikel} {get('variante')} {get('beschreibung')}", preis
            )
        bis = datum(get("gueltig_bis")) or wochen_ende(get("woche"))
        out.append(
            Angebot(
                haendler=get("haendler"),
                artikel=artikel,
                preis_cent=preis,
                variante=get("variante"),
                beschreibung=get("beschreibung"),
                app_preis_cent=euro_cent(get("app_preis")),
                streichpreis_cent=euro_cent(get("streichpreis")),
                grundpreis_cent=g_cent,
                grundpreis_einheit=g_einheit,
                gueltig_von=datum(get("gueltig_von")),
                gueltig_bis=bis,
                status=STATUS.get(_schluessel(get("status")), "offen"),
                menge=get("menge"),
                seite=get("seite"),
                datei=name,
                suchbegriffe=[
                    s.strip()
                    for s in re.split(r"[|,]", get("suchbegriffe"))
                    if s.strip()
                ],
            )
        )
    return out


def alle_lesen(
    pfade: Iterable[str | Path],
) -> tuple[list[Angebot], list[dict[str, Any]]]:
    """Mehrere Dateien zusammenführen.

    Doppelte Angebote (z. B. Wochentabelle und Datenbank-Export)
    zählen einmal; es gilt der Datensatz aus der zuerst genannten Datei. Liefert (angebote, bericht).
    """
    gesehen: dict[str, Angebot] = {}
    angebote: list[Angebot] = []
    bericht: list[dict[str, Any]] = []
    for pfad in pfade:
        p = Path(pfad).expanduser()
        if not p.is_file():
            bericht.append({"datei": str(p), "status": "fehlt"})
            continue
        try:
            zeilen = lesen(p)
        except (OSError, DateiFehler, csv.Error) as exc:
            bericht.append(
                {"datei": str(p), "status": "fehler", "fehler": str(exc)[:300]}
            )
            continue
        neu = 0
        for a in zeilen:
            if a.schluessel in gesehen:
                continue
            gesehen[a.schluessel] = a
            angebote.append(a)
            neu += 1
        bericht.append(
            {
                "datei": str(p),
                "status": "ok",
                "zeilen": len(zeilen),
                "neu": neu,
                "geaendert": p.stat().st_mtime,
            }
        )
    return angebote, bericht


def aktuelle(
    angebote: Iterable[Angebot],
    heute: dt.date | None = None,
    vorschau_tage: int = 3,
    status_ausschliessen: Sequence[str] = ("unsicher",),
    datei_alter: dict[str, float] | None = None,
) -> list[Angebot]:
    """Nur Angebote, die heute gelten oder in den nächsten Tagen beginnen.

    Ohne Gültigkeitsangabe zählt ein Angebot nur, wenn seine Datei höchstens 7 Tage alt ist.
    """
    heute = heute or _heute()
    grenze = heute + dt.timedelta(days=vorschau_tage)
    out = []
    for a in angebote:
        if a.status in status_ausschliessen:
            continue
        if a.gueltig_bis and a.gueltig_bis < heute:
            continue
        if a.gueltig_von and a.gueltig_von > grenze:
            continue
        if (
            not a.gueltig_bis
            and not a.gueltig_von
            and datei_alter is not None
            and datei_alter.get(a.datei, 0) > 7
        ):
            continue
        out.append(a)
    return out
