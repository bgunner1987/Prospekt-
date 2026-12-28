"""Schalter „Markt Aldi“ … „Markt Andere Märkte“ (0.13.0): Märkte, die man diese Woche anfahren will.

Die Einkaufsliste wird 2 Minuten nach dem letzten Umschalten neu sortiert (so kann man in Ruhe mehrere Märkte wählen).
Sind die neuen Prospekte ausgewertet (sonntags), sind wieder alle Märkte an.
"""

from typing import Any, override

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import logik
from .coordinator import WunschConfigEntry, WunschKoordinator
from .entity import WunschEntity

PARALLEL_UPDATES = 0  # merkt nur die Wahl; geschrieben wird später im Abgleich


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WunschConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Je Markt einen Schalter anlegen, wenn nach Märkten eingekauft wird."""
    koordinator = entry.runtime_data
    if koordinator.nach_maerkten:
        async_add_entities(
            MarktSchalter(koordinator, k, nr) for k, _, nr in logik.MAERKTE
        )


class MarktSchalter(WunschEntity, SwitchEntity):
    """An = dieser Markt wird angefahren. Entitäts-ID: switch.angebote_wunschliste_markt_aldi usw."""

    def __init__(self, koordinator: WunschKoordinator, markt: str, nr: int) -> None:
        """Schalter eines Markts."""
        super().__init__(koordinator, f"markt_{markt}")
        self._markt = markt
        self._attr_extra_state_attributes = {
            "nummer": nr,
            "markt": logik.MARKT_NAME[markt],
        }

    @property
    @override
    def available(self) -> bool:
        """Immer: die Wahl liegt in Home Assistant, auch ohne letzten Abgleich."""
        return True

    @property
    @override
    def is_on(self) -> bool:
        """Wird der Markt angefahren?"""
        return self.coordinator.markt_an(self._markt)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Markt anfahren."""
        await self.coordinator.markt_setzen(self._markt, True)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Markt auslassen."""
        await self.coordinator.markt_setzen(self._markt, False)
