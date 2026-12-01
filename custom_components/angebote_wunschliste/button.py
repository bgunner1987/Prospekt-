"""Knopf: gewählten Rezeptvorschlag auf die Cookidoo-Einkaufsliste setzen."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .const import CONF_REZEPTLISTEN, DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    if {**entry.data, **entry.options}.get(CONF_REZEPTLISTEN):
        async_add_entities([RezeptEinkaufen(hass, entry)])


class RezeptEinkaufen(ButtonEntity):
    _attr_name = "Angebote-Wunschliste Rezept auf die Einkaufsliste"
    _attr_icon = "mdi:cart-plus"

    def __init__(self, hass, entry):
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_rezept_einkaufen"

    async def async_press(self):
        wahl = getattr(self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id), "rezept_auswahl", None)
        rid = getattr(wahl, "rezept_id", None)
        if not rid:
            raise HomeAssistantError("Kein Rezeptvorschlag gewählt")
        await self.hass.services.async_call(DOMAIN, "rezept_einkaufen", {"rezept_id": rid}, blocking=True)
