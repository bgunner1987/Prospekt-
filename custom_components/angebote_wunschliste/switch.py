"""Schalter „Markt Aldi“ … „Markt Andere Märkte“ (0.13.0): Märkte, die man diese Woche anfahren will.

Die Einkaufsliste wird 2 Minuten nach dem letzten Umschalten neu sortiert (so kann man in Ruhe mehrere Märkte wählen).
Sind die neuen Prospekte ausgewertet (sonntags), sind wieder alle Märkte an."""
from __future__ import annotations

from homeassistant.components.switch import SwitchEntity

from . import logik
from .entity import WunschEntity

PARALLEL_UPDATES = 0

SYMBOLE = {"aldi": "mdi:alpha-a-box", "edeka": "mdi:alpha-e-box", "rewe": "mdi:alpha-r-box", "lidl": "mdi:alpha-l-box",
           "penny": "mdi:alpha-p-box", "netto": "mdi:alpha-n-box", "kaufland": "mdi:alpha-k-box",
           "andere": "mdi:store-outline"}


async def async_setup_entry(hass, entry, async_add_entities):
    koordinator = entry.runtime_data
    if not koordinator.nach_maerkten:
        return
    async_add_entities(MarktSchalter(koordinator, k, name, nr) for k, name, nr in logik.MAERKTE)


class MarktSchalter(WunschEntity, SwitchEntity):
    """An = dieser Markt wird angefahren. Entitäts-ID: switch.angebote_wunschliste_markt_aldi usw."""

    def __init__(self, koordinator, markt, name, nr):
        super().__init__(koordinator, f"markt_{markt}")
        self._markt = markt
        self._attr_name = f"Markt {name}"
        self._attr_icon = SYMBOLE.get(markt)
        self._nr = nr

    @property
    def available(self):
        return True  # auch ohne letzten Abgleich schaltbar

    @property
    def is_on(self):
        return self.coordinator.markt_an(self._markt)

    @property
    def extra_state_attributes(self):
        return {"nummer": self._nr, "markt": logik.MARKT_NAME[self._markt]}

    async def async_turn_on(self, **kwargs):
        await self.coordinator.markt_setzen(self._markt, True)

    async def async_turn_off(self, **kwargs):
        await self.coordinator.markt_setzen(self._markt, False)
