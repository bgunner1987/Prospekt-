"""Auswahl eines Rezeptvorschlags (für den Knopf „Rezept auf die Einkaufsliste“)."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity

from .const import CONF_REZEPTLISTEN
from .entity import WunschEntity

PARALLEL_UPDATES = 0  # Auswahl ändert nur den Zustand in Home Assistant


async def async_setup_entry(hass, entry, async_add_entities):
    if {**entry.data, **entry.options}.get(CONF_REZEPTLISTEN):
        koordinator = entry.runtime_data
        koordinator.rezept_auswahl = RezeptAuswahl(koordinator)  # für den Knopf „Rezept auf die Einkaufsliste“
        async_add_entities([koordinator.rezept_auswahl])


def optionen(daten):
    """{Anzeigename: Rezept-ID} der aktuellen Vorschläge, bestes zuerst."""
    out = {}
    for r in (daten or {}).get("rezepte") or []:
        name = f"{r['name']} ({r['im_angebot']}/{r['zutaten']} im Angebot)"
        out[name if name not in out else f"{name} {r['id']}"] = r["id"]
    return out


class RezeptAuswahl(WunschEntity, SelectEntity):
    _attr_name = "Rezept wählen"
    _attr_icon = "mdi:book-open-variant"

    def __init__(self, koordinator):
        super().__init__(koordinator, "rezept_wahl")
        self._gewaehlt = None

    @property
    def options(self):
        return list(optionen(self.coordinator.data)) or ["Keine Rezeptvorschläge"]

    @property
    def current_option(self):
        ids = optionen(self.coordinator.data)
        if self._gewaehlt in ids.values():
            return next(n for n, i in ids.items() if i == self._gewaehlt)
        return self.options[0]

    @property
    def rezept_id(self):
        return optionen(self.coordinator.data).get(self.current_option)

    async def async_select_option(self, option):
        self._gewaehlt = optionen(self.coordinator.data).get(option)
        self.async_write_ha_state()
