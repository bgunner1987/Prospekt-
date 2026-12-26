"""Listeneinträge lesen und schreiben, ohne fremden Text zu zerstören.

Der Zusatz wird an den Eintrag angehängt: "Butter" -> "Butter / Kerrygold Penny 1,99".
Bei jedem Lauf wird der ursprüngliche Eintrag zurückgewonnen und der Zusatz neu berechnet; gibt es kein
Angebot mehr, steht wieder nur "Butter" da.

Ursprung eines Eintrags (in dieser Reihenfolge):
  1. Gedächtnis: steht genau der zuletzt von uns geschriebene Text da, gilt der gemerkte Ursprung.
  2. Erkennungsmuster: endet der Text auf " / <Vorschlag mit Händler und Preis>", ist das unser Zusatz
     (z. B. nach einem Neustart ohne Gedächtnis oder wenn die Liste den Eintrag kopiert hat).
  3. Sonst hat jemand den Eintrag neu geschrieben oder geändert: der ganze Text ist der Ursprung.
"""

from collections.abc import Iterable, Sequence
from dataclasses import replace
import datetime as dt
import re
from typing import Any

from .abgleich import Vorschlag

PREIS = re.compile(r"\d+,\d{2}")


def ist_unser_zusatz(
    text: str | None, haendler_namen: Iterable[str], zwischen: str = " · "
) -> bool:
    """Besteht der Text genau aus Vorschlägen in unserem Format?

    Format: 'Kurzname Händler 1,99 (App 1,79) ab Mo', getrennt mit zwischen; der Kurzname fehlt bei speziellen
    Wünschen: 'Penny 1,99'. Freier Text des Benutzers ('bei Lidl 1,99 gesehen, lecker') zählt nicht.
    """
    if not text or not PREIS.search(text):
        return False
    namen = sorted({n for n in haendler_namen if n}, key=len, reverse=True)
    if not namen:
        return False
    vorschlag = re.compile(
        r"\*?(?:\S.{0,39}? )?(?:"
        + "|".join(re.escape(n) for n in namen)
        + r") \d+,\d{2}"
        r"(?: \(App \d+,\d{2}\))?(?: ab (?:Mo|Di|Mi|Do|Fr|Sa|So|\d{2}\.\d{2}\.))?(?: \(unsicher\))?",
        re.IGNORECASE,
    )
    return all(
        vorschlag.fullmatch(teil.strip())
        for teil in text.split(zwischen.strip())
        if teil.strip()
    ) and any(teil.strip() for teil in text.split(zwischen.strip()))


def ursprung(
    summary: str,
    uid: str | None,
    gedaechtnis: dict[str, dict[str, Any]],
    trenner: str,
    haendler_namen: Iterable[str],
    zwischen: str = " · ",
) -> str:
    """Ursprünglicher Eintrag ohne unseren Zusatz."""
    eintrag = gedaechtnis.get(uid) if uid else None
    if eintrag and summary == eintrag.get("geschrieben"):
        return str(eintrag.get("original", summary))
    # Von hinten abschneiden, solange der letzte Teil wie unser Zusatz aussieht - auch mehrfach, falls ein
    # ergänzter Eintrag kopiert und erneut ergänzt wurde: "Salz / Pfeffer / Bad Reichenhaller Rewe 0,79" -> "Salz / Pfeffer"
    text = summary
    while True:
        pos = text.rfind(trenner)
        if pos <= 0 or not ist_unser_zusatz(
            text[pos + len(trenner) :], haendler_namen, zwischen
        ):
            return text
        text = text[:pos].rstrip()


def neuer_text(
    original: str, zusatz: str | None, trenner: str, max_gesamt: int = 255
) -> str:
    """Eintrag mit Zusatz; zu lang: ohne."""
    if not zusatz:
        return original
    text = original + trenner + zusatz
    return text if len(text) <= max_gesamt else original


def text_mit_zusatz(
    kopf: str,
    vorschlaege: Sequence[Vorschlag],
    heute: dt.date,
    trenner: str = " / ",
    zwischen: str = " · ",
    max_gesamt: int = 100,
    app_preis: bool = True,
) -> str:
    """Kopf + trenner + so viele Vorschläge, wie in max_gesamt Zeichen passen.

    Ein Eintrag mit 102 Zeichen ließ sich bei Cookidoo nicht speichern. Passt keiner ganz, wird der erste gekürzt:
    erst ohne Kurzname (der Wunsch steht schon vorn), dann ohne App-Preis, dann ohne „(unsicher)“. Passt auch das nicht, steht nur der Kopf da.
    """
    if not vorschlaege:
        return kopf
    platz = max_gesamt - len(kopf) - len(trenner)
    teile: list[str] = []
    for v in vorschlaege:
        t = v.text(heute, app_preis)
        if len(zwischen.join([*teile, t])) > platz:
            break
        teile.append(t)
    if teile:
        return kopf + trenner + zwischen.join(teile)
    v = vorschlaege[0]
    for kuerzer in (
        replace(v, kurz=""),
        replace(v, kurz="", app_preis_cent=None),
        replace(v, kurz="", app_preis_cent=None, status=""),
    ):
        t = kuerzer.text(heute, app_preis)
        if len(t) <= platz:
            return kopf + trenner + t
    return kopf
