"""Abgleich (regelmäßig und kurz nach jeder Änderung an Wunsch- oder Einkaufsliste): Angebotstabelle vom Pi holen,
Wünsche als „W: …“ auf die Einkaufsliste setzen und normale Einträge mit Angeboten ergänzen.

Abteilungsnummern („11. Badeschaum“): Wörterbuch und Suchbegriffe vom Rig; was dort unbekannt ist, ordnet die gewählte
KI-Aufgabe von Home Assistant (ai_task, z. B. Google Gemini) einmal zu, noch im selben Abgleich. Ändert jemand die
Nummer von Hand, gilt die künftig für diesen Eintrag. Beides steht dauerhaft in .storage/…abteilungen."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta

import aiohttp
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import abgleich, angebotsdatei, cookidoo_quelle, logik, rezepte, rigsteuerung
from .wunschliste import Aktion
from .const import (CONF_ERGAENZEN, CONF_INTERVAL, CONF_MAX, CONF_PREFIX, CONF_SHOPPING, CONF_URL, CONF_WISHLIST,
                    ALTER_PREFIX, CONF_KI, CONF_REIHENFOLGE, CONF_REZEPTLISTEN, CONF_SORTIEREN, DEFAULT_SORTIEREN, CONF_RIG_STECKDOSE, CONF_VORRAT, CONF_ZUTATEN, DEFAULT_ERGAENZEN, DEFAULT_VORRAT, DEFAULT_INTERVAL, DEFAULT_MAX, DEFAULT_PREFIX, DOMAIN, KI_PAUSE_SEKUNDEN)

_LOGGER = logging.getLogger(__name__)
REIHENFOLGE = ["entfernen", "kopie_entfernen", "aendern", "ergaenzen", "wunsch_beschreibung", "zutat_zurueck",
               "zutat_abhaken", "zutat_hoch", "hinzufuegen"]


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
        self.store_zutaten = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.zutaten")  # hochgeholte Rezeptzutaten
        self.store_rezepte = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.rezepte")  # Rezeptdetails aus Cookidoo
        self._aktuell = []
        self._rezept_aufgabe = None  # Laden der Rezepte im Hintergrund (Merkliste: einige hundert Rezepte)
        self._rezept_fehler = None
        self._preise = {}  # preisliste.csv vom Pi (Richtpreise für Gesamtkosten); bleibt bei Abruffehlern
        self._verlauf = None  # frühere Angebote (angebote.csv vom Pi) für „*“ vor Bestpreisen
        self._verlauf_zeit = 0
        self.store_rig = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.rig")  # Steckdose von uns eingeschaltet?
        self.rig = {}  # letzter Stand für den Sensor „Rig“
        self.store_abteilungen = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.abteilungen")  # von Hand / per KI
        self._ki_pause = {}  # Eintrag -> Zeit, ab der die KI wieder gefragt wird (nach Fehlern)
        self._ki_stand = {}  # letzte KI-Anfrage für den Sensor
        self._wb = None

    @property
    def einst(self):
        einst = {**self.entry.data, **self.entry.options}
        if einst.get(CONF_PREFIX) == ALTER_PREFIX:  # gewünscht: „W: “ statt „Wunsch: “; Einträge werden umbenannt
            einst[CONF_PREFIX] = DEFAULT_PREFIX
        return einst

    async def _eintraege(self, liste, status=("needs_action",)):
        antwort = await self.hass.services.async_call(
            "todo", "get_items", {"entity_id": liste, "status": list(status)}, blocking=True, return_response=True)
        return list((antwort or {}).get(liste, {}).get("items", []))

    async def _rufen(self, dienst, liste, daten):
        await self.hass.services.async_call("todo", dienst, {"entity_id": liste, **daten}, blocking=True)

    def _rechnen(self, raw, wuensche, einkauf, gedaechtnis, gedaechtnis_einkauf, einst, heute, zutaten=None,
                 einkauf_alle=None, gedaechtnis_zutaten=None, zuordnungen=None):
        if self._wb is None:
            self._wb = abgleich.Woerterbuch.laden()
        alle, aktuell = logik.angebote_lesen(raw, heute)
        regeln = {"praefix": einst.get(CONF_PREFIX, DEFAULT_PREFIX), "max_vorschlaege": int(einst.get(CONF_MAX, DEFAULT_MAX))}
        offen = {e["uid"]: e for e in einkauf}
        verlauf = self._verlauf
        reihenfolge = (logik.Sortierung(logik.reihenfolge_lesen(einst.get(CONF_REIHENFOLGE) or logik.REIHENFOLGE_STANDARD),
                                        zuordnungen) if einst.get(CONF_SORTIEREN, DEFAULT_SORTIEREN) else None)
        e_aktionen, e_neu, e_uebersicht, originale = logik.einkauf_planen(
            offen, alle, aktuell, gedaechtnis_einkauf, gedaechtnis, regeln, heute, self._wb, verlauf, reihenfolge)
        if not einst.get(CONF_ERGAENZEN, DEFAULT_ERGAENZEN):
            # ausgeschaltet: nur eigene, unveränderte Ergänzungen zurücknehmen („Butter / Kerrygold …“ -> „Butter“)
            e_aktionen = [Aktion("ergaenzen", "", text=z["original"], alt=offen[u]["summary"], uid=u)
                          for u, z in gedaechtnis_einkauf.items()
                          if u in offen and offen[u]["summary"] == z.get("geschrieben") and z.get("original")]
            e_neu, e_uebersicht = {}, []
        z_aktionen, z_neu, z_uebersicht = [], dict(gedaechtnis_zutaten or {}), []
        if zutaten is not None and einst.get(CONF_ERGAENZEN, DEFAULT_ERGAENZEN):
            z_aktionen, z_neu, z_uebersicht = logik.zutaten_planen(
                zutaten, {e["uid"]: e for e in einkauf_alle or einkauf}, originale, gedaechtnis_zutaten or {}, alle, aktuell,
                regeln, heute, self._wb, verlauf, reihenfolge)
        aktionen, neu, uebersicht = logik.planen(wuensche, offen, alle, aktuell, gedaechtnis, regeln, heute, self._wb, originale,
                                                 verlauf, reihenfolge)
        self._aktuell = aktuell
        return (len(alle), len(aktuell), aktionen + e_aktionen + z_aktionen, neu, uebersicht, e_neu, e_uebersicht, z_neu,
                z_uebersicht, reihenfolge)

    async def _ki_einordnen(self, ki, sortierung):
        """Unbekannte Einträge (sonst „Sonstiges“) von der KI-Aufgabe einer Abteilung zuordnen lassen.
        Liefert {schlüssel: {'abteilung', 'quelle': 'ki'}}; Fehler halten den Abgleich nicht auf."""
        jetzt = time.time()
        offen = [(k, t) for k, t in sortierung.offen.items() if self._ki_pause.get(k, 0) <= jetzt][:logik.KI_JE_ANFRAGE]
        if not offen:
            return {}
        texte = [t for _, t in offen]
        try:
            async with asyncio.timeout(90):
                antwort = await self.hass.services.async_call(
                    "ai_task", "generate_data", {**logik.ki_anfrage(texte, sortierung.reihenfolge), "entity_id": ki},
                    blocking=True, return_response=True)
        except Exception as exc:  # noqa: BLE001 – KI nicht erreichbar, Kontingent, falsche Antwort: später noch einmal
            for k, _ in offen:
                self._ki_pause[k] = jetzt + KI_PAUSE_SEKUNDEN
            self._ki_stand = {"fehler": f"{type(exc).__name__}: {exc}", "zeit": dt_util.now().isoformat(timespec="seconds")}
            _LOGGER.warning("Abteilungen per KI (%s) nicht ermittelt: %s", ki, exc)
            return {}
        ergebnis = logik.ki_antwort(texte, (antwort or {}).get("data"))
        neu = {}
        for k, t in offen:
            if t in ergebnis:
                neu[k] = {"abteilung": ergebnis[t], "quelle": "ki"}
            else:
                self._ki_pause[k] = jetzt + KI_PAUSE_SEKUNDEN
        self._ki_stand = {"fehler": None, "zeit": dt_util.now().isoformat(timespec="seconds"),
                          "zuletzt": {t: ergebnis.get(t) for t in texte}}
        _LOGGER.info("Abteilungen per KI: %s", {t: ergebnis.get(t) for t in texte})
        return neu

    async def _async_update_data(self):
        einst = self.einst
        try:
            raw = await csv_holen(self.hass, einst[CONF_URL])
        except (aiohttp.ClientError, TimeoutError) as exc:
            # Ohne Tabelle wird nichts entfernt: die Einkaufsliste bleibt, wie sie ist
            raise UpdateFailed(f"Angebotstabelle nicht abrufbar ({einst[CONF_URL]}): {exc}") from exc
        liste, wliste, zliste = einst[CONF_SHOPPING], einst[CONF_WISHLIST], einst.get(CONF_ZUTATEN) or None
        zutaten = einkauf_alle = None
        try:
            wuensche = await self._eintraege(wliste)
            einkauf_alle = await self._eintraege(liste, ("needs_action", "completed"))
            einkauf = [e for e in einkauf_alle if e.get("status") == "needs_action"]
        except HomeAssistantError as exc:
            raise UpdateFailed(f"To-do-Liste nicht lesbar: {exc}") from exc
        if zliste:
            try:
                zutaten = await self._eintraege(zliste, ("needs_action", "completed"))
            except HomeAssistantError as exc:  # Zutatenliste ist Zusatz: Rest läuft weiter
                _LOGGER.warning("Zutatenliste %s nicht lesbar: %s", zliste, exc)
        try:  # Preisliste neben der Angebotstabelle (Angebotsfinder ab 0.9.15): Bestpreise „*“, Gesamtkosten von Rezepten
            roh = await csv_holen(self.hass, einst[CONF_URL].rsplit("/", 1)[0] + "/preisliste.csv")
            self._preise = await self.hass.async_add_executor_job(rezepte.preisliste_lesen, roh)
        except Exception as exc:  # noqa: BLE001 – ohne Preisliste fehlen nur Sternchen und Gesamtkosten
            _LOGGER.debug("Preisliste nicht abrufbar: %s", exc)
        if time.time() - self._verlauf_zeit > 6 * 3600:  # Angebotsdatenbank des Pi höchstens alle 6 Stunden holen
            try:
                roh = await csv_holen(self.hass, einst[CONF_URL].rsplit("/", 1)[0] + "/angebote.csv")
                alte = await self.hass.async_add_executor_job(angebotsdatei.aus_bytes, roh, "angebote.csv")
                self._verlauf = logik.Verlauf(alte)
                self._verlauf_zeit = time.time()
            except Exception as exc:  # noqa: BLE001 – ohne Verlauf fehlen nur die Sternchen; in 30 Minuten noch einmal
                _LOGGER.debug("Angebotsdatenbank nicht abrufbar: %s", exc)
                self._verlauf_zeit = time.time() - 6 * 3600 + 1800
        gedaechtnis = await self.store.async_load() or {}
        gedaechtnis_einkauf = await self.store_einkauf.async_load() or {}
        gedaechtnis_zutaten = await self.store_zutaten.async_load() or {}
        zuordnungen = await self.store_abteilungen.async_load() or {}
        heute = dt_util.now().date()
        try:
            ergebnis = await self.hass.async_add_executor_job(
                self._rechnen, raw, wuensche, einkauf, gedaechtnis, gedaechtnis_einkauf, einst, heute, zutaten,
                einkauf_alle, gedaechtnis_zutaten, zuordnungen)
            sortierung = ergebnis[-1]
            ki_neu = {}
            if sortierung and sortierung.offen and einst.get(CONF_KI):
                ki_neu = await self._ki_einordnen(einst[CONF_KI], sortierung)
            if ki_neu:  # gleich mit den neuen Abteilungen rechnen: „Badeschaum“ wird direkt zu „11. Badeschaum“
                ergebnis = await self.hass.async_add_executor_job(
                    self._rechnen, raw, wuensche, einkauf, gedaechtnis, gedaechtnis_einkauf, einst, heute, zutaten,
                    einkauf_alle, gedaechtnis_zutaten, {**sortierung.zuordnungen, **ki_neu})
                sortierung = ergebnis[-1]
        except ValueError as exc:  # Tabelle unlesbar (z. B. falsche Adresse liefert HTML)
            raise UpdateFailed(f"Angebotstabelle unlesbar: {exc}") from exc
        n_alle, n_aktuell, aktionen, neu, uebersicht, e_neu, e_uebersicht, z_neu, z_uebersicht = ergebnis[:-1]
        if sortierung and sortierung.zuordnungen != zuordnungen:
            await self.store_abteilungen.async_save(sortierung.zuordnungen)
        for k, z in (sortierung.gelernt if sortierung else {}).items():
            _LOGGER.info("Abteilung von Hand: %s -> %s", k, z["abteilung"])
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
                elif a.art == "kopie_entfernen":
                    await self._rufen("remove_item", liste, {"item": [a.uid]})
                elif a.art == "zutat_hoch":
                    await self._rufen("add_item", liste, {"item": a.text})
                    neue = True
                    try:  # Zutat abhaken, damit sie nicht doppelt dasteht
                        await self._rufen("update_item", zliste, {"item": a.uid, "status": "completed"})
                    except HomeAssistantError as exc:
                        z_neu[a.wunsch_uid]["abhaken_offen"] = True
                        fehler.append(f"Zutat abhaken {a.alt}: {exc}")
                elif a.art in ("zutat_abhaken", "zutat_zurueck"):
                    status = "completed" if a.art == "zutat_abhaken" else "needs_action"
                    await self._rufen("update_item", zliste, {"item": a.uid, "status": status})
                _LOGGER.info("Wunschliste: %s %s", a.art, a.text or a.alt)
            except HomeAssistantError as exc:
                fehler.append(f"{a.art} {a.text or a.alt}: {exc}")
                if a.art == "ergaenzen":  # Text blieb, wie er war: beim nächsten Lauf von dort aus weiter
                    if a.uid in e_neu:
                        e_neu[a.uid]["geschrieben"] = a.alt
                elif a.art == "zutat_hoch":  # nicht angelegt: beim nächsten Lauf erneut versuchen
                    z_neu.pop(a.wunsch_uid, None)
                elif a.art == "zutat_abhaken":
                    z_neu[a.wunsch_uid]["abhaken_offen"] = True
                elif a.art == "hinzufuegen":
                    neu[a.wunsch_uid].update(uid=None, geschrieben=None, angebote=[])
                elif a.art == "aendern":
                    neu[a.wunsch_uid].update(geschrieben=a.alt)
        if neue:  # uid der neuen Einträge nachtragen (die Liste vergibt sie)
            nach_text = {e["summary"]: e["uid"] for e in await self._eintraege(liste)}
            for z in neu.values():
                if z.get("geschrieben") and not z.get("uid") and z["geschrieben"] in nach_text:
                    z["uid"] = nach_text[z["geschrieben"]]
            for z in z_neu.values():
                if z.get("text") and not z.get("uid") and z["text"] in nach_text:
                    z["uid"] = nach_text[z["text"]]
        await self.store.async_save(neu)
        await self.store_einkauf.async_save(e_neu)
        await self.store_zutaten.async_save(z_neu)
        for f in fehler:
            _LOGGER.warning("Wunschliste: %s", f)
        rezept_daten = await self._rezeptvorschlaege(einst, heute)
        zuordnungen = sortierung.zuordnungen if sortierung else zuordnungen
        abteilungen = {"von_hand": sum(1 for z in zuordnungen.values() if z.get("quelle") == "hand"),
                       "per_ki": sum(1 for z in zuordnungen.values() if z.get("quelle") == "ki"),
                       "ohne_abteilung": sorted((sortierung.offen if sortierung else {}).values()),
                       "ki": einst.get(CONF_KI), **self._ki_stand}
        return {"angebote": n_alle, "aktuell": n_aktuell, "wuensche": uebersicht, "einkaufsliste": e_uebersicht,
                "zutaten": z_uebersicht, "abteilungen": abteilungen, **rezept_daten,
                "fehler": fehler, "stand": dt_util.now().isoformat(timespec="seconds")}

    async def _rezeptvorschlaege(self, einst, heute):
        """Rezepte der gewählten Cookidoo-Listen nach den Angeboten bewerten (Zusatz: Fehler halten nichts auf).
        Die Rezepte selbst lädt eine Hintergrundaufgabe (beim ersten Mal einige Minuten); bis dahin und bei Fehlern
        gelten die gespeicherten."""
        auswahl = list(einst.get(CONF_REZEPTLISTEN) or [])
        if not auswahl:
            return {}
        zwischenspeicher = await self.store_rezepte.async_load() or {}
        cookidoo = cookidoo_quelle.client(self.hass)
        laedt = False
        if cookidoo is None:
            self._rezept_fehler = "Cookidoo-Integration nicht eingerichtet oder nicht geladen"
        elif not cookidoo_quelle.ist_frisch(zwischenspeicher, auswahl):
            if self._rezept_aufgabe is None or self._rezept_aufgabe.done():
                self._rezept_aufgabe = self.hass.async_create_background_task(
                    self._rezepte_laden(cookidoo, auswahl, zwischenspeicher), f"{DOMAIN}_rezepte")
            laedt = True
        liste = cookidoo_quelle.aus_zwischenspeicher(zwischenspeicher)
        vorrat = rezepte.vorrat_lesen(einst.get(CONF_VORRAT, DEFAULT_VORRAT))
        preise = self._preise  # im Abgleich eben geholt
        vorschlaege = await self.hass.async_add_executor_job(
            lambda: rezepte.bewerten(liste, self._aktuell, heute, self._wb, vorrat=vorrat, preise=preise,
                                     verlauf=self._verlauf))
        return {"rezepte": vorschlaege, "rezepte_gesamt": len(liste), "rezepte_fehler": self._rezept_fehler,
                "rezepte_laden": laedt}

    async def _rezepte_laden(self, cookidoo, auswahl, zwischenspeicher):
        from homeassistant.helpers.aiohttp_client import async_get_clientsession
        try:
            _, neu = await cookidoo_quelle.rezepte_laden(cookidoo, auswahl, zwischenspeicher,
                                                         session=async_get_clientsession(self.hass))
            await self.store_rezepte.async_save(neu)
            self._rezept_fehler = None
        except Exception as exc:  # noqa: BLE001 – Cookidoo nicht erreichbar: gespeicherte Rezepte bleiben
            self._rezept_fehler = f"Cookidoo: {exc}"
            _LOGGER.warning("Rezeptvorschläge: %s", self._rezept_fehler)
            # nicht sofort wieder versuchen, aber nach etwa einer Stunde; gespeicherte Rezepte bleiben
            nochmal = time.time() - (cookidoo_quelle.NEU_LADEN_STUNDEN - 1) * 3600
            await self.store_rezepte.async_save(dict(zwischenspeicher, auswahl=sorted(auswahl), zeit=nochmal))
        await self.async_request_refresh()

    async def rig_pruefen(self, _jetzt=None):
        """Steckdose des Rigs nach dem Stand des Pi schalten (alle RIG_TAKT_SEKUNDEN)."""
        einst = self.einst
        steckdose = einst.get(CONF_RIG_STECKDOSE)
        if not steckdose:
            return
        gemerkt = await self.store_rig.async_load() or {}
        try:
            roh = await csv_holen(self.hass, einst[CONF_URL].rsplit("/", 1)[0] + "/rig-strom.json")
            import json
            pi = json.loads(roh.decode("utf-8") or "{}")
        except Exception as exc:  # noqa: BLE001 – Pi nicht erreichbar: nichts schalten
            self.rig = dict(self.rig, fehler=f"Pi nicht erreichbar: {exc}")
            self.async_update_listeners()
            return
        zustand = self.hass.states.get(steckdose)
        an = zustand is not None and zustand.state == "on"
        aktion, von_uns, text, zyklus = rigsteuerung.entscheiden(pi, an, bool(gemerkt.get("von_uns")), time.time(),
                                                                 gemerkt.get("zyklus"))
        fehler = None
        if aktion:
            try:
                await self.hass.services.async_call("switch", "turn_on" if aktion == "an" else "turn_off",
                                                    {"entity_id": steckdose}, blocking=True)
                _LOGGER.info("Rig: %s", text)
            except HomeAssistantError as exc:  # nicht geschaltet: beim nächsten Takt noch einmal von vorn
                fehler, von_uns, zyklus = f"Steckdose nicht geschaltet: {exc}", bool(gemerkt.get("von_uns")), gemerkt.get("zyklus")
        if von_uns != bool(gemerkt.get("von_uns")) or (zyklus or {}) != (gemerkt.get("zyklus") or {}):
            await self.store_rig.async_save({"von_uns": von_uns, "zyklus": zyklus, "zeit": time.time()})
        self.rig = {"phase": rigsteuerung.PHASEN.get(pi.get("phase"), pi.get("phase") or "aus"), "text": text,
                    "bedarf": bool(pi.get("bedarf")), "heruntergefahren": pi.get("heruntergefahren"),
                    "steckdose": "an" if (aktion == "an" or (an and aktion != "aus")) else "aus",
                    "von_uns_eingeschaltet": von_uns, "fehler": fehler, "stand": dt_util.now().isoformat(timespec="seconds")}
        self.async_update_listeners()
