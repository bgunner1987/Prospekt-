"""Knopf: gewählten Rezeptvorschlag auf die Cookidoo-Einkaufsliste setzen."""

from typing import override

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_REZEPTLISTEN, DOMAIN
from .coordinator import WunschConfigEntry, WunschKoordinator
from .entity import WunschEntity
from .select import gewaehlt

PARALLEL_UPDATES = 1  # schreibt auf die Cookidoo-Einkaufsliste: nacheinander


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WunschConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Knopf anlegen, wenn Rezeptlisten gewählt sind."""
    koordinator = entry.runtime_data
    if koordinator.einst.get(CONF_REZEPTLISTEN):
        async_add_entities([RezeptEinkaufen(koordinator)])


class RezeptEinkaufen(WunschEntity, ButtonEntity):
    """Setzt das unter „Rezept wählen“ gewählte Rezept auf die Einkaufsliste."""

    def __init__(self, koordinator: WunschKoordinator) -> None:
        """Knopf „Rezept auf die Einkaufsliste“."""
        super().__init__(koordinator, "rezept_einkaufen")

    @override
    async def async_press(self) -> None:
        """Aktion rezept_einkaufen mit dem gewählten Rezept aufrufen."""
        wahl = gewaehlt(self.coordinator)
        if wahl is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="kein_rezept"
            )
        await self.hass.services.async_call(
            DOMAIN, "rezept_einkaufen", {"rezept_id": wahl[1]}, blocking=True
        )
