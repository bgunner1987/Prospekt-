"""Aktionen der Integration: „abgleichen“ (jetzt abgleichen) und „rezept_einkaufen“ (Rezept auf die
Cookidoo-Einkaufsliste). Einmal in async_setup registriert; sie wirken auf alle geladenen Einträge.
"""

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from . import cookidoo_quelle
from .const import DOMAIN

REZEPT_SCHEMA = vol.Schema({vol.Required("rezept_id"): cv.string})


def _geladene(hass):
    eintraege = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED
    ]
    if not eintraege:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="nicht_geladen"
        )
    return eintraege


async def _abgleichen(call: ServiceCall) -> None:
    for entry in _geladene(call.hass):
        koordinator = entry.runtime_data
        await (
            koordinator.async_refresh()
        )  # sofort, ohne Wartezeit nach dem letzten Abgleich
        if not koordinator.last_update_success:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="abgleich_fehlgeschlagen",
                translation_placeholders={"fehler": str(koordinator.last_exception)},
            )


async def _rezept_einkaufen(call: ServiceCall) -> None:
    hass = call.hass
    eintraege = _geladene(hass)
    rid = call.data["rezept_id"].strip()
    if not rid:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="kein_rezept"
        )
    if cookidoo_quelle.koordinator(hass) is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="kein_cookidoo"
        )
    try:
        await cookidoo_quelle.rezept_einkaufen(hass, rid)
    except Exception as exc:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="rezept_fehlgeschlagen",
            translation_placeholders={"fehler": str(exc) or type(exc).__name__},
        ) from exc
    for entry in eintraege:
        await entry.runtime_data.async_request_refresh()


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    hass.services.async_register(DOMAIN, "abgleichen", _abgleichen)
    hass.services.async_register(
        DOMAIN, "rezept_einkaufen", _rezept_einkaufen, schema=REZEPT_SCHEMA
    )
