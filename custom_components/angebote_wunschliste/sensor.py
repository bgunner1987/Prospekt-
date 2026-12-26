"""Sensor: wie viele Wünsche gerade im Angebot sind (Attribute: Wünsche mit Angeboten)."""

from homeassistant.components.sensor import SensorEntity

from . import logik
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
    if koordinator.nach_maerkten:
        neu.append(EinkaufNachMaerkten(koordinator))
    async_add_entities(neu)


class EinkaufNachMaerkten(WunschEntity, SensorEntity):
    """Gewählte Märkte (0.13.0). Zustand: die Märkte, nach denen die Liste gerade sortiert ist („Aldi, Edeka, Rewe“),
    „alle Märkte“ oder „keiner“. Attribute: gewählt (Schalter), wartet_bis (Umsortieren nach dem letzten Umschalten),
    woche, zurueckgesetzt (neue Prospekte: alle Märkte wieder an).
    """

    _attr_name = "Einkauf nach Märkten"
    _attr_icon = "mdi:store-marker-outline"

    def __init__(self, koordinator):
        super().__init__(koordinator, "einkauf_nach_maerkten")

    @property
    def available(self):
        return True

    @staticmethod
    def _text(namen, gesamt):
        if not namen:
            return "keiner"
        return "alle Märkte" if len(namen) == gesamt else ", ".join(namen)

    @property
    def native_value(self):
        k = self.coordinator
        return self._text(k.markt_namen(k.maerkte["angewandt"]), len(logik.MAERKTE))

    @property
    def extra_state_attributes(self):
        k = self.coordinator
        gewaehlt = k.markt_namen(k.maerkte["aus"])
        woche = k.maerkte.get("woche")
        return {
            "gewaehlt": gewaehlt,
            "gewaehlt_text": self._text(gewaehlt, len(logik.MAERKTE)),
            "aus": [logik.MARKT_NAME[m] for m in k.maerkte["aus"]],
            "wartet_bis": k.markt_wartet_bis.isoformat(timespec="seconds")
            if k.markt_wartet_bis
            else None,
            "woche": f"{woche[0]}-KW{woche[1]:02d}" if woche else None,
            "zurueckgesetzt": k.maerkte.get("zurueckgesetzt"),
            "nummern": {name: nr for _, name, nr in logik.MAERKTE},
        }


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
            "im_angebot": [
                {
                    "wunsch": w["wunsch"],
                    "auf_der_liste": w["auf_der_liste"],
                    "text": w["text"],
                    "angebote": [v["text"] for v in w["vorschlaege"]],
                }
                for w in wuensche
                if w.get("vorschlaege")
            ],
            "ohne_angebot": [w["wunsch"] for w in wuensche if not w.get("vorschlaege")],
            "einkaufsliste_im_angebot": [
                {"eintrag": e["eintrag"], "angebote": e["angebote"]}
                for e in daten.get("einkaufsliste", [])
            ],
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
    zuerst, je Rezept Zutaten im Angebot (mit Angebot), ohne Angebot, Summe der Angebotspreise, Ersparnis.
    """

    _attr_name = "Rezeptvorschläge"
    _attr_icon = "mdi:chef-hat"
    _attr_native_unit_of_measurement = "Rezepte"
    _unrecorded_attributes = frozenset(
        {"rezepte"}
    )  # groß und wechselt wöchentlich: nicht in die Datenbank

    def __init__(self, koordinator):
        super().__init__(koordinator, "rezeptvorschlaege")

    @property
    def native_value(self):
        rezepte = (self.coordinator.data or {}).get("rezepte")
        return None if rezepte is None else len(rezepte)

    @property
    def extra_state_attributes(self):
        daten = self.coordinator.data or {}
        return {
            "rezepte": daten.get("rezepte") or [],
            "rezepte_gelesen": daten.get("rezepte_gesamt"),
            "rezepte_werden_geladen": bool(daten.get("rezepte_laden")),
            "fehler": daten.get("rezepte_fehler"),
            "stand": daten.get("stand"),
        }


class RigStrom(WunschEntity, SensorEntity):
    """Stand des Rigs (Steckdose über Home Assistant, Bedarf und Herunterfahren vom Angebotsfinder). Eigene Abfrage
    (rig-strom.json, jede Minute): nicht verfügbar, solange der Pi dafür nicht antwortet.
    """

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
