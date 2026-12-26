"""Rechnungen in einem eigenen, kurzen Python-Prozess ausführen (rechenkern.py), nicht im Prozess von Home Assistant.

Vorher hing Home Assistant bei jedem Abgleich bis zu einer Minute. Sind die Eingaben dieselben wie beim letzten Mal,
gilt das gespeicherte Ergebnis, ohne neu zu rechnen. Geht der eigene Prozess nicht, rechnet eine Stunde lang der
Notfallweg im Prozess von Home Assistant.
"""

import asyncio
import hashlib
import logging
import os
from pathlib import Path
import pickle
import sys
import tempfile
import time
from typing import Any

from homeassistant.core import HomeAssistant

from . import logik, rechenkern
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
RECHENKERN = Path(__file__).resolve().parent / "rechenkern.py"
# Sekunden; länger rechnet der eigene Prozess nie (sonst abbrechen und im Notfallweg rechnen)
RECHEN_ZEIT_MAX = 900
# nach einem Fehler des eigenen Prozesses so lange im Prozess von Home Assistant rechnen
NOTFALL_SEKUNDEN = 3600


def zwischenordner(entry_id: str) -> Path:
    """Ordner für die Angebotsdatenbank des Pi und ihre Suchergebnisse (wird bei Bedarf neu angelegt)."""
    return Path(tempfile.gettempdir()) / f"{DOMAIN}_{entry_id}"


def _einpacken(job: dict[str, Any]) -> tuple[bytes, str]:
    """Auftrag als Pickle und sein Fingerabdruck (gleiche Eingaben -> gleiches Ergebnis)."""
    blob = pickle.dumps(job, protocol=pickle.HIGHEST_PROTOCOL)
    return blob, hashlib.sha256(blob).hexdigest()


def _auspacken(blob: bytes) -> Any:
    """Ergebnis lesen; es stammt immer von dieser Integration selbst (Rechenprozess oder Notfallweg)."""
    return pickle.loads(blob)  # noqa: S301


class Rechner:
    """Rechnet Abgleich und Rezeptvorschläge für einen Konfigurationseintrag."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Noch nichts gerechnet, kein Verlauf vom Pi."""
        self.hass = hass
        self._ordner = zwischenordner(entry_id)
        # frühere Angebote (angebote.csv vom Pi) für „*“ vor Bestpreisen: liegt als Datei im Zwischenordner, der
        # Rechenprozess liest sie von dort; _verlauf_lokal nur für den Notfallweg
        self._verlauf_info: rechenkern.VerlaufInfo | None = None
        self._verlauf_lokal: logik.Verlauf | None = None
        self._verlauf_lokal_sha: str | None = None
        # Art der Rechnung -> (Fingerabdruck der Eingaben, Ergebnis als Pickle)
        self._merk: dict[str, tuple[str, bytes]] = {}
        # bis dahin im Prozess von Home Assistant rechnen (eigener Prozess ging nicht)
        self._notfall_bis = 0.0

    async def verlauf_setzen(self, roh: bytes) -> None:
        """Neue Angebotsdatenbank (angebote.csv) vom Pi übernehmen."""
        self._verlauf_info = await self.hass.async_add_executor_job(
            self._verlauf_ablegen, roh
        )

    def _verlauf_ablegen(self, roh: bytes) -> rechenkern.VerlaufInfo:
        """angebote.csv im Zwischenordner ablegen (läuft im Executor); ältere Stände löschen."""
        sha = hashlib.sha256(roh).hexdigest()
        self._ordner.mkdir(mode=0o700, parents=True, exist_ok=True)
        datei = self._ordner / f"angebote_{sha[:20]}.csv"
        if not datei.exists():
            tmp = datei.with_name(f"{datei.name}.tmp")
            tmp.write_bytes(roh)
            tmp.replace(datei)
        for alt in self._ordner.glob("angebote_*.csv"):
            if alt != datei:
                alt.unlink()
        return {"datei": str(datei), "sha": sha, "ordner": str(self._ordner)}

    async def rechnen(self, art: str, args: dict[str, Any]) -> Any:
        """Rechnung „rechnen“ (Abgleich) oder „rezepte“: im eigenen Prozess, bei gleichen Eingaben gar nicht.

        Wirft ValueError, wenn die Angebotstabelle unlesbar ist.
        """
        job = {"art": art, "args": args, "verlauf": self._verlauf_info}
        blob, fingerabdruck = await self.hass.async_add_executor_job(_einpacken, job)
        merk = self._merk.get(art)
        if merk is None or merk[0] != fingerabdruck:
            ergebnis = None
            if time.time() >= self._notfall_bis:
                ergebnis = await self._im_eigenen_prozess(art, blob)
            if ergebnis is None:
                ergebnis = await self.hass.async_add_executor_job(
                    self._lokal_rechnen, art, args
                )
            merk = self._merk[art] = (fingerabdruck, ergebnis)
        # jedes Mal frisch ausgepackt: der Abgleich ändert das Ergebnis beim Ausführen
        return await self.hass.async_add_executor_job(_auspacken, merk[1])

    async def _im_eigenen_prozess(self, art: str, blob: bytes) -> bytes | None:
        """Ergebnis (Pickle) aus dem Rechenprozess oder None, wenn der Notfallweg rechnen soll."""
        try:
            antwort: dict[str, Any] = await self.hass.async_add_executor_job(
                _auspacken, await self._prozess(blob)
            )
        except Exception as exc:  # noqa: BLE001 - Prozess ging nicht: eine Weile im eigenen Prozess rechnen
            self._notfall_bis = time.time() + NOTFALL_SEKUNDEN
            _LOGGER.warning(
                "Eigener Rechenprozess nicht möglich (%s); rechne eine Stunde lang wie bisher in Home Assistant",
                exc,
            )
            return None
        if antwort.get("ok"):
            _LOGGER.debug("%s im eigenen Prozess: %.1f s", art, antwort["dauer"])
            if antwort["verlauf_fehler"]:
                _LOGGER.debug(
                    "Angebotsdatenbank nicht lesbar: %s", antwort["verlauf_fehler"]
                )
            ergebnis: bytes = antwort["ergebnis"]
            return ergebnis
        if antwort["wertfehler"]:  # Tabelle unlesbar: als Fehler melden
            raise ValueError(antwort["fehler"])
        # unerwarteter Fehler: im Notfallweg noch einmal (dort zeigt er sich im Protokoll)
        _LOGGER.warning(
            "Rechenprozess meldet %s: %s",
            antwort["art"],
            antwort["spur"] or antwort["fehler"],
        )
        return None

    async def _prozess(self, blob: bytes) -> bytes:
        """rechenkern.py als eigenen Prozess starten; liefert dessen Antwort (Pickle)."""
        # -P: Ordner der Integration nicht in den Suchpfad (select.py hieße sonst wie das Python-Modul select)
        # -s: keine Pakete aus dem Benutzerordner. PYTHONHASHSEED fest: gleichwertige Angebote werden in jedem
        # Rechenprozess gleich gewählt (sonst wechselte z. B. „Milch“ bei jedem Rechnen zwischen zwei Marken).
        umgebung = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        umgebung["PYTHONHASHSEED"] = "0"
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-P",
            "-s",
            str(RECHENKERN),
            __package__ or DOMAIN,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=umgebung,
        )
        try:
            async with asyncio.timeout(RECHEN_ZEIT_MAX):
                aus, fehler = await proc.communicate(blob)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError(
                f"Rechenprozess nach {RECHEN_ZEIT_MAX} Sekunden abgebrochen"
            ) from None
        except asyncio.CancelledError:
            # Home Assistant fährt herunter oder lädt neu: Prozess nicht weiterlaufen lassen
            if proc.returncode is None:
                proc.kill()
            raise
        if proc.returncode != 0 or not aus:
            raise RuntimeError(
                f"Rechenprozess endete mit {proc.returncode}: {fehler.decode('utf-8', 'replace').strip()[-300:]}"
            )
        return aus

    def _lokal_rechnen(self, art: str, args: dict[str, Any]) -> bytes:
        """Notfallweg (läuft im Executor): im Prozess von Home Assistant rechnen, Ergebnis als Pickle."""
        info = self._verlauf_info
        if info and self._verlauf_lokal_sha != info["sha"]:
            try:
                self._verlauf_lokal, _ = rechenkern.verlauf_laden(info)
            except Exception as exc:  # noqa: BLE001 - ohne Verlauf fehlen nur die Sterne
                _LOGGER.debug("Angebotsdatenbank nicht lesbar: %s", exc)
                self._verlauf_lokal = None
            self._verlauf_lokal_sha = info["sha"]
        ergebnis = rechenkern.ARTEN[art](**args, verlauf=self._verlauf_lokal)
        return pickle.dumps(ergebnis, protocol=pickle.HIGHEST_PROTOCOL)
