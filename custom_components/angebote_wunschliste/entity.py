"""Gemeinsame Basis der Entitäten: ein Dienst-Gerät „Angebote-Wunschliste“ je Eintrag, Namen am Gerät."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import WunschKoordinator


class WunschEntity(CoordinatorEntity[WunschKoordinator]):
    """Name = Gerät + eigener Name („Angebote-Wunschliste Wünsche im Angebot“); Entitäts-IDs wie bisher."""

    _attr_has_entity_name = True

    def __init__(self, koordinator: WunschKoordinator, schluessel: str) -> None:
        """Eindeutige ID, übersetzter Name und Symbol gehören zum Schlüssel."""
        super().__init__(koordinator)
        entry = koordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{schluessel}"
        self._attr_translation_key = schluessel
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Angebotsfinder",
            entry_type=DeviceEntryType.SERVICE,
        )
