"""Echtes Home Assistant: zwei lokale To-do-Listen (Wunschliste, Einkaufsliste), Angebotstabelle per HTTP vom „Pi“."""
import datetime

from homeassistant.components.todo import DOMAIN as TODO
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.angebote_wunschliste.const import DOMAIN

URL = "http://192.168.178.120:45745/token/angebotstabelle.csv"
HEUTE = datetime.date.today()
BIS = (HEUTE + datetime.timedelta(days=4)).isoformat()
VON = (HEUTE - datetime.timedelta(days=2)).isoformat()  # Test-HA rechnet in US-Zeit: nicht „ab morgen“
KOPF = ("Händler;Seite;Artikel;Variante;Beschreibung;Preis €;App-/Kartenpreis €;Streichpreis/UVP €;Rabatt %;Grundpreis;"
        "gültig von;gültig bis;Status;Prüfungen;Gründe für unsicher;Bildprüfung;Anzeige")


def zeile(haendler, artikel, preis, status="bestaetigt", anzeige="verlässlich"):
    if anzeige == "bitte prüfen":
        artikel += " – bitte prüfen"
    return f"{haendler};1;{artikel};;je Stück;{preis};;;;;{VON};{BIS};{status};;;;{anzeige}"


CSV = "\n".join([KOPF,
                 zeile("PENNY", "M&M'S Peanut", "1,99"),
                 zeile("LIDL", "FIN CARRÉ Tafelschokolade", "0,75"),
                 zeile("REWE", "Ferrero Küsschen", "2,49"),
                 zeile("PENNY", "Original-Tamagotchi", "14,99", "unsicher", "bitte prüfen")]).encode("utf-8-sig")


async def listen(hass):
    import pathlib
    ablage = pathlib.Path(hass.config.path(".storage"))
    ablage.mkdir(parents=True, exist_ok=True)  # local_todo speichert dort .ics
    for alt in ablage.glob("local_todo.*.ics"):  # Listen eines vorherigen Tests
        alt.unlink()
    for name, key in (("Wunschliste", "wunschliste"), ("Einkaufsliste", "einkaufsliste")):
        e = MockConfigEntry(domain="local_todo", data={"todo_list_name": name, "storage_key": key})
        e.add_to_hass(hass)
        assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()


async def eintraege(hass, liste, status=("needs_action",)):
    r = await hass.services.async_call(TODO, "get_items", {"entity_id": liste, "status": list(status)}, blocking=True,
                                       return_response=True)
    return [i["summary"] for i in r[liste]["items"]]


async def wuensche(hass, *texte):
    for t in texte:
        await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.wunschliste", "item": t}, blocking=True)


async def einrichten(hass, aioclient_mock, csv=CSV):
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=csv)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"})
    assert r["type"] is FlowResultType.CREATE_ENTRY, r
    await hass.async_block_till_done()
    return r["result"]


async def test_wishes_on_offer_go_to_shopping_list_and_stay_on_wish_list(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's", "Ferrero Rocher", "Schokolade", "Tamagotchi", "Raclette-Käse")
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "Milch"}, blocking=True)
    await einrichten(hass, aioclient_mock)
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert "Milch" in liste
    assert "Wunsch: M&M's / Peanut Penny 1,99" in liste                   # spezieller Wunsch: nur genau dieser Artikel
    assert not any(t.startswith("Wunsch: Ferrero Rocher") for t in liste)  # Küsschen sind keine Rocher
    assert any(t.startswith("Wunsch: Schokolade / ") and "Lidl 0,75" in t for t in liste)  # allgemeiner Wunsch
    assert "Wunsch: Tamagotchi / Original-Tamagotchi Penny 14,99 (unsicher)" in liste
    assert not any("Raclette" in t for t in liste)
    assert len(await eintraege(hass, "todo.wunschliste")) == 5           # Wünsche bleiben auf der Wunschliste
    zustand = hass.states.get("sensor.angebote_wunschliste_wunsche_im_angebot")
    assert zustand is not None and zustand.state == "3"


async def test_checked_offer_stays_away_and_ended_offer_is_removed(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's", "Tamagotchi")
    entry = await einrichten(hass, aioclient_mock)
    liste = await eintraege(hass, "todo.einkaufsliste")
    mm = next(t for t in liste if t.startswith("Wunsch: M&M's"))
    # gekauft: abhaken
    await hass.services.async_call(TODO, "update_item", {"entity_id": "todo.einkaufsliste", "item": mm, "status": "completed"},
                                   blocking=True)
    # Tamagotchi-Angebot ist vorbei (nicht mehr in der Tabelle)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content="\n".join(CSV.decode("utf-8-sig").splitlines()[:-1]).encode())
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert not any(t.startswith("Wunsch: M&M's") for t in liste)       # abgehakt: kommt für dieses Angebot nicht wieder
    assert not any(t.startswith("Wunsch: Tamagotchi") for t in liste)  # Angebot vorbei: weggeräumt
    assert len(await eintraege(hass, "todo.wunschliste")) == 2
    assert entry.state.value == "loaded"


async def test_unreachable_table_changes_nothing(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    await einrichten(hass, aioclient_mock)
    vorher = await eintraege(hass, "todo.einkaufsliste")
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, status=500)
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    assert await eintraege(hass, "todo.einkaufsliste") == vorher


async def test_setup_rejects_unreachable_url_and_same_list(hass, aioclient_mock):
    await listen(hass)
    aioclient_mock.get(URL, status=404)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste"})
    assert r["errors"] == {"base": "keine_verbindung"}
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.wunschliste"})
    assert r["errors"] == {"base": "gleiche_liste"}
