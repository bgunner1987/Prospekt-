"""Knopf: gewählten Rezeptvorschlag auf die Cookidoo-Einkaufsliste setzen."""

from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import ServiceValidationError

from .const import CONF_REZEPTLISTEN, DOMAIN
from .entity import WunschEntity

PARALLEL_UPDATES = 1  # schreibt auf die Cookidoo-Einkaufsliste: nacheinander


async def async_setup_entry(hass, entry, async_add_entities):
    if {**entry.data, **entry.options}.get(CONF_REZEPTLISTEN):
        async_add_entities([RezeptEinkaufen(entry.runtime_data)])


class RezeptEinkaufen(WunschEntity, ButtonEntity):
    _attr_name = "Rezept auf die Einkaufsliste"
    _attr_icon = "mdi:cart-plus"

    def __init__(self, koordinator):
        super().__init__(koordinator, "rezept_einkaufen")

    async def async_press(self):
        rid = getattr(self.coordinator.rezept_auswahl, "rezept_id", None)
        if not rid:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="kein_rezept"
            )
        await self.hass.services.async_call(
            DOMAIN, "rezept_einkaufen", {"rezept_id": rid}, blocking=True
        )
