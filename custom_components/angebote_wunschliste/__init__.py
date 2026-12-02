"""Angebote-Wunschliste: Wünsche aus einer To-do-Liste landen als „Wunsch: …“ auf der Einkaufsliste,
sobald sie laut Angebotsfinder (Prospekte der Woche) im Angebot sind.

Home-Assistant-Importe stehen in den Funktionen, damit die reine Abgleichlogik (logik.py) ohne Home Assistant
testbar bleibt."""
from __future__ import annotations

from .const import DOMAIN

PLATFORMS = ["sensor", "select", "button"]  # select/button nur mit Rezeptvorschlägen


async def async_setup_entry(hass, entry):
    from .coordinator import WunschKoordinator

    from homeassistant.core import callback
    from homeassistant.helpers.event import async_call_later, async_track_state_change_event

    from .const import CONF_RIG_STECKDOSE, CONF_SHOPPING, CONF_WISHLIST, CONF_ZUTATEN, SOFORT_SEKUNDEN

    koordinator = WunschKoordinator(hass, entry)
    await koordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = koordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_neu_laden))

    # Kurz nach jeder Änderung an Wunsch- oder Einkaufsliste abgleichen (nicht erst beim nächsten Intervall). Mehrere
    # Änderungen kurz hintereinander ergeben einen Abgleich; die eigenen Änderungen lösen höchstens einen weiteren aus,
    # der nichts mehr zu tun findet.
    einst = {**entry.data, **entry.options}
    geplant = {}

    @callback
    def _faellig(_jetzt):
        geplant.pop("abbrechen", None)
        hass.async_create_task(koordinator.async_request_refresh())

    @callback
    def _liste_geaendert(event):
        alt, neu = event.data.get("old_state"), event.data.get("new_state")
        if alt is None or neu is None or alt.state == neu.state:
            return
        if "abbrechen" not in geplant:
            geplant["abbrechen"] = async_call_later(hass, SOFORT_SEKUNDEN, _faellig)

    if einst.get(CONF_RIG_STECKDOSE):  # Steckdose des Rigs: jede Minute beim Pi nachfragen
        from datetime import timedelta

        from homeassistant.helpers.event import async_track_time_interval

        from .const import RIG_TAKT_SEKUNDEN
        entry.async_on_unload(async_track_time_interval(hass, koordinator.rig_pruefen, timedelta(seconds=RIG_TAKT_SEKUNDEN)))
        hass.async_create_task(koordinator.rig_pruefen())
    listen = [einst[CONF_WISHLIST], einst[CONF_SHOPPING]] + ([einst[CONF_ZUTATEN]] if einst.get(CONF_ZUTATEN) else [])
    entry.async_on_unload(async_track_state_change_event(hass, listen, _liste_geaendert))
    entry.async_on_unload(lambda: geplant.pop("abbrechen", lambda: None)())

    if not hass.services.has_service(DOMAIN, "rezept_einkaufen"):
        async def _rezept_einkaufen(call):
            from homeassistant.exceptions import HomeAssistantError

            from . import cookidoo_quelle
            try:
                await cookidoo_quelle.rezept_einkaufen(hass, call.data["rezept_id"])
            except Exception as exc:  # noqa: BLE001
                raise HomeAssistantError(f"Rezept nicht auf die Einkaufsliste gesetzt: {exc}") from exc
            for k in hass.data.get(DOMAIN, {}).values():
                await k.async_request_refresh()
        hass.services.async_register(DOMAIN, "rezept_einkaufen", _rezept_einkaufen)

    if not hass.services.has_service(DOMAIN, "abgleichen"):
        async def _abgleichen(call):
            for k in hass.data.get(DOMAIN, {}).values():
                await k.async_refresh()  # „Jetzt abgleichen“: sofort, ohne Wartezeit nach dem letzten Abgleich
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
            hass.services.async_remove(DOMAIN, "rezept_einkaufen")
    return ok
