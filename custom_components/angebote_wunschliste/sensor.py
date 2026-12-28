"""Sensoren: Wünsche im Angebot, Rezeptvorschläge, Stand des Rigs und die gewählten Märkte."""

from typing import Any, override

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import logik
from .const import CONF_REZEPTLISTEN, CONF_RIG_STECKDOSE
from .coordinator import WunschConfigEntry, WunschKoordinator
from .entity import WunschEntity

PARALLEL_UPDATES = 0  # Daten kommen gesammelt vom Koordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WunschConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Sensoren anlegen: Wünsche immer, die übrigen je nach Einstellung."""
    koordinator = entry.runtime_data
    neu: list[SensorEntity] = [WuenscheImAngebot(koordinator)]
    if koordinator.einst.get(CONF_REZEPTLISTEN):
        neu.append(Rezeptvorschlaege(koordinator))
    if koordinator.einst.get(CONF_RIG_STECKDOSE):
        neu.append(RigStrom(koordinator))
    if koordinator.nach_maerkten:
        neu.append(EinkaufNachMaerkten(koordinator))
    async_add_entities(neu)


def _maerkte_text(namen: list[str]) -> str:
    """„alle Märkte“, „keiner“ oder die Namen."""
    if not namen:
        return "keiner"
    return "alle Märkte" if len(namen) == len(logik.MAERKTE) else ", ".join(namen)


class EinkaufNachMaerkten(WunschEntity, SensorEntity):
    """Gewählte Märkte (0.13.0).

    Zustand: die Märkte, nach denen die Liste gerade sortiert ist („Aldi, Edeka, Rewe“), „alle Märkte“ oder „keiner“.
    Attribute: gewaehlt (Schalter), wartet_bis (Umsortieren nach dem letzten Umschalten), woche, zurueckgesetzt (neue
    Prospekte: alle Märkte wieder an).
    """

    def __init__(self, koordinator: WunschKoordinator) -> None:
        """Sensor „Einkauf nach Märkten“."""
        super().__init__(koordinator, "einkauf_nach_maerkten")

    @property
    @override
    def available(self) -> bool:
        """Immer: die Wahl liegt in Home Assistant, auch ohne letzten Abgleich."""
        return True

    @property
    @override
    def native_value(self) -> str:
        """Märkte, nach denen die Liste gerade sortiert ist."""
        k = self.coordinator
        return _maerkte_text(k.markt_namen(k.maerkte["angewandt"]))

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Stand der Schalter und Angebotswoche."""
        k = self.coordinator
        gewaehlt = k.markt_namen(k.maerkte["aus"])
        woche = k.maerkte["woche"]
        return {
            "gewaehlt": gewaehlt,
            "gewaehlt_text": _maerkte_text(gewaehlt),
            "aus": [logik.MARKT_NAME[m] for m in k.maerkte["aus"]],
            "wartet_bis": k.markt_wartet_bis.isoformat(timespec="seconds")
            if k.markt_wartet_bis
            else None,
            "woche": f"{woche[0]}-KW{woche[1]:02d}" if woche else None,
            "zurueckgesetzt": k.maerkte["zurueckgesetzt"],
            "nummern": {name: nr for _, name, nr in logik.MAERKTE},
        }


class WuenscheImAngebot(WunschEntity, SensorEntity):
    """Wie viele Wünsche gerade im Angebot sind; Attribute: Wünsche mit Angeboten, Fehler, Stand."""

    # in jeder Sprache gleich, wie vor 0.14.0 (sonst neue Einheit für Verlauf und Automationen)
    _attr_native_unit_of_measurement = "Wünsche"
    # wechselt bei jedem Abgleich: sonst entstünde jedes Mal ein Eintrag in der Datenbank
    _unrecorded_attributes = frozenset({"stand"})

    def __init__(self, koordinator: WunschKoordinator) -> None:
        """Sensor „Wünsche im Angebot“."""
        super().__init__(koordinator, "wuensche_im_angebot")

    @property
    @override
    def native_value(self) -> int | None:
        """Anzahl Wünsche mit Angebot; unbekannt vor dem ersten Abgleich."""
        wuensche = (self.coordinator.data_or_none or {}).get("wuensche")
        if wuensche is None:
            return None
        return sum(1 for w in wuensche if w.get("vorschlaege"))

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Wünsche mit und ohne Angebot, ergänzte Einträge und Fehler beim Schreiben."""
        daten = self.coordinator.data_or_none or {}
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
    """Wie viele Rezepte aus den gewählten Cookidoo-Listen Zutaten im Angebot haben.

    Attribut „rezepte“: die besten zuerst, je Rezept Zutaten im Angebot (mit Angebot), ohne Angebot, Summe der
    Angebotspreise, Ersparnis.
    """

    _attr_native_unit_of_measurement = "Rezepte"
    # groß und wechselt wöchentlich: nicht in die Datenbank
    _unrecorded_attributes = frozenset({"rezepte", "stand"})

    def __init__(self, koordinator: WunschKoordinator) -> None:
        """Sensor „Rezeptvorschläge“."""
        super().__init__(koordinator, "rezeptvorschlaege")

    @property
    @override
    def native_value(self) -> int | None:
        """Anzahl Rezepte mit Zutaten im Angebot; unbekannt vor dem ersten Abgleich."""
        rezepte = (self.coordinator.data_or_none or {}).get("rezepte")
        return None if rezepte is None else len(rezepte)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Vorschläge und Stand des Ladens aus Cookidoo."""
        daten = self.coordinator.data_or_none or {}
        return {
            "rezepte": daten.get("rezepte") or [],
            "rezepte_gelesen": daten.get("rezepte_gesamt"),
            "rezepte_werden_geladen": bool(daten.get("rezepte_laden")),
            "fehler": daten.get("rezepte_fehler"),
            "stand": daten.get("stand"),
        }


class RigStrom(WunschEntity, SensorEntity):
    """Stand des Rigs (Steckdose über Home Assistant, Bedarf und Herunterfahren vom Angebotsfinder).

    Eigene Abfrage (rig-strom.json, jede Minute): nicht verfügbar, solange der Pi dafür nicht antwortet.
    """

    # wechselt jede Minute: sonst entstünde jedes Mal ein Eintrag in der Datenbank
    _unrecorded_attributes = frozenset({"stand"})

    def __init__(self, koordinator: WunschKoordinator) -> None:
        """Sensor „Rig“."""
        super().__init__(koordinator, "rig")

    @property
    @override
    def available(self) -> bool:
        """Antwortet der Pi auf die Abfrage des Rig-Stands?"""
        return self.coordinator.rig_erreichbar

    @property
    @override
    def native_value(self) -> str:
        """Phase des Rigs („aus“, „bereit“ …)."""
        return self.coordinator.rig.get("phase") or "unbekannt"

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Bedarf, Steckdose, Fehler und Stand."""
        return dict(self.coordinator.rig)
