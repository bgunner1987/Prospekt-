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

import glob
import os
import pickle
import time

if __name__ == "__main__":
    # Aufruf: python3 -P -s rechenkern.py <paketname>, z. B. custom_components.angebote_wunschliste.
    # Das Paket wird ohne sein __init__.py (das Home Assistant braucht) angelegt, damit nur die reinen Rechenmodule
    # geladen werden und die Klassen im Pickle denselben Namen haben wie im Koordinator.
    import importlib
    import sys
    import types

    _hier = os.path.dirname(os.path.abspath(__file__))
    _paket = sys.argv[1] if len(sys.argv) > 1 else "angebote_wunschliste"
    _teile = _paket.split(".")
    for _i in range(1, len(_teile) + 1):
        _m = types.ModuleType(".".join(_teile[:_i]))
        _m.__path__ = [_hier if _i == len(_teile) else os.path.dirname(_hier)]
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

_WB = None


def woerterbuch():
    global _WB
    if _WB is None:
        _WB = abgleich.Woerterbuch.laden()
    return _WB


# ---------------------------------------------------------------- Angebotsdatenbank (Verlauf) mit Zwischenspeicher


def _verlauf_pickle(ordner, sha):
    return (
        os.path.join(ordner, f"verlauf_{sha[:20]}.pickle") if ordner and sha else None
    )


def verlauf_laden(info):
    """info: {'datei': Pfad zu angebote.csv, 'sha': Prüfsumme, 'ordner': Zwischenordner} oder None.
    Liefert (Verlauf oder None, Anzahl gespeicherter Suchergebnisse beim Laden).
    """
    if not info or not info.get("datei"):
        return None, 0
    p = _verlauf_pickle(info.get("ordner"), info.get("sha"))
    if p and os.path.exists(p):
        try:
            with open(p, "rb") as f:
                v = pickle.load(f)
            return v, len(getattr(v, "_suchen", {}))
        except Exception:  # noqa: BLE001 - kaputter Zwischenspeicher: neu aufbauen
            pass
    with open(info["datei"], "rb") as f:
        roh = f.read()
    return logik.Verlauf(angebotsdatei.aus_bytes(roh, "angebote.csv")), -1


def verlauf_sichern(v, info, n_vorher):
    """Verlauf samt neuen Suchergebnissen aufheben (nur wenn neue dazukamen); ältere Stände löschen."""
    p = _verlauf_pickle((info or {}).get("ordner"), (info or {}).get("sha"))
    if v is None or p is None or len(getattr(v, "_suchen", {})) == n_vorher:
        return
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f"{p}.{os.getpid()}.tmp"
        # Der Textzwischenspeicher ist nach id() der Angebote geordnet - die ändern sich beim Laden; also nicht mitsichern
        if hasattr(v, "_text"):
            v._text = {}
        with open(tmp, "wb") as f:
            pickle.dump(v, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, p)
        for alt in glob.glob(os.path.join(os.path.dirname(p), "verlauf_*.pickle")):
            if alt != p:
                os.remove(alt)
    except OSError:
        pass


# ---------------------------------------------------------------- die beiden Rechnungen


def rechnen(
    raw,
    wuensche,
    einkauf,
    gedaechtnis,
    gedaechtnis_einkauf,
    einst,
    heute,
    zutaten=None,
    einkauf_alle=None,
    gedaechtnis_zutaten=None,
    zuordnungen=None,
    maerkte_aus=None,
    woche_vorher=None,
    ersatz=None,
    verlauf=None,
    wb=None,
):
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
    z_aktionen, z_neu, z_uebersicht = [], dict(gedaechtnis_zutaten or {}), []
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


def rezepte_bewerten(liste, raw, heute, vorrat, preise, verlauf=None, wb=None):
    """Rezeptvorschläge: Rezepte der Cookidoo-Listen nach den aktuellen Angeboten bewerten."""
    wb = wb or woerterbuch()
    _alle, aktuell = logik.angebote_lesen(raw, heute)
    return rezepte.bewerten(
        liste, aktuell, heute, wb, vorrat=vorrat, preise=preise, verlauf=verlauf
    )


ARTEN = {"rechnen": rechnen, "rezepte": rezepte_bewerten}


def auftrag(job):
    """Einen Auftrag {'art', 'args', 'verlauf'} rechnen; der Verlauf wird geladen und danach aufgehoben.
    Liefert (Ergebnis, Dauer in Sekunden, Fehler beim Lesen der Angebotsdatenbank oder None).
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


def hauptprogramm(ein, aus):
    """Im eigenen Prozess: Auftrag von ein (Pickle) lesen, Antwort nach aus schreiben."""
    try:
        os.nice(10)  # Home Assistant hat Vorrang
    except OSError:
        pass
    try:
        job = pickle.load(ein)
        ergebnis, dauer, verlauf_fehler = auftrag(job)
        antwort = {
            "ok": True,
            "ergebnis": pickle.dumps(ergebnis, protocol=pickle.HIGHEST_PROTOCOL),
            "dauer": dauer,
            "verlauf_fehler": verlauf_fehler,
        }
    except Exception as exc:  # noqa: BLE001 - alles an den Koordinator melden
        import traceback

        antwort = {
            "ok": False,
            "art": type(exc).__name__,
            "wertfehler": isinstance(exc, ValueError),
            "fehler": str(exc)[:500],
            "spur": traceback.format_exc()[-2000:],
        }
    pickle.dump(antwort, aus, protocol=pickle.HIGHEST_PROTOCOL)
    aus.flush()
