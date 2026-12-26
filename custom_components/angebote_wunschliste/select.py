"""Auswahl eines Rezeptvorschlags (für den Knopf „Rezept auf die Einkaufsliste“)."""

from typing import Any, override

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_REZEPTLISTEN
from .coordinator import WunschConfigEntry, WunschKoordinator
from .entity import WunschEntity

PARALLEL_UPDATES = 0  # Auswahl ändert nur den Zustand in Home Assistant


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WunschConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Auswahl anlegen, wenn Rezeptlisten gewählt sind."""
    koordinator = entry.runtime_data
    if koordinator.einst.get(CONF_REZEPTLISTEN):
        async_add_entities([RezeptAuswahl(koordinator)])


def optionen(daten: dict[str, Any] | None) -> dict[str, str]:
    """{Anzeigename: Rezept-ID} der aktuellen Vorschläge, bestes zuerst."""
    out: dict[str, str] = {}
    for r in (daten or {}).get("rezepte") or []:
        name = f"{r['name']} ({r['im_angebot']}/{r['zutaten']} im Angebot)"
        out[name if name not in out else f"{name} {r['id']}"] = r["id"]
    return out


def gewaehlt(koordinator: WunschKoordinator) -> tuple[str, str] | None:
    """(Anzeigename, Rezept-ID) der Auswahl, ohne eigene Wahl der beste Vorschlag; None ohne Vorschläge."""
    vorschlaege = optionen(koordinator.data_or_none)
    for name, rid in vorschlaege.items():
        if rid == koordinator.gewaehltes_rezept:
            return name, rid
    return next(iter(vorschlaege.items()), None)


class RezeptAuswahl(WunschEntity, SelectEntity):
    """Rezeptvorschläge der Woche als Auswahl."""

    def __init__(self, koordinator: WunschKoordinator) -> None:
        """Auswahl „Rezept wählen“."""
        super().__init__(koordinator, "rezept_wahl")

    @property
    @override
    def options(self) -> list[str]:
        """Anzeigenamen der Vorschläge, bestes zuerst."""
        return list(optionen(self.coordinator.data_or_none)) or [
            "Keine Rezeptvorschläge"
        ]

    @property
    @override
    def current_option(self) -> str:
        """Gewähltes Rezept oder der beste Vorschlag."""
        wahl = gewaehlt(self.coordinator)
        return wahl[0] if wahl else self.options[0]

    @override
    async def async_select_option(self, option: str) -> None:
        """Rezept für den Knopf merken."""
        self.coordinator.gewaehltes_rezept = optionen(
            self.coordinator.data_or_none
        ).get(option)
        self.async_write_ha_state()
