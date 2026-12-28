"""Angebote-Wunschliste: Wünsche aus einer To-do-Liste landen auf der Einkaufsliste, sobald sie im Angebot sind.

Laut Angebotsfinder (Prospekte der Woche), als „W: …“. Beim Einrichten wird nur die Angebotstabelle geprüft. Der erste
Abgleich (To-do-Listen lesen und schreiben, Cookidoo, KI-Aufgabe) läuft erst, wenn Home Assistant gestartet ist, und
hält den Start nicht auf.
"""

from datetime import datetime, timedelta
import shutil

from homeassistant.const import Platform
from homeassistant.core import (
    CALLBACK_TYPE,
    CoreState,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_RIG_STECKDOSE,
    CONF_SHOPPING,
    CONF_WISHLIST,
    CONF_ZUTATEN,
    DOMAIN,
    RIG_TAKT_SEKUNDEN,
    SOFORT_SEKUNDEN,
    VERBINDUNG,
    listen_id,
)
from .coordinator import WunschConfigEntry, WunschKoordinator
from .rechner import zwischenordner
from .services import async_setup_services

# select/button nur mit Rezeptvorschlägen, switch: Märkte
PLATFORMS = [Platform.BUTTON, Platform.SELECT, Platform.SENSOR, Platform.SWITCH]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Aktionen „abgleichen“ und „rezept_einkaufen“ (einmal, für alle Einträge)."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: WunschConfigEntry) -> None:
    """Eintrag laden: Tabelle prüfen, Entitäten anlegen, Abgleich nach dem Start und nach Änderungen einplanen."""
    koordinator = WunschKoordinator(hass, entry)
    # nicht erreichbar oder unlesbar: ConfigEntryNotReady, später erneut
    await koordinator.tabelle_pruefen()
    await koordinator.maerkte_laden()
    entry.runtime_data = koordinator
    entry.async_on_unload(koordinator.markt_abbrechen)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    einst = koordinator.einst
    rig = bool(einst.get(CONF_RIG_STECKDOSE))

    @callback
    def _gestartet(_hass: HomeAssistant) -> None:
        # Erster Abgleich erst nach dem Start: Listen lesen und schreiben (Cookidoo in der Cloud), KI-Aufgabe
        entry.async_create_task(
            hass, koordinator.async_refresh(), f"{DOMAIN} erster Abgleich"
        )
        if rig:
            entry.async_create_task(hass, koordinator.rig_pruefen(), f"{DOMAIN} Rig")

    entry.async_on_unload(async_at_started(hass, _gestartet))
    if rig:  # Steckdose des Rigs: jede Minute beim Pi nachfragen
        entry.async_on_unload(
            async_track_time_interval(
                hass, koordinator.rig_pruefen, timedelta(seconds=RIG_TAKT_SEKUNDEN)
            )
        )

    # Kurz nach jeder Änderung an Wunsch- oder Einkaufsliste abgleichen (nicht erst beim nächsten Intervall). Mehrere
    # Änderungen kurz hintereinander ergeben einen Abgleich; die eigenen Änderungen lösen höchstens einen weiteren aus,
    # der nichts mehr zu tun findet. Eine Liste, die erst nach dem Start erscheint (Cookidoo), löst ihn ebenfalls aus.
    geplant: list[CALLBACK_TYPE] = []

    @callback
    def _faellig(_jetzt: datetime) -> None:
        geplant.clear()
        entry.async_create_task(
            hass,
            koordinator.async_request_refresh(),
            f"{DOMAIN} Abgleich nach Änderung",
        )

    @callback
    def _liste_geaendert(event: Event[EventStateChangedData]) -> None:
        alt, neu = event.data["old_state"], event.data["new_state"]
        if (
            neu is None
            or (alt is not None and alt.state == neu.state)
            or hass.state is not CoreState.running
        ):
            return
        if not geplant:
            geplant.append(async_call_later(hass, SOFORT_SEKUNDEN, _faellig))

    @callback
    def _abbrechen() -> None:
        while geplant:
            geplant.pop()()

    listen = [einst[CONF_WISHLIST], einst[CONF_SHOPPING]]
    if einst.get(CONF_ZUTATEN):
        listen.append(einst[CONF_ZUTATEN])
    entry.async_on_unload(
        async_track_state_change_event(hass, listen, _liste_geaendert)
    )
    entry.async_on_unload(_abbrechen)


async def async_unload_entry(hass: HomeAssistant, entry: WunschConfigEntry) -> None:
    """Eintrag entladen; ein Abgleich, der gerade die Listen schreibt, darf das noch zu Ende bringen."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await entry.runtime_data.beenden()


async def async_migrate_entry(hass: HomeAssistant, entry: WunschConfigEntry) -> None:
    """Einträge von vor 0.14.0 (1.1): Adresse und Listen stehen nur noch in den Daten, nicht mehr in den Optionen.

    Bis 0.13 schrieb „Konfigurieren“ beides in die Optionen, dort galt es vor den Daten. Alles Übrige bleibt, auch ein
    selbst eingestelltes „intervall“.
    """
    if entry.version != 1 or entry.minor_version >= 2:
        return
    einst = {**entry.data, **entry.options}
    unique_id = listen_id(einst)
    if any(
        e.unique_id == unique_id and e.entry_id != entry.entry_id
        for e in hass.config_entries.async_entries(DOMAIN)
    ):
        unique_id = entry.unique_id or entry.entry_id
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, **{k: einst[k] for k in VERBINDUNG if k in einst}},
        options={k: v for k, v in entry.options.items() if k not in VERBINDUNG},
        unique_id=unique_id,
        minor_version=2,
    )


async def async_remove_entry(hass: HomeAssistant, entry: WunschConfigEntry) -> None:
    """Eintrag gelöscht: gespeicherte Daten und Zwischenordner mit löschen."""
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
        store = Store[dict[str, object]](hass, 1, f"{DOMAIN}.{entry.entry_id}{teil}")
        await store.async_remove()
    await hass.async_add_executor_job(
        shutil.rmtree, zwischenordner(entry.entry_id), True
    )
