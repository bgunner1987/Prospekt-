"""Angebote-Wunschliste: Wünsche aus einer To-do-Liste landen als „Wunsch: …“ auf der Einkaufsliste,
sobald sie laut Angebotsfinder (Prospekte der Woche) im Angebot sind.

Home-Assistant-Importe stehen in den Funktionen, damit die reine Abgleichlogik (logik.py) ohne Home Assistant
testbar bleibt."""
from __future__ import annotations

from .const import DOMAIN

PLATFORMS = ["sensor"]


async def async_setup_entry(hass, entry):
    from .coordinator import WunschKoordinator

    koordinator = WunschKoordinator(hass, entry)
    await koordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = koordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_neu_laden))

    if not hass.services.has_service(DOMAIN, "abgleichen"):
        async def _abgleichen(call):
            for k in hass.data.get(DOMAIN, {}).values():
                await k.async_request_refresh()
        hass.services.async_register(DOMAIN, "abgleichen", _abgleichen)
    return True


async def _neu_laden(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, "abgleichen")
    return ok
