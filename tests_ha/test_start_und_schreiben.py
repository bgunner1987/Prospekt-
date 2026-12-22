"""Start ohne Aufhalten, To-do-Listen, die erst später erscheinen, abgelehnte Texte (Cookidoo), Steckdose „nicht
verfügbar“, Aktionen und Einrichtung (Integration Quality Scale: Bronze und Silver)."""
import json
import logging
import time
import types
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from custom_components.angebote_wunschliste import cookidoo_quelle, coordinator as koord_modul
from custom_components.angebote_wunschliste.const import DOMAIN
from custom_components.angebote_wunschliste.coordinator import WunschKoordinator

from test_integration import CSV, URL, einrichten, eintraege, listen, wuensche

SENSOR = "sensor.angebote_wunschliste_wunsche_im_angebot"


def eintrag(hass, einkauf="todo.einkaufsliste", **optionen):
    e = MockConfigEntry(domain=DOMAIN, title="Angebote-Wunschliste", unique_id=f"todo.wunschliste->{einkauf}",
                        data={"url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": einkauf},
                        options={"sortieren": False, "nach_maerkten": False, **optionen})
    e.add_to_hass(hass)
    return e


def spaeter(monkeypatch, sekunden):
    """Uhr des Koordinators vorstellen (Pausen, Wartezeit auf Listen)."""
    jetzt = time.time() + sekunden
    monkeypatch.setattr(koord_modul, "time", types.SimpleNamespace(time=lambda: jetzt))


class HttpFehler(Exception):
    """Wie aiohttp.ClientResponseError: mit HTTP-Status."""

    def __init__(self, status):
        super().__init__(f"{status}, message='Bad Request'")
        self.status = status


class CookidooAuthException(Exception):
    pass


def cookidoo_liste(ablehnen, fehler=lambda: HttpFehler(400)):
    """Ersatz für WunschKoordinator._rufen: wie die Cookidoo-Liste, die bestimmte Texte nicht speichert
    (HomeAssistantError „Failed to save …“ mit der eigentlichen Ursache darunter)."""
    original = WunschKoordinator._rufen
    texte = []

    async def rufen(self, dienst, liste, daten):
        text = daten.get("item") if dienst == "add_item" else daten.get("rename")
        if text is not None:
            texte.append(text)
            if ablehnen(text):
                try:
                    raise fehler()
                except Exception as ursache:
                    raise HomeAssistantError(f"Failed to save {text} to Cookidoo shopping list") from ursache
        return await original(self, dienst, liste, daten)
    return texte, rufen


async def test_setup_only_checks_table_and_first_sync_waits_for_start(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    aioclient_mock.get(URL, content=CSV)
    hass.set_state(CoreState.starting)  # Home Assistant startet gerade
    e = eintrag(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    assert e.state is ConfigEntryState.LOADED
    assert await eintraege(hass, "todo.einkaufsliste") == []     # Einrichten hält den Start nicht auf
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert await eintraege(hass, "todo.einkaufsliste") == ["W: M&M's / Peanut Penny 1,99"]


@pytest.mark.parametrize("antwort", [{"status": 500}, {"content": b"<html>Fehler</html>"}])
async def test_unreachable_or_unreadable_table_retries_setup_later(hass, aioclient_mock, antwort):
    await listen(hass)
    aioclient_mock.get(URL, **antwort)
    e = eintrag(hass)
    assert not await hass.config_entries.async_setup(e.entry_id)
    assert e.state is ConfigEntryState.SETUP_RETRY


async def test_list_that_appears_after_start_is_synced_without_error(hass, aioclient_mock, caplog, monkeypatch):
    await listen(hass)
    await wuensche(hass, "M&M's")
    aioclient_mock.get(URL, content=CSV)
    e = eintrag(hass, einkauf="todo.spaet")  # Cookidoo-Liste noch nicht geladen
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    zustand = hass.states.get(SENSOR)
    assert zustand.state == "0" and zustand.attributes["wartet_auf"] == ["todo.spaet"]
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING and "angebote_wunschliste" in r.name]
    spaet = MockConfigEntry(domain="local_todo", data={"todo_list_name": "Spaet", "storage_key": "spaet"})
    spaet.add_to_hass(hass)
    assert await hass.config_entries.async_setup(spaet.entry_id)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))  # Liste erscheint: gleich abgleichen
    await hass.async_block_till_done()
    assert await eintraege(hass, "todo.spaet") == ["W: M&M's / Peanut Penny 1,99"]
    assert hass.states.get(SENSOR).attributes["wartet_auf"] is None
    # Liste bleibt weg (gelöscht): nach der Wartezeit nicht verfügbar, die Aktion meldet es
    await hass.config_entries.async_remove(spaet.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)  # wartet noch still
    spaeter(monkeypatch, 700)
    with pytest.raises(HomeAssistantError, match="todo.spaet"):
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    assert hass.states.get(SENSOR).state == "unavailable"


async def test_rejected_text_is_written_in_simple_form_once(hass, aioclient_mock, caplog):
    await listen(hass)
    await wuensche(hass, "M&M's")
    texte, rufen = cookidoo_liste(lambda t: "Peanut" in t)  # z. B. zu lang oder Sonderzeichen: HTTP 400
    with patch.object(WunschKoordinator, "_rufen", rufen):
        await einrichten(hass, aioclient_mock)
        assert await eintraege(hass, "todo.einkaufsliste") == ["W: M&M's / Penny 1,99"]
        assert "HttpFehler: 400" in caplog.text                         # Ursache steht im Protokoll
        for _ in range(2):                                              # gemerkt: kein erneuter Versuch
            await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    assert texte == ["W: M&M's / Peanut Penny 1,99", "W: M&M's / Penny 1,99"]
    attr = hass.states.get(SENSOR).attributes
    assert attr["fehler"] == [] and attr["ersatzfassungen"] == 1
    assert (await WunschKoordinator(hass, hass.config_entries.async_entries(DOMAIN)[0]).store_texte.async_load()) == {
        "ersatz": {"W: M&M's / Peanut Penny 1,99": "W: M&M's / Penny 1,99"}}


async def test_failed_write_pauses_instead_of_retrying_every_sync(hass, aioclient_mock, caplog, monkeypatch):
    await listen(hass)
    await wuensche(hass, "M&M's")
    kaputt = {"an": True}
    texte, rufen = cookidoo_liste(lambda t: kaputt["an"], fehler=lambda: HttpFehler(500))  # Serverfehler
    with patch.object(WunschKoordinator, "_rufen", rufen):
        await einrichten(hass, aioclient_mock)
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
        assert len(texte) == 1                                          # pausiert: nicht bei jedem Abgleich
        assert "pausiert bis" in hass.states.get(SENSOR).attributes["fehler"][0]
        assert caplog.text.count("gescheitert, nächster Versuch in 15 Minuten") == 1
        spaeter(monkeypatch, 16 * 60)
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
        assert len(texte) == 2                                          # nach der Pause erneut; nächste Pause länger
        kaputt["an"] = False
        spaeter(monkeypatch, 16 * 60 + 31 * 60)
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    assert await eintraege(hass, "todo.einkaufsliste") == ["W: M&M's / Peanut Penny 1,99"]
    assert "wieder geschrieben" in caplog.text and hass.states.get(SENSOR).attributes["fehler"] == []


async def test_expired_cookidoo_login_is_renewed_and_write_repeated(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    erster = {"an": True}

    def ablehnen(_text):
        war, erster["an"] = erster["an"], False
        return war
    texte, rufen = cookidoo_liste(ablehnen, fehler=CookidooAuthException)
    with patch.object(WunschKoordinator, "_rufen", rufen), \
            patch.object(cookidoo_quelle, "anmeldung_erneuern", AsyncMock(return_value=True)) as erneuern:
        await einrichten(hass, aioclient_mock)
    assert erneuern.await_count == 1
    assert await eintraege(hass, "todo.einkaufsliste") == ["W: M&M's / Peanut Penny 1,99"]


async def test_renew_cookidoo_login(hass):
    assert not await cookidoo_quelle.anmeldung_erneuern(hass)          # keine Cookidoo-Integration
    c = MockConfigEntry(domain="cookidoo", data={})
    c.add_to_hass(hass)
    c.runtime_data = types.SimpleNamespace(cookidoo=types.SimpleNamespace(refresh_token=AsyncMock()))
    assert await cookidoo_quelle.anmeldung_erneuern(hass)
    c.runtime_data.cookidoo.refresh_token.side_effect = CookidooAuthException("abgelaufen")
    assert not await cookidoo_quelle.anmeldung_erneuern(hass)


async def test_annotation_dropped_when_list_rejects_annotated_shopping_item(hass, aioclient_mock):
    from homeassistant.components.todo import DOMAIN as TODO
    await listen(hass)
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "Butter"}, blocking=True)
    texte, rufen = cookidoo_liste(lambda t: "Kerrygold" in t)
    with patch.object(WunschKoordinator, "_rufen", rufen):
        await einrichten(hass, aioclient_mock)
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    assert await eintraege(hass, "todo.einkaufsliste") == ["Butter"]   # Eintrag des Benutzers bleibt, wie er war
    assert texte == ["Butter / Kerrygold Penny 2,22"]


async def test_unavailable_plug_does_not_forget_it_was_switched_on_by_us(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    an = async_mock_service(hass, "switch", "turn_on")
    aus = async_mock_service(hass, "switch", "turn_off")
    status = URL.rsplit("/", 1)[0] + "/rig-strom.json"
    aioclient_mock.get(status, text=json.dumps({"bedarf": True, "bis": time.time() + 3600, "phase": "einschalten"}))
    hass.states.async_set("switch.eve_energy_rig", "off")
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rig_steckdose": "switch.eve_energy_rig"})
    await hass.async_block_till_done()
    assert len(an) == 1
    koordinator = entry.runtime_data
    hass.states.async_set("switch.eve_energy_rig", "unavailable")   # z. B. Neustart von Home Assistant, Matter weg
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    aioclient_mock.get(status, text=json.dumps({"bedarf": False, "heruntergefahren": True, "phase": "aus"}))
    await koordinator.rig_pruefen()
    assert aus == [] and hass.states.get("sensor.angebote_wunschliste_rig").attributes["steckdose"] == "nicht verfügbar"
    hass.states.async_set("switch.eve_energy_rig", "on")
    await koordinator.rig_pruefen()
    assert [c.data["entity_id"] for c in aus] == ["switch.eve_energy_rig"]  # bis 0.11 blieb sie an
    # Pi nicht erreichbar: Sensor „Rig“ nicht verfügbar, einmal protokolliert; danach wieder da
    aioclient_mock.clear_requests()
    aioclient_mock.get(status, status=500)
    await koordinator.rig_pruefen()
    await koordinator.rig_pruefen()
    assert hass.states.get("sensor.angebote_wunschliste_rig").state == "unavailable"
    aioclient_mock.clear_requests()
    aioclient_mock.get(status, text=json.dumps({"bedarf": False, "phase": "aus"}))
    await koordinator.rig_pruefen()
    assert hass.states.get("sensor.angebote_wunschliste_rig").state == "aus"


async def test_actions_validate_and_report_errors(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    with pytest.raises(ServiceValidationError):                     # ohne Cookidoo-Integration
        await hass.services.async_call(DOMAIN, "rezept_einkaufen", {"rezept_id": "r1"}, blocking=True)
    with pytest.raises(ServiceValidationError):                     # leere Rezept-ID
        await hass.services.async_call(DOMAIN, "rezept_einkaufen", {"rezept_id": " "}, blocking=True)
    c = MockConfigEntry(domain="cookidoo", data={})
    c.add_to_hass(hass)
    c.runtime_data = types.SimpleNamespace(cookidoo=types.SimpleNamespace(
        add_ingredient_items_for_recipes=AsyncMock(side_effect=RuntimeError("Cookidoo antwortet nicht"))))
    with pytest.raises(HomeAssistantError, match="Cookidoo antwortet nicht"):
        await hass.services.async_call(DOMAIN, "rezept_einkaufen", {"rezept_id": "r1"}, blocking=True)
    # Knopf ohne Rezeptvorschlag
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rezeptlisten": ["merkliste"]})
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("button", "press",
                                       {"entity_id": "button.angebote_wunschliste_rezept_auf_die_einkaufsliste"},
                                       blocking=True)
    # entladen: Aktionen bleiben registriert und sagen, dass nichts geladen ist
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED and hass.services.has_service(DOMAIN, "abgleichen")
    for dienst, daten in (("abgleichen", {}), ("rezept_einkaufen", {"rezept_id": "r1"})):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, dienst, daten, blocking=True)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_entities_belong_to_one_service_device(hass, aioclient_mock):
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    geraete = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert [(g.name, g.entry_type) for g in geraete] == [("Angebote-Wunschliste", dr.DeviceEntryType.SERVICE)]
    ent = er.async_get(hass).async_get(SENSOR)
    assert ent.unique_id == f"{entry.entry_id}_wuensche_im_angebot" and ent.device_id == geraete[0].id
    assert hass.states.get(SENSOR).name == "Angebote-Wunschliste Wünsche im Angebot"


async def test_config_flow_recovers_from_every_error_and_rejects_duplicates(hass, aioclient_mock):
    await listen(hass)
    werte = {"url": f" {URL} ", "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"}
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    for antwort, fehler, aenderung in (({"status": 404}, "keine_verbindung", {}),
                                       ({"content": b"<html></html>"}, "keine_tabelle", {}),
                                       ({"content": CSV}, "gleiche_liste", {"einkaufsliste": "todo.wunschliste"})):
        aioclient_mock.clear_requests()
        aioclient_mock.get(URL, **antwort)
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {**werte, **aenderung})
        assert r["type"] is FlowResultType.FORM and r["errors"] == {"base": fehler}
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {**werte, "sortieren": False, "nach_maerkten": False})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["result"].unique_id == "todo.wunschliste->todo.einkaufsliste"
    assert r["data"] == {"url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"}
    assert r["options"]["sortieren"] is False and r["options"]["praefix"] == "W: "
    await hass.async_block_till_done()
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], werte)
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "already_configured"


async def test_options_flow_checks_input_and_saves(hass, aioclient_mock):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.FORM and "rezeptlisten" not in r["data_schema"].schema  # ohne Cookidoo
    werte = {**entry.data, **entry.options}
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**werte, "wunschliste": "todo.einkaufsliste"})
    assert r["errors"] == {"base": "gleiche_liste"}
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**werte, "max_vorschlaege": 3})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["max_vorschlaege"] == 3 and entry.options["ki_aufgabe"] is None
    assert entry.state is ConfigEntryState.LOADED                    # neu geladen


async def test_list_errors_are_reported_rolled_back_and_retried(hass, aioclient_mock, monkeypatch, caplog):
    from homeassistant.components.todo import DOMAIN as TODO
    await listen(hass)
    await wuensche(hass, "M&M's", "Tamagotchi")
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "Schokolade"}, blocking=True)
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.zutaten", "item": "Butter", "description": "250 g"},
                                   blocking=True)
    kaputt = set()
    original = WunschKoordinator._rufen

    async def rufen(self, dienst, liste, daten):
        art = "abhaken" if dienst == "update_item" and "status" in daten else dienst
        if art in kaputt:
            raise HomeAssistantError(f"{art} gescheitert")
        return await original(self, dienst, liste, daten)

    async def abgleichen(sekunden):
        spaeter(monkeypatch, sekunden)
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
        return hass.states.get(SENSOR).attributes["fehler"]

    with patch.object(WunschKoordinator, "_rufen", rufen):
        kaputt |= {"add_item", "update_item"}                      # nichts lässt sich schreiben
        entry = await einrichten(hass, aioclient_mock)
        hass.config_entries.async_update_entry(entry, options={**entry.options, "zutatenliste": "todo.zutaten"})
        await hass.async_block_till_done()
        assert await eintraege(hass, "todo.einkaufsliste") == ["Schokolade"]
        assert len(hass.states.get(SENSOR).attributes["fehler"]) == 4  # 2 Wünsche, Ergänzung, Zutat
        kaputt.clear()
        kaputt.add("abhaken")                                     # Zutat geholt, aber nicht abgehakt
        fehler = await abgleichen(1000)
        assert "Butter, 250 g / Kerrygold Penny 2,22" in await eintraege(hass, "todo.einkaufsliste")
        assert any(f.startswith("Zutat abhaken Butter") for f in fehler)
        assert any(f.startswith("zutat_abhaken") for f in await abgleichen(1100))  # nächster Versuch, wieder nicht
        kaputt.clear()
        kaputt |= {"update_item", "remove_item"}                   # Preis ändert sich, Tamagotchi vorbei
        csv = CSV.decode("utf-8-sig").replace("M&M'S Peanut;;je Stück;1,99", "M&M'S Peanut;;je Stück;1,89")
        aioclient_mock.clear_requests()
        aioclient_mock.get(URL, content="\n".join(z for z in csv.splitlines() if "Tamagotchi" not in z).encode())
        fehler = await abgleichen(5000)
        liste = await eintraege(hass, "todo.einkaufsliste")
        assert "W: M&M's / Peanut Penny 1,99" in liste and any(t.startswith("W: Tamagotchi") for t in liste)
        assert {f.split()[0] for f in fehler} >= {"aendern", "entfernen"}
        assert "Wunschliste: entfernen W: Tamagotchi" in caplog.text
        kaputt.clear()                                             # alles geht wieder
        assert await abgleichen(50000) == []
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert "W: M&M's / Peanut Penny 1,89" in liste and not any(t.startswith("W: Tamagotchi") for t in liste)
    assert await eintraege(hass, "todo.zutaten") == []


async def test_unreadable_lists_and_table_during_sync(hass, aioclient_mock, caplog):
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "zutatenliste": "todo.zutaten"})
    await hass.async_block_till_done()
    original = WunschKoordinator._eintraege

    async def zutaten_kaputt(self, liste, status=("needs_action",)):
        if liste == "todo.zutaten":
            raise HomeAssistantError("Zutatenliste weg")
        return await original(self, liste, status)
    with patch.object(WunschKoordinator, "_eintraege", zutaten_kaputt):
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)  # Zusatz: Rest läuft weiter
    assert "Zutatenliste todo.zutaten nicht lesbar" in caplog.text
    with patch.object(WunschKoordinator, "_eintraege", AsyncMock(side_effect=HomeAssistantError("weg"))), \
            pytest.raises(HomeAssistantError, match="To-do-Liste nicht lesbar"):
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=b"<html>Anmeldung</html>")
    with pytest.raises(HomeAssistantError, match="Angebotstabelle unlesbar"):
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    hass.states.async_set("todo.zutaten", "unavailable")             # Zutatenliste noch nicht geladen: übergehen
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    assert hass.states.get(SENSOR).state == "0"


async def test_price_list_ai_answer_gaps_and_plug_errors(hass, aioclient_mock):
    from homeassistant.core import SupportsResponse
    from homeassistant.components.todo import DOMAIN as TODO
    await listen(hass)
    fragen = []

    async def ki(call):
        fragen.append(call)
        return {"conversation_id": "1", "data": {}}                 # Antwort ohne die gefragten Einträge
    hass.services.async_register("ai_task", "generate_data", ki, supports_response=SupportsResponse.ONLY)
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "Badeschaum"}, blocking=True)
    preise = "Begriff;Einheit;Normalpreis €/Einheit;Angebotspreis typisch €/Einheit;Angebote\nButter;kg;9,96;7,96;12\n"
    entry = await einrichten(hass, aioclient_mock, sortieren=True, ki="ai_task.x",
                             weitere={URL.rsplit("/", 1)[0] + "/preisliste.csv": preise.encode()})
    assert entry.runtime_data._preise["Butter"]["einheit"] == "kg"
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    assert len(fragen) == 1                                         # nicht beantwortet: erst nach der Pause erneut
    await entry.runtime_data.rig_pruefen()                          # ohne Steckdose: nichts zu tun
    # Steckdose lässt sich nicht schalten: Fehler im Sensor, beim nächsten Takt erneut
    status = URL.rsplit("/", 1)[0] + "/rig-strom.json"
    aioclient_mock.get(status, text=json.dumps({"bedarf": True, "bis": time.time() + 3600, "phase": "einschalten"}))

    async def kaputt(call):
        raise HomeAssistantError("Matter nicht erreichbar")
    hass.services.async_register("switch", "turn_on", kaputt)
    hass.states.async_set("switch.eve_energy_rig", "off")
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rig_steckdose": "switch.eve_energy_rig"})
    await hass.async_block_till_done()
    rig = hass.states.get("sensor.angebote_wunschliste_rig").attributes
    assert "Matter nicht erreichbar" in rig["fehler"] and rig["von_uns_eingeschaltet"] is False


async def test_removing_the_entry_deletes_stored_data(hass, aioclient_mock, hass_storage):
    await listen(hass)
    await wuensche(hass, "M&M's")
    entry = await einrichten(hass, aioclient_mock)
    eigene = lambda: sorted(k for k in hass_storage if k.startswith(f"{DOMAIN}.{entry.entry_id}"))  # noqa: E731
    assert f"{DOMAIN}.{entry.entry_id}" in eigene()
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert eigene() == []
