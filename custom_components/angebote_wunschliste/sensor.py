"""Sensor: wie viele Wünsche gerade im Angebot sind (Attribute: Wünsche mit Angeboten)."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([WuenscheImAngebot(hass.data[DOMAIN][entry.entry_id], entry)])


class WuenscheImAngebot(CoordinatorEntity, SensorEntity):
    _attr_name = "Angebote-Wunschliste Wünsche im Angebot"
    _attr_icon = "mdi:gift-outline"
    _attr_native_unit_of_measurement = "Wünsche"

    def __init__(self, koordinator, entry):
        super().__init__(koordinator)
        self._attr_unique_id = f"{entry.entry_id}_wuensche_im_angebot"

    @property
    def native_value(self):
        daten = self.coordinator.data or {}
        return sum(1 for w in daten.get("wuensche", []) if w.get("vorschlaege"))

    @property
    def extra_state_attributes(self):
        daten = self.coordinator.data or {}
        wuensche = daten.get("wuensche", [])
        return {
            "im_angebot": [{"wunsch": w["wunsch"], "auf_der_liste": w["auf_der_liste"], "text": w["text"],
                            "angebote": [v["text"] for v in w["vorschlaege"]]} for w in wuensche if w.get("vorschlaege")],
            "ohne_angebot": [w["wunsch"] for w in wuensche if not w.get("vorschlaege")],
            "einkaufsliste_im_angebot": [{"eintrag": e["eintrag"], "angebote": e["angebote"]} for e in daten.get("einkaufsliste", [])],
            "zutaten_hochgeholt": [z["text"] for z in daten.get("zutaten", [])],
            "angebote_gelesen": daten.get("angebote"),
            "angebote_gueltig": daten.get("aktuell"),
            "fehler": daten.get("fehler", []),
            "stand": daten.get("stand"),
        }
