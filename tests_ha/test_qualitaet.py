"""Neu konfigurieren, Optionen, Umstellung alter Einträge, Reparaturhinweise, Diagnose, Märkte und Rechenprozess
(Integration Quality Scale: Gold und Platinum)."""
import asyncio
import datetime
import inspect
import json
import os
import pickle
import runpy
import subprocess
import sys
import types
from datetime import timedelta
from io import BytesIO, TextIOWrapper
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.todo import DOMAIN as TODO
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry

from custom_components.angebote_wunschliste import cookidoo_quelle, logik, rechenkern, rechner as rechner_modul
from custom_components.angebote_wunschliste.const import DOMAIN
from custom_components.angebote_wunschliste.coordinator import WunschKoordinator
from custom_components.angebote_wunschliste.rechner import Rechner, zwischenordner

import test_integration
import test_start_und_schreiben
from test_integration import CSV, KOPF, URL, einrichten, eintraege, listen, optionen, wuensche
from test_start_und_schreiben import SENSOR, eintrag, spaeter

MARKT_SENSOR = "sensor.angebote_wunschliste_einkauf_nach_markten"
NEBEN = URL.rsplit("/", 1)[0]


async def abgleichen(hass):
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()


async def neue_liste(hass, name, key):
    e = MockConfigEntry(domain="local_todo", data={"todo_list_name": name, "storage_key": key})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return e


# ---------------------------------------------------------------- Neu konfigurieren und Optionen

async def neu_konfigurieren(hass, entry):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_RECONFIGURE,
                                                                      "entry_id": entry.entry_id})


async def test_reconfigure_recovers_from_errors_and_keeps_options_and_entities(hass, aioclient_mock):
    await listen(hass)
    await neue_liste(hass, "Neue Einkaufsliste", "neue_einkaufsliste")
    await wuensche(hass, "M&M's", "Tamagotchi")
    entry = await einrichten(hass, aioclient_mock)
    await optionen(hass, entry, {"zutatenliste": "todo.zutaten", "max_vorschlaege": 4})
    await hass.services.async_call(TODO, "update_item", {  # schon gekauft: bleibt auch auf der neuen Liste erledigt
        "entity_id": "todo.einkaufsliste", "item": "W: Tamagotchi / Penny 14,99 (unsicher)", "status": "completed"}, blocking=True)
    await abgleichen(hass)
    vorher = dict(entry.options)
    ids = {e.entity_id: e.unique_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    neue_url = "http://pi.local:45745/anderer/angebotstabelle.csv"
    werte = {"url": f" {neue_url} ", "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.neue_einkaufsliste"}
    r = await neu_konfigurieren(hass, entry)
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "reconfigure"
    for antwort, fehler, aenderung in (({"status": 404}, "keine_verbindung", {}),
                                       ({"exc": TimeoutError()}, "keine_verbindung", {}),
                                       ({"content": b""}, "keine_tabelle", {}),
                                       ({"exc": RuntimeError("unerwartet")}, "unknown", {}),
                                       ({"content": CSV}, "gleiche_liste", {"einkaufsliste": "todo.zutaten"})):
        aioclient_mock.clear_requests()
        aioclient_mock.get(neue_url, **antwort)
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {**werte, **aenderung})
        assert r["type"] is FlowResultType.FORM and r["errors"] == {"base": fehler}
    assert entry.data["url"] == URL                                      # bis hierher nichts geändert
    r = await hass.config_entries.flow.async_configure(r["flow_id"], werte)
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert dict(entry.data) == {**werte, "url": neue_url} and dict(entry.options) == vorher
    assert entry.unique_id == "todo.wunschliste->todo.neue_einkaufsliste" and entry.state is ConfigEntryState.LOADED
    assert await eintraege(hass, "todo.neue_einkaufsliste") == ["W: M&M's / Peanut Penny 1,99"]  # gleich abgeglichen
    assert ids == {e.entity_id: e.unique_id
                   for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}


async def test_reconfigure_same_lists_and_lists_of_another_entry(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    anderer = eintrag(hass, einkauf="todo.zutaten")
    werte = dict(entry.data)
    r = await neu_konfigurieren(hass, entry)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {**werte, "einkaufsliste": "todo.zutaten"})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "already_configured"
    r = await neu_konfigurieren(hass, entry)                         # nur neu geprüft: gleiche Listen sind erlaubt
    r = await hass.config_entries.flow.async_configure(r["flow_id"], werte)
    assert r["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert dict(entry.data) == werte and anderer.unique_id == "todo.wunschliste->todo.zutaten"


async def test_user_flow_reports_unexpected_error_and_can_be_finished(hass, aioclient_mock):
    await listen(hass)
    aioclient_mock.get(URL, exc=RuntimeError("unerwartet"))
    werte = {"url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"}
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], werte)
    assert r["errors"] == {"base": "unknown"}
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], werte)
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_stored_interval_is_kept_but_no_longer_offered(hass, aioclient_mock):
    await listen(hass)
    aioclient_mock.get(URL, content=CSV)
    e = eintrag(hass, intervall=60)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert e.runtime_data.update_interval == timedelta(minutes=60)
    r = await hass.config_entries.options.async_init(e.entry_id)
    felder = {str(k) for k in r["data_schema"].schema}
    assert not felder & {"intervall", "url", "wunschliste", "einkaufsliste"}
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"max_vorschlaege": 1})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert e.options["intervall"] == 60 and e.options["max_vorschlaege"] == 1
    assert e.runtime_data.update_interval == timedelta(minutes=60)      # auch nach dem Speichern der Optionen
    neu = await einrichten_neu(hass, aioclient_mock)
    assert "intervall" not in {**neu.data, **neu.options}
    assert neu.runtime_data.update_interval == timedelta(minutes=15)


async def einrichten_neu(hass, aioclient_mock):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert "intervall" not in {str(k) for k in r["data_schema"].schema}
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.zutaten"})
    await hass.async_block_till_done()
    return r["result"]


async def test_chosen_recipe_lists_survive_when_cookidoo_is_not_available(hass, aioclient_mock):
    """Bis 0.13 löschte „Konfigurieren“ die gewählten Rezeptlisten, wenn Cookidoo gerade nicht lief."""
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    await optionen(hass, entry, {"rezeptlisten": ["merkliste", "eigen:alt"], "vorrat": "Salz"})
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"max_vorschlaege": 3})
    await hass.async_block_till_done()
    assert entry.options["rezeptlisten"] == ["merkliste", "eigen:alt"] and entry.options["vorrat"] == "Salz"
    # Cookidoo wieder da, eine Liste fehlt dort: bleibt gewählt, lässt sich aber abwählen
    c = MockConfigEntry(domain="cookidoo", data={})
    c.add_to_hass(hass)
    c.runtime_data = types.SimpleNamespace(cookidoo=object())
    with patch.object(cookidoo_quelle, "sammlungen", AsyncMock(return_value=[("merkliste", "Merkliste", ["r1"]),
                                                                             ("cookidoo:x", "Winter", [])])):
        r = await hass.config_entries.options.async_init(entry.entry_id)
        feld = next(k for k in r["data_schema"].schema if k == "rezeptlisten")
        auswahl = {o["value"]: o["label"] for o in r["data_schema"].schema[feld].config["options"]}
        assert feld.default() == ["merkliste", "eigen:alt"]
        assert auswahl == {"merkliste": "Merkliste (1 Rezepte)", "cookidoo:x": "Winter (0 Rezepte, Cookidoo-Sammlung)",
                           "eigen:alt": "eigen:alt (zurzeit nicht lesbar)"}
        r = await hass.config_entries.options.async_configure(r["flow_id"], {"rezeptlisten": []})
    await hass.async_block_till_done()
    assert entry.options["rezeptlisten"] == []


# ---------------------------------------------------------------- Einträge von vor 0.14.0

async def test_old_entry_is_migrated_without_changing_ids(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    aioclient_mock.get(URL, content=CSV)
    # bis 0.13 schrieb „Konfigurieren“ Adresse und Listen in die Optionen; dort galten sie vor den Daten
    e = MockConfigEntry(domain=DOMAIN, title="Angebote-Wunschliste", unique_id="todo.wunschliste->todo.alt", version=1,
                        minor_version=1,
                        data={"url": "http://alt/angebotstabelle.csv", "wunschliste": "todo.wunschliste",
                              "einkaufsliste": "todo.alt"},
                        options={"url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste",
                                 "intervall": 30, "sortieren": False, "nach_maerkten": False, "praefix": "Wunsch: "})
    e.add_to_hass(hass)
    alt = er.async_get(hass).async_get_or_create("sensor", DOMAIN, f"{e.entry_id}_wuensche_im_angebot", config_entry=e,
                                                 suggested_object_id="mein_name")
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert (e.version, e.minor_version, e.unique_id) == (1, 2, "todo.wunschliste->todo.einkaufsliste")
    assert dict(e.data) == {"url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"}
    assert dict(e.options) == {"intervall": 30, "sortieren": False, "nach_maerkten": False, "praefix": "Wunsch: "}
    assert e.runtime_data.update_interval == timedelta(minutes=30)
    assert await eintraege(hass, "todo.einkaufsliste") == ["W: M&M's / Peanut Penny 1,99"]
    assert hass.states.get(alt.entity_id).state == "1"                   # gleiche Entität wie vorher


async def test_migration_keeps_unique_id_when_another_entry_owns_the_lists(hass, aioclient_mock):
    await listen(hass)
    aioclient_mock.get(URL, content=CSV)
    eintrag(hass)
    doppelt = MockConfigEntry(domain=DOMAIN, unique_id="alt", version=1, minor_version=1,
                              data={"url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.zutaten"},
                              options={"einkaufsliste": "todo.einkaufsliste"})
    doppelt.add_to_hass(hass)
    assert await hass.config_entries.async_setup(doppelt.entry_id)
    await hass.async_block_till_done()
    assert doppelt.unique_id == "alt" and doppelt.data["einkaufsliste"] == "todo.einkaufsliste"
    assert "einkaufsliste" not in doppelt.options and doppelt.minor_version == 2


async def test_entry_of_a_newer_minor_version_is_left_alone(hass, aioclient_mock):
    await listen(hass)
    aioclient_mock.get(URL, content=CSV)
    e = MockConfigEntry(domain=DOMAIN, unique_id="neuer", version=1, minor_version=9,
                        data={"url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert e.minor_version == 9 and e.unique_id == "neuer"


# ---------------------------------------------------------------- Reparaturhinweise, Diagnose, Sprache

@pytest.mark.parametrize(("feld", "entitaet"), [("wunschliste", "todo.weg"), ("einkaufsliste", "todo.weg"),
                                                ("zutatenliste", "todo.weg"), ("ki_aufgabe", "ai_task.weg"),
                                                ("rig_steckdose", "switch.weg")])
async def test_missing_entity_is_shown_as_repair_issue_until_it_is_back(hass, aioclient_mock, monkeypatch, feld, entitaet):
    await listen(hass)
    aioclient_mock.get(URL, content=CSV)
    daten = {"url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"}
    opt = {"nach_maerkten": False, "sortieren": False}
    (daten if feld in daten else opt)[feld] = entitaet
    e = MockConfigEntry(domain=DOMAIN, unique_id="x", version=1, minor_version=2, data=daten, options=opt)
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    hinweise = ir.async_get(hass)
    problem = f"{feld}_fehlt_{e.entry_id}"
    assert hinweise.async_get_issue(DOMAIN, problem) is None             # beim Start: kommt vielleicht noch
    spaeter(monkeypatch, 700)
    await e.runtime_data.async_refresh()
    hinweis = hinweise.async_get_issue(DOMAIN, problem)
    assert hinweis.translation_key == f"{feld}_fehlt" and hinweis.translation_placeholders == {"entitaet": entitaet}
    assert hinweis.severity is (ir.IssueSeverity.ERROR if feld in daten else ir.IssueSeverity.WARNING)
    texte = json.loads((Path(cookidoo_quelle.__file__).parent / "translations" / "de.json").read_text())["issues"]
    assert "{entitaet}" in texte[f"{feld}_fehlt"]["description"]
    hass.states.async_set(entitaet, "0")                                 # wieder da
    await e.runtime_data.async_refresh()
    assert hinweise.async_get_issue(DOMAIN, problem) is None


async def test_registered_but_unavailable_list_is_no_repair_issue(hass, aioclient_mock, monkeypatch):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    hass.states.async_remove("todo.einkaufsliste")                       # z. B. Integration der Liste gerade entladen
    await abgleichen(hass)
    spaeter(monkeypatch, 700)
    with pytest.raises(HomeAssistantError, match="todo.einkaufsliste"):
        await abgleichen(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"einkaufsliste_fehlt_{entry.entry_id}") is None


async def test_diagnostics_hide_key_and_list_contents(hass, hass_client, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's", "Geheimer Wunsch")
    entry = await einrichten(hass, aioclient_mock, nach_maerkten=True)
    await optionen(hass, entry, {"vorrat": "Privater Vorrat"})
    await hass.async_block_till_done()
    d = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert d["daten"] == {"url": "**REDACTED**", "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"}
    assert d["optionen"]["vorrat"] == "**REDACTED**"
    assert d["anzahl"]["wuensche"] == 2 and d["angebote"]["gelesen"] == 5 and d["maerkte"]["aus"] == []
    assert d["abgleich"]["erfolgreich"] and d["abgleich"]["fehler"] is None and d["abgleich"]["alle_sekunden"] == 900
    text = json.dumps(d, ensure_ascii=False)
    assert not [t for t in ("token", "45745", "Geheimer", "M&M", "Privater") if t in text]
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, status=500)
    await entry.runtime_data.async_refresh()
    d = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert (d["abgleich"]["erfolgreich"], d["abgleich"]["fehler"]) == (False, "UpdateFailedUnreachable")


async def test_english_names_and_translated_errors(hass, aioclient_mock):
    hass.config.language = "en"
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock, nach_maerkten=True)
    namen = {hass.states.get(e.entity_id).name
             for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    assert namen == {f"Angebote-Wunschliste {n}" for n in (
        "Wishes on offer", "Shopping by store", "Store Aldi", "Store Edeka", "Store Rewe", "Store Lidl", "Store Penny",
        "Store Netto", "Store Kaufland", "Other stores")}
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, status=503)
    with pytest.raises(HomeAssistantError) as fehler:
        await abgleichen(hass)
    assert fehler.value.translation_key == "abgleich_fehlgeschlagen"
    assert "token" not in str(fehler.value)                              # Adresse enthält den Zugangsschlüssel


async def test_outage_is_logged_once_and_recovery_too(hass, aioclient_mock, caplog):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, status=500)
    caplog.clear()
    for _ in range(3):
        await entry.runtime_data.async_refresh()
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    await entry.runtime_data.async_refresh()
    zeilen = [r.getMessage() for r in caplog.records if r.name.endswith("angebote_wunschliste.coordinator")
              and r.levelname != "DEBUG"]
    assert len([z for z in zeilen if "HTTP 500" in z]) == 1 and len([z for z in zeilen if "recovered" in z]) == 1, zeilen
    assert "token" not in "".join(zeilen)


# ---------------------------------------------------------------- Tabelle

async def test_empty_file_does_not_strip_the_shopping_list_but_empty_table_does(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    await einrichten(hass, aioclient_mock)
    vorher = await eintraege(hass, "todo.einkaufsliste")
    assert vorher
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=b"")                                 # Pi schreibt gerade, Platte voll …
    with pytest.raises(HomeAssistantError, match="not readable"):
        await abgleichen(hass)
    assert await eintraege(hass, "todo.einkaufsliste") == vorher
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=KOPF.encode())                       # Tabelle ohne Angebote: alle vorbei
    await abgleichen(hass)
    assert await eintraege(hass, "todo.einkaufsliste") == []


async def test_offer_for_zero_euro_does_not_stop_the_sync(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    csv = CSV.decode("utf-8-sig").replace("M&M'S Peanut;;je Stück;1,99", "M&M'S Peanut;;je Stück;0,00").encode()
    entry = await einrichten(hass, aioclient_mock, csv=csv, nach_maerkten=True)
    assert entry.runtime_data.last_update_success


# ---------------------------------------------------------------- Einkauf nach Märkten

@pytest.mark.parametrize("eigener_prozess", [True, False])
async def test_switching_stores_resorts_the_list_two_minutes_later(hass, aioclient_mock, freezer, eigener_prozess):
    """Schalter: zwei Minuten nach dem letzten Umschalten neu sortiert. Im Rechenprozess und im Notfallweg gleich."""
    prozess = Rechner._prozess if eigener_prozess else AsyncMock(side_effect=OSError("kein Prozess"))
    with patch.object(Rechner, "_prozess", prozess):
        await listen(hass)
        await wuensche(hass, "Schokolade")
        for t in ("Milch", "Butter"):
            await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": t}, blocking=True)
        await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.zutaten", "item": "Butter",
                                                          "description": "250 g"}, blocking=True)
        entry = await einrichten(hass, aioclient_mock, nach_maerkten=True)
        await optionen(hass, entry, {"zutatenliste": "todo.zutaten"})
        await hass.async_block_till_done()
        liste = await eintraege(hass, "todo.einkaufsliste")
        assert {"000 —— EGAL WO ——", "400 —— LIDL ——", "500 —— PENNY ——", "000. Milch", "500. Butter › Kerrygold",
                "500. Butter, 250 g › Kerrygold"} <= set(liste), liste
        assert hass.states.get(MARKT_SENSOR).state == "alle Märkte"
        for markt in ("penny", "aldi"):
            await hass.services.async_call("switch", "turn_off", {"entity_id": f"switch.angebote_wunschliste_markt_{markt}"},
                                           blocking=True)
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.angebote_wunschliste_markt_aldi"},
                                       blocking=True)
        zustand = hass.states.get(MARKT_SENSOR)
        assert zustand.state == "alle Märkte" and zustand.attributes["aus"] == ["Penny"]   # noch nicht umsortiert
        assert zustand.attributes["wartet_bis"]
        assert hass.states.get("switch.angebote_wunschliste_markt_penny").state == "off"
        assert await eintraege(hass, "todo.einkaufsliste") == liste
        freezer.tick(timedelta(seconds=121))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        freezer.tick(timedelta(seconds=30))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        neu = await eintraege(hass, "todo.einkaufsliste")
        assert "000. Butter" in neu and not any(t.startswith("500") for t in neu), neu     # Penny abgewählt
        assert "400 —— LIDL ——" in neu
        zustand = hass.states.get(MARKT_SENSOR)
        assert zustand.state == "Aldi, Edeka, Rewe, Lidl, Netto, Kaufland, Andere Märkte"
        assert zustand.attributes["wartet_bis"] is None


async def test_new_flyers_switch_all_stores_on_again(hass, aioclient_mock, hass_storage):
    await listen(hass)
    await wuensche(hass, "Schokolade")
    aioclient_mock.get(URL, content=CSV)
    e = eintrag(hass, nach_maerkten=True)
    # letzte Woche alle abgewählt; Home Assistant wurde während der Wartezeit beendet
    alle = ["aldi", "edeka", "rewe", "lidl", "penny", "netto", "kaufland", "andere"]
    hass_storage[f"{DOMAIN}.{e.entry_id}.maerkte"] = {"version": 1, "key": f"{DOMAIN}.{e.entry_id}.maerkte", "data": {
        "aus": alle, "angewandt": [], "woche": [2020, 1], "zurueckgesetzt": None}}
    with patch.object(WunschKoordinator, "_async_update_data", AsyncMock(return_value={})):
        assert await hass.config_entries.async_setup(e.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(MARKT_SENSOR).state == "keiner"            # gleich übernommen
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.angebote_wunschliste_markt_lidl"},
                                       blocking=True)
    await abgleichen(hass)
    zustand = hass.states.get(MARKT_SENSOR)
    assert zustand.state == "alle Märkte" and zustand.attributes["zurueckgesetzt"] and not zustand.attributes["wartet_bis"]
    assert all(hass.states.get(f"switch.angebote_wunschliste_markt_{m}").state == "on"
               for m in [*alle[:-1], "andere_markte"])


# ---------------------------------------------------------------- Rechenprozess

def auftrag(raw=CSV, **mehr):
    return {"raw": raw, "wuensche": [{"uid": "1", "summary": "M&M's", "status": "needs_action"}], "einkauf": [],
            "gedaechtnis": {}, "gedaechtnis_einkauf": {}, "einst": {"sortieren": False}, "heute": datetime.date.today(),
            **mehr}


VERLAUF = ("woche;haendler;artikel;variante;menge;preis_eur;app_preis_eur;streichpreis_eur;grundpreis_eur;"
           "grundpreis_einheit;gueltig_von;gueltig_bis;status;quelle;prospekt_seite;quelle_url\n"
           "2020-KW48;LIDL;M&M'S Peanut;;;2,29;;;;;2020-11-23;2020-11-28;bestaetigt;prospekt_pdf;1;\n").encode("utf-8-sig")


def texte(ergebnis):
    return [a.text for a in ergebnis[2] if a.art == "hinzufuegen"]


def test_calculation_process_runs_with_the_standard_library_only():
    """rechenkern.py lädt die Module der Integration ohne __init__.py und ohne Home Assistant (-S: keine Pakete)."""
    job = {"art": "rechnen", "args": auftrag(), "verlauf": None}
    r = subprocess.run([sys.executable, "-S", "-P", "-s", str(rechner_modul.RECHENKERN), "custom_components.angebote_wunschliste"],
                       input=pickle.dumps(job), capture_output=True, timeout=60, check=True)
    antwort = pickle.loads(r.stdout)
    assert antwort["ok"], antwort
    assert texte(pickle.loads(antwort["ergebnis"])) == ["W: M&M's / Peanut Penny 1,99"]


def im_test_starten(job):
    """rechenkern.py als Programm, aber in diesem Prozess (für die Testabdeckung); Home Assistant ist nicht ladbar."""
    aus = BytesIO()
    aus.close = lambda: None
    paket = "custom_components.angebote_wunschliste"
    fremd = {m: None for m in sys.modules if m.partition(".")[0] in ("homeassistant", "aiohttp")}
    with patch.dict(sys.modules, fremd), patch.object(sys, "argv", ["rechenkern.py", paket]), \
            patch.object(sys, "stdin", TextIOWrapper(BytesIO(pickle.dumps(job)))), \
            patch.object(sys, "stdout", TextIOWrapper(aus)), patch.object(os, "nice", side_effect=OSError), \
            pytest.raises(SystemExit) as ende:
        for m in [m for m in sys.modules if m.startswith("custom_components")]:
            del sys.modules[m]
        runpy.run_path(str(rechner_modul.RECHENKERN), run_name="__main__")
    assert ende.value.code == 0
    return pickle.loads(aus.getvalue())


def test_calculation_process_reports_results_and_errors(tmp_path):
    datei = tmp_path / "angebote.csv"
    datei.write_bytes(VERLAUF)
    ordner = tmp_path / "neu"
    info = {"datei": str(datei), "sha": "a" * 64, "ordner": str(ordner)}
    for _ in range(2):                                                   # zweites Mal aus dem Zwischenspeicher
        antwort = im_test_starten({"art": "rechnen", "args": auftrag(), "verlauf": info})
        assert antwort["ok"] and antwort["verlauf_fehler"] is None, antwort
        assert texte(pickle.loads(antwort["ergebnis"])) == ["W: M&M's / *Peanut Penny 1,99"]   # Bestpreis: Stern
        assert [p.name for p in ordner.iterdir()] == [f"verlauf_{'a' * 20}.pickle"]
    # neue Datenbank: alter Zwischenspeicher weg; kaputter wird neu aufgebaut
    (ordner / f"verlauf_{'b' * 20}.pickle").write_bytes(b"kaputt")
    antwort = im_test_starten({"art": "rechnen", "args": auftrag(), "verlauf": {**info, "sha": "b" * 64}})
    assert texte(pickle.loads(antwort["ergebnis"])) == ["W: M&M's / *Peanut Penny 1,99"]
    assert [p.name for p in ordner.iterdir()] == [f"verlauf_{'b' * 20}.pickle"]
    # Datenbank weg: ohne Sterne weiter
    antwort = im_test_starten({"art": "rechnen", "args": auftrag(), "verlauf": {"datei": str(tmp_path / "fehlt")}})
    assert "FileNotFoundError" in antwort["verlauf_fehler"]
    assert texte(pickle.loads(antwort["ergebnis"])) == ["W: M&M's / Peanut Penny 1,99"]
    # Tabelle unlesbar: als Wertfehler gemeldet; alles andere als unerwarteter Fehler
    antwort = im_test_starten({"art": "rechnen", "args": auftrag(raw=b"<html>"), "verlauf": None})
    assert (antwort["ok"], antwort["wertfehler"]) == (False, True)
    antwort = im_test_starten({"art": "gibt es nicht", "args": {}, "verlauf": None})
    assert (antwort["ok"], antwort["wertfehler"], antwort["art"]) == (False, False, "KeyError")


async def test_calculation_falls_back_to_home_assistant(hass, tmp_path, caplog):
    r = Rechner(hass, "x")
    r._ordner = tmp_path / "x"
    await r.verlauf_setzen(VERLAUF)
    await r.verlauf_setzen(VERLAUF + b"\n")                              # neuer Stand ersetzt den alten
    assert len(list(r._ordner.glob("angebote_*.csv"))) == 1 and (r._ordner.stat().st_mode & 0o777) == 0o700
    with patch.object(rechner_modul, "RECHENKERN", tmp_path / "gibt es nicht.py"):
        for _ in range(2):
            assert texte(await r.rechnen("rechnen", auftrag())) == ["W: M&M's / *Peanut Penny 1,99"]
    assert "Eigener Rechenprozess nicht möglich (Rechenprozess endete mit 2" in caplog.text
    with patch.object(r, "_prozess", AsyncMock()) as prozess:            # eine Stunde lang nicht erneut versucht
        with pytest.raises(ValueError):
            await r.rechnen("rechnen", auftrag(raw=b"<html>"))
        assert prozess.await_count == 0
    # Datenbank des Pi inzwischen gelöscht: ohne Sterne weiter
    r._verlauf_info = {**r._verlauf_info, "sha": "neu", "datei": str(tmp_path / "weg")}
    assert texte(await r.rechnen("rechnen", auftrag())) == ["W: M&M's / Peanut Penny 1,99"]


async def test_errors_from_the_calculation_process(hass, tmp_path, caplog):
    r = Rechner(hass, "x")
    r._verlauf_info = {"datei": str(tmp_path / "weg"), "sha": "s", "ordner": str(tmp_path)}
    with pytest.raises(ValueError):                                      # Tabelle unlesbar: kein Notfallweg
        await r.rechnen("rechnen", auftrag(raw=b"<html>"))
    assert texte(await r.rechnen("rechnen", auftrag())) == ["W: M&M's / Peanut Penny 1,99"]
    r = Rechner(hass, "y")
    unerwartet = pickle.dumps({"ok": False, "art": "KeyError", "wertfehler": False, "fehler": "x", "spur": "Spur hier"})
    with patch.object(r, "_prozess", AsyncMock(return_value=unerwartet)):
        assert texte(await r.rechnen("rechnen", auftrag())) == ["W: M&M's / Peanut Penny 1,99"]
    assert "Rechenprozess meldet KeyError: Spur hier" in caplog.text


async def test_calculation_process_is_killed_when_it_takes_too_long_or_is_cancelled(hass, tmp_path, caplog):
    langsam = tmp_path / "langsam.py"
    langsam.write_text("import time\ntime.sleep(60)\n")
    prozesse = []
    original = asyncio.create_subprocess_exec

    async def merken(*args, **kwargs):
        prozesse.append(await original(*args, **kwargs))
        return prozesse[-1]
    with patch.object(rechner_modul, "RECHENKERN", langsam), patch.object(asyncio, "create_subprocess_exec", merken):
        with patch.object(rechner_modul, "RECHEN_ZEIT_MAX", 0.2):
            r = Rechner(hass, "x")
            assert texte(await r.rechnen("rechnen", auftrag())) == ["W: M&M's / Peanut Penny 1,99"]
        assert "nach 0.2 Sekunden abgebrochen" in caplog.text and prozesse[0].returncode is not None
        aufgabe = asyncio.create_task(Rechner(hass, "y").rechnen("rechnen", auftrag()))
        while len(prozesse) < 2:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        aufgabe.cancel()                                                 # Home Assistant fährt herunter
        with pytest.raises(asyncio.CancelledError):
            await aufgabe
        assert await asyncio.wait_for(prozesse[1].wait(), 5) != 0


async def test_removing_the_entry_deletes_the_temporary_folder(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock, weitere={f"{NEBEN}/angebote.csv": VERLAUF})
    ordner = zwischenordner(entry.entry_id)
    assert list(ordner.glob("angebote_*.csv"))
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not ordner.exists()


# ---------------------------------------------------------------- Rig und Cookidoo

async def test_unreadable_rig_answer_switches_nothing(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    hass.states.async_set("switch.eve_energy_rig", "on")
    aioclient_mock.get(f"{NEBEN}/rig-strom.json", text="[]")
    await optionen(hass, entry, {"rig_steckdose": "switch.eve_energy_rig"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.angebote_wunschliste_rig").state == "unavailable"
    assert "unerwartete Antwort" in entry.runtime_data.rig["fehler"]


def test_login_is_renewed_with_a_method_the_cookidoo_library_has():
    """Bis 0.13 rief die Integration refresh_token() auf; in der Bibliothek heißt es refresh()."""
    bibliothek = pytest.importorskip("cookidoo_api")
    for name in ("refresh", "add_ingredient_items_for_recipes", "count_custom_collections", "get_custom_collections",
                 "count_managed_collections", "get_managed_collections", "get_recipe_details"):
        assert callable(getattr(bibliothek.Cookidoo, name)), name


async def test_recipe_errors_keep_stored_recipes(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    c = MockConfigEntry(domain="cookidoo", data={})
    c.add_to_hass(hass)
    c.runtime_data = types.SimpleNamespace(cookidoo=object())
    koordinator = entry.runtime_data
    rezept = {"id": "r1", "name": "Butterbrot", "link": None, "portionen": 1, "zeit": 5,
              "zutaten": [{"name": "Butter", "menge": "50 g"}]}
    await koordinator.store_rezepte.async_save({"auswahl": ["merkliste"], "zeit": 0, "reihenfolge": ["r1"],
                                                "details": {"r1": rezept}})
    with patch.object(cookidoo_quelle, "rezepte_laden", AsyncMock(side_effect=RuntimeError("Cookidoo weg"))) as laden:
        await optionen(hass, entry, {"rezeptlisten": ["merkliste"]})
        await hass.async_block_till_done(wait_background_tasks=True)
        await abgleichen(hass)
        assert laden.await_count == 1                                    # nicht sofort wieder
    zustand = hass.states.get("sensor.angebote_wunschliste_rezeptvorschlage")
    assert zustand.state == "1" and zustand.attributes["fehler"] == "Cookidoo: Cookidoo weg"


async def test_new_items_that_cannot_be_read_back_are_found_by_text_later(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    original = WunschKoordinator._eintraege
    aufrufe = []

    async def nach_dem_schreiben_kaputt(self, liste, status=("needs_action",)):
        aufrufe.append(liste)
        if len(aufrufe) == 3:                                            # Wünsche, Einkaufsliste, dann neue Einträge
            raise HomeAssistantError("Liste antwortet nicht")
        return await original(self, liste, status)
    with patch.object(WunschKoordinator, "_eintraege", nach_dem_schreiben_kaputt):
        entry = await einrichten(hass, aioclient_mock)
        assert entry.runtime_data.last_update_success and len(aufrufe) == 3
        gespeichert = await entry.runtime_data.store.async_load()
        assert [z["geschrieben"] for z in gespeichert.values()] == ["W: M&M's / Peanut Penny 1,99"]
        await abgleichen(hass)
    assert await eintraege(hass, "todo.einkaufsliste") == ["W: M&M's / Peanut Penny 1,99"]     # nicht doppelt
    gespeichert = await entry.runtime_data.store.async_load()
    assert all(z["uid"] for z in gespeichert.values())
    assert hass.states.get(SENSOR).state == "1"


async def test_store_headings_follow_the_groups(hass, aioclient_mock):
    """Überschrift abgehakt: wieder geöffnet; umbenannt: berichtigt; Gruppe leer: entfernt; doppelt: eine bleibt."""
    await listen(hass)
    await wuensche(hass, "Schokolade")
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "Butter"}, blocking=True)
    await einrichten(hass, aioclient_mock, nach_maerkten=True)

    async def aendern(titel, **neu):
        await hass.services.async_call(TODO, "update_item", {"entity_id": "todo.einkaufsliste", "item": titel, **neu},
                                       blocking=True)
    await aendern("400 —— LIDL ——", status="completed")
    await aendern("500 —— PENNY ——", rename="500 —— Penny ——")
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "500 —— PENNY ——"},
                                   blocking=True)
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "300 —— REWE ——"},
                                   blocking=True)
    await abgleichen(hass)
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert sorted(t for t in liste if "——" in t) == ["400 —— LIDL ——", "500 —— PENNY ——"], liste
    # Angebot vorbei: Eintrag ohne Zusatz unter „egal wo“, leere Gruppe weg
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content="\n".join(z for z in CSV.decode("utf-8-sig").splitlines() if "Kerrygold" not in z).encode())
    await abgleichen(hass)
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert "000. Butter" in liste and "500 —— PENNY ——" not in liste and "000 —— EGAL WO ——" in liste, liste


def test_simple_form_of_store_entries():
    assert logik.einfacher_text("500. W: M&M's › *Peanut 45 % ☕ (auch Lidl)") == "500. W: M&M's"
    assert logik.einfacher_text("500. Butter 250 g › Kerrygold", eigen=False) == "500. Butter 250 g"
    lang = logik.einfacher_text("500. W: " + "Sehr langer Wunsch " * 10 + "› Marke")
    assert len(lang) <= logik.ANZEIGE["max_gesamt"] and lang.endswith(("Wunsch", "langer", "Sehr"))


@pytest.mark.parametrize("ablauf", [test_integration.test_checked_offer_stays_away_and_ended_offer_is_removed,
                                    test_integration.test_shopping_items_annotated_restored_and_synced_right_after_a_change,
                                    test_integration.test_recipe_ingredients_on_offer_move_to_shopping_list,
                                    test_integration.test_best_price_star_from_offer_history,
                                    test_start_und_schreiben.test_list_errors_are_reported_rolled_back_and_retried])
async def test_fallback_without_own_process_does_the_same(hass, aioclient_mock, monkeypatch, caplog, ablauf):
    """Dieselben Abläufe mit dem Notfallweg (Rechnen im Prozess von Home Assistant)."""
    vorhanden = {"hass": hass, "aioclient_mock": aioclient_mock, "monkeypatch": monkeypatch, "caplog": caplog}
    with patch.object(Rechner, "_prozess", AsyncMock(side_effect=OSError("kein Prozess"))):
        await ablauf(**{k: vorhanden[k] for k in inspect.signature(ablauf).parameters})
    assert "Eigener Rechenprozess nicht möglich (kein Prozess)" in caplog.text


def test_entry_for_a_store_shows_start_and_best_price():
    """„ab Do“, wenn das Angebot erst in einigen Tagen gilt; Stern für den besten Preis; Preis 0 zählt nicht."""
    heute = datetime.date.today()
    csv = "\n".join([KOPF, f"PENNY;1;Kerrygold Original Irische Butter;;250 g;2,22;;;;8,88 €/kg;"
                     f"{heute + timedelta(days=3)};{heute + timedelta(days=6)};bestaetigt;;;;verlässlich"]).encode()
    aktionen = rechenkern.rechnen(**auftrag(raw=csv, wuensche=[{"uid": "1", "summary": "Butter", "status": "needs_action"}],
                                            maerkte_aus=[]))[2]
    tag = logik.abgleich.WOCHENTAGE[(heute + timedelta(days=3)).weekday()]
    assert any(a.art == "hinzufuegen" and "Kerrygold" in a.text and f"ab {tag}" in a.text for a in aktionen), aktionen
    assert logik.ist_bestpreis(None, []) is False


async def test_bookmarks_with_odd_entries_and_unreadable_recipe():
    """Unbekannte Lesezeichen werden übergangen, ein nicht lesbares Rezept hält die anderen nicht auf."""
    assert cookidoo_quelle.rezept_link(object(), "r1") is None
    fremd = types.SimpleNamespace(localization=types.SimpleNamespace(url="https://cookidoo.example/de"))
    assert cookidoo_quelle.rezept_link(fremd, "r1") is None

    class Cookidoo:
        localization = types.SimpleNamespace(url="https://cookidoo.de/foundation/de-DE", language="de-DE")
        auth_data = types.SimpleNamespace(access_token="x")
        count_custom_collections = count_managed_collections = AsyncMock(return_value=(0, 0))
        get_custom_collections = get_managed_collections = AsyncMock(return_value=[])

        async def get_recipe_details(self, rid):
            if rid == "r2":
                raise RuntimeError("nicht mehr da")
            return types.SimpleNamespace(name="Brot", ingredients=[], serving_size=1, total_time=60)

    class Antwort:
        status = 200
        raise_for_status = staticmethod(lambda: None)
        json = AsyncMock(return_value={"bookmarks": ["?", {"recipe": {"title": "ohne ID"}}, {"id": "r1", "name": "Brot"},
                                                     {"recipe": {"id": "r2"}}]})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None
    session = types.SimpleNamespace(get=lambda url, headers: Antwort())
    rezepte, speicher = await cookidoo_quelle.rezepte_laden(Cookidoo(), ["merkliste"], None, session=session, pause=0.001)
    assert [r["name"] for r in rezepte] == ["Brot"] and speicher["reihenfolge"] == ["r1"]
