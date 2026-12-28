"""Abgleich Einkaufslisten-Eintrag <-> Angebote.

Ablauf je Eintrag:
  1. Eintrag zerlegen: Mengen ("2x", "500 g") und Notizen in Klammern weg, Kernbegriff und Zusatzwörter bestimmen.
  2. Kernbegriff im Wörterbuch nachschlagen (begriffe.json):
       gleichbedeutend  Klopapier      -> Toilettenpapier, WC-Papier, Klopapier
       Unterart         Spaghetti      -> nur Spaghetti (nicht andere Nudeln)
       zusammengesetzt  Rinderhack     -> Hack-Begriffe + Bestimmungswort "Rind"
       unbekannt        Spekulatius    -> das Wort selbst (+ Antworten des Jetson, sobald vorhanden)
  3. Angebote prüfen. Deutsche Komposita: der Begriff am Wortende passt (Süßrahmbutter, Rinderhack), am Wortanfang
     nicht (Buttermilch, Butterkekse). Ausnahmen je Begriff ("nicht": Erdnussbutter …).
     Treffer im Artikelnamen sind stark, nur in der Beschreibung schwach.
  4. Rangfolge: Urteil des Jetson (falls vorhanden) > Stärke > Grundpreis bzw. Preis; je Kurzname nur das günstigste.
"""

# Läuft auch auf dem Pi (angebote/einkauf) mit älterem Python: Typangaben dort nicht auswerten
from __future__ import annotations  # noqa: TID251

from collections.abc import Iterable
from dataclasses import dataclass, field
import datetime as dt
import difflib
import fnmatch
import functools
import json
from pathlib import Path
import re
from typing import Any
import unicodedata

from .angebotsdatei import Angebot

HIER = Path(__file__).resolve().parent

# Endungen, die das Produkt nicht ändern: Hähnchenbrust -> Hähnchenbrustfilet, Lachs -> Lachsfilet
NEUTRALE_KOEPFE = (
    "filet",
    "filets",
    "fleisch",
    "stuecke",
    "stueckchen",
    "scheiben",
    "streifen",
    "wuerfel",
)
MENGEN_EINHEITEN = (
    r"kg|g|gr|gramm|mg|l|ltr|liter|ml|cl|stk|st|stueck|pck|pkg|pckg|packung(?:en)?|pack|packs|"
    r"dosen?|flaschen?|becher|glas|glaeser|beutel|tueten?|kisten?|kasten|kaesten|bund|netze?|rollen?|"
    r"tafeln?|schalen?|x|mal"
)
BEHAELTER = {
    "packung",
    "packungen",
    "pack",
    "packs",
    "dose",
    "dosen",
    "flasche",
    "flaschen",
    "becher",
    "glas",
    "glaeser",
    "beutel",
    "tuete",
    "tueten",
    "kiste",
    "kisten",
    "kasten",
    "bund",
    "netz",
    "stueck",
    "stk",
    "rolle",
    "rollen",
    "tafel",
    "tafeln",
    "schale",
    "schalen",
    "pkg",
    "pck",
    "pckg",
    "kg",
    "g",
    "l",
    "ml",
    "liter",
}
FUELLWOERTER = {
    "die",
    "der",
    "das",
    "den",
    "dem",
    "des",
    "ein",
    "eine",
    "einen",
    "einem",
    "und",
    "oder",
    "mit",
    "fuer",
    "von",
    "vom",
    "zum",
    "zur",
    "fuers",
    "noch",
    "mal",
    "bitte",
    "evtl",
    "eventuell",
    "vielleicht",
    "gute",
    "guten",
    "gutes",
    "normale",
    "normal",
    "normalen",
    "viel",
    "wenig",
    "paar",
    "etwas",
    "neue",
    "neu",
    "zb",
    "ca",
    "je",
    "auch",
    "wieder",
    "leer",
    "alle",
    "aus",
    "im",
    "in",
    "am",
    "an",
    "mehr",
    "nochmal",
    "bei",
    "beim",
    "gern",
    "gerne",
    "wenn",
    "falls",
    "angebot",
    "angebote",
    "guenstig",
    "billig",
    "wunsch",
}
# Wörter, die im Kurznamen nichts aussagen
# „Dtsch.“, „Kl. II“: Herkunft/Klasse, keine Marke
KURZ_WEG = {
    "original",
    "originale",
    "classic",
    "klassik",
    "klassisch",
    "klassische",
    "feine",
    "feiner",
    "fein",
    "frische",
    "frischer",
    "frisches",
    "deutsche",
    "deutscher",
    "deutsches",
    "je",
    "versch",
    "verschiedene",
    "sorten",
    "sorte",
    "packung",
    "neu",
    "nur",
    "aktion",
    "xxl",
    "family",
    "familienpackung",
    "vorteilspack",
    "vorteilspackung",
    "beste",
    "bester",
    "premium",
    "qualitaet",
    "ca",
    "oder",
    "und",
    "mit",
    "aus",
    "vom",
    "von",
    "der",
    "die",
    "das",
    "den",
    "dem",
    "in",
    "im",
    "zum",
    "zur",
    "gramm",
    "stueck",
    "el",
    "ml",
    "kg",
    "g",
    "l",
    "pack",
    "ab",
    "dtsch",
    "dt",
    "bzw",
    "kl",
    "lose",
    "tk",
}

# Wünsche, die eine Marke bzw. ein Markenprodukt sind (wie „M&M's“, aber mit bekanntem Grundwort: „Kinderschokolade“
# ist Kinder Schokolade von Ferrero, nicht Schokolade für Kinder). Für sie zählen nur Treffer im Artikelnamen, keine
# Suchbegriffe vom Rig - sonst kam „FIN CARRÉ“ (Suchbegriff „Kinderschokolade“) auf die Liste.
MARKEN = {
    "kinderschokolade",
    "kinderriegel",
    "kinderbueno",
    "kindercountry",
    "kinderpingui",
    "kindermaxi",
    "kindermilchschnitte",
    "milchschnitte",
    "kinderueberraschung",
    "kinderjoy",
    "duplo",
    "hanuta",
    "nutella",
    "raffaello",
    "yogurette",
    "toffifee",
    "mms",
    "ferrerorocher",
    "ferrerokuesschen",
    "milka",
    "haribo",
    "twix",
    "snickers",
    "mars",
    "bounty",
    "kitkat",
    "lindt",
    "ritter",
    "rittersport",
    "oreo",
    "pringles",
    "coca",
    "cocacola",
    "pepsi",
    "nescafe",
    "tempo",
    "kerrygold",
    "philadelphia",
    "leerdammer",
    "rougette",
    "babybel",
}
UNTERSCHEIDER = {
    "gemischt",
    "gemischtes",
    "rind",
    "rinder",
    "schwein",
    "schweine",
    "haehnchen",
    "pute",
    "puten",
    "gefluegel",
    "bio",
    "vegan",
    "vegane",
    "veganes",
    "vegetarisch",
    "vegetarische",
    "fettarm",
    "fettarme",
    "laktosefrei",
    "laktosefreie",
    "mild",
    "gesalzen",
    "ungesalzen",
    "zartbitter",
    "vollmilch",
    "light",
    "zero",
    "natur",
    "still",
    "medium",
    "spritzig",
    "gemahlen",
    "ganze",
    "bohne",
    "tk",
}


_APOSTROPH = re.compile(r"[’'`´]")
_NICHT_ALNUM = re.compile(r"[^a-z0-9]")


def _norm_roh(text: str | None) -> str:
    """Kleinschreibung ohne Umlaute und Akzente (ohne Zwischenspeicher)."""
    t = (
        (text or "")
        .casefold()
        .replace("ß", "ss")
        .replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
    )
    t = _APOSTROPH.sub("", t)  # M&M's -> m&ms, Lay's -> lays
    t = unicodedata.normalize("NFKD", t)
    return "".join(c for c in t if not unicodedata.combining(c))


# 0.13.2: Dieselben Angebots- und Zutatentexte werden beim Abgleich hunderttausendfach aufbereitet; zwischengespeichert
# ist der Abgleich rund dreimal so schnell (gleiches Ergebnis).
_norm_merk = functools.lru_cache(maxsize=65536)(_norm_roh)
_flach_merk = functools.lru_cache(maxsize=65536)(
    lambda text: _NICHT_ALNUM.sub("", _norm_merk(text))
)


def norm(text: str | None) -> str:
    """Kleinschreibung, ß->ss, ä->ae …, Akzente weg."""
    try:
        return _norm_merk(text)
    except TypeError:  # nicht hashbar (kommt nicht vor, aber sicher ist sicher)
        return _norm_roh(text)


def flach(text: str | None) -> str:
    """Nur Buchstaben und Ziffern (für Wortgruppen und Ausschlussmuster mit Leerzeichen/Bindestrich)."""
    try:
        return _flach_merk(text)
    except TypeError:
        return _NICHT_ALNUM.sub("", _norm_roh(text))


_WORT = re.compile(r"[a-z0-9]+(?:[-&+][a-z0-9]+)*")
# „Wein-/Cocktailzubehör“, „Süßrahm- oder Sauerrahmbutter“: Das Wort vor dem hängenden Bindestrich ist nur ein
# Bestimmungswort
_WORT_HAENGEND = re.compile(
    r"([a-z0-9]+(?:[-&+][a-z0-9]+)*)(-(?=\s*(?:/|oder\b|und\b|bzw\b)))?"
)


def zerlegen(text: str | None) -> list[tuple[str, bool]]:
    """Text in (wort, kopffaehig) zerlegen.

    Bindestrich-Wörter zählen zusammengeschrieben und mit ihrem letzten Teil
    (Grundwort) als kopffähig, die vorderen Teile nur als Bestimmungswörter (Weizen-Toast ist kein Weizen).
    """
    out = []
    for w, haengend in _WORT_HAENGEND.findall(norm(text)):
        teile = [t for t in re.split(r"[-&+]", w) if t]
        if len(teile) > 1:
            out.append(("".join(teile), not haengend))
            out += [(t, False) for t in teile[:-1]]
            out.append((teile[-1], not haengend))
        else:
            out.append((w, not haengend))
    return out


def eintrag_woerter(text: str | None) -> list[str]:
    """Wörter eines Listeneintrags; Bindestrich-/&-Wörter zusammengezogen (WC-Papier -> wcpapier, M&M's -> mms)."""
    return [re.sub(r"[-&+]", "", w) for w in _WORT.findall(norm(text))]


def haendler_aus_eintrag(
    text: str | None, haendler_woerter: set[str]
) -> tuple[str, set[str]]:
    """'Handschuhe bei Aldi' -> ('Handschuhe bei', {'aldi'}): genannte Händler werden zum Filter.

    haendler_woerter: bekannte Händlerwörter (normalisiert).
    """
    gefunden = set()
    teile = []
    for roh in re.split(r"(\s+)", text or ""):
        w = flach(roh)
        if w and w in haendler_woerter:
            gefunden.add(w)
            continue
        teile.append(roh)
    rest = re.sub(r"\s+", " ", "".join(teile)).strip(" ,;:-/")
    return (rest or text or ""), gefunden


def haendler_woerter_von(
    haendler_roh: str, eigene: dict[str, str] | None = None
) -> set[str]:
    """Wörter, an denen ein Händler im Eintrag erkannt wird: 'ALDI_NORD' -> {'aldi', 'nord', 'aldinord'}."""
    name = haendler_name(haendler_roh, eigene)
    out = {flach(name), flach(haendler_roh)}
    for teil in re.split(r"[^A-Za-z0-9ÄÖÜäöüß]+", haendler_roh + " " + name):
        if len(teil) >= 3:
            out.add(flach(teil))
    return out - {"", "nord", "sued", "markt", "md"}


@functools.lru_cache(maxsize=200000)
def stamm(w: str) -> str:
    """Sehr leichte Plural-/Beugungsangleichung (Tomaten/Tomate, Zwiebeln/Zwiebel). Kein 'er' (Butter ≠ Butt)."""
    for s in ("en", "n", "e", "s"):
        if w.endswith(s) and len(w) - len(s) >= 4:
            return w[: -len(s)]
    return w


def wort_treffer(term: str, wort: str, kopf: bool = True, min_kopf: int = 4) -> int:
    """3 = gleich, 2 = Kompositum mit term als Grundwort / neutrale Endung, 0 = kein Treffer."""
    if wort == term:
        return 3
    st, sw = stamm(term), stamm(wort)
    if len(term) >= 4 and st == sw:
        return 3
    if kopf and len(term) >= min_kopf:
        if wort.endswith(term) and len(wort) - len(term) >= 3:
            return 2
        if (
            len(st) >= min_kopf
            and len(st) >= 3
            and sw.endswith(st)
            and len(sw) - len(st) >= 3
        ):
            return 2
    for basis in (term, st):
        if (
            len(basis) >= 4
            and wort.startswith(basis)
            and wort[len(basis) :] in NEUTRALE_KOEPFE
        ):
            return 2
    return 0


class Muster:
    """Ausschlussmuster: ein Wort (mit *) prüft einzelne Wörter, eine Wortgruppe prüft den flachen Text."""

    def __init__(self, roh: str) -> None:
        """Muster einmal übersetzen."""
        self.roh = roh
        n = norm(roh).strip()
        self.wort: str | None = None
        self.text: str | None = None
        if re.fullmatch(r"[a-z0-9*]+", n):
            self.wort = n
        else:
            core = re.sub(r"[^a-z0-9*]", "", n)
            self.text = "*" + core.strip("*") + "*"
        # einmal übersetzen statt bei jedem Wort neu (fnmatch ist sonst der größte Zeitfresser)
        self._re = re.compile(fnmatch.translate(self.wort or self.text or ""))

    def wort_passt(self, wort: str) -> bool:
        """Passt das Muster auf dieses einzelne Wort?"""
        return self.wort is not None and self._re.match(wort) is not None

    def text_passt(self, flacher_text: str) -> bool:
        """Passt die Wortgruppe irgendwo im flachen Text?"""
        return self.text is not None and self._re.match(flacher_text) is not None


@dataclass
class Begriff:
    """Ein Begriff des Wörterbuchs mit gleichbedeutenden Wörtern und Unterarten."""

    name: str
    woerter: list[str]
    unterarten: list[str]
    nicht: list[Muster]
    kopf: bool = True
    min_kopf: int = 4
    abteilung: str = ""  # Gang im Supermarkt (Sortierung der Einkaufsliste)
    # weitere Suchbegriffe vom Rig, die einen Treffer im Artikelnamen bestätigen („Raclette“ für Käse)
    bestaetigt: list[str] = field(default_factory=list)


def _terme(liste: Iterable[str]) -> list[str]:
    """Begriffe normalisieren: Wortgruppen mit Leerzeichen bleiben Gruppen, Bindestrich-Wörter werden zusammengezogen."""
    out = []
    for w in liste:
        n = norm(w).strip()
        if " " in n:
            out.append(" ".join(flach(x) for x in n.split()))
        else:
            out.append(flach(n))
    return [t for t in dict.fromkeys(out) if t]


class Woerterbuch:
    """Alle bekannten Begriffe, nach Wortstamm nachschlagbar."""

    def __init__(self, daten_liste: list[dict[str, Any]]) -> None:
        """Begriffe aus den geladenen Dateien aufnehmen."""
        self.begriffe: list[Begriff] = []
        self.ignorieren: list[Muster] = []
        # stamm(wort) -> (begriff, art, wort)
        self.index: dict[str, tuple[Begriff, str, str]] = {}
        # (wortgruppe, begriff, art)
        self.gruppen: list[tuple[str, Begriff, str]] = []
        for daten in daten_liste:
            self.ignorieren += [Muster(m) for m in daten.get("ignorieren", [])]
            for b in daten.get("begriffe", []):
                self.hinzufuegen(b)

    def hinzufuegen(self, b: dict[str, Any]) -> None:
        """Einen Begriff aufnehmen oder einen vorhandenen erweitern."""
        name = b["name"]
        vorhanden = next(
            (x for x in self.begriffe if x.name.casefold() == name.casefold()), None
        )
        if vorhanden:  # eigene Ergänzungen erweitern einen mitgelieferten Begriff
            vorhanden.woerter += [
                t for t in _terme(b.get("woerter", [])) if t not in vorhanden.woerter
            ]
            vorhanden.unterarten += [
                t
                for t in _terme(b.get("unterarten", []))
                if t not in vorhanden.unterarten
            ]
            vorhanden.nicht += [Muster(m) for m in b.get("nicht", [])]
            vorhanden.abteilung = b.get("abteilung") or vorhanden.abteilung
            vorhanden.bestaetigt += _terme(b.get("bestaetigt", []))
            begriff = vorhanden
        else:
            begriff = Begriff(
                name=name,
                woerter=_terme([name, *b.get("woerter", [])]),
                unterarten=_terme(b.get("unterarten", [])),
                nicht=[Muster(m) for m in b.get("nicht", [])],
                kopf=b.get("kopf", True),
                min_kopf=int(b.get("min_kopf", 4)),
                abteilung=b.get("abteilung", ""),
                bestaetigt=_terme(b.get("bestaetigt", [])),
            )
            self.begriffe.append(begriff)
        for art, liste in (("wort", begriff.woerter), ("unterart", begriff.unterarten)):
            for t in liste:
                if " " in t:
                    self.gruppen.append((t, begriff, art))
                    continue
                key = stamm(t)
                alt = self.index.get(key)
                if alt is None or (alt[1] == "unterart" and art == "wort"):
                    self.index[key] = (begriff, art, t)

    @classmethod
    def laden(cls, eigene: str | Path | None = None) -> Woerterbuch:
        """Mitgeliefertes Wörterbuch laden, auf Wunsch mit eigenen Ergänzungen."""
        daten = [json.loads((HIER / "begriffe.json").read_text(encoding="utf-8"))]
        if eigene and Path(eigene).is_file():
            daten.append(json.loads(Path(eigene).read_text(encoding="utf-8")))
        return cls(daten)

    def nachschlagen(self, wort: str) -> tuple[Begriff, str, str] | None:
        """(Begriff, Art, Wort) zu einem Wort oder None."""
        return self.index.get(stamm(wort))

    def berichtigt(self, wort: str) -> str:
        """Tippfehler in langen Wörtern: „backcammenbert“ -> „backcamembert“. Sonst das Wort selbst."""
        if len(wort) < 8 or self.nachschlagen(wort) or _kompositum_lookup(self, wort):
            return wort
        cache: dict[str, str] = self.__dict__.setdefault("_berichtigt", {})
        if wort not in cache:
            # höchstens ein Buchstabe anders und gleiches Ende: nicht „Crunchies“ -> Crunchips
            alle = [
                w
                for b in self.begriffe
                for w in (*b.woerter, *b.unterarten)
                if " " not in w
                and w[:2] == wort[:2]
                and w[-2:] == wort[-2:]
                and len(set(w) ^ set(wort)) <= 1
            ]
            cache[wort] = next(
                iter(difflib.get_close_matches(wort, alle, 1, 0.88)), wort
            )
        return cache[wort]

    def gruppe_im_text(
        self, text_flach_mit_leer: str
    ) -> tuple[str, Begriff, str] | None:
        """Längste bekannte Wortgruppe im Eintrag (z. B. 'passierte tomaten')."""
        best = None
        for gruppe, begriff, art in self.gruppen:
            if re.search(
                r"(?:^| )" + re.escape(gruppe) + r"(?: |$)", text_flach_mit_leer
            ):
                if best is None or len(gruppe) > len(best[0]):
                    best = (gruppe, begriff, art)
        return best

    def ignoriert(self, wort: str) -> bool:
        """Steht das Wort auf der Liste der Wörter, die nie zählen?"""
        cache: dict[str, bool] = self.__dict__.setdefault("_ignoriert", {})
        if wort not in cache:
            cache[wort] = any(m.wort_passt(wort) for m in self.ignorieren)
        return cache[wort]


@dataclass
class Suche:
    """Was zu einem Listeneintrag gesucht wird."""

    eintrag: str  # bereinigter Eintrag, z. B. 'Butter'
    schluessel: str  # normalisiert, für Zwischenspeicher/KI
    terme: list[str]  # gleichwertige Suchbegriffe (normalisiert)
    begriff: str | None = None
    art: str = "unbekannt"  # wort | unterart | kompositum | unbekannt
    kopf: bool = True
    min_kopf: int = 4
    # Bestimmungswort-Varianten (rinder, rind)
    modifikatoren: list[str] = field(default_factory=list)
    modifikator_terme: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)
    nicht: list[Muster] = field(default_factory=list)
    # Oberbegriffe für KI-Einordnung
    ki_begriffe: list[str] = field(default_factory=list)
    # gleichbedeutende Wörter (Treffer darauf = keine Sorte)
    basis: list[str] = field(default_factory=list)
    nutzer: list[str] = field(default_factory=list)  # Wörter des Eintrags

    @property
    def unbekannt(self) -> bool:
        """Kennt das Wörterbuch den Eintrag nicht?"""
        return self.art == "unbekannt"


def bereinigen(text: str | None) -> str:
    """'2x Butter (die gute)' -> 'Butter'; '500 g Hack' -> 'Hack'; 'Milch 3 Liter' -> 'Milch'."""
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    einheit = MENGEN_EINHEITEN
    t = re.sub(
        rf"^\s*\d+(?:[.,]\d+)?\s*(?:{einheit})?\.?\s*(?:x|×)?\s+",
        "",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"^\s*\d+\s*(?:x|×)\s*", "", t, flags=re.IGNORECASE)
    t = re.sub(
        rf"\s+\d+(?:[.,]\d+)?\s*(?:{einheit})\.?\s*$", "", t, flags=re.IGNORECASE
    )
    t = re.sub(r"\s+(?:x|×)?\s*\d+\s*(?:x|×)?\s*$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^(?:x|×)\s*", "", t)
    return t.strip(" ,;:-") or (text or "").strip()


def _modifikator_varianten(m: str) -> list[str]:
    """Bestimmungswort mit und ohne Fugenlaut (rinder, rind)."""
    out = [m]
    if m.endswith("er") and len(m) - 2 >= 3:
        out.append(m[:-2])
    if m.endswith("en") and len(m) - 2 >= 3:
        out.append(m[:-2])
    if m[-1:] in ("e", "s", "n") and len(m) - 1 >= 3:
        out.append(m[:-1])
    return list(dict.fromkeys(out))


def _kompositum_lookup(
    wb: Woerterbuch, wort: str
) -> tuple[str, Begriff, str, str] | None:
    """Längstes bekanntes Grundwort am Wortende: 'rinderhack' -> ('rinder', Hackfleisch, 'wort', 'hack')."""
    best = None
    for i in range(3, len(wort) - 2):
        kopf = wort[i:]
        hit = wb.nachschlagen(kopf)
        if hit and len(kopf) >= 3 and (best is None or len(kopf) > len(best[3])):
            best = (wort[:i], hit[0], hit[1], hit[2])
    return best


def suche_bauen(
    eintrag: str, wb: Woerterbuch, ki_begriff: dict[str, Any] | None = None
) -> Suche:
    """Listeneintrag -> Suche. ki_begriff: gespeicherte Jetson-Antwort für unbekannte Begriffe."""
    s = _suche_bauen(eintrag, wb, ki_begriff)
    woerter = s.schluessel.split()
    s.nutzer = woerter + (["".join(woerter)] if len(woerter) > 1 else [])
    return s


def _suche_bauen(
    eintrag: str, wb: Woerterbuch, ki_begriff: dict[str, Any] | None = None
) -> Suche:
    """Kernbegriff und Zusatzwörter eines Eintrags bestimmen."""
    rein = bereinigen(eintrag)
    woerter = []
    ohne = False
    for w in eintrag_woerter(rein):
        if ohne:  # "ohne Zucker": beide Wörter sind keine Suchbedingung
            ohne = False
            continue
        if w == "ohne":
            ohne = True
            continue
        if w in FUELLWOERTER or w in BEHAELTER or re.fullmatch(r"\d+[a-z]{0,3}", w):
            continue
        woerter.append(wb.berichtigt(w))
    schluessel = " ".join(woerter) or flach(rein)
    nutzer = woerter + (["".join(woerter)] if len(woerter) > 1 else [])
    if not woerter:
        return Suche(eintrag=rein, schluessel=schluessel, terme=[])
    # 1. bekannte Wortgruppe ("passierte tomaten") hat Vorrang
    gruppe = wb.gruppe_im_text(" ".join(woerter))
    if gruppe:
        g, begriff, art = gruppe
        rest = [w for w in woerter if w not in g.split()]
        return _suche_aus_begriff(rein, schluessel, begriff, art, g, rest, nutzer)
    # 2. Einzelwörter: letztes bekanntes Wort ist der Kern (deutsch: "Kerrygold Butter", "passierte Tomaten")
    treffer = [(i, wb.nachschlagen(w)) for i, w in enumerate(woerter)]
    bekannt = [(i, h) for i, h in treffer if h]
    if bekannt:
        i, (begriff, art, term) = bekannt[-1]
        rest = woerter[:i] + woerter[i + 1 :]
        return _suche_aus_begriff(rein, schluessel, begriff, art, term, rest, nutzer)
    # 3. zusammengeschrieben ("Butter Kekse" -> butterkekse) oder Kompositum mit bekanntem Grundwort
    if len(woerter) > 1:
        zusammen = "".join(woerter)
        hit = wb.nachschlagen(zusammen)
        if hit:
            return _suche_aus_begriff(
                rein, schluessel, hit[0], hit[1], hit[2], [], nutzer
            )
    for i in range(len(woerter) - 1, -1, -1):
        komp = _kompositum_lookup(wb, woerter[i])
        if komp:
            modifikator, begriff, art, kopfwort = komp
            rest = woerter[:i] + woerter[i + 1 :]
            basis = begriff.woerter if art == "wort" else [kopfwort]
            varianten = _modifikator_varianten(modifikator)
            terme = list(
                dict.fromkeys(
                    [woerter[i]]
                    + [v + b for v in varianten for b in basis if " " not in b]
                )
            )
            nicht = [
                m
                for m in begriff.nicht
                if not m.wort_passt(woerter[i]) and not m.text_passt(woerter[i])
            ]
            return Suche(
                eintrag=rein,
                schluessel=schluessel,
                terme=terme,
                begriff=begriff.name,
                art="kompositum",
                kopf=True,
                min_kopf=4,
                modifikatoren=varianten,
                modifikator_terme=basis,
                extras=rest,
                nicht=nicht,
                ki_begriffe=[woerter[i]],
                basis=nutzer + terme,
            )
    # 4. unbekannt: das Wort selbst (längstes/letztes Wort als Kern), ggf. erweitert um die Jetson-Antwort
    kern = woerter[-1]
    rest = woerter[:-1]
    terme = [kern]
    nicht = []
    if ki_begriff:
        terme += [
            t for t in _terme(ki_begriff.get("suchwoerter", [])) if t and t not in terme
        ]
        nicht = [Muster(m) for m in ki_begriff.get("nicht", [])]
    return Suche(
        eintrag=rein,
        schluessel=schluessel,
        terme=terme,
        art="unbekannt",
        extras=rest,
        nicht=nicht,
        ki_begriffe=[kern]
        + (
            [norm(ki_begriff["oberbegriff"])]
            if ki_begriff and ki_begriff.get("oberbegriff")
            else []
        ),
        basis=nutzer + [t for t in terme if " " not in t],
    )


def _gewuenscht(m: Muster, rein: str) -> bool:
    """Ausschlussmuster, das der Eintrag selbst nennt („feuchtes Toilettenpapier“), gilt für ihn nicht."""
    return m.text_passt(flach(rein)) or any(
        m.wort_passt(flach(w)) for w in rein.split()
    )


def _suche_aus_begriff(
    rein: str,
    schluessel: str,
    begriff: Begriff,
    art: str,
    term: str,
    rest: list[str],
    nutzer: list[str],
) -> Suche:
    """Suche für einen Begriff des Wörterbuchs."""
    if art == "wort":
        terme = begriff.woerter + begriff.unterarten
    else:  # Unterart: nur diese (Spaghetti ≠ Penne)
        terme = [term]
    nicht = [
        m
        for m in begriff.nicht
        if not (
            m.wort_passt(term.replace(" ", "")) or m.text_passt(term.replace(" ", ""))
        )
        and not _gewuenscht(m, rein)
    ]
    return Suche(
        eintrag=rein,
        schluessel=schluessel,
        terme=terme,
        begriff=begriff.name,
        art=art,
        kopf=begriff.kopf,
        min_kopf=begriff.min_kopf,
        extras=rest,
        nicht=nicht,
        ki_begriffe=[norm(begriff.name)] + [w for w in begriff.woerter if " " not in w],
        basis=nutzer
        + [term.replace(" ", "")]
        + [w.replace(" ", "") for w in begriff.woerter],
    )


@dataclass
class Treffer:
    """Ein Angebot, das zu einer Suche passt."""

    angebot: Angebot
    staerke: int  # 2 = im Artikelnamen (oder Jetson), 1 = nur in der Beschreibung
    guete: int  # 3 = gleiches Wort, 2 = zusammengesetzt
    wort: str  # getroffenes Wort (normalisiert)
    quelle: str = "text"  # text | einordnung
    ki: bool | None = None
    ki_kurz: str | None = None


# Wörter nach diesen Präpositionen nennen eine Zutat oder Beigabe, nicht das Produkt: „Schnittkäse aus Heumilch“,
# „Weihnachtsmann mit Alpenmilch“, „Frischkäsezubereitung mit Rucola“, „Thunfisch in Öl“. Bis zum nächsten Komma,
# „oder“ bzw. „bzw.“ („Trollinger mit Lemberger, Rotwein“; „Kräutertopf, aus Deutschland, z. B. Basilikum“).
ZUTAT_PRAEPOSITIONEN = {"mit", "aus", "auf", "in", "im", "an", "nach"}
_ZUTAT_ENDE = {"oder", "bzw", ",", ";", "/"}
# „gefüllt mit Spinat, Hackfleisch oder Käse“: Nach diesen Wörtern gilt die ganze Aufzählung als Zutat, bis zum
# Semikolon oder zur Packungsangabe („je St.“, „500-g-Packung“)
ZUTAT_PARTIZIPIEN = {
    "gefuellt",
    "gefuellte",
    "gefuellter",
    "gefuelltes",
    "gefuellten",
    "fuellung",
    "belegt",
    "belegte",
    "belegter",
    "belegtes",
    "ueberbacken",
    "verfeinert",
    "garniert",
    "ummantelt",
    "umwickelt",
}
_FUELLUNG_ENDE = {";", "je", "ca", "versch"}
_TOKEN = re.compile(r"[a-z0-9]+(?:[-&+][a-z0-9]+)*|[,;/]")


def _inhaltswort(w: str) -> bool:
    """Wort, das ein Produkt nennen kann (keine Menge, kein Behälter, kein Füllwort).

    „Schale mit Erdbeeren“ bleibt ganz Produkt, weil vor „mit“ nur der Behälter steht.
    """
    return (
        len(re.sub(r"[^a-z]", "", w)) >= 3
        and w not in BEHAELTER
        and w not in FUELLWOERTER
    )


def _ohne_zutaten(
    text: str | None, praepositionen: Iterable[str] = ZUTAT_PRAEPOSITIONEN
) -> str:
    """Text ohne die Wörter nach „mit/aus/in …“.

    Nur wenn davor schon ein Produktwort steht („3 in 1 Duschgel“ und „Schale mit Erdbeeren“ bleiben ganz).
    """
    woerter, zutat, inhalt, vorher = [], False, False, ""
    fuellung = False
    for w in _TOKEN.findall(norm(text)):
        if fuellung and w not in _FUELLUNG_ENDE and not w[0].isdigit():
            continue
        fuellung = False
        if w in ZUTAT_PARTIZIPIEN and inhalt:
            fuellung = True
        elif w in _ZUTAT_ENDE:
            zutat = False
        elif w in praepositionen and inhalt and not vorher.isdigit():
            zutat = True
        elif not zutat:
            woerter.append(w)
            inhalt = inhalt or _inhaltswort(w)
        vorher = w
    return " ".join(woerter)


_SORTEN = re.compile(r"\b(?:versch(?:iedene|\.)?\s*sorten|z\.?\s*b\.)", re.IGNORECASE)


def _ohne_geschmack(beschreibung: str | None) -> str:
    """Beschreibung ohne aufgezählte Sorten, wenn davor schon das Produkt steht.

    „Feinkostsauce Versch. Sorten, z. B. Curry-Mango oder Knoblauch; 220 ml“ -> „Feinkostsauce ; 220 ml“. Beginnt sie
    gleich mit den Sorten („Versch. Sorten, z. B. Milchreis oder Grießbrei“), sind sie das Produkt und bleiben.
    """
    text = beschreibung or ""
    m = _SORTEN.search(text)
    if not m or not any(
        _inhaltswort(w) for w in _WORT.findall(norm(text[: m.start()]))
    ):
        return text
    _, semikolon, danach = text[m.start() :].partition(";")
    return text[: m.start()] + semikolon + danach


def _marke_vorn(artikel: str | None) -> tuple[set[str], list[str]]:
    """(Markenwörter, Hauptwörter dahinter) eines Artikelnamens.

    Marke: führende Wörter in Großbuchstaben („HEMME MILCH Fruchtjoghurt“,
    „SALZBURGMILCH Österr. Hartkäse“), wenn bis zum ersten „oder“ noch groß geschriebene Hauptwörter folgen; sonst
    (set(), []). Klein geschriebene Wörter („flüssig“) zählen nicht.
    """
    teile = (artikel or "").split()
    i = 0
    while i < len(teile):
        buchstaben = re.sub(r"[^A-Za-zÄÖÜäöüß]", "", teile[i])
        if len(buchstaben) < 2 or buchstaben != buchstaben.upper():
            break
        i += 1
    if not i:
        return set(), []
    hauptwoerter = []
    for teil in teile[i:]:
        if norm(teil).strip(".,;") in ("oder", "bzw") or "/" in teil:
            break
        buchstaben = re.sub(r"[^A-Za-zÄÖÜäöüß]", "", teil)
        if (
            len(buchstaben) >= 3
            and buchstaben[0].isupper()
            and buchstaben != buchstaben.upper()
        ):
            hauptwoerter.append(teil)
    if not hauptwoerter:
        return set(), []
    nomen = [w for w, k in zerlegen(_ohne_zutaten(" ".join(hauptwoerter))) if k]
    return {w for w, _ in zerlegen(" ".join(teile[:i]))}, nomen


class _Text:
    """Vorbereiteter Angebotstext (je Angebot einmal)."""

    __slots__ = (
        "alle_flach",
        "alle_woerter",
        "bindestrich",
        "kern_woerter",
        "marke",
        "nach_marke",
        "name_alle",
        "name_flach",
        "name_woerter",
        "produkt_flach",
        "produkt_woerter",
    )

    def __init__(self, a: Angebot) -> None:
        """Artikelname und Beschreibung einmal zerlegen."""
        name = a.artikel + " " + (a.variante or "")
        z = zerlegen(name)
        self.name_woerter = [w for w, k in z if k]
        self.name_alle = [w for w, _ in z]
        self.name_flach = flach(name)
        zb = zerlegen(a.beschreibung or "")
        self.alle_woerter = self.name_alle + [w for w, _ in zb]
        self.alle_flach = self.name_flach + " " + flach(a.beschreibung or "")
        produkt = _ohne_zutaten(name)
        self.produkt_woerter = [w for w, k in zerlegen(produkt) if k]
        self.produkt_flach = flach(produkt)
        # Name und Beschreibung ohne Zutaten, Füllungen und Geschmacksrichtungen. „aus“ bleibt: „Hähnchen-Raclette,
        # aus dem Hähnchenbrustfilet“ nennt das Fleisch selbst
        kern = _ohne_zutaten(
            name + " , " + _ohne_geschmack(a.beschreibung),
            ZUTAT_PRAEPOSITIONEN - {"aus"},
        )
        self.kern_woerter = [w for w, _ in zerlegen(kern)]
        self.marke, self.nach_marke = _marke_vorn(a.artikel)
        # Grundwort -> ganze Bindestrich-Wörter („milch“ -> [„muellermilch“] bei „Müller-milch“)
        self.bindestrich: dict[str, list[str]] = {}
        for w in _WORT.findall(norm(name)):
            teile = [x for x in re.split(r"[-&+]", w) if x]
            if len(teile) > 1:
                self.bindestrich.setdefault(teile[-1], []).append("".join(teile))


def _text(a: Angebot, cache: dict[int, _Text]) -> _Text:
    """Vorbereiteter Text eines Angebots aus dem Zwischenspeicher."""
    t = cache.get(id(a))
    if t is None:
        t = cache[id(a)] = _Text(a)
    return t


def _gesperrt(suche: Suche, wb: Woerterbuch, w: str) -> bool:
    """Darf dieses Wort für diese Suche nicht zählen?"""
    cache: dict[str, bool] = suche.__dict__.setdefault("_gesperrt", {})
    if w not in cache:
        cache[w] = wb.ignoriert(w) or any(m.wort_passt(w) for m in suche.nicht)
    return cache[w]


def _bester_treffer(
    terme: list[str], woerter: list[str], flach_text: str, suche: Suche, wb: Woerterbuch
) -> tuple[int, str | None]:
    """(Güte, getroffenes Wort) des besten Suchbegriffs."""
    best: tuple[int, str | None] = (0, None)
    erlaubt = None
    # zwei Wörter hintereinander: „kinder Schokolade“ für „Kinderschokolade“
    paare = None
    for term in terme:
        if " " in term:
            if term.replace(" ", "") in flach_text:
                best = max(best, (3, term.replace(" ", "")), key=lambda x: x[0])
            continue
        # Vorfilter: jeder Treffer (gleich, Plural, Kompositum, neutrale Endung) enthält den Wortstamm
        if stamm(term) not in flach_text:
            continue
        if paare is None:
            # ohne strict und itertools.pairwise: beides gibt es erst ab Python 3.10
            paare = {a + b for a, b in zip(woerter, woerter[1:])}  # noqa: B905, RUF007
        if term in paare:
            return (3, term)
        if erlaubt is None:
            erlaubt = [w for w in woerter if not _gesperrt(suche, wb, w)]
        for w in erlaubt:
            g = wort_treffer(term, w, suche.kopf, suche.min_kopf)
            if g > best[0]:
                best = (g, w)
                if g == 3:
                    return best
    return best


ENDUNGEN = ("e", "n", "s", "en", "er", "es", "em")


def _extra_passt(extra: str, woerter: Iterable[str]) -> bool:
    """Steht das Zusatzwort des Eintrags (Marke, Eigenschaft) im Angebotstext?

    Gleich, gebeugt (fettarm/fettarme), als Wortanfang (butter -> Butterkekse) oder Wortende (rind -> Jungrind). 'fettarm' passt nicht auf 'Fett'.
    """
    for w in woerter:
        if w == extra or (len(extra) >= 4 and stamm(w) == stamm(extra)):
            return True
        if w.startswith(extra) and (w[len(extra) :] in ENDUNGEN or len(extra) >= 5):
            return True
        if len(extra) >= 4 and w.endswith(extra):
            return True
        if len(w) >= 4 and extra.startswith(w) and extra[len(w) :] in ENDUNGEN:
            return True
        if (
            len(extra) >= 5
            and len(w) >= 5
            and w[:3] == extra[:3]
            and difflib.SequenceMatcher(None, w, extra).ratio() >= 0.83
        ):
            return True  # „Ferro“ für Ferrero, „Copenrath“ für Coppenrath
    return False


# Produktwelten: Ein Angebot aus einer dieser Welten passt nur, wenn die Suche selbst dazugehört - im eigenen Text
# („Schokoeier“) oder über ihren Begriff (Kekse kennt „Schokokekse“, Eis „Schokoladeneis“, Hundefutter „Hunde…“).
# Sonst findet „Eier“ Schoko-Eier, „Lachs“ Katzenfutter mit Lachs, „Milch“ Kakaomilch, „Nüsse“ Schoko-Nüsse.
WELTEN = {
    "Süßwaren": (
        "schoko",
        "nougat",
        "marzipan",
        "praline",
        "fruchtgummi",
        "gummibaer",
        "weingummi",
        "lakritz",
        "bonbon",
        "karamell",
        "krokant",
        "kakao",
        "dragee",
        "konfekt",
        "ueberraschung",
        "zuckerguss",
        "smarties",
        # „Milch“ fand Weihnachtsmänner, Dominosteine „Vollmilch oder Zartbitter“, Lidl FAVORINA, MISTER CHOC
        "favorina",
        "=choc",
        "zartbitter",
        "lebkuchen",
        "dominostein",
        "baumkuchen",
        "spekulatius",
        "=weihnachtsmann",
        "=weihnachtsmaenner",
        "osterhase",
        "adventskalender",
    ),
    "Tierfutter": (
        "hunde",
        "katzen",
        "tierfutter",
        "vogelfutter",
        "nagerfutter",
        "leckerli",
    ),
    "Spirituosen": ("likoer", "schnaps", "wodka", "whisky", "weinbrand", "korn"),
    "Feuerwerk": (
        "feuerwerk",
        "effektbatterie",
        "wunderkerze",
        "knall",
        "boeller",
        "rakete",
    ),
    "Blumen": ("=stiele", "blumenstrauss", "schnittblumen", "=topfpflanze"),
    "Körperpflege": (
        "duschgel",
        "shampoo",
        "bodylotion",
        "badezusatz",
        "handseife",
        "deo",
        "haarspuelung",
        "=spuelung",
        "conditioner",
    ),
}
# „Trüffel“ fehlt absichtlich (Trüffel-Chips sind keine Süßwaren); „=“: nur das ganze Wort („Spülung“, nicht
# „Klarspülung“ für die Spülmaschine)


def welten(woerter: Iterable[str]) -> set[str]:
    """Produktwelten (siehe WELTEN), die diese Wörter nennen."""
    out = set()
    for w in woerter:
        for welt, marker in WELTEN.items():
            if any(
                (w == m[1:]) if m.startswith("=") else (m in w) for m in marker
            ) and not (welt == "Spirituosen" and w.startswith("korn") and w != "korn"):
                out.add(welt)  # „Kornspitz“, „Körner“ sind kein Schnaps
    return out


def _erlaubte_welten(suche: Suche, wb: Woerterbuch) -> set[str]:
    """Produktwelten, zu denen die Suche selbst gehört."""
    erlaubt = suche.__dict__.get("_welten")
    if erlaubt is None:
        woerter = [
            flach(w) for w in re.findall(r"[\wÄÖÜäöüß]+", suche.eintrag or "")
        ] + [flach(t) for t in suche.terme]
        b = (
            next((x for x in wb.begriffe if x.name == suche.begriff), None)
            if suche.begriff
            else None
        )
        if b is not None:
            woerter += [flach(x) for x in (b.name, *b.woerter, *b.unterarten)]
        erlaubt = suche.__dict__["_welten"] = welten(woerter)
    return erlaubt


def fremde_welt(
    suche: Suche,
    t: _Text,
    wort: str | None,
    quelle: str,
    wb: Woerterbuch,
    angebot: Angebot | None = None,
) -> bool:
    """Gehört das Angebot zu einer Produktwelt, die die Suche nicht nennt?

    Bei bekannten Begriffen (Eier, Milch,
    Lachs) und Treffern über Suchbegriffe zählen Artikelname, Beschreibung und Suchbegriffe des Angebots
    („Ostereier aus Vollmilchschokolade“, „Milka Feine Eier“ mit Suchbegriff Schokolade); bei unbekannten Wünschen
    und Marken nur das getroffene Wort samt Bindestrich-Teilen („Schoko-Ostereier“), damit „Milka“ weiter
    „Milka Schokolade“ findet.
    """
    erlaubt = _erlaubte_welten(suche, wb)
    if suche.begriff or quelle == "einordnung":
        woerter = list(t.alle_woerter) + [
            flach(b) for b in (getattr(angebot, "suchbegriffe", None) or [])
        ]
        return bool(welten(woerter) - erlaubt)
    if not wort:
        return False
    return any(wort in w and welten([w]) - erlaubt for w in t.name_alle)


def _begriff_von(text: str, wb: Woerterbuch) -> str | None:
    """Bekannter Begriff (nur direkt im Wörterbuch, keine Wortzusammensetzung) oder None."""
    gruppe = wb.gruppe_im_text(" ".join(flach(w) for w in text.split()))
    if gruppe:
        return gruppe[1].name
    hit = wb.nachschlagen(flach(text))
    return hit[0].name if hit else None


def _nur_zutat(suche: Suche, t: _Text) -> bool:
    """Steht das Gesuchte im Angebot, aber nur als Zutat, Füllung oder Geschmacksrichtung?

    Kommt es gar nicht vor („Kerrygold Original“ für Butter), ist das kein Gegenbeweis: False.
    """

    def getroffen(woerter: Iterable[str]) -> bool:
        return any(
            wort_treffer(term, w, suche.kopf, suche.min_kopf)
            for term in [*suche.terme, *suche.modifikator_terme]
            if " " not in term
            for w in woerter
        )

    return getroffen(t.alle_woerter) and not getroffen(t.kern_woerter)


def _tag_wort(tag: str) -> str:
    """Grundwort eines Suchbegriffs: „Geriebener Käse“ -> kaese, „Hackfleisch Light“ -> hackfleisch."""
    woerter = eintrag_woerter(tag)
    while len(woerter) > 1 and (
        woerter[-1] in UNTERSCHEIDER or woerter[-1] in KURZ_WEG
    ):
        woerter.pop()
    return woerter[-1] if woerter else ""


def _als_wortteil(t: _Text, wort: str, tags: list[str]) -> bool:
    """„Sahne Rolle“ mit Suchbegriff „Sahnerolle“: Das Wort gehört zu einem zusammengesetzten Produkt.

    Nicht bei „Thunfisch Filets“ (dasselbe Produkt) und nicht, wenn das Rig das Wort mehrfach nennt („4-Käse-Mix“ mit
    „Käse-Mix“, „Geriebener Käse“, „Käse“).
    """
    zusammen = {flach(s) for s in tags if " " not in s.strip()}
    if sum(stamm(_tag_wort(s)) == stamm(wort) for s in tags) >= 2:
        return False
    return any(
        w == wort and danach not in NEUTRALE_KOEPFE and w + danach in zusammen
        # ohne strict und itertools.pairwise: beides gibt es erst ab Python 3.10
        for w, danach in zip(t.name_woerter, t.name_woerter[1:])  # noqa: B905, RUF007
    )


def _rig_widerspricht(
    suche: Suche, t: _Text, wort: str, tags: list[str], wb: Woerterbuch
) -> bool:
    """Sagt das Rig, dass der Treffer im Artikelnamen etwas anderes ist?

    Bei EDEKA, REWE und PENNY steht die ganze Beschreibung im Artikelnamen; ein Wort darin sagt wenig: „Chio Tortillas
    Paprika“ (Tortillas), „Petersilienwurzeln“ für Möhren (Pastinaken), „4 kleine Kuchen Zitrone“ (Kuchen), „KOKETT
    Servietten“ für Toilettenpapier. Bei bekannten Begriffen muss deshalb einer der Suchbegriffe vom Rig das Gesuchte
    nennen. Nicht für Marken und unbekannte Wünsche („Hanuta“: Das Rig nennt nur „Waffeln“) und nicht ohne Suchbegriffe.
    """
    if not tags or suche.begriff is None or _ist_marke(suche):
        return False
    if _als_wortteil(t, wort, tags):
        return True
    begriff = next((b for b in wb.begriffe if b.name == suche.begriff), None)
    terme = [
        x.replace(" ", "")
        for x in (
            *suche.terme,
            *suche.modifikator_terme,
            *suche.ki_begriffe,
            *(begriff.bestaetigt if begriff else ()),
        )
    ]
    genannt = False
    for tag in tags:
        if any(
            m.wort_passt(flach(tag)) or m.text_passt(flach(tag)) for m in suche.nicht
        ):
            continue
        grund = _tag_wort(tag)
        woerter = {flach(tag), grund}
        if "-" in tag:
            woerter |= {w for w, kopf in zerlegen(tag.split()[-1]) if kopf}
        if any(
            wort_treffer(term, w, suche.kopf, suche.min_kopf)
            for term in terme
            for w in woerter
        ):
            genannt = True
            break
    if not genannt:
        return True
    # „Perwoll Weichspüler“ mit Weichspüler vor Waschmittel: Die Gattung ist ein anderer Begriff, das getroffene Wort
    # (hier die Marke) nennt das Rig nicht
    gattung = _begriff_von(tags[0], wb)
    if not gattung or gattung == suche.begriff:
        return False
    if begriff and any(flach(s) in begriff.bestaetigt for s in tags):
        return False
    return not any(
        wort_treffer(wort, flach(s)) or wort_treffer(_tag_wort(s), wort)
        for s in tags
        if s
    )


# „Hackfleisch gemischt, vom Schwein und Rind“ ist kein Rinderhack
TIERE = {
    "rind": ("rind",),
    "schwein": ("schwein",),
    "gefluegel": ("gefluegel", "haehnchen", "huhn", "huehner", "pute", "truthahn"),
    "lamm": ("lamm",),
}


def _andere_tierart(suche: Suche, angebot: Angebot) -> bool:
    """Sucht der Eintrag Fleisch einer Tierart, und das Angebot ist gemischt?"""

    def arten(text: str) -> set[str]:
        return {k for k, ws in TIERE.items() if any(w in text for w in ws)}

    gesucht = arten(flach(suche.schluessel))
    if suche.art != "kompositum" or not gesucht:
        return False
    text = flach(angebot.artikel + " " + (angebot.beschreibung or ""))
    return "gemischt" in text or bool(arten(text) - gesucht)


# Zubereitete Gerichte: Wer eine Zutat sucht (Hackfleisch, Käse, Tomaten), meint sie nicht, auch wenn das Rig die
# Zutat als Suchbegriff vergeben hat. Am Wortende („Gulaschsuppe“, nicht „Suppenfleisch“), „*“ auch mitten im Wort.
GERICHTE = (
    "*boerek",
    "*doener",
    "*cordonbleu",
    "*fruehlingsrolle",
    "*teigtasche",
    "*maultasche",
    "*quiche",
    "*calzone",
    "*gyoza",
    "*burrito",
    "*enchilada",
    "*cannelloni",
    "*moussaka",
    "lasagne",
    "pizza",
    "pizzen",
    "suppe",
    "suppen",
    "eintopf",
    "auflauf",
    "gratin",
    "frikadelle",
    "frikadellen",
    "bulette",
    "buletten",
    "nuggets",
    "flammkuchen",
    "strudel",
    "ravioli",
    "tortellini",
    "tortelloni",
    "hamburger",
    "cheeseburger",
    "hotdog",
    "gericht",
)


def gerichte(woerter: Iterable[str]) -> set[str]:
    """Zubereitete Gerichte (siehe GERICHTE), die diese Wörter nennen."""
    return {
        g
        for w in woerter
        for g in GERICHTE
        if (g[1:] in w if g[0] == "*" else w.endswith(g))
    }


def fremdes_gericht(suche: Suche, t: _Text, wb: Woerterbuch, angebot: Angebot) -> bool:
    """Ist das Angebot ein zubereitetes Gericht, der Eintrag aber nicht?

    Geprüft werden die Grundwörter im Artikelnamen („Pizza Salami“ ist keine Salami, „Pizza-Mozzarella“ bleibt Käse;
    nach „für“ steht nur der Zweck: „Nudeln für Suppen“) und der erste Suchbegriff (die Gattung).
    """
    woerter = [flach(w) for w in (suche.schluessel or "").split()]
    b = next((x for x in wb.begriffe if x.name == suche.begriff), None)
    if b is not None:
        woerter += [flach(x) for x in (b.name, *b.woerter, *b.unterarten)]
    if gerichte([*woerter, *(flach(x) for x in suche.terme)]):
        return False
    gattung = [flach(s) for s in (getattr(angebot, "suchbegriffe", None) or [])[:1]]
    namen = t.produkt_woerter
    if "fuer" in namen:
        namen = namen[: namen.index("fuer")]
    return bool(gerichte([*namen, *gattung]))


def _einordnung_glaubhaft(
    suche: Suche, t: _Text, einordnung: list[str], passend: str, wb: Woerterbuch
) -> bool:
    """Ist ein Treffer glaubhaft, der nur über die Suchbegriffe vom Rig zustande kam?

    Nein, wenn das Angebot erkennbar etwas anderes ist (gemeldet: „Regina Küchentücher“ mit Suchbegriff „Toilettenpapier“):
      * Name oder Beschreibung enthält ein Wort, das der Begriff ausschließt (Toilettenpapier: *küchentücher),
      * der Artikelname enthält ein Wort eines anderen bekannten Begriffs (Küchentücher -> Küchenrolle),
      * der erste Suchbegriff (die Gattung) ist ein anderer bekannter Begriff und der passende steht nur dahinter,
      * das Gesuchte kommt im Angebot nur als Zutat oder Füllung vor (gemeldet: „Börekstangen, gefüllt mit
        Rinderhackfleisch“ mit Suchbegriff „Rinderhackfleisch“).
    """
    if _nur_zutat(suche, t):
        return False
    gattung_wort = flach(einordnung[0])
    if any(
        m.wort_passt(gattung_wort) or m.text_passt(gattung_wort) for m in suche.nicht
    ):
        return False  # „MEGGLE Kräuter-Tube“: Kräuterbutter, dann Butter
    if _als_wortteil(t, flach(passend), einordnung):
        return False
    if any(
        m.wort_passt(w) for m in suche.nicht if m.wort for w in t.alle_woerter
    ) or any(m.text_passt(t.alle_flach) for m in suche.nicht if m.text):
        return False
    if suche.begriff:
        for w in t.name_woerter:
            hit = wb.nachschlagen(w)
            if (
                hit
                and hit[0].name != suche.begriff
                and not wb.ignoriert(w)
                # „JACOBS Ganze Bohnen“ sind keine Bohnen, also kein Einwand gegen Kaffee
                and not any(m.text_passt(t.name_flach) for m in hit[0].nicht)
            ):
                return False
        gattung = _begriff_von(einordnung[0], wb)
        if (
            flach(einordnung[0]) != flach(passend)
            and gattung
            and gattung != suche.begriff
        ):
            return False
    return True


def _produktarten(
    woerter: Iterable[str], wb: Woerterbuch, eigene: Iterable[str] = ()
) -> set[str]:
    """Bekannte Produktarten (Begriffe des Wörterbuchs), die diese Wörter nennen.

    Marken des Wunsches selbst
    (Unterarten wie „Kerrygold“, „Milka“) zählen nicht als eigene Art des Angebots.
    """
    arten, vorher = set(), ""
    for w in woerter:
        hit = wb.nachschlagen(w)
        # „Schoko Eier“, „Marzipan Kartoffeln“: das Wort nach einem Süßwaren-/Weltwort beschreibt nur die Form
        if hit and not (hit[1] == "unterart" and w in eigene) and not welten([vorher]):
            arten.add(hit[0].name)
        vorher = w
    return arten


def _ist_marke(suche: Suche) -> bool:
    """Ist der Wunsch eine Marke bzw. ein Markenprodukt?"""
    return flach(suche.schluessel) in MARKEN or any(
        flach(w) in MARKEN for w in (suche.schluessel or "").split()
    )


def andere_produktart(suche: Suche, t: _Text, wb: Woerterbuch) -> bool:
    """Nennt der Artikelname eine andere Produktart als der Wunsch?

    „Kinder Bueno“ meint den Riegel, nicht „Kinder
    Bueno Eis“; „Kerrygold“ die Butter, nicht „Kerrygold Cheddar“; „Milka“ Schokolade, nicht „Milka Eis“. Allgemein:
    Steht im Namen ein Wort einer bekannten Produktart (Eis, Käse, Saft …) und keine davon ist die des Wunsches
    (sein Begriff oder eine Art, die der Wunsch selbst nennt), passt das Angebot nicht. „Oder“-Angebote mit der
    eigenen Art („Kerrygold Butter oder Streichfett“) passen weiter. Gezählt werden nur Grundwörter (bei
    „Milch-Haselnuss-Schnitte“ nur „Schnitte“).
    """
    if suche.art not in ("unbekannt", "unterart") and not _ist_marke(suche):
        return False  # allgemeine Begriffe („Saft“, „Käse“) umfassen ihre Arten (Apfelsaft, Schafskäse)
    eigene = suche.__dict__.get("_eigene_arten")
    if eigene is None:
        woerter = [flach(w) for w in (suche.schluessel or "").split()]
        eigene = suche.__dict__["_eigene_arten"] = (
            {suche.begriff} if suche.begriff else set()
        ) | _produktarten(woerter, wb)
        suche.__dict__["_wunsch_woerter"] = set(woerter)
    arten = _produktarten(t.name_woerter, wb, suche.__dict__["_wunsch_woerter"])
    return bool(arten) and not (arten & eigene)


def _begriff_im_wort(wb: Woerterbuch, w: str) -> str | None:
    """Bekannter Begriff eines Worts, auch als Grundwort („Fruchtjoghurt“ -> Joghurt, „Hartkäse“ -> Käse)."""
    if wb.ignoriert(w):
        return None
    hit = wb.nachschlagen(w)
    if hit:
        return hit[0].name
    komp = _kompositum_lookup(wb, w)
    return komp[1].name if komp else None


def _marke_oder_unterart(wort: str, wb: Woerterbuch) -> bool:
    """Ist das Wort eine Marke oder eine Unterart?"""
    hit = wb.nachschlagen(wort)
    return wort in MARKEN or bool(hit and hit[1] == "unterart")


def _nennt_produkt(suche: Suche, t: _Text, wort: str, wb: Woerterbuch) -> bool:
    """Steht der Treffer dort im Namen, wo das Produkt steht?

    Nicht, wenn er nur in einer Zutat steht („Schnittkäse aus
    Heumilch“, „Frischkäsezubereitung mit Rucola“) oder - bei allgemeinen Begriffen wie Milch - nur in der Marke vorn,
    hinter der ein anderes Produkt folgt („HEMME MILCH Fruchtjoghurt“, „SALZBURGMILCH Österr. Hartkäse“). Gesuchte
    Marken („Milka“) passen weiter überall.
    """
    if _ist_marke(suche):
        return True
    if wort in t.name_woerter:
        if wort not in t.produkt_woerter:
            return False
    elif wort not in t.produkt_flach:
        # Wortgruppe oder zwei Wörter („kinder Schokolade“)
        return False
    if (
        suche.art in ("wort", "kompositum")
        and wort in t.marke
        and wort not in t.nach_marke
        and not _marke_oder_unterart(wort, wb)
    ):
        # „MILKA Erdbeer“ bleibt Schokolade
        andere = {_begriff_im_wort(wb, w) for w in t.nach_marke} - {None, suche.begriff}
        if andere:
            return False
    ganze = t.bindestrich.get(wort)
    if (
        ganze
        and t.name_woerter.count(wort) <= len(ganze)
        and all(_gesperrt(suche, wb, g) for g in ganze)
    ):
        return False  # „Müller-milch“: das ganze Wort ist ausgeschlossen (*müllermilch), dann auch sein Grundwort
    if suche.begriff and _fremde_marke_davor(suche, t, wort, wb):
        return False
    return True


def _fremde_marke_davor(suche: Suche, t: _Text, wort: str, wb: Woerterbuch) -> bool:
    """Steht vor dem Treffer die Marke aus einer Produktwelt, die die Suche nicht kennt?

    „Lindt Lindor
    Milch“, „Ritter Sport Alpenmilch“, „Milka Tender Milch“ sind Süßwaren, keine Milch. „Kerrygold Cheddar“ (Marke
    von Butter) bleibt Käse, „Milka Kekse“ bleiben Kekse.
    """
    woerter = t.produkt_woerter
    if wort not in woerter:
        return False
    davor = woerter[: woerter.index(wort)]
    for i, w in enumerate(davor):
        if w not in MARKEN and (i + 1 >= len(davor) or w + davor[i + 1] not in MARKEN):
            continue
        hit = wb.nachschlagen(w)  # (Begriff, Art, Wort)
        begriff = hit[0] if hit else None
        if begriff is None:
            # Marke aus zwei Wörtern („Ritter Sport“): (Wortgruppe, Begriff, Art)
            gruppe = wb.gruppe_im_text(" ".join(davor[i : i + 2]))
            begriff = gruppe[1] if gruppe else None
        if begriff is None or begriff.name == suche.begriff:
            continue
        if _begriff_welten(begriff) - _erlaubte_welten(suche, wb):
            return True
    return False


@functools.cache
def _welten_von(name: str, woerter: tuple[str, ...]) -> frozenset[str]:
    """Produktwelten eines Begriffs (zwischengespeichert)."""
    return frozenset(welten(woerter))


def _begriff_welten(b: Begriff) -> frozenset[str]:
    """Produktwelten eines Begriffs samt seiner Wörter und Unterarten."""
    return _welten_von(
        b.name, tuple(flach(x) for x in (b.name, *b.woerter, *b.unterarten))
    )


def angebot_pruefen(
    suche: Suche,
    angebot: Angebot,
    wb: Woerterbuch,
    cache: dict[int, _Text],
    einordnung: list[str] | None = None,
) -> Treffer | None:
    """Treffer oder None. einordnung: Jetson-Oberbegriffe dieses Angebots (Liste) oder None."""
    if not suche.terme:
        return None
    t = _text(angebot, cache)
    if any(m.text_passt(t.name_flach) for m in suche.nicht):
        return None
    g, wort = _bester_treffer(suche.terme, t.name_woerter, t.name_flach, suche, wb)
    if wort and not _nennt_produkt(suche, t, wort, wb):
        g, wort = 0, None  # zählt höchstens wie ein Treffer in der Beschreibung
    staerke, quelle = (2, "text") if g else (0, "text")
    if not g and suche.modifikatoren:
        # "Hackfleisch vom Rind" für "Rinderhack": Grundbegriff + Bestimmungswort im Namen
        g2, w2 = _bester_treffer(
            suche.modifikator_terme, t.name_woerter, t.name_flach, suche, wb
        )
        if g2 and w2 and not _nennt_produkt(suche, t, w2, wb):
            g2 = 0  # „Börekstangen …, gefüllt mit Rinderhackfleisch“
        if g2 and any(
            w.startswith(v)
            for v in suche.modifikatoren
            for w in t.name_alle
            if len(v) >= 3
        ):
            g, wort, staerke = g2, w2, 2
    if not g:
        g, wort = _bester_treffer(suche.terme, t.alle_woerter, t.alle_flach, suche, wb)
        if g:
            staerke = 1
            if any(m.text_passt(t.alle_flach) for m in suche.nicht if m.text):
                return None
    if staerke < 2 and einordnung:
        # Oberbegriffe des Angebots (Jetson oder Suchbegriffe vom Rig): „Kerrygold Original“ -> Butter. Zählen wie ein
        # Treffer im Artikelnamen, auch wenn das Wort sonst nur in der Beschreibung steht.
        # Unterarten nur über sich selbst: „Rucola“ ist nicht jeder Salat (Popp Feinkostsalat mit Suchbegriff Salat),
        # „Spaghetti“ nicht jede Nudel
        quellen = (
            suche.terme if suche.art == "unterart" else suche.ki_begriffe + suche.terme
        )
        ziel = {stamm(flach(x)) for x in quellen if x and " " not in x}
        # Unterarten (Fleischwurst für Aufschnitt) nur, wenn das Rig sie als Gattung nennt, nicht weiter hinten
        haupt = (
            {stamm(flach(x)) for x in suche.ki_begriffe if x and " " not in x}
            if suche.art == "wort"
            else ziel  # „Spaghetti“ ist nicht jede Nudel
        )
        passend = [
            e
            for i, e in enumerate(einordnung)
            if stamm(flach(e)) in (ziel if i == 0 else haupt)
        ]
        if passend and _einordnung_glaubhaft(suche, t, einordnung, passend[0], wb):
            g, wort, staerke, quelle = 2, flach(passend[0]), 2, "einordnung"
    if not g:
        return None
    if (
        suche.art == "kompositum"
        and staerke == 2
        and quelle == "text"
        # „Rin der-Hackfleisch“ (Zeilenumbruch im PDF): Das ganze Wort ist gefunden, nur steht es zerrissen da
        and wort not in suche.terme
    ):
        # Bestimmungswort muss im Namen stehen (Schweinehack ist kein Rinderhack)
        if not any(
            w.startswith(v)
            for v in suche.modifikatoren
            for w in t.name_alle
            if len(v) >= 3
        ):
            return None
    for extra in suche.extras:
        if not _extra_passt(extra, t.alle_woerter):
            return None
    if (
        fremde_welt(suche, t, wort, quelle, wb, angebot)
        or andere_produktart(suche, t, wb)
        or fremdes_gericht(suche, t, wb, angebot)
        or (staerke == 1 and _nur_zutat(suche, t))
        or _andere_tierart(suche, angebot)
        or (
            quelle == "text"
            and staerke == 2
            and _rig_widerspricht(
                suche, t, wort or "", getattr(angebot, "suchbegriffe", None) or [], wb
            )
        )
    ):
        return None
    return Treffer(
        angebot=angebot, staerke=staerke, guete=g, wort=wort or "", quelle=quelle
    )


def treffer_finden(
    suche: Suche,
    angebote: Iterable[Angebot],
    wb: Woerterbuch,
    cache: dict[int, _Text] | None = None,
    wissen: Any = None,
) -> list[Treffer]:
    """Alle Treffer zu einer Suche; Urteile des Jetson (wissen) werden eingerechnet."""
    cache = {} if cache is None else cache
    marke = _ist_marke(suche)
    out = []
    for a in angebote:
        # Oberbegriffe dieses Angebots: vom Jetson (wissen) oder aus der Spalte „Suchbegriffe“ der Angebotstabelle
        # (Angebotsfinder ab 0.9.13: einmal je Woche vom Rig vergeben, z. B. Kerrygold Original -> Butter)
        einordnung = (
            wissen.einordnung(a)
            if wissen
            else (list(getattr(a, "suchbegriffe", None) or []) or None)
        )
        if marke:
            einordnung = None
        tr = angebot_pruefen(suche, a, wb, cache, einordnung)
        if tr is None:
            continue
        if wissen:
            urteil = wissen.urteil(suche, a)
            if urteil is not None:
                tr.ki, tr.ki_kurz = urteil.get("passt"), urteil.get("kurz")
                if tr.ki is False:
                    continue
                if tr.ki is True:
                    tr.staerke = 2
        out.append(tr)
    return out


# ---------------------------------------------------------------- Auswahl und Anzeige

HAENDLER_NAMEN = {
    "PENNY": "Penny",
    "ALDI_NORD": "Aldi",
    "ALDI_SUED": "Aldi Süd",
    "ALDI": "Aldi",
    "REWE": "Rewe",
    "EDEKA": "Edeka",
    "NETTO": "Netto",
    "NETTO_MD": "Netto",
    "LIDL": "Lidl",
    "KAUFLAND": "Kaufland",
    "NORMA": "Norma",
    "MARKTKAUF": "Marktkauf",
    "FAMILA": "famila",
    "ROSSMANN": "Rossmann",
    "DM": "dm",
    "GLOBUS": "Globus",
    "REAL": "real",
    "COMBI": "combi",
    "JAWOLL": "Jawoll",
    "ACTION": "Action",
}
WOCHENTAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def haendler_name(roh: str, eigene: dict[str, str] | None = None) -> str:
    """Anzeigename eines Händlers („ALDI_NORD“ -> „Aldi“)."""
    eigene = eigene or {}
    if roh in eigene:
        return eigene[roh]
    key = re.sub(r"[^A-Z0-9]+", "_", roh.upper()).strip("_")
    if key in eigene:
        return eigene[key]
    return HAENDLER_NAMEN.get(key) or (
        roh if not roh.isupper() else roh.replace("_", " ").title()
    )


def euro(cents: int) -> str:
    """Cent als Text mit Komma (199 -> „1,99“)."""
    return f"{cents / 100:.2f}".replace(".", ",")


def _wort_original(artikel: str, wort_norm: str) -> str | None:
    """Schreibweise des getroffenen Worts im Artikelnamen."""
    woerter: list[str] = re.findall(r"[\wÄÖÜäöüß]+(?:[-&][\wÄÖÜäöüß]+)*", artikel)
    return next((ow for ow in woerter if flach(ow) == wort_norm), None)


def _schoen(w: str) -> str:
    """Wort in Großbuchstaben normal schreiben."""
    if len(w) >= 3 and w.isupper() and not re.search(r"[\d&]", w):
        # „M&M“ bleibt (nicht „M&m“)
        return w.capitalize()
    return w


def kurzname(treffer: Treffer, suche: Suche) -> str:
    """Kurzer Name für die Liste.

    * Sorte, wenn das getroffene Wort spezieller ist als der Eintrag: 'Rinderhackfleisch', 'Weidemilch', 'Penne'
      (mit Marke davor, wenn der Artikelname mit ihr beginnt: 'Barilla Spaghetti', 'Krombacher Pils')
    * sonst die Marke: 'Kerrygold', 'Hakle', 'Pril'
    * Unterscheider wie 'gemischt', 'Bio', 'fettarm' werden angehängt: 'Hackfleisch gemischt'
    """
    if treffer.ki_kurz:
        return treffer.ki_kurz.strip()[:28]
    a = treffer.angebot
    artikel = (
        re.split(r"\s+[–—]\s+", a.artikel)[-1]
        if (" – " in a.artikel or " — " in a.artikel)
        else a.artikel
    )
    worte = re.findall(r"[\wÄÖÜäöüß]+(?:[-&'][\wÄÖÜäöüß]+)*", artikel)
    generisch = {
        stamm(t) for t in suche.basis + suche.nutzer if t and t not in suche.extras
    }
    marke_weg = {stamm(w) for w in suche.nutzer if w not in suche.extras} | {
        stamm(flach(suche.begriff or ""))
    }
    getroffen = _wort_original(artikel, treffer.wort) if treffer.wort else None
    wunsch = {stamm(flach(w)) for w in suche.nutzer + suche.extras if flach(w)}
    if (
        suche.art == "unbekannt"
        and getroffen
        and treffer.quelle == "text"
        and getroffen in worte
    ):
        # Spezieller Wunsch (Duplo, M&M's, Ferrero Rocher): der Wunsch steht schon vorn auf der Liste. Ein Hersteller
        # davor führt in die Irre („Ferrero Duplo oder Kinder Riegel“ ergab „Ferrero“ bzw. „Kinder“); nur eine Sorte
        # direkt dahinter sagt etwas („M&M'S Peanut“ -> „Peanut“). Sonst kein Kurzname: „Duplo / Penny 1,99“.
        i = worte.index(getroffen)
        nach = worte[i + 1] if i + 1 < len(worte) else ""
        f = flach(nach)
        if (
            len(f) >= 3
            and nach[:1].isupper()
            and not re.search(r"\d", nach)
            and f not in KURZ_WEG
            and f not in UNTERSCHEIDER
            and stamm(f) not in wunsch
        ):
            return _schoen(nach)[:28]
        return ""
    ist_sorte = bool(getroffen) and stamm(treffer.wort) not in generisch
    erste = next((w for w in worte if flach(w)), "")
    m = re.match(r"\s*([\wÄÖÜäöüß]+\s*&\s*[\wÄÖÜäöüß]+)", artikel)
    marke = None
    for i, w in enumerate(worte[:2]):  # Marken stehen vorn im Artikelnamen
        f = flach(w)
        teile = [flach(t) for t in re.split(r"[-&']", w) if flach(t)]
        if (
            not f
            or re.search(r"\d", w)
            or f in KURZ_WEG
            or f in UNTERSCHEIDER
            or len(f) < 2
            or stamm(f) in marke_weg
            or f == treffer.wort
            or (getroffen and f == flach(getroffen))
            or any(t in KURZ_WEG for t in teile)
        ):
            # „Grill-oder“ (aus „Grill- oder Ofenkäse“) ist keine Marke
            continue
        marke = m.group(1) if (m and i == 0) else w
        break
    zusatz = next(
        (
            w
            for w in worte
            if flach(w) in UNTERSCHEIDER and flach(w) not in suche.extras
        ),
        None,
    )
    if ist_sorte and getroffen:
        name = _schoen(getroffen)
        if (
            marke
            and erste
            and flach(marke).startswith(flach(erste))
            and len(marke) + len(name) < 24
        ):
            name = _schoen(marke) + " " + name
    elif marke:
        name = _schoen(marke)
    else:
        name = _schoen(getroffen or suche.eintrag)
    if zusatz and flach(zusatz) not in flach(name) and len(name) + len(zusatz) < 28:
        name += " " + (zusatz.lower() if not zusatz.isupper() else zusatz)
    teile = [stamm(flach(w)) for w in name.split() if flach(w)]
    if teile and all(t in wunsch for t in teile):
        return ""  # nur Wörter, die schon im Wunsch stehen („Pfanner Eistee / Pfanner Lidl“) -> „Pfanner Eistee / Lidl“
    return name[:28]


@dataclass
class Vorschlag:
    """Ein Angebot, wie es auf der Liste steht."""

    kurz: str
    haendler: str
    preis_cent: int
    app_preis_cent: int | None
    grundpreis: str | None
    artikel: str
    gueltig_von: dt.date | None
    gueltig_bis: dt.date | None
    status: str
    ki: bool | None
    angebot_schluessel: str
    bestpreis: bool = False  # günstigster Grundpreis seit Wochen (Preisliste des Angebotsfinders): „*“ davor

    def text(self, heute: dt.date, app_preis: bool = True) -> str:
        """Kurzer Text für den Listeneintrag."""
        s = (
            "*" if self.bestpreis else ""
        ) + f"{self.kurz} {self.haendler} {euro(self.preis_cent)}".lstrip()
        if app_preis and self.app_preis_cent and self.app_preis_cent < self.preis_cent:
            s += f" (App {euro(self.app_preis_cent)})"
        if self.gueltig_von and self.gueltig_von > heute:
            tage = (self.gueltig_von - heute).days
            s += (
                f" ab {WOCHENTAGE[self.gueltig_von.weekday()]}"
                if tage < 7
                else f" ab {self.gueltig_von:%d.%m.}"
            )
        if self.status == "unsicher":
            s += " (unsicher)"  # Angebotsfinder: „bitte prüfen“ - nicht bestätigt, nach Messung meist richtig
        return s

    def zeile(self, heute: dt.date) -> str:
        """Ausführliche Zeile mit Grundpreis und Zeitraum."""
        teile = [f"{self.artikel} – {self.haendler} {euro(self.preis_cent)} €"]
        if self.app_preis_cent and self.app_preis_cent < self.preis_cent:
            teile.append(f"mit App {euro(self.app_preis_cent)} €")
        if self.grundpreis:
            teile.append(self.grundpreis)
        if self.gueltig_von and self.gueltig_von > heute:
            teile.append(
                f"ab {WOCHENTAGE[self.gueltig_von.weekday()]} {self.gueltig_von:%d.%m.}"
            )
        if self.gueltig_bis:
            teile.append(
                f"bis {WOCHENTAGE[self.gueltig_bis.weekday()]} {self.gueltig_bis:%d.%m.}"
            )
        return ", ".join(teile)

    def als_dict(self, heute: dt.date) -> dict[str, Any]:
        """Alle Angaben für Sensor und Übersicht."""
        return {
            "kurz": self.kurz,
            "haendler": self.haendler,
            "preis": euro(self.preis_cent),
            "app_preis": euro(self.app_preis_cent) if self.app_preis_cent else None,
            "grundpreis": self.grundpreis,
            "artikel": self.artikel,
            "gueltig_von": self.gueltig_von.isoformat() if self.gueltig_von else None,
            "gueltig_bis": self.gueltig_bis.isoformat() if self.gueltig_bis else None,
            "status": self.status,
            "jetson": self.ki,
            "bestpreis": self.bestpreis,
            "text": self.text(heute),
        }


STATUS_RANG = {"bestaetigt": 3, "wahrscheinlich": 2, "offen": 1, "unsicher": 0}


def auswaehlen(
    suche: Suche,
    treffer: list[Treffer],
    haendler_namen: dict[str, str] | None = None,
    max_anzahl: int = 3,
    heute: dt.date | None = None,
) -> list[Vorschlag]:
    """Beste Vorschläge zu einer Suche.

    Starke Treffer vor schwachen, heute gültige vor kommenden, günstigster Grundpreis zuerst,
    je Kurzname das günstigste. Ein kommendes Angebot erscheint zusätzlich, wenn es günstiger ist als das heutige.
    """
    if not treffer:
        return []
    stark = [t for t in treffer if t.staerke >= 2]
    kandidaten = stark or [t for t in treffer if t.staerke == 1][:2]
    # Grundpreise sind nur innerhalb derselben Einheit vergleichbar; die häufigste Einheit zählt.
    einheiten = [
        t.angebot.grundpreis_einheit for t in kandidaten if t.angebot.grundpreis_cent
    ]
    haupt = max(set(einheiten), key=einheiten.count) if len(einheiten) >= 2 else None

    def kommt_noch(a: Angebot) -> bool:
        return bool(heute and a.gueltig_von and a.gueltig_von > heute)

    def vergleich(a: Angebot) -> int | None:
        return (
            a.grundpreis_cent
            if haupt and a.grundpreis_einheit == haupt and a.grundpreis_cent
            else None
        )

    def rang(t: Treffer) -> tuple[int, ...]:
        a = t.angebot
        v = vergleich(a)
        return (
            0 if t.ki else 1,
            1 if kommt_noch(a) else 0,
            1 if a.status == "unsicher" else 0,
            0 if v is not None else 1,
            v or a.preis_cent,
            a.preis_cent,
            -STATUS_RANG.get(a.status, 0),
            -t.guete,
        )

    kandidaten.sort(key=rang)
    gewaehlt: list[Vorschlag] = []
    namen: dict[str, Angebot] = {}
    for t in kandidaten:
        k = kurzname(t, suche)
        # ohne Kurznamen: je Händler das günstigste
        key = flach(k) or "#" + t.angebot.haendler
        a = t.angebot
        if key in namen:
            frueher = namen[key]
            if not (
                kommt_noch(a)
                and not kommt_noch(frueher)
                and (vergleich(a) or a.preis_cent)
                < (vergleich(frueher) or frueher.preis_cent)
            ):
                continue
        namen.setdefault(key, a)
        gp = (
            f"{euro(a.grundpreis_cent)} €/{a.grundpreis_einheit}"
            if a.grundpreis_cent and a.grundpreis_einheit
            else None
        )
        gewaehlt.append(
            Vorschlag(
                kurz=k,
                haendler=haendler_name(a.haendler, haendler_namen),
                preis_cent=a.preis_cent,
                app_preis_cent=a.app_preis_cent,
                grundpreis=gp,
                artikel=a.artikel + (f" ({a.variante})" if a.variante else ""),
                gueltig_von=a.gueltig_von,
                gueltig_bis=a.gueltig_bis,
                status=a.status,
                ki=t.ki,
                angebot_schluessel=a.schluessel,
            )
        )
        if len(gewaehlt) >= max_anzahl:
            break
    return gewaehlt


def zusatztext(
    vorschlaege: Iterable[Vorschlag],
    heute: dt.date,
    zwischen: str = " · ",
    max_zeichen: int = 100,
    app_preis: bool = True,
) -> str:
    """'Kerrygold Penny 1,99 · Meggle Lidl 2,19' - so viele Vorschläge, wie in max_zeichen passen (mind. einer)."""
    teile: list[str] = []
    for v in vorschlaege:
        t = v.text(heute, app_preis)
        kandidat = zwischen.join([*teile, t])
        if teile and len(kandidat) > max_zeichen:
            break
        teile.append(t)
    return zwischen.join(teile)
