"""Sensor: wie viele Wünsche gerade im Angebot sind (Attribute: Wünsche mit Angeboten)."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity

from .const import CONF_REZEPTLISTEN, CONF_RIG_STECKDOSE
from .entity import WunschEntity

PARALLEL_UPDATES = 0  # Daten kommen gesammelt vom Koordinator


async def async_setup_entry(hass, entry, async_add_entities):
    koordinator = entry.runtime_data
    einst = {**entry.data, **entry.options}
    neu = [WuenscheImAngebot(koordinator)]
    if einst.get(CONF_REZEPTLISTEN):
        neu.append(Rezeptvorschlaege(koordinator))
    if einst.get(CONF_RIG_STECKDOSE):
        neu.append(RigStrom(koordinator))
    async_add_entities(neu)


class WuenscheImAngebot(WunschEntity, SensorEntity):
    _attr_name = "Wünsche im Angebot"
    _attr_icon = "mdi:gift-outline"
    _attr_native_unit_of_measurement = "Wünsche"

    def __init__(self, koordinator):
        super().__init__(koordinator, "wuensche_im_angebot")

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
            "abteilungen": daten.get("abteilungen"),
            "angebote_gelesen": daten.get("angebote"),
            "angebote_gueltig": daten.get("aktuell"),
            "fehler": daten.get("fehler", []),
            "ersatzfassungen": daten.get("ersatzfassungen"),
            "wartet_auf": daten.get("wartet_auf"),
            "stand": daten.get("stand"),
        }


class Rezeptvorschlaege(WunschEntity, SensorEntity):
    """Wie viele Rezepte aus den gewählten Cookidoo-Listen Zutaten im Angebot haben; Attribut „rezepte“: die besten
    zuerst, je Rezept Zutaten im Angebot (mit Angebot), ohne Angebot, Summe der Angebotspreise, Ersparnis."""
    _attr_name = "Rezeptvorschläge"
    _attr_icon = "mdi:chef-hat"
    _attr_native_unit_of_measurement = "Rezepte"
    _unrecorded_attributes = frozenset({"rezepte"})  # groß und wechselt wöchentlich: nicht in die Datenbank

    def __init__(self, koordinator):
        super().__init__(koordinator, "rezeptvorschlaege")

    @property
    def native_value(self):
        rezepte = (self.coordinator.data or {}).get("rezepte")
        return None if rezepte is None else len(rezepte)

    @property
    def extra_state_attributes(self):
        daten = self.coordinator.data or {}
        return {"rezepte": daten.get("rezepte") or [], "rezepte_gelesen": daten.get("rezepte_gesamt"),
                "rezepte_werden_geladen": bool(daten.get("rezepte_laden")),
                "fehler": daten.get("rezepte_fehler"), "stand": daten.get("stand")}


class RigStrom(WunschEntity, SensorEntity):
    """Stand des Rigs (Steckdose über Home Assistant, Bedarf und Herunterfahren vom Angebotsfinder). Eigene Abfrage
    (rig-strom.json, jede Minute): nicht verfügbar, solange der Pi dafür nicht antwortet."""
    _attr_name = "Rig"
    _attr_icon = "mdi:server"

    def __init__(self, koordinator):
        super().__init__(koordinator, "rig")

    @property
    def available(self):
        return self.coordinator.rig_erreichbar

    @property
    def native_value(self):
        return (self.coordinator.rig or {}).get("phase") or "unbekannt"

    @property
    def extra_state_attributes(self):
        return dict(self.coordinator.rig or {})
