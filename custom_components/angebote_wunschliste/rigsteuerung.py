"""Steckdose des Rigs nach dem Bedarf des Angebotsfinders schalten.

Einschalten, wenn der Angebotsfinder das Rig braucht, ausschalten, wenn er es sicher heruntergefahren hat (Pi: zustand/rig-strom.json, siehe angebote/rigstrom.py). Ohne Home Assistant testbar.

Regeln:
  * Bedarf gemeldet und noch gültig, Steckdose aus -> einschalten (und merken: „von uns“).
  * Kein Bedarf mehr, Pi meldet „heruntergefahren“, Steckdose an und von uns eingeschaltet -> ausschalten.
  * Stromzyklus (0.11.1): Meldet der Pi „Rig kommt nicht hoch“ (zyklus, nur wenn das Rig weder auf Ollama noch auf
    SSH antwortet), Steckdose aus, zyklus_aus Sekunden (10 Minuten) aus lassen, wieder ein („von uns“). Nötig, wenn
    die Steckdose schon an war, das Rig aber aus: Das BIOS startet es nur, wenn der Strom wiederkommt.
  * Sonst nichts: Wer die Steckdose von Hand einschaltet, behält sie an; meldet der Pi kein sicheres Aus (SSH oder
    sudoers fehlen, Rig hängt), bleibt der Strom an - lieber Strom verbraucht als ein hart abgeschaltetes System.
"""

import time
from typing import Any

PHASEN = {
    "einschalten": "wird eingeschaltet",
    "laeuft": "läuft",
    "herunterfahren": "fährt herunter",
    "aus": "aus",
    "fehler": "Fehler",
    "nicht_erreichbar": "nicht erreichbar",
    "messung": "Messung läuft",
    "stromzyklus": "Stromzyklus (aus und wieder an)",
}
ZYKLUS_AUS_STANDARD = 600


def _uhrzeit(t: float) -> str:
    """Zeitstempel als Ortszeit „06:30“."""
    return time.strftime("%H:%M", time.localtime(t))


def entscheiden(
    pi: dict[str, Any] | None,
    steckdose_an: bool,
    von_uns: bool,
    jetzt: float,
    zyklus: dict[str, Any] | None = None,
) -> tuple[str | None, bool, str, dict[str, Any]]:
    """(aktion 'an'|'aus'|None, von_uns_neu, text, zyklus_neu).

    zyklus: gemerkter Stand des Stromzyklus {'id': Zeit der Bitte vom Pi, 'aus_seit', 'erledigt': id}.
    """
    pi = pi or {}
    zyklus = dict(zyklus or {})
    bedarf = bool(pi.get("bedarf")) and jetzt < (pi.get("bis") or 0)
    text = pi.get("text") or ""
    bitte = pi.get("zyklus") if bedarf else None
    if bitte and bitte != zyklus.get("erledigt"):
        pause = pi.get("zyklus_aus") or ZYKLUS_AUS_STANDARD
        if zyklus.get("id") != bitte:  # neue Bitte: Strom weg
            zyklus.update(id=bitte, aus_seit=jetzt)
            wieder = f"Rig kam nicht hoch – Steckdose aus, wieder an um {_uhrzeit(jetzt + pause)}"
            return ("aus" if steckdose_an else None), von_uns, wieder, zyklus
        if (
            jetzt - zyklus.get("aus_seit", jetzt) < pause
        ):  # aus lassen, auch wenn Bedarf gemeldet ist
            return (
                None,
                von_uns,
                f"Stromzyklus: Steckdose aus, wieder an um {_uhrzeit(zyklus['aus_seit'] + pause)}",
                zyklus,
            )
        zyklus.update(erledigt=bitte)
        if not steckdose_an:
            return "an", True, "Stromzyklus: Steckdose wieder eingeschaltet", zyklus
        return None, von_uns, text, zyklus
    if bedarf and not steckdose_an:
        return (
            "an",
            True,
            "Steckdose eingeschaltet: " + (pi.get("grund") or "Rig wird gebraucht"),
            zyklus,
        )
    if not bedarf and steckdose_an and von_uns and pi.get("heruntergefahren"):
        return "aus", False, "Rig heruntergefahren – Steckdose ausgeschaltet", zyklus
    if not steckdose_an:
        von_uns = False
    return None, von_uns, text, zyklus
