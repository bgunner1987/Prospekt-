"""Schutz der Einkaufs- und Wunschliste: Was zwischen Lesen und Schreiben passiert (Liste weg, Eintrag von Hand geändert,
Eintrag neu geladen), darf nichts löschen, überschreiben, verdoppeln oder als abgehakt gelten lassen."""
import asyncio
import json
import time
from unittest.mock import patch

import pytest
from homeassistant.components.todo import DOMAIN as TODO
from homeassistant.exceptions import HomeAssistantError

from custom_components.angebote_wunschliste.const import DOMAIN
from custom_components.angebote_wunschliste.coordinator import WunschKoordinator
from custom_components.angebote_wunschliste.rechner import Rechner

from test_integration import CSV, URL, einrichten, eintraege, listen, optionen, wuensche

SENSOR = "sensor.angebote_wunschliste_wunsche_im_angebot"
LISTE = "todo.einkaufsliste"
MMS = "W: M&M's / Peanut Penny 1,99"
TAMAGOTCHI = "W: Tamagotchi / Penny 14,99 (unsicher)"


async def abgleichen(hass):
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()


async def todo(hass, dienst, daten, liste=LISTE):
    await hass.services.async_call(TODO, dienst, {"entity_id": liste, **daten}, blocking=True)


def tabelle(aioclient_mock, *ersetzen, ohne="\0"):
    """Angebotstabelle mit anderen Preisen oder ohne ein Angebot."""
    text = CSV.decode("utf-8-sig")
    for alt, neu in ersetzen:
        assert alt in text
        text = text.replace(alt, neu)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content="\n".join(z for z in text.splitlines() if ohne not in z).encode())


PREIS = ("M&M'S Peanut;;je Stück;1,99", "M&M'S Peanut;;je Stück;1,89")


def verfuegbar(hass, an, liste=LISTE):
    """To-do-Liste „nicht verfügbar“ machen wie Cookidoo nach einer gescheiterten Abfrage."""
    e = hass.data["entity_components"][TODO].get_entity(liste)
    e._attr_available = an
    e.async_write_ha_state()


def beim_rechnen(tun):
    """tun() läuft, während gerechnet wird (auf dem Pi bis zu einer Minute nach dem Lesen der Listen)."""
    original = Rechner.rechnen
    offen = [tun]

    async def rechnen(self, art, args):
        ergebnis = await original(self, art, args)
        if offen:
            await offen.pop()()
        return ergebnis
    return patch.object(Rechner, "rechnen", rechnen)


async def test_list_without_items_yet_counts_as_not_loaded(hass, aioclient_mock):
    """Zustand „unbekannt“: die Liste hat ihre Einträge noch nicht. Bis dahin sind die Wünsche nicht verschwunden."""
    await listen(hass)
    await wuensche(hass, "M&M's")
    await einrichten(hass, aioclient_mock)
    assert await eintraege(hass, LISTE) == [MMS]
    for liste in ("todo.wunschliste", LISTE):
        e = hass.data["entity_components"][TODO].get_entity(liste)
        vorher, e._attr_todo_items = e._attr_todo_items, None
        e.async_write_ha_state()
        assert hass.states.get(liste).state == "unknown"
        await abgleichen(hass)
        assert hass.states.get(SENSOR).attributes["wartet_auf"] == [liste]
        e._attr_todo_items = vorher
        e.async_write_ha_state()
        await abgleichen(hass)
        assert await eintraege(hass, LISTE) == [MMS]


@pytest.mark.parametrize("nach", [0, 1])
async def test_list_that_becomes_unavailable_while_writing(hass, aioclient_mock, nach):
    """Home Assistant überspringt nicht verfügbare Listen ohne Fehler; das darf nicht als geschrieben gelten."""
    await listen(hass)
    await wuensche(hass, "M&M's", "Tamagotchi")
    await einrichten(hass, aioclient_mock)
    assert sorted(await eintraege(hass, LISTE)) == [MMS, TAMAGOTCHI]
    tabelle(aioclient_mock, PREIS, ohne="Tamagotchi")
    original = WunschKoordinator._aktion
    n = 0

    async def aktion(self, *args):
        nonlocal n
        if n == nach:                                                    # gelesen, gerechnet, dann ist die Liste weg
            verfuegbar(hass, False)
        n += 1
        return await original(self, *args)
    with patch.object(WunschKoordinator, "_aktion", aktion):
        await abgleichen(hass)
    verfuegbar(hass, True)
    assert sorted(await eintraege(hass, LISTE)) == [MMS, TAMAGOTCHI][:2 - nach]
    await abgleichen(hass)
    assert await eintraege(hass, LISTE) == ["W: M&M's / Peanut Penny 1,89"]  # gleich danach nachgeholt, ohne Pause


async def test_failed_new_entry_is_not_mistaken_for_an_old_checked_off_one(hass, aioclient_mock):
    """Neuer Eintrag ließ sich nicht schreiben; von früher steht derselbe Text abgehakt da: trotzdem nachholen."""
    await listen(hass)
    await todo(hass, "add_item", {"item": MMS})
    await todo(hass, "update_item", {"item": MMS, "status": "completed"})
    await wuensche(hass, "M&M's")
    original = WunschKoordinator._aktion

    async def aktion(self, *args):
        verfuegbar(hass, False)
        return await original(self, *args)
    with patch.object(WunschKoordinator, "_aktion", aktion):
        await einrichten(hass, aioclient_mock)
    verfuegbar(hass, True)
    await abgleichen(hass)
    assert await eintraege(hass, LISTE) == [MMS]


async def test_changes_by_hand_during_the_calculation_win(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's", "Tamagotchi")
    await einrichten(hass, aioclient_mock)
    await todo(hass, "add_item", {"item": "Butter"})
    tabelle(aioclient_mock, PREIS, ohne="Tamagotchi")

    async def von_hand():
        await todo(hass, "update_item", {"item": "Butter", "rename": "Butter, 2 Stück"})
        await todo(hass, "update_item", {"item": MMS, "rename": "M&M's für Oma"})
        await todo(hass, "update_item", {"item": TAMAGOTCHI, "rename": "Tamagotchi in Blau"})
    with beim_rechnen(von_hand):
        await abgleichen(hass)
    assert sorted(await eintraege(hass, LISTE)) == ["Butter, 2 Stück", "M&M's für Oma", "Tamagotchi in Blau"]
    await abgleichen(hass)
    assert sorted(await eintraege(hass, LISTE)) == [
        "Butter, 2 Stück / Kerrygold Penny 2,22", "M&M's für Oma", "Tamagotchi in Blau"]


async def test_ingredient_checked_off_during_the_calculation_is_not_bought(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    await optionen(hass, entry, {"zutatenliste": "todo.zutaten"})
    await hass.async_block_till_done()
    await todo(hass, "add_item", {"item": "Butter", "description": "250 g"}, "todo.zutaten")

    async def abhaken():
        await todo(hass, "update_item", {"item": "Butter", "status": "completed"}, "todo.zutaten")
    with beim_rechnen(abhaken):
        await abgleichen(hass)
    await abgleichen(hass)
    assert await eintraege(hass, LISTE) == []


async def test_reload_during_a_sync_does_not_write_twice(hass, aioclient_mock):
    """„Konfigurieren“ gespeichert, während noch gerechnet wird: nur der neu geladene Eintrag schreibt."""
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    await wuensche(hass, "M&M's")
    await todo(hass, "add_item", {"item": "Butter"}, "todo.wunschliste")
    rechnet, weiter = asyncio.Event(), asyncio.Event()

    async def warten():
        rechnet.set()
        await weiter.wait()
    with beim_rechnen(warten):
        alt = hass.async_create_task(hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True))
        await rechnet.wait()
        assert await hass.config_entries.async_reload(entry.entry_id)
        await entry.runtime_data.async_refresh()
        assert sorted(await eintraege(hass, LISTE)) == ["W: Butter / Kerrygold Penny 2,22", MMS]
        gespeichert = await entry.runtime_data.store.async_load()
        weiter.set()
        await alt
        await hass.async_block_till_done()
    assert sorted(await eintraege(hass, LISTE)) == ["W: Butter / Kerrygold Penny 2,22", MMS]
    assert await entry.runtime_data.store.async_load() == gespeichert


async def test_unload_while_writing_finishes_writing_and_remembers_it(hass, aioclient_mock):
    """Der regelmäßige Abgleich wird beim Entladen abgebrochen, das begonnene Schreiben nicht."""
    await listen(hass)
    await wuensche(hass, "M&M's", "Tamagotchi")
    entry = await einrichten(hass, aioclient_mock)
    original = WunschKoordinator._rufen
    schreibt, weiter = asyncio.Event(), asyncio.Event()

    async def rufen(self, dienst, liste, daten):
        await original(self, dienst, liste, daten)
        schreibt.set()
        await weiter.wait()
    hass.config_entries.async_update_entry(entry, options={**entry.options, "praefix": "Angebot: "})
    with patch.object(WunschKoordinator, "_rufen", rufen):
        lauf = entry.async_create_background_task(hass, entry.runtime_data.async_refresh(), "wie das Intervall")
        await schreibt.wait()                                            # umbenannt, aber noch nicht gemerkt
        lauf.cancel()                                                    # so bricht Home Assistant beim Entladen ab
        neu_laden = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        await asyncio.sleep(0.05)
        weiter.set()
        assert await neu_laden
        await hass.async_block_till_done()
    assert sorted(await eintraege(hass, LISTE)) == [MMS.replace("W", "Angebot", 1), TAMAGOTCHI.replace("W", "Angebot", 1)]
    await optionen(hass, entry, {"praefix": "W: "})
    await hass.async_block_till_done()
    assert sorted(await eintraege(hass, LISTE)) == [MMS, TAMAGOTCHI]     # gehören weiter der Wunschliste


async def test_wish_deleted_and_added_again_stays_on_the_list(hass, aioclient_mock):
    """Neuer Wunsch mit demselben Text übernimmt den Eintrag; er darf dann nicht für den alten Wunsch entfernt werden."""
    await listen(hass)
    await wuensche(hass, "M&M's")
    await einrichten(hass, aioclient_mock)
    await todo(hass, "remove_item", {"item": "M&M's"}, "todo.wunschliste")
    await wuensche(hass, "M&M's")
    await abgleichen(hass)
    await abgleichen(hass)
    assert await eintraege(hass, LISTE) == [MMS]


async def test_item_without_uid_is_recognised_even_if_offer_changed_or_checked_off(hass, aioclient_mock):
    """Neue Einträge nicht zurücklesbar: beim nächsten Mal am gemerkten Text wiederfinden, auch wenn sich der Preis
    geändert hat oder jemand den Eintrag inzwischen abgehakt hat."""
    await listen(hass)
    await wuensche(hass, "M&M's", "Tamagotchi")

    async def nicht_lesbar(self, lauf):
        return None
    with patch.object(WunschKoordinator, "_uids_nachtragen", nicht_lesbar):
        await einrichten(hass, aioclient_mock)
    await todo(hass, "update_item", {"item": TAMAGOTCHI, "status": "completed"})
    tabelle(aioclient_mock, PREIS)
    await abgleichen(hass)
    assert await eintraege(hass, LISTE) == ["W: M&M's / Peanut Penny 1,89"]
    assert await eintraege(hass, LISTE, ("completed",)) == [TAMAGOTCHI]


async def test_unexpected_error_of_a_list_does_not_lose_the_other_entries(hass, aioclient_mock):
    """Eine Liste wirft einen Fehler, der kein HomeAssistantError ist: Der Rest wird geschrieben und gemerkt."""
    await listen(hass)
    await wuensche(hass, "M&M's", "Tamagotchi")
    original = WunschKoordinator._rufen

    async def rufen(self, dienst, liste, daten):
        if "Tamagotchi" in str(daten):
            raise ValueError("unerwartet")
        await original(self, dienst, liste, daten)
    with patch.object(WunschKoordinator, "_rufen", rufen):
        entry = await einrichten(hass, aioclient_mock)
    assert await eintraege(hass, LISTE) == [MMS]
    assert entry.runtime_data.last_update_success
    assert [bool(z["uid"]) for z in (await entry.runtime_data.store.async_load()).values()] == [True, False]
    assert "unerwartet" in hass.states.get(SENSOR).attributes["fehler"][0]


@pytest.mark.parametrize("neustart", [False, True])
async def test_plug_that_switches_on_despite_an_error_is_switched_off_again(hass, aioclient_mock, neustart):
    """Die Steckdose meldet einen Fehler (z. B. Zeitüberschreitung), geht aber an: Sie bliebe sonst für immer an."""
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    status = URL.rsplit("/", 1)[0] + "/rig-strom.json"
    aus = []

    async def an_mit_fehler(call):
        hass.states.async_set("switch.rig", "on")
        raise HomeAssistantError("Zeitüberschreitung")

    async def ausschalten(call):
        aus.append(call)
        hass.states.async_set("switch.rig", "off")
    hass.services.async_register("switch", "turn_on", an_mit_fehler)
    hass.services.async_register("switch", "turn_off", ausschalten)
    hass.states.async_set("switch.rig", "off")
    aioclient_mock.get(status, text=json.dumps({"bedarf": True, "bis": time.time() + 3600}))
    await optionen(hass, entry, {"rig_steckdose": "switch.rig"})
    await hass.async_block_till_done()
    if neustart:
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    await entry.runtime_data.rig_pruefen()
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    aioclient_mock.get(status, text=json.dumps({"bedarf": False, "heruntergefahren": True}))
    await entry.runtime_data.rig_pruefen()
    assert len(aus) == 1
    hass.states.async_set("switch.rig", "on")                            # von Hand eingeschaltet: bleibt an
    await entry.runtime_data.rig_pruefen()
    assert len(aus) == 1


async def test_failed_switch_on_is_forgotten_when_the_plug_stayed_off(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    status = URL.rsplit("/", 1)[0] + "/rig-strom.json"
    aus = []

    async def kaputt(call):
        raise HomeAssistantError("nicht erreichbar")

    async def ausschalten(call):
        aus.append(call)
    hass.services.async_register("switch", "turn_on", kaputt)
    hass.services.async_register("switch", "turn_off", ausschalten)
    hass.states.async_set("switch.rig", "off")
    aioclient_mock.get(status, text=json.dumps({"bedarf": True, "bis": time.time() + 3600}))
    await optionen(hass, entry, {"rig_steckdose": "switch.rig"})
    await hass.async_block_till_done()
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    aioclient_mock.get(status, text=json.dumps({"bedarf": False, "heruntergefahren": True}))
    await entry.runtime_data.rig_pruefen()                               # kein Bedarf mehr, Steckdose aus
    hass.states.async_set("switch.rig", "on")                            # später von Hand eingeschaltet
    await entry.runtime_data.rig_pruefen()
    assert aus == []


async def test_units_are_the_same_as_before(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    await optionen(hass, entry, {"rezeptlisten": ["merkliste"]})
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).attributes["unit_of_measurement"] == "Wünsche"
    assert hass.states.get("sensor.angebote_wunschliste_rezeptvorschlage").attributes["unit_of_measurement"] == "Rezepte"
