"""Rezeptvorschläge: Rezepte aus Cookidoo-Listen nach den Angeboten der Woche bewerten (ohne Home Assistant testbar).

Je Rezept: welche Zutaten gerade im Angebot sind (gleiche Regeln wie Wunsch- und Einkaufsliste, auch die Suchbegriffe
vom Rig: „Butter“ findet Kerrygold), was diese Angebote an der Kasse kosten (ganze Packungen, App-Preis wenn günstiger)
und anteilig nur für die Rezeptmenge (über den Grundpreis),
wie viel man gegenüber dem Streichpreis spart und welche Zutaten nicht im Angebot sind.

Was ein Rezept insgesamt kostet, lässt sich nicht ehrlich ausrechnen: Die Tabelle kennt nur Angebotspreise, keine
Normalpreise der übrigen Zutaten. Deshalb steht dort „Zutaten im Angebot: 5 von 9, zusammen 9,40 €“ und die Liste der
Zutaten ohne Angebot. Was als Vorrat nicht mitzählt, steht in den Optionen (Standard: Wasser, Salz, Pfeffer, Eiswürfel).
"""

import csv
import datetime as dt
import io
import math
import re
from typing import Any

from . import abgleich, angebotsdatei, logik

VORRAT_STANDARD = "Wasser, Salz, Pfeffer, Eiswürfel"
ANZAHL = 10  # so viele Rezepte stehen im Sensor
BRUCH = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125}
EINHEIT = {
    "g": ("kg", 0.001),
    "gramm": ("kg", 0.001),
    "kg": ("kg", 1),
    "ml": ("l", 0.001),
    "cl": ("l", 0.01),
    "dl": ("l", 0.1),
    "l": ("l", 1),
    "liter": ("l", 1),
}


def _euro(cent: int | None) -> str | None:
    """Cent als Text, None bleibt None."""
    return abgleich.euro(cent) if cent is not None else None


def zutat_name(name: str | None) -> str:
    """„Butter, in Stücken“ -> „Butter“; „Parmesan, in Stücken (3 cm)“ -> „Parmesan“."""
    return re.sub(r"\s*\(.*?\)", "", re.split(r",(?!\d)", name or "")[0]).strip()


def vorrat_lesen(text: str | None) -> set[str]:
    """Freitext „Wasser, Salz, Pfeffer, Öl“ -> {'wasser', 'salz', 'pfeffer', 'oel'}."""
    return {
        abgleich.flach(t) for t in re.split(r"[,;\n]+", text or "") if abgleich.flach(t)
    }


def ist_vorrat(name: str | None, vorrat: set[str] | None = None) -> bool:
    """Zählt die Zutat als Vorrat?

    Gleiches Wort („Pfeffer, frisch gemahlen“), erstes Wort („Salz und Pfeffer“) oder als
    Grundwort ab drei Buchstaben („Olivenöl“ für „Öl“, „Meersalz“ für „Salz“; „Salzbrezeln“ nicht).
    """
    vorrat = vorrat_lesen(VORRAT_STANDARD) if vorrat is None else vorrat
    name = zutat_name(name)
    ganz, woerter = (
        abgleich.flach(name),
        [abgleich.flach(w) for w in name.split() if abgleich.flach(w)],
    )
    if not woerter:
        return False
    return (
        ganz in vorrat
        or woerter[0] in vorrat
        or any(len(v) >= 3 and woerter[-1].endswith(v) for v in vorrat)
    )


def menge_lesen(text: str | None) -> tuple[float, str] | None:
    """„600 g“ -> (0.6, 'kg'); „1 - 2 l“ -> (2, 'l'); „½ TL“, „2“, „1 Prise“ -> None (nicht in kg/l)."""
    t = (text or "").strip().lower()
    for zeichen, wert in BRUCH.items():

        def mit_ganzen(m: re.Match[str], bruch: float = wert) -> str:
            return str(int(m.group(1)) + bruch)  # „1½“ -> „1.5“

        t = re.sub(r"(\d)\s*" + zeichen, mit_ganzen, t).replace(zeichen, str(wert))
    zahlen = [float(z.replace(",", ".")) for z in re.findall(r"\d+(?:[.,]\d+)?", t)]
    einheit = re.findall(r"[a-zäöü]+", t)
    if not zahlen or not einheit or einheit[-1] not in EINHEIT:
        return None
    basis, faktor = EINHEIT[einheit[-1]]
    return max(zahlen) * faktor, basis


def kosten(
    menge: str | None, angebot: angebotsdatei.Angebot, preis: int
) -> tuple[int, int, int | None]:
    """(Packungen, an der Kasse in Cent, anteilig in Cent oder None).

    Anteilig über den Grundpreis, wenn die
    Rezeptmenge in g/kg/ml/l steht und das Angebot einen Grundpreis je kg oder l hat (g und ml gelten dabei gleich).
    """
    m = menge_lesen(menge)
    gp, einheit = (
        getattr(angebot, "grundpreis_cent", None),
        getattr(angebot, "grundpreis_einheit", None),
    )
    if not m or not gp or einheit not in ("kg", "l") or not angebot.preis_cent:
        return 1, preis, None
    bedarf = m[0]
    packung = angebot.preis_cent / gp
    packungen = max(1, math.ceil(bedarf / packung - 0.05)) if packung > 0 else 1
    # App-/Kartenpreis günstiger: der Grundpreis gilt anteilig zu diesem Preis
    return packungen, packungen * preis, round(gp * bedarf * preis / angebot.preis_cent)


def preisliste_lesen(raw: bytes | str) -> dict[str, dict[str, Any]]:
    """Richtpreise je Begriff aus preisliste.csv vom Angebotsfinder lesen.

    Sie stammen aus den Prospekten vergangener Wochen: {begriff: {'einheit': 'kg'|'l', 'normal': Cent|None, 'angebot': Cent|None}}.
    """
    text = (raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw).lstrip("\ufeff")

    def cent(zeile: dict[str, str], spalte: str) -> int | None:
        return angebotsdatei.euro_cent(zeile.get(spalte) or "")

    out = {}
    for z in csv.DictReader(io.StringIO(text), delimiter=";"):
        if z.get("Begriff") and z.get("Einheit") in ("kg", "l"):
            out[z["Begriff"]] = {
                "einheit": z["Einheit"],
                "normal": cent(z, "Normalpreis €/Einheit"),
                "angebot": cent(z, "Angebotspreis typisch €/Einheit"),
                "anzahl": int(z["Angebote"])
                if (z.get("Angebote") or "").isdigit()
                else None,
                "bestpreis_vorher": cent(z, "Bestpreis vorher €/Einheit"),
                "wochen_vorher": int(z["Wochen vorher"])
                if (z.get("Wochen vorher") or "").isdigit()
                else 0,
            }
    return out


def richtpreis(
    name: str,
    menge: str | None,
    preise: dict[str, dict[str, Any]] | None,
    wb: abgleich.Woerterbuch,
) -> tuple[int, str] | None:
    """(Cent, Quelle) für eine Zutat ohne Angebot aus der Preisliste oder None.

    None: Begriff unbekannt, keine Menge in g/kg/ml/l oder kein Preis.
    """
    if not preise:
        return None
    eintrag = preise.get(abgleich.suche_bauen(name, wb).begriff or "")
    m = menge_lesen(menge)
    if not eintrag or not m:
        return None
    # typischer Angebots-Grundpreis aus den Prospekten der letzten Wochen: so kauft ihr meist ein; die Normalpreise
    # in Prospekten sind oft Markenpreise und läge zu hoch
    cent = eintrag.get("angebot") or eintrag.get("normal")
    if not cent:
        return None
    return round(
        cent * m[0]
    ), f"Prospektpreis ({eintrag.get('anzahl') or '?'} Angebote)"


def bewerten(
    rezepte: list[dict[str, Any]],
    aktuell: list[angebotsdatei.Angebot],
    heute: dt.date,
    wb: abgleich.Woerterbuch | None = None,
    anzahl: int = ANZAHL,
    vorrat: set[str] | None = None,
    preise: dict[str, dict[str, Any]] | None = None,
    verlauf: logik.Verlauf | None = None,
) -> list[dict[str, Any]]:
    """Rezepte nach den aktuellen Angeboten bewerten, bestes zuerst.

    rezepte: [{'id', 'name', 'link', 'portionen', 'zeit', 'zutaten': [{'name', 'menge'}]}]
    Liefert die Rezepte mit Angebotszutaten: meiste Zutaten im Angebot, dann größter Anteil, dann
    größte Ersparnis. Je Rezept: 'summe' (an der Kasse: ganze Packungen) und 'anteilig' (nur die Rezeptmenge, über
    den Grundpreis; wo das nicht geht, zählt die Packung - dann 'anteilig_geschaetzt'). Mit preise (preisliste.csv):
    'gesamt' = anteilig + Richtpreise der Zutaten ohne Angebot, 'pro_portion', 'ohne_preis' (fehlt in der Rechnung).
    """
    wb = wb or abgleich.Woerterbuch.laden()
    vorrat = vorrat_lesen(VORRAT_STANDARD) if vorrat is None else vorrat
    index = logik.haendler_index(aktuell)
    je_schluessel = {a.schluessel: a for a in aktuell}
    cache: dict[int, Any] = {}
    ergebnis: list[dict[str, Any]] = []
    merk: dict[str, list[abgleich.Vorschlag]] = {}
    for r in rezepte:
        angebote, ohne, summe, anteilig, ersparnis, n, geschaetzt = (
            [],
            [],
            0,
            0,
            0,
            0,
            False,
        )
        richt, ohne_preis, rest = [], [], 0
        for z in r.get("zutaten", []):
            name = zutat_name(z.get("name"))
            if not name or ist_vorrat(name, vorrat):
                continue
            n += 1
            if name not in merk:
                merk[name] = logik.wunsch_treffer(
                    name, aktuell, wb, heute, cache, index, verlauf
                )[1]
            vorschlaege = merk[name]
            if not vorschlaege:
                ohne.append(name)
                r_preis = richtpreis(name, z.get("menge"), preise, wb)
                if r_preis:
                    rest += r_preis[0]
                    richt.append(
                        {
                            "zutat": name,
                            "menge": z.get("menge") or "",
                            "preis": _euro(r_preis[0]),
                            "quelle": r_preis[1],
                        }
                    )
                else:
                    ohne_preis.append(name)
                continue
            v = vorschlaege[0]
            a = je_schluessel.get(v.angebot_schluessel)
            preis = min(v.preis_cent, v.app_preis_cent or v.preis_cent)
            packungen, kasse, anteil = (
                kosten(z.get("menge"), a, preis) if a is not None else (1, preis, None)
            )
            summe += kasse
            anteilig += anteil if anteil is not None else kasse
            geschaetzt |= anteil is None
            if a is not None and a.streichpreis_cent and a.streichpreis_cent > preis:
                ersparnis += (a.streichpreis_cent - preis) * packungen
            angebote.append(
                {
                    "zutat": name,
                    "menge": z.get("menge") or "",
                    "text": (f"{packungen} × " if packungen > 1 else "")
                    + v.text(heute),
                    "artikel": v.artikel,
                    "anteilig": _euro(anteil),
                    "unsicher": v.status == "unsicher",
                }
            )
        if not angebote:
            continue
        ergebnis.append(
            {
                "id": r["id"],
                "name": r["name"],
                "link": r.get("link"),
                "zeit": r.get("zeit"),
                "portionen": r.get("portionen"),
                "zutaten": n,
                "im_angebot": len(angebote),
                "anteil": round(len(angebote) / n, 2) if n else 0,
                "summe": _euro(summe),
                "anteilig": _euro(anteilig),
                "anteilig_geschaetzt": geschaetzt,
                "ersparnis": _euro(ersparnis) if ersparnis else None,
                "angebote": angebote,
                "ohne_angebot": ohne,
                "gesamt": _euro(anteilig + rest),
                "gesamt_vollstaendig": not geschaetzt and not ohne_preis,
                "pro_portion": _euro(round((anteilig + rest) / r["portionen"]))
                if r.get("portionen")
                else None,
                "richtpreise": richt,
                "ohne_preis": ohne_preis,
                "_rang": (
                    -len(angebote),
                    -(len(angebote) / n if n else 0),
                    -ersparnis,
                    r["name"],
                ),
            }
        )
    ergebnis.sort(key=lambda x: x["_rang"])
    for x in ergebnis:
        del x["_rang"]
    return ergebnis[:anzahl] if anzahl else ergebnis
