"""0.9.13: Wochenlauf aus der crontab (montags, ganze Woche, Bildprüfung und Suchbegriffe auf dem Rig)."""
import contextlib
import json
import sys
import time
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Zeitplan(unittest.TestCase):
    def test_cron_line_for_weekly_run_with_hourly_retries_and_state(self):
        from beschaffung import zeitplan
        plan = json.loads((ROOT / 'beschaffung' / 'quellen.json').read_text())['zeitplan']
        self.assertEqual(plan['wochenlauf'], 'So 07:30-21:30')
        lines = zeitplan.lines_for(ROOT, '/home/user/zustand', plan, python='/usr/bin/python3')
        self.assertEqual(len(lines), 3)
        week = lines[-1]
        self.assertTrue(week.startswith('30 7-21 * * 0 AF060_STATE=/home/user/zustand /usr/bin/python3 -I -B '), week)
        self.assertIn('client.py wochenlauf >> /home/user/zustand/wochenlauf.log 2>&1', week)
        self.assertTrue(all(line.endswith(zeitplan.MARK) for line in lines))       # wird beim nächsten Einrichten ersetzt
        self.assertEqual(zeitplan.wochenlauf_line(ROOT, '/z', 'So 08:15'), zeitplan.wochenlauf_line(ROOT, '/z', 'So 08:15'))
        self.assertTrue(zeitplan.wochenlauf_line(ROOT, '/z', 'So 08:15', python='p').startswith('15 8 * * 0 '))
        self.assertIsNone(zeitplan.wochenlauf_line(ROOT, '/z', None))
        self.assertEqual(len(zeitplan.lines_for(ROOT, '/z', {'uhrzeiten': ['06:40']})), 1)


class Wochenlauf(unittest.TestCase):
    def test_sunday_targets_next_week(self):
        import datetime
        import client
        self.assertEqual(client.target_monday(datetime.date(2026, 12, 6)), datetime.date(2026, 12, 7))   # Sonntag
        self.assertEqual(client.target_monday(datetime.date(2026, 12, 5)), datetime.date(2026, 12, 7))   # Samstag
        self.assertEqual(client.target_monday(datetime.date(2026, 12, 1)), datetime.date(2026, 12, 1))   # Dienstag: heute

    def test_state_decides_new_run_catch_up_late_flyer_or_nothing(self):
        import client
        from autonomy.common import VERSION
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertEqual(client.weekly_state(state, '2026-KW50', ['a']), 'neu')
            (state / 'wochenlauf.json').write_text(json.dumps({'woche': '2026-KW50', 'pdfs': ['a', 'b']}))
            (state / 'selected-sources-plan.json').write_text(json.dumps({'week': '2026-KW49', 'selection_method': 'stichprobe'}))
            (state / 'complete.json').write_text(json.dumps({'version': VERSION}))
            self.assertEqual(client.weekly_state(state, '2026-KW50', ['a', 'b']), 'neu')       # nur Stichprobe: ganze Woche fehlt
            (state / 'selected-sources-plan.json').write_text(json.dumps({'week': '2026-KW49', 'selection_method': 'alle'}))
            self.assertEqual(client.weekly_state(state, '2026-KW50', ['a', 'b']), 'pruefen')   # Rig war aus: nachholen
            (state / 'complete.json').write_text(json.dumps({'version': VERSION, 'bildpruefung': {'rig': True}}))
            self.assertEqual(client.weekly_state(state, '2026-KW50', ['a', 'b']), 'fertig')
            self.assertEqual(client.weekly_state(state, '2026-KW50', ['a', 'b', 'c']), 'neu')  # Nachzügler-Prospekt
            self.assertEqual(client.weekly_state(state, '2026-KW51', ['a', 'b']), 'neu')       # neue Woche

    def run_weekly(self, state, pdfs, weekly_state=None):
        import os
        import client
        import quellen
        from beschaffung import woche
        patches = [unittest.mock.patch.object(client, 'STATE', state), unittest.mock.patch.object(client, 'main'),
                   unittest.mock.patch.object(woche, 'run', return_value={'neue_seiten': 3}),
                   unittest.mock.patch.object(quellen, 'zielprospekte', return_value=pdfs),
                   unittest.mock.patch.object(quellen, '_fitz', return_value=None),
                   unittest.mock.patch.object(client, 'rig_bereitstellen', return_value='Rig (Test)'),
                   unittest.mock.patch.dict(os.environ, {}, clear=False)]
        if weekly_state:
            patches.append(unittest.mock.patch.object(client, 'weekly_state', return_value=weekly_state))
        with contextlib.ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            result = client.weekly_run()
            return result, mocks[1], dict(os.environ)

    def test_weekly_run_requests_new_selection_without_jetson(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            result, main, env = self.run_weekly(state, ['a', 'b'])
            self.assertEqual(result, 'neu')
            main.assert_called_once()
            self.assertTrue((state / 'neue-auswahl-angefordert').is_file())
            self.assertEqual(json.loads((state / 'wochenlauf.json').read_text())['pdfs'], ['a', 'b'])
            self.assertEqual((env['AF_ALLE_SEITEN'], env['AF_OHNE_JETSON'], env['AF_WOCHENLAUF'], env['AF_ABRUF_ERLEDIGT']),
                             ('1', '1', '1', '1'))                                         # Jetson macht tagsüber Spracherkennung
            result, main, _ = self.run_weekly(state, ['a', 'b'], weekly_state='fertig')
            self.assertEqual(result, 'fertig')
            main.assert_not_called()

    def test_no_flyer_for_next_week_yet_starts_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            result, main, _ = self.run_weekly(state, [])
            self.assertEqual(result, 'warten')
            main.assert_not_called()
            self.assertFalse((state / 'neue-auswahl-angefordert').exists())              # alter Lauf bleibt stehen

    def test_expired_flyers_never_count_in_weekly_run(self):
        import quellen
        pages = [{'retailer': 'REWE', 'valid_from': '2026-11-30', 'valid_to': '2026-12-05', 'pdf_sha256': 'alt'},
                 {'retailer': 'EDEKA', 'valid_from': '2026-11-30', 'valid_to': '2026-12-05', 'pdf_sha256': 'alt2'},
                 {'retailer': 'EDEKA', 'valid_from': '2026-12-07', 'valid_to': '2026-12-12', 'pdf_sha256': 'neu'},
                 {'retailer': 'KAUFLAND', 'valid_from': '2026-12-03', 'valid_to': '2026-12-09', 'pdf_sha256': 'kl'}]
        sel = {p['pdf_sha256'] for p in quellen.target_pages(pages, '2026-12-07', only_valid=True)}
        self.assertEqual(sel, {'neu', 'kl'})                       # REWE ohne neuen Prospekt: nicht die Vorwoche
        self.assertIn('alt', {p['pdf_sha256'] for p in quellen.target_pages(pages, '2026-12-07')})   # sonst wie bisher

    def test_new_package_reevaluates_same_pages_of_finished_text_run(self):
        import client
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            plan = {'mode': 'weekly_download', 'week': '2026-KW49', 'pages': [], 'plan_id': 'x'}
            (state / 'selected-sources-plan.json').write_text(json.dumps(plan))
            (state / 'complete.json').write_text(json.dumps({'modus': 'pdf_textebene'}))
            (state / 'angebotstabelle.json').write_text('{}')
            (state / 'wochenlauf.json').write_text('{"woche": "2026-KW50"}')
            with unittest.mock.patch.object(client, 'STATE', state):
                moved, reused = client.new_package_run()
            self.assertTrue(reused)
            self.assertEqual(json.loads((state / 'selected-sources-plan.json').read_text()), plan)  # gleiche Seiten, kein Abruf
            self.assertFalse((state / 'complete.json').exists())                                    # wird neu ausgewertet
            self.assertTrue((moved / 'angebotstabelle.json').is_file())
            self.assertTrue((state / 'wochenlauf.json').is_file())                                  # bleibt über Laufwechsel
            # Lauf aus dem OCR-Weg oder nicht fertig: wie bisher neu abrufen und auswählen
            (state / 'complete.json').write_text(json.dumps({'modus': 'ocr'}))
            with unittest.mock.patch.object(client, 'STATE', state):
                moved, reused = client.new_package_run()
            self.assertFalse(reused)
            self.assertFalse((state / 'selected-sources-plan.json').exists())

    def test_new_package_keeps_a_week_already_checked_by_the_rig(self):
        import os
        import client
        from autonomy.common import VERSION
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / 'complete.json').write_text(json.dumps({'modus': 'pdf_textebene', 'version': 'alt', 'bildpruefung': {'rig': True}}))
            (state / 'angebotstabelle.json').write_text(json.dumps({'angebote': [{'artikel': 'x'}], 'zusammenfassung': {}}))
            geschrieben = []
            with unittest.mock.patch.object(client, 'STATE', state), \
                    unittest.mock.patch('angebote.wochentabelle.write_outputs', lambda st, t: geschrieben.append(t)), \
                    unittest.mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop('AF_NEU_AUSWERTEN', None)
                self.assertTrue(client.keep_checked_week())
                self.assertEqual(len(geschrieben), 1)
                self.assertEqual(json.loads((state / 'complete.json').read_text())['version'], VERSION)
                os.environ['AF_NEU_AUSWERTEN'] = '1'
                self.assertFalse(client.keep_checked_week())                      # neu auswerten erzwungen
                os.environ.pop('AF_NEU_AUSWERTEN')
                (state / 'complete.json').write_text(json.dumps({'modus': 'pdf_textebene'}))
                self.assertFalse(client.keep_checked_week())                      # ohne Rig-Prüfung: wie bisher

    def test_text_path_does_not_render_page_images(self):
        source = (ROOT / 'client.py').read_text()
        self.assertIn('prepare_weekly_sources(ROOT,STATE,progress,render=False)', source)
        self.assertIn("if sources.get('unrendered'):sources=prepare_weekly_sources(ROOT,STATE,progress)", source)
        self.assertIn("if os.environ.get('AF_WOCHENLAUF')=='1':raise", source)          # crontab wartet nie auf Uploads

    def test_rig_check_adds_search_terms_and_survives_their_failure(self):
        source = (ROOT / 'client.py').read_text()
        self.assertIn("tags=_suchbegriffe(rig,say)", source)
        self.assertIn("elif sys.argv[1:]==['wochenlauf']:", source)
        import client
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            broken = unittest.mock.Mock()
            broken.suchbegriffe_ergaenzen.side_effect = RuntimeError('Rig aus')
            with unittest.mock.patch.object(client, 'STATE', state):
                self.assertIn('nicht ergänzt', client._suchbegriffe(broken, print))
                self.assertTrue((state / 'suchbegriffe-fehler.json').is_file())


    def test_search_terms_even_when_the_image_model_crashes(self):
        """0.9.37 (28.12.): qwen3-vl fiel aus, 7 von 209 ALDI-Artikeln hatten Suchbegriffe."""
        import client
        from angebote import rig
        for fehler, soll in ((rig.RigCrash('qwen3-vl auf dem Rig ausgefallen'), 1), (rig.RigGone('weg'), 0)):
            with tempfile.TemporaryDirectory() as tmp:
                state = Path(tmp)
                with unittest.mock.patch.object(client, 'STATE', state), unittest.mock.patch.object(client, 'register'), \
                        unittest.mock.patch('quellen._fitz'), unittest.mock.patch.object(client, 'progress'), \
                        unittest.mock.patch.object(rig, 'weekly_check', side_effect=fehler), \
                        unittest.mock.patch.object(rig, 'suchbegriffe_ergaenzen', return_value=209) as terms, \
                        unittest.mock.patch.object(client, '_rig_freigeben', return_value=' Rig aus.') as off:
                    client.rig_check_process()
                self.assertEqual((terms.call_count, off.call_count), (soll, 1), str(fehler))
                self.assertTrue((state / 'bildpruefung-fehler.json').is_file())
                self.assertFalse((state / 'complete.json').is_file())  # der nächste Wochenlauf holt die Bildprüfung nach


class RigStrom(unittest.TestCase):
    """0.9.16: Steckdose des Rigs über Home Assistant – Pi meldet Bedarf und sicheres Aus (zustand/rig-strom.json)."""

    def test_request_is_limited_per_week_and_expires(self):
        from angebote import rigstrom
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertTrue(rigstrom.anfordern(state, 'Wochenlauf', '2026-KW50', jetzt=1000))
            self.assertTrue(rigstrom.bedarf_aktiv(state, jetzt=1001))
            self.assertFalse(rigstrom.bedarf_aktiv(state, jetzt=1000 + rigstrom.BEDARF_MINUTEN * 60 + 1))   # abgelaufen
            rigstrom.melden(state, bedarf=False, heruntergefahren=False)
            self.assertTrue(rigstrom.anfordern(state, 'Wochenlauf', '2026-KW50', jetzt=5000))            # zweiter Versuch
            rigstrom.melden(state, bedarf=False)
            self.assertFalse(rigstrom.anfordern(state, 'Wochenlauf', '2026-KW50', jetzt=9000))           # kein Pendeln
            self.assertTrue(rigstrom.anfordern(state, 'Wochenlauf', '2026-KW51', jetzt=9000))            # neue Woche

    def bereitstellen(self, state, finden, offen=lambda host, port: False):
        from angebote import rigstrom
        uhr = [0.0]

        def schlafen(sekunden):
            uhr[0] += sekunden
        url, text = rigstrom.bereitstellen(state, '2026-KW51', lambda: finden(uhr[0]), offen=offen, schlafen=schlafen,
                                           uhr=lambda: uhr[0])
        return url, text, uhr[0]

    def test_power_cycle_when_plug_was_already_on_but_rig_stayed_off(self):
        # 13.12.: Steckdose seit der Vorwoche an, Rig aus – nach 10 Minuten ohne Antwort: aus, 10 Minuten, wieder an
        from angebote import rigstrom
        adresse = 'http://192.168.178.223:11434'
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / 'rig').mkdir()
            (state / 'rig' / 'adresse.json').write_text(json.dumps({'rig': adresse}))
            zyklus = []

            def finden(t):
                if rigstrom.status(state).get('zyklus') and not zyklus:
                    zyklus.append(t)
                return adresse if zyklus and t > zyklus[0] + rigstrom.ZYKLUS_AUS_SEKUNDEN + 120 else None
            url, text, _ = self.bereitstellen(state, finden)
            self.assertEqual(url, adresse)
            self.assertIn('Stromzyklus', text)
            self.assertGreaterEqual(zyklus[0], rigstrom.HOCHFAHREN_SEKUNDEN)           # erst nach 10 Minuten Warten
            d = rigstrom.status(state)
            self.assertEqual((d['zyklen'], d['zyklus_aus'], d['phase'], d['bedarf']), (1, 600, 'laeuft', True))

    def test_no_power_cycle_while_rig_answers_and_at_most_two_per_week(self):
        from angebote import rigstrom
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / 'rig').mkdir()
            (state / 'rig' / 'adresse.json').write_text(json.dumps({'rig': 'http://192.168.178.223:11434'}))
            url, text, dauer = self.bereitstellen(state, lambda t: None, offen=lambda host, port: port == 22)
            self.assertIsNone(url)
            self.assertIn('SSH', text)                                                  # läuft: nie Strom weg
            self.assertNotIn('zyklus', rigstrom.status(state))
            self.assertLess(dauer, rigstrom.HOCHFAHREN_SEKUNDEN + 30)
            for erwartet in (1, 2, 2):                                                  # stündliche Versuche
                url, text, _ = self.bereitstellen(state, lambda t: None)
                self.assertEqual(rigstrom.status(state)['zyklen'], erwartet)
            self.assertIn('nach 10 Minuten nicht erreichbar', text)
            self.assertTrue(rigstrom.anfordern(state, 'Wochenlauf', '2026-KW52'))
            self.assertEqual(rigstrom.status(state)['zyklen'], 0)                      # neue Woche

    def test_rig_switched_on_by_hand_after_request_is_used_and_shut_down_later(self):
        import client
        from angebote import rigstrom
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with unittest.mock.patch.object(client, 'STATE', state), \
                    unittest.mock.patch('angebote.rig.known_rig', return_value='http://192.168.178.223:11434'):
                self.assertIn('bleibt an', client.rig_bereitstellen('2026-KW51'))         # nicht angefordert
                rigstrom.anfordern(state, 'Wochenlauf', '2026-KW51')
                self.assertIn('wird danach heruntergefahren', client.rig_bereitstellen('2026-KW51'))
            self.assertEqual(rigstrom.status(state)['phase'], 'laeuft')

    def run_shutdown(self, returncode, antworten, stderr=''):
        from angebote import rigstrom
        uhr = [0.0]
        befehle = []

        def ausfuehren(cmd):
            befehle.append(cmd)
            return SimpleNamespace(returncode=returncode, stdout='', stderr=stderr)

        def offen(host, port):
            return antworten(uhr[0], port)

        def schlafen(s):
            uhr[0] += s
        with tempfile.TemporaryDirectory() as tmp:
            ok, text = rigstrom.herunterfahren(Path(tmp), 'http://192.168.178.223:11434', ausfuehren=ausfuehren, offen=offen,
                                               schlafen=schlafen, uhr=lambda: uhr[0])
        return ok, text, befehle

    def test_shutdown_reports_off_only_after_a_quiet_minute(self):
        ok, text, befehle = self.run_shutdown(255, lambda t, port: t < 30)     # nach 30 s weg, Verbindung riss ab (255)
        self.assertTrue(ok, text)
        self.assertEqual(befehle[0][-5:], ['user@192.168.178.223', 'sudo', '-n', 'systemctl', 'poweroff'])
        self.assertIn('BatchMode=yes', befehle[0])

    def test_shutdown_refused_or_hanging_keeps_power_on(self):
        ok, text, _ = self.run_shutdown(1, lambda t, port: True, stderr='sudo: a password is required')
        self.assertFalse(ok)
        self.assertIn('sudoers', text)
        ok, text, _ = self.run_shutdown(0, lambda t, port: port == 22)        # SSH antwortet weiter: nicht aus
        self.assertFalse(ok)
        self.assertIn('Strom bleibt an', text)

    def test_rig_released_even_after_a_long_week(self):
        # 6.12.: Wochenlauf 07:30 bis nach 16 Uhr; die Anforderung (2,5 h) war abgelaufen, das Rig blieb an
        import client
        from angebote import rigstrom
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            rigstrom.anfordern(state, 'Wochenlauf', '2026-KW50', jetzt=1000)          # vor neun Stunden
            self.assertFalse(rigstrom.bedarf_aktiv(state))
            rigstrom.verlaengern(state, jetzt=time.time())
            self.assertTrue(rigstrom.bedarf_aktiv(state))                               # verlängert, solange es arbeitet
            with unittest.mock.patch.object(client, 'STATE', state), \
                    unittest.mock.patch('angebote.rig.known_rig', return_value='http://192.168.178.223:11434'), \
                    unittest.mock.patch.object(rigstrom, 'herunterfahren', return_value=(True, 'Rig heruntergefahren')):
                rigstrom.melden(state, bis=1)                                           # abgelaufen
                self.assertIn('Home Assistant schaltet die Steckdose aus', client._rig_freigeben(print))
            self.assertTrue(rigstrom.status(state)['heruntergefahren'])

    def test_rig_released_after_rig_work_only_if_weekly_run_switched_it_on(self):
        import client
        from angebote import rigstrom
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with unittest.mock.patch.object(client, 'STATE', state):
                self.assertEqual(client._rig_freigeben(print), '')                   # kein Bedarf gemeldet: bleibt an
                rigstrom.anfordern(state, 'Wochenlauf', '2026-KW50')
                with unittest.mock.patch('angebote.rig.known_rig', return_value='http://192.168.178.223:11434'), \
                        unittest.mock.patch.object(rigstrom, 'herunterfahren', return_value=(True, 'Rig heruntergefahren')):
                    self.assertIn('Home Assistant schaltet die Steckdose aus', client._rig_freigeben(print))
            d = rigstrom.status(state)
            self.assertEqual((d['bedarf'], d['heruntergefahren'], d['phase']), (False, True, 'aus'))
        self.assertIn("'rig-strom.json'", (ROOT / 'core' / 'server.py').read_text())
        self.assertIn("'rig-strom.json'", (ROOT / 'laufwechsel.py').read_text())


class MessungMitStrom(unittest.TestCase):
    """0.9.21: Die Rig-Messung schaltet das Rig über Home Assistant ein und fährt es danach wieder herunter."""

    def test_rigcheck_is_recognised_by_its_lock_not_by_a_stale_process_file(self):
        import fcntl
        import client
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            # 20.12.: ein zweiter, sofort beendeter Start hatte die Prozessdatei überschrieben
            (state / 'process-rigcheck.json').write_text(json.dumps({'pid': 999999, 'start': 'weg'}))
            with unittest.mock.patch.object(client, 'STATE', state):
                self.assertFalse(client._rigcheck_laeuft())
                with (state / 'rigcheck.lock').open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)            # so hält die laufende Prüfung die Sperre
                    import subprocess
                    code = ('import sys,unittest.mock;sys.path.insert(0,%r);import client;from pathlib import Path;'
                            'client.STATE=Path(%r);print(client._rigcheck_laeuft())') % (str(ROOT), str(state))
                    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60)
                    self.assertEqual(out.stdout.strip().splitlines()[-1], 'True', out.stderr)
                self.assertFalse(client._rigcheck_laeuft())

    def test_measurement_requests_power_only_when_rig_is_off(self):
        import client
        from angebote import rig, rigstrom
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            calls = []
            with unittest.mock.patch.object(client, 'STATE', state), \
                    unittest.mock.patch.object(rig, 'known_rig', return_value='http://192.168.178.223:11434'), \
                    unittest.mock.patch.object(rigstrom, 'bereitstellen', side_effect=lambda *a, **k: calls.append(k) or (None, '')):
                client._messung_strom(rig, rigstrom)
            self.assertEqual(calls, [])                                              # läuft schon: nichts anfordern
            with unittest.mock.patch.object(client, 'STATE', state), \
                    unittest.mock.patch.object(rig, 'known_rig', return_value=None), \
                    unittest.mock.patch.object(rigstrom, 'bereitstellen',
                                               side_effect=lambda *a, **k: calls.append(k) or (None, 'Rig nach 10 Minuten nicht erreichbar – x')):
                client._messung_strom(rig, rigstrom)
                with unittest.mock.patch.dict('os.environ', {'AF_RIG_STROM': '0'}):
                    client._messung_strom(rig, rigstrom)                             # abgeschaltet: nie anfordern
            self.assertEqual([c['grund'] for c in calls], ['Rig-Messung'])
            self.assertIn('suche alle 2 Minuten weiter', json.loads((state / 'rig' / 'status.json').read_text())['text'])
            # echte Anforderung: zählt unter eigenem Schlüssel, die Versuche des Wochenlaufs bleiben
            rigstrom.anfordern(state, 'Wochenlauf 2026-KW52', '2026-KW52')
            rigstrom.melden(state, bedarf=False)
            uhr = [0.0]
            url, _ = rigstrom.bereitstellen(state, 'Messung 2026-12-21', lambda: 'http://rig:11434', schlafen=lambda s: uhr.__setitem__(0, uhr[0] + s),
                                            uhr=lambda: uhr[0], grund='Rig-Messung')
            d = rigstrom.status(state)
            self.assertEqual((url, d['grund'], d['versuche'], d['phase']), ('http://rig:11434', 'Rig-Messung', 1, 'laeuft'))

    def test_every_measurement_start_may_switch_the_rig_on(self):
        # 20.12.: dritte Messung am selben Tag – „Rig diese Woche schon 2-mal angefordert“, Steckdose blieb aus
        import client
        from angebote import rig, rigstrom
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            keys = []

            def fake(st, woche, finden, **k):
                keys.append(woche)
                ok = rigstrom.anfordern(st, k['grund'], woche)
                rigstrom.melden(st, bedarf=False, heruntergefahren=True, phase='aus')   # Messung fertig, Rig aus
                return ('http://rig:11434', '') if ok else (None, 'schon angefordert')
            times = iter(['2026-12-20 13:40:00', '2026-12-20 16:45:00', '2026-12-20 20:50:00'])
            real = client.time.strftime
            with unittest.mock.patch.object(client, 'STATE', state), \
                    unittest.mock.patch.object(rig, 'known_rig', return_value=None), \
                    unittest.mock.patch.object(rigstrom, 'bereitstellen', side_effect=fake), \
                    unittest.mock.patch.object(client.time, 'strftime', side_effect=lambda f, *a: next(times) if f == '%Y-%m-%d %H:%M:%S' else real(f, *a)):
                for _ in range(3):
                    client._messung_strom(rig, rigstrom)
            self.assertEqual(len(set(keys)), 3)
            self.assertEqual(rigstrom.status(state)['versuche'], 1)                 # jede Messung ihr eigener Zähler
            self.assertNotIn('suche alle 2 Minuten', (state / 'rig' / 'status.json').read_text() if (state / 'rig' / 'status.json').exists() else '')

    def test_measurement_shuts_rig_down_unless_weekly_check_still_runs(self):
        import client
        from angebote import rigstrom
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            # die Messung selbst steht in process-rig.json: aus ihrer Sicht zählt nur die Wochenprüfung
            (state / 'process-rig.json').write_text(json.dumps({'pid': 1, 'start': 'x'}))
            with unittest.mock.patch.object(client, 'STATE', state), \
                    unittest.mock.patch('autonomy.activity.process_identity', return_value='x'), \
                    unittest.mock.patch('angebote.rig.known_rig', return_value='http://192.168.178.223:11434'), \
                    unittest.mock.patch.object(rigstrom, 'herunterfahren', return_value=(True, 'Rig heruntergefahren')) as aus:
                self.assertEqual(client._rig_freigeben(print, messung=True), '')    # nicht vom Pi eingeschaltet
                rigstrom.anfordern(state, 'Rig-Messung', 'Messung 2026-12-21')
                self.assertIn('Rig-Messung läuft', client._rig_freigeben(print))    # Wochenlauf: Messung läuft noch
                with unittest.mock.patch.object(client, '_rigcheck_laeuft', return_value=True):
                    self.assertIn('Bildprüfung der Wochentabelle läuft', client._rig_freigeben(print, messung=True))
                aus.assert_not_called()
                self.assertIn('Home Assistant schaltet die Steckdose aus', client._rig_freigeben(print, messung=True))
            d = rigstrom.status(state)
            self.assertEqual((d['bedarf'], d['heruntergefahren'], d['phase']), (False, True, 'aus'))

    def test_measurement_process_releases_rig_after_measuring(self):
        import client
        from angebote import rig
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            order = []
            fake_rig = SimpleNamespace(
                main=lambda st, f: order.append('messen') or rig.status(st, 'fertig', 'Messung fertig.'),
                status=rig.status, _read=rig._read, rig_dir=rig.rig_dir, known_rig=lambda st: None)
            with unittest.mock.patch.object(client, 'STATE', state), \
                    unittest.mock.patch.dict('sys.modules', {'quellen': SimpleNamespace(_fitz=lambda *a: None)}), \
                    unittest.mock.patch('angebote.rig', fake_rig), \
                    unittest.mock.patch.object(client, '_messung_strom', side_effect=lambda r, s: order.append('strom')), \
                    unittest.mock.patch.object(client, '_rig_freigeben', side_effect=lambda say, messung=False: order.append(('frei', messung)) or ' Rig heruntergefahren.'):
                client.rig_measurement()
            self.assertEqual(order, ['strom', 'messen', ('frei', True)])
            self.assertEqual(json.loads((state / 'rig' / 'status.json').read_text())['text'], 'Messung fertig. Rig heruntergefahren.')


if __name__ == '__main__':
    unittest.main()
