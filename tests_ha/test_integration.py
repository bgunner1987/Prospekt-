"""Echtes Home Assistant: zwei lokale To-do-Listen (Wunschliste, Einkaufsliste), Angebotstabelle per HTTP vom „Pi“."""
import datetime

import pytest
from homeassistant.components.todo import DOMAIN as TODO
from homeassistant.exceptions import HomeAssistantError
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
                 f"PENNY;1;Kerrygold Original Irische Butter;;250 g;2,22;;2,99;;8,88 €/kg;{VON};{BIS};bestaetigt;;;;verlässlich",
                 zeile("LIDL", "FIN CARRÉ Tafelschokolade", "0,75"),
                 zeile("REWE", "Ferrero Küsschen", "2,49"),
                 zeile("PENNY", "Original-Tamagotchi", "14,99", "unsicher", "bitte prüfen")]).encode("utf-8-sig")


async def listen(hass):
    import pathlib
    ablage = pathlib.Path(hass.config.path(".storage"))
    ablage.mkdir(parents=True, exist_ok=True)  # local_todo speichert dort .ics
    for alt in ablage.glob("local_todo.*.ics"):  # Listen eines vorherigen Tests
        alt.unlink()
    for name, key in (("Wunschliste", "wunschliste"), ("Einkaufsliste", "einkaufsliste"), ("Zutaten", "zutaten")):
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


async def einrichten(hass, aioclient_mock, csv=CSV, weitere=None, sortieren=False, ki=None, nach_maerkten=False):
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=csv)
    for adresse, inhalt in (weitere or {}).items():
        aioclient_mock.get(adresse, content=inhalt)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste", "sortieren": sortieren,
        "nach_maerkten": nach_maerkten, **({"ki_aufgabe": ki} if ki else {})})
    assert r["type"] is FlowResultType.CREATE_ENTRY, r
    await hass.async_block_till_done()
    return r["result"]


async def test_wishes_on_offer_go_to_shopping_list_and_stay_on_wish_list(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's", "Ferrero Rocher", "Schokolade", "Tamagotchi", "Raclette-Käse")
    for t in ("Milch", "Butter"):
        await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": t}, blocking=True)
    await einrichten(hass, aioclient_mock)
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert "Milch" in liste                                               # ohne Angebot: unverändert
    assert "Butter / Kerrygold Penny 2,22" in liste                     # normaler Eintrag mit Angebot ergänzt
    assert "W: M&M's / Peanut Penny 1,99" in liste                   # spezieller Wunsch: nur genau dieser Artikel
    assert not any(t.startswith("W: Ferrero Rocher") for t in liste)  # Küsschen sind keine Rocher
    assert any(t.startswith("W: Schokolade / ") and "Lidl 0,75" in t for t in liste)  # allgemeiner Wunsch
    assert "W: Tamagotchi / Penny 14,99 (unsicher)" in liste
    assert not any("Raclette" in t for t in liste)
    assert len(await eintraege(hass, "todo.wunschliste")) == 5           # Wünsche bleiben auf der Wunschliste
    zustand = hass.states.get("sensor.angebote_wunschliste_wunsche_im_angebot")
    assert zustand is not None and zustand.state == "3"


async def test_shopping_by_market_numbers_entries_and_adds_market_headers(hass, aioclient_mock):
    """0.13.0 „Einkauf nach Märkten“ (Standard): vorn Marktnummer und Abteilung, darüber eine Überschrift je Markt."""
    await listen(hass)
    await wuensche(hass, "M&M's", "Schokolade")
    for t in ("Milch", "Butter"):
        await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": t}, blocking=True)
    await einrichten(hass, aioclient_mock, nach_maerkten=True)
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert "500. Butter › Kerrygold" in liste and "500. W: M&M's › Peanut" in liste
    assert any(t.startswith("400. W: Schokolade › ") for t in liste)
    assert "000. Milch" in liste                                           # ohne Angebot: „egal wo“
    assert {"000 —— EGAL WO ——", "400 —— LIDL ——", "500 —— PENNY ——"} <= set(liste)
    assert hass.states.get("switch.angebote_wunschliste_markt_penny") is not None


async def test_checked_offer_stays_away_and_ended_offer_is_removed(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's", "Tamagotchi")
    entry = await einrichten(hass, aioclient_mock)
    liste = await eintraege(hass, "todo.einkaufsliste")
    mm = next(t for t in liste if t.startswith("W: M&M's"))
    # gekauft: abhaken
    await hass.services.async_call(TODO, "update_item", {"entity_id": "todo.einkaufsliste", "item": mm, "status": "completed"},
                                   blocking=True)
    # Tamagotchi-Angebot ist vorbei (nicht mehr in der Tabelle)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content="\n".join(CSV.decode("utf-8-sig").splitlines()[:-1]).encode())
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert not any(t.startswith("W: M&M's") for t in liste)       # abgehakt: kommt für dieses Angebot nicht wieder
    assert not any(t.startswith("W: Tamagotchi") for t in liste)  # Angebot vorbei: weggeräumt
    assert len(await eintraege(hass, "todo.wunschliste")) == 2
    assert entry.state.value == "loaded"


async def test_unreachable_table_changes_nothing(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    await einrichten(hass, aioclient_mock)
    vorher = await eintraege(hass, "todo.einkaufsliste")
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, status=500)
    with pytest.raises(HomeAssistantError, match="Angebotstabelle nicht abrufbar"):  # Aktion meldet den Fehler
        await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    assert await eintraege(hass, "todo.einkaufsliste") == vorher
    assert hass.states.get("sensor.angebote_wunschliste_wunsche_im_angebot").state == "unavailable"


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


async def test_shopping_items_annotated_restored_and_synced_right_after_a_change(hass, aioclient_mock):
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    # neuer Eintrag auf der Einkaufsliste: ohne Warten auf das Intervall nach wenigen Sekunden ergänzt
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "Butter"}, blocking=True)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()
    assert "Butter / Kerrygold Penny 2,22" in await eintraege(hass, "todo.einkaufsliste")
    # neuer Wunsch: ebenso sofort
    await wuensche(hass, "M&M's")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=12))
    await hass.async_block_till_done()
    assert "W: M&M's / Peanut Penny 1,99" in await eintraege(hass, "todo.einkaufsliste")
    # Angebot vorbei: wieder nur „Butter“
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content="\n".join(l for l in CSV.decode("utf-8-sig").splitlines() if "Kerrygold" not in l).encode())
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    assert "Butter" in await eintraege(hass, "todo.einkaufsliste")
    # ausgeschaltet: eigene Ergänzungen werden zurückgenommen, nichts Neues ergänzt
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    assert "Butter / Kerrygold Penny 2,22" in await eintraege(hass, "todo.einkaufsliste")
    hass.config_entries.async_update_entry(entry, options={**entry.data, **entry.options, "einkauf_ergaenzen": False})
    await hass.async_block_till_done()
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert "Butter" in liste and not any(t.startswith("Butter /") for t in liste)
    assert "W: M&M's / Peanut Penny 1,99" in liste                 # Wünsche laufen weiter


async def test_recipe_ingredients_on_offer_move_to_shopping_list(hass, aioclient_mock):
    await listen(hass)
    for t, menge in (("Butter", "250 g"), ("Zucker", "100 g")):
        await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.zutaten", "item": t, "description": menge},
                                       blocking=True)
    entry = await einrichten(hass, aioclient_mock)
    hass.config_entries.async_update_entry(entry, options={**entry.data, **entry.options, "zutatenliste": "todo.zutaten"})
    await hass.async_block_till_done()
    assert "Butter, 250 g / Kerrygold Penny 2,22" in await eintraege(hass, "todo.einkaufsliste")
    assert await eintraege(hass, "todo.zutaten") == ["Zucker"]                        # Butter abgehakt, Zucker bleibt
    assert await eintraege(hass, "todo.zutaten", ("completed",)) == ["Butter"]
    # Angebot vorbei: „Butter, 250 g“ bleibt auf der Einkaufsliste
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content="\n".join(l for l in CSV.decode("utf-8-sig").splitlines() if "Kerrygold" not in l).encode())
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    assert "Butter, 250 g" in await eintraege(hass, "todo.einkaufsliste")
    assert await eintraege(hass, "todo.zutaten") == ["Zucker"]
    # Kopie gelöscht (nicht gekauft): Butter kommt zurück ins Rezept
    await hass.services.async_call(TODO, "remove_item", {"entity_id": "todo.einkaufsliste", "item": "Butter, 250 g"},
                                   blocking=True)
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    assert sorted(await eintraege(hass, "todo.zutaten")) == ["Butter", "Zucker"]


async def test_recipe_suggestions_from_cookidoo_lists(hass, aioclient_mock):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_rezepte import FakeCookidoo

    from homeassistant.data_entry_flow import FlowResultType as T
    await listen(hass)
    fake = FakeCookidoo()
    koord = type("K", (), {"cookidoo": fake, "refreshed": 0})()

    async def _refresh():
        koord.refreshed += 1
    koord.async_request_refresh = _refresh
    added = []

    async def _add(ids):
        added.extend(ids)
    fake.add_ingredient_items_for_recipes = _add
    cookidoo_entry = MockConfigEntry(domain="cookidoo", data={})
    cookidoo_entry.add_to_hass(hass)
    cookidoo_entry.runtime_data = koord
    entry = await einrichten(hass, aioclient_mock)
    aioclient_mock.get("https://cookidoo.de/organize/de-DE/api/bookmark",
                       json={"bookmarks": [{"recipe": {"id": "r3", "title": "Käsebrot"}}]})
    # Optionen: Merkliste und Listen aus Cookidoo stehen zur Auswahl
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is T.FORM
    auswahl = next(k for k in r["data_schema"].schema if k == "rezeptlisten")
    werte = {**entry.data, "rezeptlisten": ["merkliste", "eigen:c1"], "vorrat": "Wasser, Salz, Zwiebeln"}
    r = await hass.config_entries.options.async_configure(r["flow_id"], werte)
    assert r["type"] is T.CREATE_ENTRY, r
    await hass.async_block_till_done()
    zustand = hass.states.get("sensor.angebote_wunschliste_rezeptvorschlage")
    assert zustand is not None and zustand.attributes["rezepte_werden_geladen"], zustand  # lädt im Hintergrund
    await hass.async_block_till_done(wait_background_tasks=True)
    await hass.async_block_till_done()
    zustand = hass.states.get("sensor.angebote_wunschliste_rezeptvorschlage")
    assert zustand.state == "2", zustand
    assert zustand.attributes["rezepte_gelesen"] == 3                           # Merkliste + Liste „Ideen“
    rezepte = zustand.attributes["rezepte"]
    assert [x["name"] for x in rezepte] == ["Butterbrot", "Zwiebelkuchen"]     # beide: alle Zutaten im Angebot
    assert rezepte[1]["angebote"][0]["text"] == "Kerrygold Penny 2,22"
    assert rezepte[1]["ohne_angebot"] == []                                     # Zwiebeln: Vorrat (eigenes Feld)
    assert auswahl is not None
    # Rezept auf die Cookidoo-Einkaufsliste: per Aktion
    await hass.services.async_call(DOMAIN, "rezept_einkaufen", {"rezept_id": "r1"}, blocking=True)
    assert added == ["r1"] and koord.refreshed == 1
    # … oder im Dashboard: Rezept wählen, Knopf drücken
    wahl = "select.angebote_wunschliste_rezept_wahlen"
    assert hass.states.get(wahl).attributes["options"] == ["Butterbrot (1/1 im Angebot)", "Zwiebelkuchen (1/1 im Angebot)"]
    await hass.services.async_call("select", "select_option", {"entity_id": wahl, "option": "Zwiebelkuchen (1/1 im Angebot)"},
                                   blocking=True)
    await hass.services.async_call("button", "press", {"entity_id": "button.angebote_wunschliste_rezept_auf_die_einkaufsliste"},
                                   blocking=True)
    assert added == ["r1", "r1"]
    # Dashboard-Karte aus HOMEASSISTANT.md: als YAML gelesen (wie Home Assistant) und mit dessen Vorlagen gerendert
    text = karte_rendern(hass)
    assert "| 2 | [Zwiebelkuchen](https://cookidoo.de/recipes/recipe/de-DE/r1) | 1/1 | 2,22 € | 0,44 € | 0,11 € |" in text, text
    assert "- **Butter** 50 g: Kerrygold Penny 2,22 (fürs Rezept 0,44 €)" in text
    assert "<details><summary><b>Zwiebelkuchen</b> · 1 von 1 im Angebot · 0,77 € gespart · 45 min</summary>" in text


def karte_rendern(hass):
    import yaml
    from pathlib import Path

    from homeassistant.helpers.template import Template
    doku = (Path(__file__).resolve().parents[1] / "HOMEASSISTANT.md").read_text()
    block = doku.split("```yaml\ntype: vertical-stack", 1)[1].split("\n```", 1)[0]
    karte = yaml.safe_load("type: vertical-stack" + block)
    assert karte["cards"][1]["entities"][1]["entity"] == "button.angebote_wunschliste_rezept_auf_die_einkaufsliste"
    return Template(karte["cards"][0]["content"], hass).async_render(parse_result=False)


async def test_rig_plug_follows_offer_finder(hass, aioclient_mock):
    import json
    import time

    from pytest_homeassistant_custom_component.common import async_mock_service
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    aufrufe_an = async_mock_service(hass, "switch", "turn_on")
    aufrufe_aus = async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set("switch.eve_energy_rig", "off")
    status = URL.rsplit("/", 1)[0] + "/rig-strom.json"
    aioclient_mock.get(status, text=json.dumps({"bedarf": True, "bis": time.time() + 3600, "grund": "Wochenlauf 2026-KW50",
                                                "phase": "einschalten"}))
    hass.config_entries.async_update_entry(entry, options={**entry.data, **entry.options, "rig_steckdose": "switch.eve_energy_rig"})
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in aufrufe_an] == ["switch.eve_energy_rig"]          # Bedarf: eingeschaltet
    assert hass.states.get("sensor.angebote_wunschliste_rig").state == "wird eingeschaltet"
    hass.states.async_set("switch.eve_energy_rig", "on")
    koordinator = entry.runtime_data
    # fertig, aber Herunterfahren gescheitert: Strom bleibt an
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    aioclient_mock.get(status, text=json.dumps({"bedarf": False, "heruntergefahren": False, "phase": "fehler",
                                                "text": "Herunterfahren abgelehnt"}))
    await koordinator.rig_pruefen()
    assert aufrufe_aus == []
    # sicher heruntergefahren: ausgeschaltet
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    aioclient_mock.get(status, text=json.dumps({"bedarf": False, "heruntergefahren": True, "phase": "aus"}))
    await koordinator.rig_pruefen()
    assert [c.data["entity_id"] for c in aufrufe_aus] == ["switch.eve_energy_rig"]
    # von Hand eingeschaltet (nicht von uns): wird nicht ausgeschaltet
    hass.states.async_set("switch.eve_energy_rig", "on")
    await koordinator.rig_pruefen()
    assert len(aufrufe_aus) == 1


async def test_rig_plug_power_cycle_when_rig_does_not_come_up(hass, aioclient_mock):
    """13.12.: Steckdose war schon an, Rig aus. Pi bittet um Stromzyklus: aus, 10 Minuten aus lassen, wieder an."""
    import json
    import time
    from types import SimpleNamespace
    from unittest.mock import patch

    from pytest_homeassistant_custom_component.common import async_mock_service

    from custom_components.angebote_wunschliste import coordinator as modul
    await listen(hass)
    entry = await einrichten(hass, aioclient_mock)
    aufrufe_an = async_mock_service(hass, "switch", "turn_on")
    aufrufe_aus = async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set("switch.eve_energy_rig", "on")
    jetzt = time.time()
    status = URL.rsplit("/", 1)[0] + "/rig-strom.json"
    aioclient_mock.get(status, text=json.dumps({"bedarf": True, "bis": jetzt + 3600, "zyklus": jetzt - 5, "zyklus_aus": 600,
                                                "phase": "stromzyklus", "text": "Rig nicht hochgekommen"}))
    hass.config_entries.async_update_entry(entry, options={**entry.data, **entry.options, "rig_steckdose": "switch.eve_energy_rig"})
    await hass.async_block_till_done()
    assert len(aufrufe_aus) == 1 and aufrufe_an == []                                   # Strom weg
    hass.states.async_set("switch.eve_energy_rig", "off")
    koordinator = entry.runtime_data
    with patch.object(modul, "time", SimpleNamespace(time=lambda: jetzt + 300)):
        await koordinator.rig_pruefen()
    assert aufrufe_an == []                                                             # bleibt 10 Minuten aus
    assert "wieder an um" in koordinator.rig["text"], koordinator.rig
    with patch.object(modul, "time", SimpleNamespace(time=lambda: jetzt + 620)):
        await koordinator.rig_pruefen()
    assert [c.data["entity_id"] for c in aufrufe_an] == ["switch.eve_energy_rig"]       # wieder an
    hass.states.async_set("switch.eve_energy_rig", "on")
    with patch.object(modul, "time", SimpleNamespace(time=lambda: jetzt + 700)):
        await koordinator.rig_pruefen()
    assert len(aufrufe_an) == 1 and len(aufrufe_aus) == 1                               # nur einmal je Bitte
    # nach der Arbeit sicher heruntergefahren: jetzt „von uns“ eingeschaltet, also wieder aus
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    aioclient_mock.get(status, text=json.dumps({"bedarf": False, "heruntergefahren": True, "phase": "aus"}))
    await koordinator.rig_pruefen()
    assert len(aufrufe_aus) == 2


async def test_old_prefix_is_switched_to_w(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, content=CSV)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "url": URL, "wunschliste": "todo.wunschliste", "einkaufsliste": "todo.einkaufsliste", "praefix": "Wunsch: ",
        "sortieren": False, "nach_maerkten": False})
    await hass.async_block_till_done()
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert "W: M&M's / Peanut Penny 1,99" in liste and not any(t.startswith("Wunsch:") for t in liste)


async def test_best_price_star_from_offer_history(hass, aioclient_mock):
    import datetime as dt
    await listen(hass)
    await wuensche(hass, "M&M's")
    alt = (HEUTE - dt.timedelta(days=14)).isoformat()
    verlauf = ("woche;haendler;artikel;variante;menge;preis_eur;app_preis_eur;streichpreis_eur;grundpreis_eur;"
               "grundpreis_einheit;gueltig_von;gueltig_bis;status;quelle;prospekt_seite;quelle_url\n"
               f"2026-KW48;LIDL;M&M'S Peanut;;;2,29;;;;;{alt};{alt};bestaetigt;prospekt_pdf;1;\n").encode("utf-8-sig")
    await einrichten(hass, aioclient_mock, weitere={URL.rsplit("/", 1)[0] + "/angebote.csv": verlauf})
    assert "W: M&M's / *Peanut Penny 1,99" in await eintraege(hass, "todo.einkaufsliste")


async def test_shopping_list_sorted_by_aisle_numbers(hass, aioclient_mock):
    await listen(hass)
    await wuensche(hass, "M&M's")
    for t in ("Toilettenpapier", "Butter", "Kartoffeln, kleines Netz", "Handschuhe"):
        await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": t}, blocking=True)
    entry = await einrichten(hass, aioclient_mock, sortieren=True)
    liste = sorted(await eintraege(hass, "todo.einkaufsliste"))           # so sortiert die Cookidoo-App
    assert liste == ["01. Kartoffeln, kleines Netz", "03. Butter / Kerrygold Penny 2,22", "11. Toilettenpapier",
                     "12. Handschuhe", "12. W: M&M's / Peanut Penny 1,99"], liste
    # Reihenfolge des eigenen Markts: Drogerie zuerst
    hass.config_entries.async_update_entry(entry, options={**entry.data, **entry.options, "sortieren": True, "reihenfolge": "Drogerie\nObst"})
    await hass.async_block_till_done()
    liste = sorted(await eintraege(hass, "todo.einkaufsliste"))
    assert liste[:2] == ["01. Toilettenpapier", "02. Kartoffeln, kleines Netz"], liste
    # ausgeschaltet: Nummern verschwinden wieder
    hass.config_entries.async_update_entry(entry, options={**entry.data, **entry.options, "sortieren": False})
    await hass.async_block_till_done()
    liste = await eintraege(hass, "todo.einkaufsliste")
    assert "Butter / Kerrygold Penny 2,22" in liste and not any(t[:2].isdigit() for t in liste), liste


async def test_unknown_items_sorted_by_ai_task_and_hand_corrections_stick(hass, aioclient_mock):
    """„Badeschaum“ kennt weder Wörterbuch noch Rig: die KI-Aufgabe (z. B. Google Gemini) ordnet ihn im selben Abgleich
    der Drogerie zu. Nummer von Hand geändert: bleibt und gilt beim nächsten Mal; die KI wird nicht erneut gefragt."""
    from homeassistant.core import SupportsResponse
    await listen(hass)
    fragen = []
    zuordnung = {"Badeschaum": "drogerie_haushalt", "Blumenerde": "sonstiges"}

    async def ki(call):
        fragen.append(dict(call.data))
        felder = call.data["structure"]
        return {"conversation_id": "1",
                "data": {k: zuordnung.get(f["description"].split("„")[1].rstrip("“"), "quatsch") for k, f in felder.items()}}

    hass.services.async_register("ai_task", "generate_data", ki, supports_response=SupportsResponse.ONLY)
    for t in ("Butter", "Badeschaum", "Blumenerde"):
        await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": t}, blocking=True)
    entry = await einrichten(hass, aioclient_mock, sortieren=True, ki="ai_task.google_ai_task")
    liste = sorted(await eintraege(hass, "todo.einkaufsliste"))
    assert liste == ["03. Butter / Kerrygold Penny 2,22", "11. Badeschaum", "12. Blumenerde"], liste
    assert len(fragen) == 1 and fragen[0]["entity_id"] == "ai_task.google_ai_task"
    assert sorted(f["description"] for f in fragen[0]["structure"].values()) == ["Abteilung für „Badeschaum“",
                                                                                 "Abteilung für „Blumenerde“"]
    # von Hand: Badeschaum zu den Konserven (05.) – bleibt so
    r = await hass.services.async_call(TODO, "get_items", {"entity_id": "todo.einkaufsliste"}, blocking=True,
                                       return_response=True)
    uid = next(i["uid"] for i in r["todo.einkaufsliste"]["items"] if i["summary"] == "11. Badeschaum")
    await hass.services.async_call(TODO, "update_item", {"entity_id": "todo.einkaufsliste", "item": uid,
                                                         "rename": "05. Badeschaum"}, blocking=True)
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    assert "05. Badeschaum" in await eintraege(hass, "todo.einkaufsliste")
    # abgehakt und nächste Woche neu aufgeschrieben: gelernte Nummer, keine neue Frage an die KI
    await hass.services.async_call(TODO, "remove_item", {"entity_id": "todo.einkaufsliste", "item": [uid]}, blocking=True)
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "Badeschaum"}, blocking=True)
    await hass.services.async_call(DOMAIN, "abgleichen", {}, blocking=True)
    await hass.async_block_till_done()
    assert "05. Badeschaum" in await eintraege(hass, "todo.einkaufsliste")
    assert len(fragen) == 1
    attr = hass.states.get("sensor.angebote_wunschliste_wunsche_im_angebot").attributes["abteilungen"]
    assert (attr["von_hand"], attr["per_ki"], attr["ohne_abteilung"], attr["fehler"]) == (1, 1, [], None), attr
    # nach einem Neustart ist alles noch da (gespeichert)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert "05. Badeschaum" in await eintraege(hass, "todo.einkaufsliste") and len(fragen) == 1


async def test_unreachable_ai_task_does_not_stop_the_sync(hass, aioclient_mock):
    await listen(hass)
    await hass.services.async_call(TODO, "add_item", {"entity_id": "todo.einkaufsliste", "item": "Badeschaum"}, blocking=True)
    await einrichten(hass, aioclient_mock, sortieren=True, ki="ai_task.gibt_es_nicht")  # kein ai_task-Dienst
    assert await eintraege(hass, "todo.einkaufsliste") == ["12. Badeschaum"]
    attr = hass.states.get("sensor.angebote_wunschliste_wunsche_im_angebot").attributes["abteilungen"]
    assert attr["ohne_abteilung"] == ["Badeschaum"] and attr["fehler"], attr
