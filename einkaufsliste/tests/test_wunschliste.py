import datetime
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from hilfen import BEISPIEL, FakeHA

import einkauf

MO, SA, SO, NAECHSTE = (datetime.date(2026, 11, 30), datetime.date(2026, 12, 5), datetime.date(2026, 12, 6),
                        datetime.date(2026, 12, 13))
ZUSATZ = """Lidl;14;Rougette Ofenkäse;;mit Preiselbeeren, 180-g-Packung (1 kg = 13.83);2,49;;3,29;;13,83 €/kg;2026-11-30;2026-12-05;bestätigt;;;
PENNY;16;M&M's Peanut;;250-g-Beutel (1 kg = 7.96);1,99;;;;7,96 €/kg;2026-11-30;2026-12-05;bestätigt;;;
ALDI_NORD;31;Arbeitshandschuhe;;Größen M–XL, 3 Paar;3,99;;;;;2026-11-30;2026-12-05;wahrscheinlich;;;
Lidl;42;Winterhandschuhe;;Touchscreen-geeignet;4,99;;;;;2026-11-30;2026-12-05;wahrscheinlich;;;
EDEKA;18;Käse-Gebäck;;mit Ofenkäse-Geschmack;1,49;;;;;2026-11-30;2026-12-05;bestätigt;;;
ALDI_NORD;14;Rougette Ofenkäse;;180 g;2,29;;;;12,72 €/kg;2026-12-07;2026-12-12;bestätigt;;;
"""


class Wunschliste(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.csv = self.tmp / 'angebotstabelle.csv'
        self.csv.write_text(BEISPIEL.read_text(encoding='utf-8-sig') + ZUSATZ, encoding='utf-8')
        self.ha = None
        self.ausgaben = []

    def tearDown(self):
        if self.ha:
            self.ha.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def umgebung(self, einkauf_liste, wuensche, beschreibung=False, wunsch_beschreibung=False):
        self.ha = FakeHA(einkauf_liste, beschreibung=beschreibung, weitere={'todo.wunschliste': wuensche},
                         weitere_beschreibung=wunsch_beschreibung)
        umg = einkauf.Umgebung(self.tmp / 'zustand')
        umg.cfg['homeassistant'].update(url=self.ha.url, token='geheim')
        umg.cfg['angebote']['dateien'] = [str(self.csv)]
        umg.cfg['wunschliste']['liste'] = 'todo.wunschliste'
        return umg

    def lauf(self, umg, heute=MO, **kw):
        return einkauf.lauf(umg, heute=heute, ausgabe=self.ausgaben.append, **kw)

    def wuensche_auf_liste(self):
        return [t for t in self.ha.text() if t.startswith('Wunsch: ')]

    def test_wuensche_im_angebot_landen_gekennzeichnet_auf_der_einkaufsliste(self):
        umg = self.umgebung(['Butter'], ['Ofenkäse', "M&M's", 'Handschuhe bei Aldi', 'Einhorn-Plüschtier'])
        s = self.lauf(umg)
        self.assertEqual(self.ha.text(), [
            'Butter / Markenbutter Aldi 1,59 · Kerrygold Penny 1,99 · Meggle Lidl 2,19 (App 1,89)',
            'Wunsch: Ofenkäse / Rougette Lidl 2,49',
            "Wunsch: M&M's / Peanut Penny 1,99",
            'Wunsch: Handschuhe bei Aldi / Arbeitshandschuhe Aldi 3,99'])     # nur Aldi, nicht die Lidl-Handschuhe
        self.assertEqual(self.ha.text('todo.wunschliste'), ['Ofenkäse', "M&M's", 'Handschuhe bei Aldi', 'Einhorn-Plüschtier'])
        self.assertEqual((s['wuensche_offen'], s['wuensche_im_angebot']), (4, 3))
        # zweiter Lauf: nichts ändert sich, Wunsch-Einträge werden nicht noch einmal "ergänzt"
        aufrufe = len(self.ha.aufrufe)
        self.lauf(umg)
        neue = [a for a in self.ha.aufrufe[aufrufe:] if a[0] == 'POST' and a[1] != '/api/services/todo/get_items']
        self.assertEqual(neue, [])
        sensor = self.ha.sensoren['sensor.einkaufsliste_angebote']['attributes']
        self.assertEqual([w['wunsch'] for w in sensor['wuensche']], ['Ofenkäse', "M&M's", 'Handschuhe bei Aldi'])
        self.assertEqual(sensor['wuensche_ohne_angebot'], ['Einhorn-Plüschtier'])

    def test_abgehakt_bleibt_weg_bis_zum_naechsten_angebot(self):
        umg = self.umgebung([], ['Ofenkäse'])
        self.lauf(umg)
        self.ha.item('Wunsch: Ofenkäse')['status'] = 'completed'   # gekauft
        self.lauf(umg)
        self.assertEqual(self.wuensche_auf_liste(), [])
        self.lauf(umg, heute=datetime.date(2026, 12, 1))
        self.assertEqual(self.wuensche_auf_liste(), [], 'dasselbe Angebot kommt nicht wieder')
        self.lauf(umg, heute=SO)                                    # neues Angebot ab Montag bei Aldi
        self.assertEqual(self.wuensche_auf_liste(), ['Wunsch: Ofenkäse / Rougette Aldi 2,29 ab Mo'])
        self.assertEqual(self.ha.text(alle=True).count('Wunsch: Ofenkäse / Rougette Lidl 2,49'), 1)  # abgehakter bleibt, wie er ist

    def test_geloescht_zaehlt_wie_abgehakt(self):
        umg = self.umgebung([], ['Ofenkäse'])
        self.lauf(umg)
        self.ha.items.clear()
        self.lauf(umg)
        self.assertEqual(self.wuensche_auf_liste(), [])

    def test_angebot_vorbei_eintrag_verschwindet(self):
        umg = self.umgebung([], ["M&M's"])
        self.lauf(umg)
        self.assertEqual(len(self.wuensche_auf_liste()), 1)
        self.lauf(umg, heute=SO)
        self.assertEqual(self.wuensche_auf_liste(), [])
        self.assertTrue(any('Wunsch entfernt' in a for a in self.ausgaben))

    def test_angebot_wechselt_eintrag_wird_aktualisiert(self):
        umg = self.umgebung([], ['Ofenkäse'])
        self.lauf(umg, heute=SA)
        uid = self.ha.item('Wunsch: Ofenkäse')['uid']
        self.assertEqual(self.wuensche_auf_liste(), ['Wunsch: Ofenkäse / Rougette Lidl 2,49 · Rougette Aldi 2,29 ab Mo'])
        self.lauf(umg, heute=SO)
        self.assertEqual(self.wuensche_auf_liste(), ['Wunsch: Ofenkäse / Rougette Aldi 2,29 ab Mo'])
        self.assertEqual(self.ha.item('Wunsch: Ofenkäse')['uid'], uid, 'derselbe Eintrag, kein neuer')

    def test_von_hand_geaendert_gehoert_euch(self):
        umg = self.umgebung([], ['Ofenkäse'])
        self.lauf(umg)
        self.ha.item('Wunsch: Ofenkäse')['summary'] = 'Ofenkäse für Samstag'
        self.lauf(umg)
        self.lauf(umg, heute=SO)
        self.assertEqual(self.ha.text(), ['Ofenkäse für Samstag'])

    def test_wunsch_geloescht_eigener_eintrag_wird_weggeraeumt(self):
        umg = self.umgebung(['Brot'], ['Ofenkäse', "M&M's"])
        self.lauf(umg)
        self.ha.listen['todo.wunschliste'][:] = [i for i in self.ha.listen['todo.wunschliste'] if i['summary'] != 'Ofenkäse']
        self.lauf(umg)
        self.assertEqual(self.ha.text(), ['Brot', "Wunsch: M&M's / Peanut Penny 1,99"])
        self.ha.listen['todo.wunschliste'][0]['status'] = 'completed'   # Wunsch abgehakt = nicht mehr gewünscht
        self.lauf(umg)
        self.assertEqual(self.ha.text(), ['Brot'])

    def test_steht_schon_normal_auf_der_liste(self):
        umg = self.umgebung(['Ofenkäse'], ['Ofenkäse'], wunsch_beschreibung=True)
        self.lauf(umg)
        self.assertEqual(self.ha.text(), ['Ofenkäse / Rougette Lidl 2,49'])
        beschreibung = self.ha.listen['todo.wunschliste'][0]['description']
        self.assertIn('Rougette Ofenkäse – Lidl 2,49 €', beschreibung)
        self.assertIn('steht schon auf der Einkaufsliste', beschreibung)

    def test_beschreibungen_auf_beiden_listen(self):
        umg = self.umgebung([], ['Ofenkäse', 'Einhorn'], beschreibung=True, wunsch_beschreibung=True)
        self.ha.listen['todo.wunschliste'][0]['description'] = 'den mit Preiselbeeren'
        self.lauf(umg)
        wunsch = self.ha.item('Wunsch: Ofenkäse')
        self.assertIn('Von der Wunschliste', wunsch['description'])
        ofen, einhorn = self.ha.listen['todo.wunschliste']
        self.assertTrue(ofen['description'].startswith('den mit Preiselbeeren\n\nAngebote (automatisch):\n• Rougette Ofenkäse – Lidl'))
        self.assertNotIn('description', einhorn)
        self.lauf(umg, heute=NAECHSTE)                              # nichts mehr im Angebot
        self.assertEqual(ofen['description'], 'den mit Preiselbeeren')
        self.assertEqual(self.wuensche_auf_liste(), [])

    def test_keine_schwachen_treffer_bei_wuenschen(self):
        umg = self.umgebung([], ['Ofenkäse'])
        self.lauf(umg)
        self.assertNotIn('Gebäck', ' '.join(self.ha.text()))        # "Ofenkäse-Geschmack" steht nur im Kleingedruckten

    def test_trockenlauf_und_vorschau(self):
        umg = self.umgebung([], ['Ofenkäse'])
        puffer = io.StringIO()
        with redirect_stdout(puffer):
            einkauf.befehl_probe(umg, None)
        self.assertEqual(self.ha.text(), [])
        self.assertIn('neu auf die Einkaufsliste: Wunsch: Ofenkäse / Rougette', puffer.getvalue())

    def test_zuruecksetzen_entfernt_wunsch_eintraege(self):
        umg = self.umgebung(['Butter'], ['Ofenkäse'], wunsch_beschreibung=True)
        self.lauf(umg)
        with redirect_stdout(io.StringIO()):
            einkauf.befehl_zuruecksetzen(umg, None)
        self.assertEqual(self.ha.text(), ['Butter'])
        self.assertIsNone(self.ha.listen['todo.wunschliste'][0].get('description'))

    def test_fehler_beim_hinzufuegen_wird_beim_naechsten_lauf_wiederholt(self):
        umg = self.umgebung([], ['Ofenkäse'])
        original = einkauf.HomeAssistant.eintrag_hinzufuegen

        def kaputt(*a, **k):
            raise einkauf.HAFehler('kaputt')
        einkauf.HomeAssistant.eintrag_hinzufuegen = kaputt
        try:
            s = self.lauf(umg)
        finally:
            einkauf.HomeAssistant.eintrag_hinzufuegen = original
        self.assertTrue(any('kaputt' in f for f in s['fehler']))
        self.lauf(umg)
        self.assertEqual(self.wuensche_auf_liste(), ['Wunsch: Ofenkäse / Rougette Lidl 2,49'])
        gedaechtnis = json.loads((umg.zustand / 'wuensche.json').read_text())
        self.assertEqual(len([z for z in gedaechtnis.values() if z['uid']]), 1)

    def test_ohne_wunschliste_unveraendert(self):
        umg = self.umgebung(['Wunsch: Ofenkäse'], ['Ofenkäse'])
        umg.cfg['wunschliste']['liste'] = None
        self.lauf(umg)
        self.assertEqual(self.ha.text(), ['Wunsch: Ofenkäse / Rougette Lidl 2,49'])  # normaler Eintrag ohne Wunschliste

    def test_jetson_fragen_auch_fuer_wuensche(self):
        umg = self.umgebung([], ['Ofenkäse'])
        umg.cfg['ki'].update(aktiv=True, angebote_einordnen=False)
        self.lauf(umg)
        fragen = json.loads((umg.zustand / 'ki-fragen.json').read_text())
        self.assertIn('Ofenkäse', [f['eintrag'] for f in fragen['pruefen']])


if __name__ == '__main__':
    unittest.main()
