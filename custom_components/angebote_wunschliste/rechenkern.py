"""Rechnen außerhalb von Home Assistant (0.13.2).

Der Abgleich (Wünsche und Einkaufsliste gegen die Angebote) und die Rezeptvorschläge rechnen auf dem Pi von Home
Assistant 30 bis 60 Sekunden am Stück. Liefen sie wie bisher im Prozess von Home Assistant, kam der in der Zeit kaum zum
Zug (Python lässt immer nur einen Teil eines Prozesses rechnen): Automationen, Oberfläche und Sensoren hingen.

Deshalb startet der Koordinator für jede Rechnung einen eigenen, kurzen Python-Prozess mit dieser Datei. Der rechnet
auf einem anderen Kern mit niedriger Priorität, Home Assistant läuft unbehelligt weiter. Ein- und Ausgabe gehen als
Pickle über stdin/stdout. Die Angebotsdatenbank des Pi (angebote.csv, für die Sterne bei Bestpreisen) liest der
Prozess aus einer Datei und hebt sie samt den Suchergebnissen als Pickle im Zwischenordner auf, damit nicht jeder
Lauf die ganze Datenbank neu durchsucht.

Die Funktionen rechnen() und rezepte_bewerten() sind dieselben, die der Koordinator notfalls (eigener Prozess nicht
möglich) im eigenen Prozess aufruft - das Ergebnis ist in beiden Fällen gleich.
"""

from collections.abc import Callable
import contextlib
import csv
import datetime as dt
import functools
import importlib
import os
from pathlib import Path
import pickle
import sys
import time
import traceback
import types
from typing import IO, Any

if __name__ == "__main__":
    # Aufruf: python3 -P -s rechenkern.py <paketname>, z. B. custom_components.angebote_wunschliste.
    # Das Paket wird ohne sein __init__.py (das Home Assistant braucht) angelegt, damit nur die reinen Rechenmodule
    # geladen werden und die Klassen im Pickle denselben Namen haben wie im Koordinator.
    _hier = Path(__file__).resolve().parent
    _paket = sys.argv[1] if len(sys.argv) > 1 else "angebote_wunschliste"
    _teile = _paket.split(".")
    for _i in range(1, len(_teile) + 1):
        _m = types.ModuleType(".".join(_teile[:_i]))
        _m.__path__ = [str(_hier if _i == len(_teile) else _hier.parent)]
        sys.modules[_m.__name__] = _m
    _aus = sys.stdout.buffer
    sys.stdout = sys.stderr  # nichts außer der Antwort auf stdout
    importlib.import_module(_paket + ".rechenkern").hauptprogramm(
        sys.stdin.buffer, _aus
    )
    raise SystemExit(0)

from . import abgleich, angebotsdatei, logik, rezepte
from .const import (
    CONF_ERGAENZEN,
    CONF_MAX,
    CONF_PREFIX,
    CONF_REIHENFOLGE,
    CONF_SORTIEREN,
    DEFAULT_ERGAENZEN,
    DEFAULT_MAX,
    DEFAULT_PREFIX,
    DEFAULT_SORTIEREN,
)
from .wunschliste import Aktion

type VerlaufInfo = dict[str, str]
type Ergebnis = tuple[Any, ...]


@functools.cache
def woerterbuch() -> abgleich.Woerterbuch:
    """Mitgeliefertes Wörterbuch, je Prozess einmal geladen."""
    return abgleich.Woerterbuch.laden()


# ---------------------------------------------------------------- Angebotsdatenbank (Verlauf) mit Zwischenspeicher


def _verlauf_pickle(info: VerlaufInfo | None) -> Path | None:
    """Datei im Zwischenordner, in der der eingelesene Verlauf liegt."""
    if not info or not info.get("ordner") or not info.get("sha"):
        return None
    return Path(info["ordner"]) / f"verlauf_{info['sha'][:20]}.pickle"


def verlauf_laden(info: VerlaufInfo | None) -> tuple[logik.Verlauf | None, int]:
    """Verlauf der Angebote laden, wenn möglich aus dem Zwischenspeicher.

    info: {'datei': Pfad zu angebote.csv, 'sha': Prüfsumme, 'ordner': Zwischenordner} oder None.
    Liefert (Verlauf oder None, Anzahl gespeicherter Suchergebnisse beim Laden).
    """
    if not info or not info.get("datei"):
        return None, 0
    p = _verlauf_pickle(info)
    if p and p.exists():
        try:
            # eigener Ordner (0700), geschrieben nur von verlauf_sichern()
            v = pickle.loads(p.read_bytes())  # noqa: S301
        except Exception:  # noqa: BLE001 - kaputter Zwischenspeicher: neu aufbauen
            v = None
        if isinstance(v, logik.Verlauf):
            return v, v.anzahl_suchen
    roh = Path(info["datei"]).read_bytes()
    return logik.Verlauf(angebotsdatei.aus_bytes(roh, "angebote.csv")), -1


def verlauf_sichern(
    v: logik.Verlauf | None, info: VerlaufInfo | None, n_vorher: int
) -> None:
    """Verlauf samt neuen Suchergebnissen aufheben (nur wenn neue dazukamen); ältere Stände löschen."""
    p = _verlauf_pickle(info)
    if v is None or p is None or v.anzahl_suchen == n_vorher:
        return
    with contextlib.suppress(OSError):
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
        v.texte_vergessen()
        tmp.write_bytes(pickle.dumps(v, protocol=pickle.HIGHEST_PROTOCOL))
        tmp.replace(p)
        for alt in p.parent.glob("verlauf_*.pickle"):
            if alt != p:
                alt.unlink()


# ---------------------------------------------------------------- die beiden Rechnungen


def rechnen(
    raw: bytes,
    wuensche: list[dict[str, Any]],
    einkauf: list[dict[str, Any]],
    gedaechtnis: dict[str, dict[str, Any]],
    gedaechtnis_einkauf: dict[str, dict[str, Any]],
    einst: dict[str, Any],
    heute: dt.date,
    zutaten: list[dict[str, Any]] | None = None,
    einkauf_alle: list[dict[str, Any]] | None = None,
    gedaechtnis_zutaten: dict[str, dict[str, Any]] | None = None,
    zuordnungen: dict[str, dict[str, str]] | None = None,
    maerkte_aus: list[str] | None = None,
    woche_vorher: list[int] | None = None,
    ersatz: dict[str, str] | None = None,
    verlauf: logik.Verlauf | None = None,
    wb: abgleich.Woerterbuch | None = None,
) -> Ergebnis:
    """Abgleich: Aktionen für die Listen und das neue Gedächtnis (bis 0.13.1 WunschKoordinator._rechnen)."""
    wb = wb or woerterbuch()
    alle, aktuell = logik.angebote_lesen(raw, heute)
    # Einkauf nach Märkten: neue Angebotswoche (sonntags die Prospekte ausgewertet) -> wieder alle Märkte
    woche = logik.angebotswoche(alle)
    neue_woche = bool(
        woche and woche_vorher and list(woche) > list(woche_vorher)
    )  # nur vorwärts (nicht bei Rückgriff auf eine alte Tabelle)
    maerkte = None
    if maerkte_aus is not None:
        maerkte = (
            logik.ALLE_MAERKTE if neue_woche else logik.ALLE_MAERKTE - set(maerkte_aus)
        )
    regeln = {
        "praefix": einst.get(CONF_PREFIX, DEFAULT_PREFIX),
        "max_vorschlaege": int(einst.get(CONF_MAX, DEFAULT_MAX)),
    }
    offen = {e["uid"]: e for e in einkauf}
    reihenfolge = (
        logik.Sortierung(
            logik.reihenfolge_lesen(
                einst.get(CONF_REIHENFOLGE) or logik.REIHENFOLGE_STANDARD
            ),
            zuordnungen,
        )
        if einst.get(CONF_SORTIEREN, DEFAULT_SORTIEREN)
        else None
    )
    e_aktionen, e_neu, e_uebersicht, originale = logik.einkauf_planen(
        offen,
        alle,
        aktuell,
        gedaechtnis_einkauf,
        gedaechtnis,
        regeln,
        heute,
        wb,
        verlauf,
        reihenfolge,
        maerkte,
    )
    if not einst.get(CONF_ERGAENZEN, DEFAULT_ERGAENZEN):
        # ausgeschaltet: nur eigene, unveränderte Ergänzungen zurücknehmen („Butter / Kerrygold …“ -> „Butter“)
        e_aktionen = [
            Aktion("ergaenzen", "", text=z["original"], alt=offen[u]["summary"], uid=u)
            for u, z in gedaechtnis_einkauf.items()
            if u in offen
            and offen[u]["summary"] == z.get("geschrieben")
            and z.get("original")
        ]
        e_neu, e_uebersicht = {}, []
    z_aktionen: list[Aktion] = []
    z_neu = dict(gedaechtnis_zutaten or {})
    z_uebersicht: list[dict[str, Any]] = []
    if zutaten is not None and einst.get(CONF_ERGAENZEN, DEFAULT_ERGAENZEN):
        z_aktionen, z_neu, z_uebersicht = logik.zutaten_planen(
            zutaten,
            {e["uid"]: e for e in einkauf_alle or einkauf},
            originale,
            gedaechtnis_zutaten or {},
            alle,
            aktuell,
            regeln,
            heute,
            wb,
            verlauf,
            reihenfolge,
            maerkte,
        )
    aktionen, neu, uebersicht = logik.planen(
        wuensche,
        offen,
        alle,
        aktuell,
        gedaechtnis,
        regeln,
        heute,
        wb,
        originale,
        verlauf,
        reihenfolge,
        maerkte,
    )
    alle_aktionen = aktionen + e_aktionen + z_aktionen
    # Überschriften je Markt („200 —— EDEKA ——“); ohne Markt-Modus werden vorhandene entfernt
    k_aktionen = logik.koepfe_planen(
        einkauf_alle or einkauf,
        logik.endtexte(offen, alle_aktionen),
        maerkte is not None,
        ersatz,
    )
    return (
        len(alle),
        len(aktuell),
        alle_aktionen + k_aktionen,
        neu,
        uebersicht,
        e_neu,
        e_uebersicht,
        z_neu,
        z_uebersicht,
        (woche, neue_woche),
        reihenfolge,
    )


def rezepte_bewerten(
    liste: list[dict[str, Any]],
    raw: bytes,
    heute: dt.date,
    vorrat: set[str] | None,
    preise: dict[str, dict[str, Any]] | None,
    verlauf: logik.Verlauf | None = None,
    wb: abgleich.Woerterbuch | None = None,
) -> list[dict[str, Any]]:
    """Rezeptvorschläge: Rezepte der Cookidoo-Listen nach den aktuellen Angeboten bewerten."""
    wb = wb or woerterbuch()
    _alle, aktuell = logik.angebote_lesen(raw, heute)
    return rezepte.bewerten(
        liste, aktuell, heute, wb, vorrat=vorrat, preise=preise, verlauf=verlauf
    )


ARTEN: dict[str, Callable[..., Any]] = {"rechnen": rechnen, "rezepte": rezepte_bewerten}


def auftrag(job: dict[str, Any]) -> tuple[Any, float, str | None]:
    """Einen Auftrag {'art', 'args', 'verlauf'} rechnen.

    Der Verlauf wird geladen und danach aufgehoben. Liefert (Ergebnis, Dauer in Sekunden, Fehler beim Lesen der Angebotsdatenbank oder None).
    """
    verlauf_fehler = None
    try:
        v, n = verlauf_laden(job.get("verlauf"))
    except Exception as exc:  # noqa: BLE001 - ohne Verlauf fehlen nur die Sterne bei Bestpreisen
        v, n, verlauf_fehler = None, 0, f"{type(exc).__name__}: {exc}"[:300]
    t = time.monotonic()
    ergebnis = ARTEN[job["art"]](**job["args"], verlauf=v)
    dauer = time.monotonic() - t
    verlauf_sichern(v, job.get("verlauf"), n)
    return ergebnis, dauer, verlauf_fehler


def hauptprogramm(ein: IO[bytes], aus: IO[bytes]) -> None:
    """Im eigenen Prozess: Auftrag von ein (Pickle) lesen, Antwort nach aus schreiben."""
    with contextlib.suppress(OSError):
        os.nice(10)  # Home Assistant hat Vorrang
    try:
        job = pickle.load(ein)  # noqa: S301 - kommt nur vom Koordinator
        ergebnis, dauer, verlauf_fehler = auftrag(job)
        antwort = {
            "ok": True,
            "ergebnis": pickle.dumps(ergebnis, protocol=pickle.HIGHEST_PROTOCOL),
            "dauer": dauer,
            "verlauf_fehler": verlauf_fehler,
        }
    except Exception as exc:  # noqa: BLE001 - alles an den Koordinator melden
        antwort = {
            "ok": False,
            "art": type(exc).__name__,
            "wertfehler": isinstance(exc, (ValueError, csv.Error)),
            "fehler": str(exc)[:500],
            "spur": traceback.format_exc()[-2000:],
        }
    pickle.dump(antwort, aus, protocol=pickle.HIGHEST_PROTOCOL)
    aus.flush()
