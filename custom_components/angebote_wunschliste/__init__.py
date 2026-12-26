"""Angebote-Wunschliste: Wünsche aus einer To-do-Liste landen als „W: …“ auf der Einkaufsliste,
sobald sie laut Angebotsfinder (Prospekte der Woche) im Angebot sind.

Home-Assistant-Importe stehen in den Funktionen, damit die reine Abgleichlogik (logik.py) ohne Home Assistant
testbar bleibt.

Start (0.12.0): Beim Einrichten wird nur die Angebotstabelle geprüft. Der erste Abgleich (To-do-Listen lesen und
schreiben, Cookidoo, KI-Aufgabe) läuft erst, wenn Home Assistant gestartet ist, und hält den Start nicht auf.
"""

from .const import DOMAIN

PLATFORMS = [
    "sensor",
    "select",
    "button",
    "switch",
]  # select/button nur mit Rezeptvorschlägen, switch: Märkte

try:  # nur über die Oberfläche einzurichten; ohne Home Assistant (reine Logiktests) entfällt das
    from homeassistant.helpers import config_validation as cv

    CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
except ImportError:  # pragma: no cover
    pass


async def async_setup(hass, config):
    """Aktionen „abgleichen“ und „rezept_einkaufen“ (einmal, für alle Einträge)."""
    from .services import async_setup_services

    async_setup_services(hass)
    return True


async def async_setup_entry(hass, entry):
    from homeassistant.core import CoreState, callback
    from homeassistant.helpers.event import (
        async_call_later,
        async_track_state_change_event,
    )
    from homeassistant.helpers.start import async_at_started

    from .const import (
        CONF_RIG_STECKDOSE,
        CONF_SHOPPING,
        CONF_WISHLIST,
        CONF_ZUTATEN,
        SOFORT_SEKUNDEN,
    )
    from .coordinator import WunschKoordinator

    koordinator = WunschKoordinator(hass, entry)
    await (
        koordinator.tabelle_pruefen()
    )  # nicht erreichbar oder unlesbar: ConfigEntryNotReady, später erneut
    await koordinator.maerkte_laden()  # Einkauf nach Märkten: gewählte Märkte (0.13.0)
    entry.runtime_data = koordinator
    entry.async_on_unload(koordinator.markt_abbrechen)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_neu_laden))
    einst = {**entry.data, **entry.options}

    @callback
    def _gestartet(_hass):
        # Erster Abgleich erst nach dem Start: Listen lesen und schreiben (Cookidoo in der Cloud), KI-Aufgabe
        entry.async_create_task(
            hass, koordinator.async_refresh(), f"{DOMAIN} erster Abgleich"
        )
        if einst.get(CONF_RIG_STECKDOSE):
            entry.async_create_task(hass, koordinator.rig_pruefen(), f"{DOMAIN} Rig")

    entry.async_on_unload(async_at_started(hass, _gestartet))

    # Kurz nach jeder Änderung an Wunsch- oder Einkaufsliste abgleichen (nicht erst beim nächsten Intervall). Mehrere
    # Änderungen kurz hintereinander ergeben einen Abgleich; die eigenen Änderungen lösen höchstens einen weiteren aus,
    # der nichts mehr zu tun findet. Eine Liste, die erst nach dem Start erscheint (Cookidoo), löst ihn ebenfalls aus.
    geplant = {}

    @callback
    def _faellig(_jetzt):
        geplant.pop("abbrechen", None)
        entry.async_create_task(
            hass,
            koordinator.async_request_refresh(),
            f"{DOMAIN} Abgleich nach Änderung",
        )

    @callback
    def _liste_geaendert(event):
        alt, neu = event.data.get("old_state"), event.data.get("new_state")
        if (
            neu is None
            or (alt is not None and alt.state == neu.state)
            or hass.state is not CoreState.running
        ):
            return
        if "abbrechen" not in geplant:
            geplant["abbrechen"] = async_call_later(hass, SOFORT_SEKUNDEN, _faellig)

    if einst.get(
        CONF_RIG_STECKDOSE
    ):  # Steckdose des Rigs: jede Minute beim Pi nachfragen
        from datetime import timedelta

        from homeassistant.helpers.event import async_track_time_interval

        from .const import RIG_TAKT_SEKUNDEN

        entry.async_on_unload(
            async_track_time_interval(
                hass, koordinator.rig_pruefen, timedelta(seconds=RIG_TAKT_SEKUNDEN)
            )
        )
    listen = [einst[CONF_WISHLIST], einst[CONF_SHOPPING]] + (
        [einst[CONF_ZUTATEN]] if einst.get(CONF_ZUTATEN) else []
    )
    entry.async_on_unload(
        async_track_state_change_event(hass, listen, _liste_geaendert)
    )
    entry.async_on_unload(lambda: geplant.pop("abbrechen", lambda: None)())
    return True


async def _neu_laden(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    """Eintrag gelöscht: gespeicherte Daten (Gedächtnis, Abteilungen, Rezepte, Steckdose, Ersatzfassungen) mit löschen."""
    from homeassistant.helpers.storage import Store

    for teil in (
        "",
        ".einkauf",
        ".zutaten",
        ".rezepte",
        ".rig",
        ".abteilungen",
        ".texte",
        ".maerkte",
    ):
        await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}{teil}").async_remove()
