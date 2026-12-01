"""Abgleich (regelmäßig und kurz nach jeder Änderung an Wunsch- oder Einkaufsliste): Angebotstabelle vom Pi holen,
Wünsche als „Wunsch: …“ auf die Einkaufsliste setzen und normale Einträge mit Angeboten ergänzen."""
from __future__ import annotations

import logging
from datetime import timedelta

import aiohttp
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import abgleich, logik
from .wunschliste import Aktion
from .const import (CONF_ERGAENZEN, CONF_INTERVAL, CONF_MAX, CONF_PREFIX, CONF_SHOPPING, CONF_URL, CONF_WISHLIST,
                    DEFAULT_ERGAENZEN, DEFAULT_INTERVAL, DEFAULT_MAX, DEFAULT_PREFIX, DOMAIN)

_LOGGER = logging.getLogger(__name__)
REIHENFOLGE = ["entfernen", "aendern", "ergaenzen", "wunsch_beschreibung", "hinzufuegen"]


async def csv_holen(hass, url):
    session = async_get_clientsession(hass)
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as antwort:
        antwort.raise_for_status()
        return await antwort.read()


class WunschKoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry):
        self.entry = entry
        einst = {**entry.data, **entry.options}
        super().__init__(hass, _LOGGER, name=DOMAIN,
                         update_interval=timedelta(minutes=int(einst.get(CONF_INTERVAL, DEFAULT_INTERVAL))))
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.store_einkauf = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.einkauf")  # ergänzte normale Einträge
        self._wb = None

    @property
    def einst(self):
        return {**self.entry.data, **self.entry.options}

    async def _eintraege(self, liste):
        antwort = await self.hass.services.async_call(
            "todo", "get_items", {"entity_id": liste, "status": ["needs_action"]}, blocking=True, return_response=True)
        return list((antwort or {}).get(liste, {}).get("items", []))

    async def _rufen(self, dienst, liste, daten):
        await self.hass.services.async_call("todo", dienst, {"entity_id": liste, **daten}, blocking=True)

    def _rechnen(self, raw, wuensche, einkauf, gedaechtnis, gedaechtnis_einkauf, einst, heute):
        if self._wb is None:
            self._wb = abgleich.Woerterbuch.laden()
        alle, aktuell = logik.angebote_lesen(raw, heute)
        regeln = {"praefix": einst.get(CONF_PREFIX, DEFAULT_PREFIX), "max_vorschlaege": int(einst.get(CONF_MAX, DEFAULT_MAX))}
        offen = {e["uid"]: e for e in einkauf}
        e_aktionen, e_neu, e_uebersicht, originale = logik.einkauf_planen(
            offen, alle, aktuell, gedaechtnis_einkauf, gedaechtnis, regeln, heute, self._wb)
        if not einst.get(CONF_ERGAENZEN, DEFAULT_ERGAENZEN):
            # ausgeschaltet: nur eigene, unveränderte Ergänzungen zurücknehmen („Butter / Kerrygold …“ -> „Butter“)
            e_aktionen = [Aktion("ergaenzen", "", text=z["original"], alt=offen[u]["summary"], uid=u)
                          for u, z in gedaechtnis_einkauf.items()
                          if u in offen and offen[u]["summary"] == z.get("geschrieben") and z.get("original")]
            e_neu, e_uebersicht = {}, []
        aktionen, neu, uebersicht = logik.planen(wuensche, offen, alle, aktuell, gedaechtnis, regeln, heute, self._wb, originale)
        return len(alle), len(aktuell), aktionen + e_aktionen, neu, uebersicht, e_neu, e_uebersicht

    async def _async_update_data(self):
        einst = self.einst
        try:
            raw = await csv_holen(self.hass, einst[CONF_URL])
        except (aiohttp.ClientError, TimeoutError) as exc:
            # Ohne Tabelle wird nichts entfernt: die Einkaufsliste bleibt, wie sie ist
            raise UpdateFailed(f"Angebotstabelle nicht abrufbar ({einst[CONF_URL]}): {exc}") from exc
        liste, wliste = einst[CONF_SHOPPING], einst[CONF_WISHLIST]
        try:
            wuensche = await self._eintraege(wliste)
            einkauf = await self._eintraege(liste)
        except HomeAssistantError as exc:
            raise UpdateFailed(f"To-do-Liste nicht lesbar: {exc}") from exc
        gedaechtnis = await self.store.async_load() or {}
        gedaechtnis_einkauf = await self.store_einkauf.async_load() or {}
        heute = dt_util.now().date()
        try:
            n_alle, n_aktuell, aktionen, neu, uebersicht, e_neu, e_uebersicht = await self.hass.async_add_executor_job(
                self._rechnen, raw, wuensche, einkauf, gedaechtnis, gedaechtnis_einkauf, einst, heute)
        except ValueError as exc:  # Tabelle unlesbar (z. B. falsche Adresse liefert HTML)
            raise UpdateFailed(f"Angebotstabelle unlesbar: {exc}") from exc
        fehler, neue = [], False
        for a in sorted(aktionen, key=lambda x: REIHENFOLGE.index(x.art)):
            try:
                if a.art == "entfernen":
                    await self._rufen("remove_item", liste, {"item": [a.uid]})
                elif a.art in ("aendern", "ergaenzen"):
                    await self._rufen("update_item", liste, {"item": a.uid, "rename": a.text})
                elif a.art == "hinzufuegen":
                    await self._rufen("add_item", liste, {"item": a.text})
                    neue = True
                _LOGGER.info("Wunschliste: %s %s", a.art, a.text or a.alt)
            except HomeAssistantError as exc:
                fehler.append(f"{a.art} {a.text or a.alt}: {exc}")
                if a.art == "ergaenzen":  # Text blieb, wie er war: beim nächsten Lauf von dort aus weiter
                    if a.uid in e_neu:
                        e_neu[a.uid]["geschrieben"] = a.alt
                elif a.art == "hinzufuegen":
                    neu[a.wunsch_uid].update(uid=None, geschrieben=None, angebote=[])
                elif a.art == "aendern":
                    neu[a.wunsch_uid].update(geschrieben=a.alt)
        if neue:  # uid der neuen Einträge nachtragen (die Liste vergibt sie)
            nach_text = {e["summary"]: e["uid"] for e in await self._eintraege(liste)}
            for z in neu.values():
                if z.get("geschrieben") and not z.get("uid") and z["geschrieben"] in nach_text:
                    z["uid"] = nach_text[z["geschrieben"]]
        await self.store.async_save(neu)
        await self.store_einkauf.async_save(e_neu)
        for f in fehler:
            _LOGGER.warning("Wunschliste: %s", f)
        return {"angebote": n_alle, "aktuell": n_aktuell, "wuensche": uebersicht, "einkaufsliste": e_uebersicht,
                "fehler": fehler, "stand": dt_util.now().isoformat(timespec="seconds")}
