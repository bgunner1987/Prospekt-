"""Einrichtung über die Oberfläche: Adresse der Angebotstabelle, Wunschliste, Einkaufsliste."""

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from . import angebotsdatei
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
    DEFAULT_INTERVAL,
    DEFAULT_MAX,
    DEFAULT_NACH_MAERKTEN,
    DEFAULT_PREFIX,
    DEFAULT_SORTIEREN,
    DEFAULT_VORRAT,
    DOMAIN,
)

VERBINDUNG = (CONF_URL, CONF_WISHLIST, CONF_SHOPPING)


def _reihenfolge_standard():
    from .logik import REIHENFOLGE_STANDARD

    return REIHENFOLGE_STANDARD


def _schema(werte, rezeptlisten=None):
    todo = selector.EntitySelector(selector.EntitySelectorConfig(domain="todo"))
    zusatz = {}
    if rezeptlisten:  # nur wenn die Cookidoo-Integration läuft: ihre Listen zur Auswahl
        zusatz[
            vol.Optional(
                CONF_REZEPTLISTEN,
                default=[
                    w
                    for w in werte.get(CONF_REZEPTLISTEN) or []
                    if w in {o["value"] for o in rezeptlisten}
                ],
            )
        ] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=rezeptlisten,
                multiple=True,
                mode=selector.SelectSelectorMode.LIST,
            )
        )
        zusatz[
            vol.Optional(CONF_VORRAT, default=werte.get(CONF_VORRAT, DEFAULT_VORRAT))
        ] = selector.TextSelector(selector.TextSelectorConfig(multiline=True))
    return vol.Schema(
        {
            vol.Required(CONF_URL, default=werte.get(CONF_URL, "")): str,
            vol.Required(
                CONF_WISHLIST, default=werte.get(CONF_WISHLIST, vol.UNDEFINED)
            ): todo,
            vol.Required(
                CONF_SHOPPING, default=werte.get(CONF_SHOPPING, vol.UNDEFINED)
            ): todo,
            vol.Optional(
                CONF_PREFIX, default=werte.get(CONF_PREFIX, DEFAULT_PREFIX)
            ): str,
            vol.Optional(
                CONF_ERGAENZEN, default=werte.get(CONF_ERGAENZEN, DEFAULT_ERGAENZEN)
            ): bool,
            vol.Optional(
                CONF_SORTIEREN, default=werte.get(CONF_SORTIEREN, DEFAULT_SORTIEREN)
            ): bool,
            vol.Optional(
                CONF_NACH_MAERKTEN,
                default=werte.get(CONF_NACH_MAERKTEN, DEFAULT_NACH_MAERKTEN),
            ): bool,
            vol.Optional(
                CONF_REIHENFOLGE,
                default=werte.get(CONF_REIHENFOLGE) or _reihenfolge_standard(),
            ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            vol.Optional(
                CONF_KI, description={"suggested_value": werte.get(CONF_KI)}
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="ai_task")),
            vol.Optional(
                CONF_ZUTATEN, description={"suggested_value": werte.get(CONF_ZUTATEN)}
            ): todo,
            vol.Optional(
                CONF_RIG_STECKDOSE,
                description={"suggested_value": werte.get(CONF_RIG_STECKDOSE)},
            ): selector.EntitySelector(selector.EntitySelectorConfig(domain="switch")),
            vol.Optional(CONF_MAX, default=werte.get(CONF_MAX, DEFAULT_MAX)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=5)
            ),
            vol.Optional(
                CONF_INTERVAL, default=werte.get(CONF_INTERVAL, DEFAULT_INTERVAL)
            ): vol.All(vol.Coerce(int), vol.Range(min=5, max=1440)),
            **zusatz,
        }
    )


async def _rezeptlisten(hass):
    """Auswahl der Cookidoo-Listen [{'value', 'label'}] oder [] ohne Cookidoo-Integration."""
    from . import cookidoo_quelle

    cookidoo = cookidoo_quelle.client(hass)
    if cookidoo is None:
        return []
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    try:
        listen = await cookidoo_quelle.sammlungen(
            cookidoo, async_get_clientsession(hass)
        )
    except Exception:  # noqa: BLE001
        return []
    return [
        {
            "value": k,
            "label": f"{n} ({len(r)} Rezepte{', Cookidoo-Sammlung' if k.startswith('cookidoo:') else ''})",
        }
        for k, n, r in listen
    ]


async def _pruefen(hass, werte):
    """Fehlerschlüssel oder None. Holt die Tabelle einmal und liest sie."""
    from .coordinator import csv_holen

    listen = [werte[CONF_WISHLIST], werte[CONF_SHOPPING]] + (
        [werte[CONF_ZUTATEN]] if werte.get(CONF_ZUTATEN) else []
    )
    if len(set(listen)) != len(listen):
        return "gleiche_liste"
    try:
        raw = await csv_holen(hass, werte[CONF_URL].strip())
    except Exception:  # noqa: BLE001 - jede Art Verbindungsfehler
        return "keine_verbindung"
    try:
        await hass.async_add_executor_job(angebotsdatei.aus_bytes, raw)
    except Exception:  # noqa: BLE001
        return "keine_tabelle"
    return None


class AngeboteWunschlisteFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        fehler = {}
        if user_input is not None:
            user_input[CONF_URL] = user_input[CONF_URL].strip()
            fehler_key = await _pruefen(self.hass, user_input)
            if fehler_key:
                fehler["base"] = fehler_key
            else:
                await self.async_set_unique_id(
                    f"{user_input[CONF_WISHLIST]}->{user_input[CONF_SHOPPING]}"
                )
                self._abort_if_unique_id_configured()
                # Verbindung (Tabelle, Listen) in data, alles Übrige in options (änderbar unter „Konfigurieren“)
                return self.async_create_entry(
                    title="Angebote-Wunschliste",
                    data={k: v for k, v in user_input.items() if k in VERBINDUNG},
                    options={
                        k: v for k, v in user_input.items() if k not in VERBINDUNG
                    },
                )
        return self.async_show_form(
            step_id="user", data_schema=_schema(user_input or {}), errors=fehler
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return Optionen()


class Optionen(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        fehler = {}
        if user_input is not None:
            user_input[CONF_URL] = user_input[CONF_URL].strip()
            fehler_key = await _pruefen(self.hass, user_input)
            if fehler_key:
                fehler["base"] = fehler_key
            else:
                user_input.setdefault(CONF_ZUTATEN, None)
                user_input.setdefault(CONF_RIG_STECKDOSE, None)
                user_input.setdefault(CONF_KI, None)
                return self.async_create_entry(title="", data=user_input)
        werte = {
            **self.config_entry.data,
            **self.config_entry.options,
            **(user_input or {}),
        }
        return self.async_show_form(
            step_id="init",
            data_schema=_schema(werte, await _rezeptlisten(self.hass)),
            errors=fehler,
        )
