"""Diagnosedaten zum Herunterladen: Einstellungen, Zählwerte und Zustände, ohne Schlüssel und ohne Listeninhalte."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_URL, CONF_VORRAT
from .coordinator import WunschConfigEntry

# Adresse: enthält den Zugangsschlüssel des Angebotsfinders; Vorrat: eigener Text
GEHEIM = {CONF_URL, CONF_VORRAT}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: WunschConfigEntry
) -> dict[str, Any]:
    """Diagnosedaten eines Eintrags.

    Wünsche, Einträge und Rezepte (auch in den Fehlertexten) sind persönlich: davon nur die Anzahl.
    """
    koordinator = entry.runtime_data
    daten = koordinator.data_or_none or {}
    intervall = koordinator.update_interval
    ausnahme = koordinator.last_exception
    return {
        "daten": async_redact_data(entry.data, GEHEIM),
        "optionen": async_redact_data(entry.options, GEHEIM),
        "abgleich": {
            "erfolgreich": koordinator.last_update_success,
            "fehler": type(ausnahme).__name__ if ausnahme else None,
            "alle_sekunden": intervall.total_seconds() if intervall else None,
            "stand": daten.get("stand"),
            "wartet_auf": daten.get("wartet_auf"),
        },
        "angebote": {"gelesen": daten.get("angebote"), "gueltig": daten.get("aktuell")},
        "anzahl": {
            "wuensche": len(daten.get("wuensche") or []),
            "ergaenzte_eintraege": len(daten.get("einkaufsliste") or []),
            "hochgeholte_zutaten": len(daten.get("zutaten") or []),
            "schreibfehler": len(daten.get("fehler") or []),
            "ersatzfassungen": daten.get("ersatzfassungen"),
            "rezepte": daten.get("rezepte_gesamt"),
            "rezeptvorschlaege": len(daten.get("rezepte") or []),
        },
        "abteilungen": {
            k: v
            for k, v in (daten.get("abteilungen") or {}).items()
            if k in ("von_hand", "per_ki", "ki")
        },
        "maerkte": koordinator.maerkte,
        "rig": {k: v for k, v in koordinator.rig.items() if k != "fehler"},
        "rig_erreichbar": koordinator.rig_erreichbar,
    }
