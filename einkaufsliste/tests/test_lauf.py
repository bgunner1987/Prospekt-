import csv
import datetime
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from hilfen import BEISPIEL, FakeHA

import einkauf
from ha_api import HAFehler, HomeAssistant

HEUTE = datetime.date(2026, 12, 1)


class LaufGegenHomeAssistant(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.csv = self.tmp / 'angebotstabelle.csv'
        shutil.copy(BEISPIEL, self.csv)
        self.ha = None
        self.ausgaben = []

    def tearDown(self):
        if self.ha:
            self.ha.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def umgebung(self, eintraege, **ha_optionen):
        self.ha = FakeHA(eintraege, **ha_optionen)
        umg = einkauf.Umgebung(self.tmp / 'zustand')
        umg.cfg['homeassistant'].update(url=self.ha.url, token='geheim', liste='todo.einkaufsliste')
        umg.cfg['angebote']['dateien'] = [str(self.csv)]
        return umg

    def lauf(self, umg, **kw):
        return einkauf.lauf(umg, heute=kw.pop('heute', HEUTE), ausgabe=self.ausgaben.append, **kw)

    def updates(self):
        return [a for a in self.ha.aufrufe if a[1] == '/api/services/todo/update_item']

    def test_ergaenzen_stabil_und_ohne_doppelte_zusaetze(self):
        umg = self.umgebung(['Butter', 'Hack', 'Klopapier', 'Brot', '2x Milch'])
        s = self.lauf(umg)
        self.assertEqual(self.ha.text(), [
            'Butter / Markenbutter Aldi 1,59 · Kerrygold Penny 1,99 · Meggle Lidl 2,19 (App 1,89)',
            'Hack / Hackfleisch gemischt Penny 2,99 · Schweinehack Rewe 3,49 · Rinderhackfleisch Lidl 4,99',
            'Klopapier / Hakle Kaufland 3,99 (App 3,49) · Kokett Aldi 4,49',
            'Brot',
            '2x Milch / H-Milch Aldi 0,99 · Weidemilch Edeka 1,15'])
        self.assertEqual((s['eintraege'], s['mit_angebot'], s['geaendert']), (5, 4, 4))
        anzahl = len(self.updates())
        self.lauf(umg)
        self.lauf(umg)
        self.assertEqual(len(self.updates()), anzahl, 'Ein zweiter Lauf darf nichts ändern')
        self.assertNotIn('description', json.dumps(self.updates()))  # Liste ohne Beschreibungen

    def test_abgelaufene_angebote_verschwinden_wieder(self):
        umg = self.umgebung(['Butter'])
        self.lauf(umg)
        self.assertIn('Kerrygold', self.ha.text()[0])
        self.lauf(umg, heute=datetime.date(2026, 12, 6))  # Sonntag: Wochenangebote abgelaufen, neues Kerrygold ab Montag
        self.assertEqual(self.ha.text(), ['Butter / Kerrygold Penny 2,29 ab Mo'])
        self.lauf(umg, heute=datetime.date(2026, 12, 13))
        self.assertEqual(self.ha.text(), ['Butter'])

    def test_benutzer_aendert_eintrag(self):
        umg = self.umgebung(['Butter'])
        self.lauf(umg)
        self.ha.items[0]['summary'] = 'Kerrygold Butter'          # jemand schreibt den Eintrag neu
        self.lauf(umg)
        self.assertEqual(self.ha.text(), ['Kerrygold Butter / Kerrygold Penny 1,99'])
        self.ha.items[0]['summary'] = 'Kerrygold Butter / Kerrygold Penny 1,99 / Meggle Lidl 2,19'  # fremd kopiert
        self.lauf(umg)
        self.assertEqual(self.ha.text(), ['Kerrygold Butter / Kerrygold Penny 1,99'])

    def test_ohne_gedaechtnis_wird_eigener_zusatz_erkannt(self):
        umg = self.umgebung(['Butter'])
        self.lauf(umg)
        (umg.zustand / 'gedaechtnis.json').unlink()
        self.lauf(umg)
        self.assertEqual(self.ha.text()[0].count(' / '), 1)

    def test_fehlende_tabelle_laesst_liste_in_ruhe(self):
        umg = self.umgebung(['Butter'])
        self.lauf(umg)
        vorher = self.ha.text()
        self.csv.unlink()
        s = self.lauf(umg)
        self.assertEqual(self.ha.text(), vorher)
        self.assertTrue(s['fehler'])
        self.assertIn('Liste bleibt unverändert', self.ausgaben[-1])

    def test_beschreibung_wenn_die_liste_sie_kann(self):
        umg = self.umgebung(['Butter', 'Brot'], beschreibung=True)
        self.ha.items[0]['description'] = 'für den Kuchen'
        self.lauf(umg)
        b = self.ha.items[0]['description']
        self.assertTrue(b.startswith('für den Kuchen\n\nAngebote (automatisch):\n'
                                     '• Deutsche Markenbutter – Aldi 1,59 €, 6,36 €/kg, bis Sa 05.12.\n'
                                     '• KERRYGOLD Original Irische Butter – Penny 1,99 €, 7,96 €/kg, bis Sa 05.12.\n'
                                     '• Meggle Feine Butter – Lidl 2,19 €, mit App 1,89 €, 8,76 €/kg, bis Sa 05.12.\n'
                                     'Stand der Angebote: '), b)
        self.assertNotIn('description', self.ha.items[1])
        anzahl = len(self.updates())
        self.lauf(umg)
        self.assertEqual(len(self.updates()), anzahl)
        # Zurücksetzen entfernt Zusatz und unseren Beschreibungsteil, nicht den eigenen Text
        with redirect_stdout(io.StringIO()):
            einkauf.befehl_zuruecksetzen(umg, None)
        self.assertEqual(self.ha.text(), ['Butter', 'Brot'])
        self.assertEqual(self.ha.items[0]['description'], 'für den Kuchen')

    def test_nur_beschreibung_namen_bleiben_sauber(self):
        umg = self.umgebung(['Butter'], beschreibung=True)
        self.lauf(umg)
        self.assertTrue(self.ha.text()[0].startswith('Butter / '))
        umg.cfg['anzeige']['im_namen'] = False
        self.lauf(umg)
        self.assertEqual(self.ha.text(), ['Butter'])
        self.assertIn('KERRYGOLD Original Irische Butter – Penny 1,99 €', self.ha.items[0]['description'])

    def test_im_namen_aus_aber_liste_ohne_beschreibung(self):
        umg = self.umgebung(['Butter'])
        umg.cfg['anzeige']['im_namen'] = False
        self.lauf(umg)
        self.assertTrue(self.ha.text()[0].startswith('Butter / '), 'ohne Beschreibung bleibt nur der Name')

    def test_beschreibung_ausgeschaltet(self):
        umg = self.umgebung(['Butter'], beschreibung=True)
        umg.cfg['anzeige']['beschreibung'] = 'nein'
        self.lauf(umg)
        self.assertNotIn('description', json.dumps(self.updates()))

    def test_sensor_fuer_das_dashboard(self):
        umg = self.umgebung(['Butter', 'Brot'])
        self.lauf(umg)
        sensor = self.ha.sensoren['sensor.einkaufsliste_angebote']
        self.assertEqual(sensor['state'], 1)
        self.assertEqual(sensor['attributes']['eintraege'][0]['eintrag'], 'Butter')
        self.assertEqual(sensor['attributes']['eintraege'][0]['vorschlaege'][0]['haendler'], 'Aldi')
        self.assertEqual(sensor['attributes']['ohne_angebot'], ['Brot'])
        n = sum(1 for a in self.ha.aufrufe if a[1].startswith('/api/states/sensor'))
        self.lauf(umg)
        self.assertEqual(sum(1 for a in self.ha.aufrufe if a[1].startswith('/api/states/sensor')), n, 'unveränderter Sensor wird nicht neu gesetzt')

    def test_trockenlauf_schreibt_nichts(self):
        umg = self.umgebung(['Butter'])
        s = self.lauf(umg, trocken=True)
        self.assertEqual(self.ha.text(), ['Butter'])
        self.assertEqual(s['aenderungen'][0].nachher[:8], 'Butter /')
        self.assertFalse((umg.zustand / 'gedaechtnis.json').exists())

    def test_alte_antwortform_von_home_assistant(self):
        umg = self.umgebung(['Butter'], alte_antwortform=True)
        self.lauf(umg)
        self.assertIn('Kerrygold', self.ha.text()[0])

    def test_fehler_beim_schreiben_wird_gemeldet_und_nicht_gemerkt(self):
        umg = self.umgebung(['Butter'])
        self.ha.fehler_bei_update = True
        s = self.lauf(umg)
        self.assertTrue(any('Butter' in f for f in s['fehler']))
        gedaechtnis = json.loads((umg.zustand / 'gedaechtnis.json').read_text())
        self.assertEqual(list(gedaechtnis.values())[0]['geschrieben'], 'Butter')

    def test_falscher_token(self):
        umg = self.umgebung(['Butter'])
        umg.cfg['homeassistant']['token'] = 'falsch'
        with self.assertRaises(HAFehler) as ctx:
            self.lauf(umg)
        self.assertIn('401', str(ctx.exception))

    def test_listen_finden_und_pruefen(self):
        self.ha = FakeHA(['Butter'], beschreibung=True)
        ha = HomeAssistant(self.ha.url, 'geheim')
        self.assertEqual(ha.pruefen(), 'API running.')
        self.assertEqual([l['entity_id'] for l in ha.todo_listen()], ['todo.einkaufsliste'])
        self.assertTrue(ha.beschreibung_moeglich('todo.einkaufsliste'))
        with self.assertRaises(HAFehler):
            HomeAssistant('homeassistant.local:8123', 'x')

    def test_einstellungen_nur_fuer_den_benutzer_lesbar(self):
        umg = self.umgebung([])
        umg.speichern()
        self.assertEqual(os.stat(umg.einstellungen_datei).st_mode & 0o777, 0o600)

    def test_kommandozeile_suche_und_demo(self):
        umg = self.umgebung([])
        umg.speichern()
        puffer = io.StringIO()
        with redirect_stdout(puffer):
            einkauf.main(['--zustand', str(umg.zustand), 'suche', 'Hack', '--heute', '2026-12-01'])
            einkauf.main(['--zustand', str(umg.zustand), 'demo'])
        text = puffer.getvalue()
        self.assertIn('Hack / Hackfleisch gemischt Penny 2,99', text)
        self.assertIn('Klopapier            → Klopapier / Hakle Kaufland 3,99', text)

    def test_zeitplan_zeilen(self):
        import cronplan
        z = cronplan.zeilen('/home/user/einkaufsliste-angebote/aktuell/einkauf.py', '/home/user/einkaufsliste-angebote/zustand', 5, 30, ki=True,
                            python='/usr/bin/python3')
        self.assertEqual(len(z), 2)
        self.assertTrue(z[0].startswith('*/5 * * * * /usr/bin/python3 -I -B /home/user/einkaufsliste-angebote/aktuell/einkauf.py'))
        self.assertIn(' lauf --still >> ', z[0])
        self.assertTrue(z[1].startswith('7-59/30 * * * * '))
        self.assertTrue(all(x.endswith(cronplan.MARKE) for x in z))


class AndereCsvQuelle(unittest.TestCase):
    """Die Schnittstelle ist nur die CSV: auch eine selbst gebaute Tabelle funktioniert."""

    def test_minimale_tabelle(self):
        tmp = Path(tempfile.mkdtemp())
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=';')
        w.writerow(['Händler', 'Artikel', 'Preis €'])
        w.writerow(['NETTO', 'Zewa Klopapier 8 Rollen', '2,99'])
        (tmp / 'a.csv').write_text(buf.getvalue(), encoding='utf-8')
        ha = FakeHA(['Toilettenpapier'])
        try:
            umg = einkauf.Umgebung(tmp / 'zustand')
            umg.cfg['homeassistant'].update(url=ha.url, token='geheim')
            umg.cfg['angebote']['dateien'] = [str(tmp / 'a.csv')]
            einkauf.lauf(umg, heute=HEUTE, ausgabe=lambda *_: None)
            self.assertEqual(ha.text(), ['Toilettenpapier / Zewa Netto 2,99'])
        finally:
            ha.stop()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
