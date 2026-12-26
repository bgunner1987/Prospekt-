"""Einrichtung über die Oberfläche: Adresse der Angebotstabelle, Wunschliste, Einkaufsliste und Optionen."""

from collections.abc import Mapping
import csv
import logging
from typing import Any, override

import aiohttp
import probatio

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from . import angebotsdatei, cookidoo_quelle
from .const import (
    CONF_ERGAENZEN,
    CONF_INTERVAL,
    CONF_KI,
    CONF_MAX,
    CONF_NACH_MAERKTEN,
    CONF_PREFIX,
    CONF_REIHENFOLGE,
    CONF_REZEPTLISTEN,
    CONF_RIG_STECKDOSE,
    CONF_SHOPPING,
    CONF_SORTIEREN,
    CONF_URL,
    CONF_VORRAT,
    CONF_WISHLIST,
    CONF_ZUTATEN,
    DEFAULT_ERGAENZEN,
    DEFAULT_MAX,
    DEFAULT_NACH_MAERKTEN,
    DEFAULT_PREFIX,
    DEFAULT_SORTIEREN,
    DEFAULT_VORRAT,
    DOMAIN,
    VERBINDUNG,
    listen_id,
)
from .coordinator import WunschConfigEntry, neue_einkaufsliste, tabelle_holen
from .logik import REIHENFOLGE_STANDARD

_LOGGER = logging.getLogger(__name__)
TODO = EntitySelector(EntitySelectorConfig(domain="todo"))
MEHRZEILIG = TextSelector(TextSelectorConfig(multiline=True))


def _verbindung_felder(werte: Mapping[str, Any]) -> dict[Any, Any]:
    """Felder für Angebotstabelle und Listen (Einrichten und Neu konfigurieren)."""
    return {
        probatio.Required(CONF_URL, default=werte.get(CONF_URL, "")): str,
        probatio.Required(
            CONF_WISHLIST, default=werte.get(CONF_WISHLIST, probatio.UNDEFINED)
        ): TODO,
        probatio.Required(
            CONF_SHOPPING, default=werte.get(CONF_SHOPPING, probatio.UNDEFINED)
        ): TODO,
    }


def _options_felder(werte: Mapping[str, Any]) -> dict[Any, Any]:
    """Felder, die auch unter „Konfigurieren“ stehen."""
    return {
        probatio.Optional(
            CONF_PREFIX, default=werte.get(CONF_PREFIX, DEFAULT_PREFIX)
        ): str,
        probatio.Optional(
            CONF_ERGAENZEN, default=werte.get(CONF_ERGAENZEN, DEFAULT_ERGAENZEN)
        ): bool,
        probatio.Optional(
            CONF_SORTIEREN, default=werte.get(CONF_SORTIEREN, DEFAULT_SORTIEREN)
        ): bool,
        probatio.Optional(
            CONF_NACH_MAERKTEN,
            default=werte.get(CONF_NACH_MAERKTEN, DEFAULT_NACH_MAERKTEN),
        ): bool,
        probatio.Optional(
            CONF_REIHENFOLGE,
            default=werte.get(CONF_REIHENFOLGE) or REIHENFOLGE_STANDARD,
        ): MEHRZEILIG,
        probatio.Optional(
            CONF_KI, description={"suggested_value": werte.get(CONF_KI)}
        ): EntitySelector(EntitySelectorConfig(domain="ai_task")),
        probatio.Optional(
            CONF_ZUTATEN, description={"suggested_value": werte.get(CONF_ZUTATEN)}
        ): TODO,
        probatio.Optional(
            CONF_RIG_STECKDOSE,
            description={"suggested_value": werte.get(CONF_RIG_STECKDOSE)},
        ): EntitySelector(EntitySelectorConfig(domain="switch")),
        probatio.Optional(
            CONF_MAX, default=werte.get(CONF_MAX, DEFAULT_MAX)
        ): probatio.All(probatio.Coerce(int), probatio.Range(min=1, max=5)),
    }


def _rezept_felder(
    werte: Mapping[str, Any], listen: list[SelectOptionDict]
) -> dict[Any, Any]:
    """Felder für Rezeptvorschläge (nur mit Cookidoo-Integration)."""
    gewaehlt = list(werte.get(CONF_REZEPTLISTEN) or [])
    # Gewählte Listen, die Cookidoo gerade nicht liefert, bleiben gewählt, bis man sie selbst abwählt
    bekannt = {o["value"] for o in listen}
    listen = listen + [
        SelectOptionDict(value=w, label=f"{w} (zurzeit nicht lesbar)")
        for w in gewaehlt
        if w not in bekannt
    ]
    return {
        probatio.Optional(CONF_REZEPTLISTEN, default=gewaehlt): SelectSelector(
            SelectSelectorConfig(
                options=listen, multiple=True, mode=SelectSelectorMode.LIST
            )
        ),
        probatio.Optional(
            CONF_VORRAT, default=werte.get(CONF_VORRAT, DEFAULT_VORRAT)
        ): MEHRZEILIG,
    }


async def _rezeptlisten(hass: HomeAssistant) -> list[SelectOptionDict]:
    """Cookidoo-Listen zur Auswahl; leer ohne Cookidoo-Integration."""
    cookidoo = cookidoo_quelle.client(hass)
    if cookidoo is None:
        return []
    return [
        SelectOptionDict(
            value=k,
            label=f"{n} ({len(r)} Rezepte{', Cookidoo-Sammlung' if k.startswith('cookidoo:') else ''})",
        )
        for k, n, r in await cookidoo_quelle.sammlungen(
            cookidoo, async_get_clientsession(hass)
        )
    ]


def _listen_verschieden(werte: Mapping[str, Any]) -> bool:
    """Sind Wunsch-, Einkaufs- und (falls gewählt) Zutatenliste drei verschiedene Listen?"""
    listen = [
        werte[feld]
        for feld in (CONF_WISHLIST, CONF_SHOPPING, CONF_ZUTATEN)
        if werte.get(feld)
    ]
    return len(set(listen)) == len(listen)


async def _pruefen(hass: HomeAssistant, werte: Mapping[str, Any]) -> dict[str, str]:
    """Listen verschieden, Tabelle erreichbar und lesbar? Liefert die Fehler für das Formular."""
    if not _listen_verschieden(werte):
        return {"base": "gleiche_liste"}
    try:
        raw = await tabelle_holen(hass, werte[CONF_URL])
        await hass.async_add_executor_job(angebotsdatei.aus_bytes, raw)
    except aiohttp.ClientError, TimeoutError:
        return {"base": "keine_verbindung"}
    except ValueError, csv.Error:
        return {"base": "keine_tabelle"}
    except Exception:
        _LOGGER.exception("Unerwarteter Fehler beim Prüfen der Angebotstabelle")
        return {"base": "unknown"}
    return {}


class AngeboteWunschlisteFlow(ConfigFlow, domain=DOMAIN):
    """Einrichten und neu konfigurieren."""

    VERSION = 1
    MINOR_VERSION = 2

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: WunschConfigEntry) -> Optionen:
        """Dialog „Konfigurieren“."""
        return Optionen()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Einrichten: Angebotstabelle, Listen und die wichtigsten Optionen."""
        fehler: dict[str, str] = {}
        if user_input is not None:
            user_input = {**user_input, CONF_URL: user_input[CONF_URL].strip()}
            await self.async_set_unique_id(listen_id(user_input))
            self._abort_if_unique_id_configured()
            fehler = await _pruefen(self.hass, user_input)
            if not fehler:
                return self.async_create_entry(
                    title="Angebote-Wunschliste",
                    data={k: v for k, v in user_input.items() if k in VERBINDUNG},
                    options={
                        k: v for k, v in user_input.items() if k not in VERBINDUNG
                    },
                )
        werte = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(
                {**_verbindung_felder(werte), **_options_felder(werte)}
            ),
            errors=fehler,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Neu konfigurieren: andere Adresse oder andere Listen, alles Gelernte bleibt."""
        entry: WunschConfigEntry = self._get_reconfigure_entry()
        fehler: dict[str, str] = {}
        if user_input is not None:
            user_input = {**user_input, CONF_URL: user_input[CONF_URL].strip()}
            unique_id = listen_id(user_input)
            await self.async_set_unique_id(unique_id)
            if unique_id != entry.unique_id:
                self._abort_if_unique_id_configured()
            fehler = await _pruefen(self.hass, {**entry.options, **user_input})
            if not fehler:
                if user_input[CONF_SHOPPING] != entry.data[CONF_SHOPPING]:
                    await self.hass.config_entries.async_unload(entry.entry_id)
                    await neue_einkaufsliste(self.hass, entry.entry_id)
                return self.async_update_reload_and_abort(
                    entry, unique_id=unique_id, data_updates=user_input
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=probatio.Schema(_verbindung_felder(user_input or entry.data)),
            errors=fehler,
        )


class Optionen(OptionsFlowWithReload):
    """Alles außer Angebotstabelle und Listen."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Optionen ändern; der Eintrag lädt danach neu."""
        bisher = self.config_entry.options
        fehler: dict[str, str] = {}
        if user_input is not None:
            if _listen_verschieden({**self.config_entry.data, **user_input}):
                # was das Formular nicht zeigt, bleibt: ein früher eingestelltes Intervall und die Rezeptlisten,
                # solange die Cookidoo-Integration gerade nicht läuft
                behalten = {
                    k: bisher[k]
                    for k in (CONF_INTERVAL, CONF_REZEPTLISTEN, CONF_VORRAT)
                    if k in bisher
                }
                leer = dict.fromkeys((CONF_ZUTATEN, CONF_RIG_STECKDOSE, CONF_KI))
                return self.async_create_entry(data={**leer, **behalten, **user_input})
            fehler = {"base": "gleiche_liste"}
        werte = {**bisher, **(user_input or {})}
        felder = _options_felder(werte)
        if listen := await _rezeptlisten(self.hass):
            felder.update(_rezept_felder(werte, listen))
        return self.async_show_form(
            step_id="init", data_schema=probatio.Schema(felder), errors=fehler
        )
