"""0.9.13: Wochenlauf aus der crontab (montags, ganze Woche, Bildprüfung und Suchbegriffe auf dem Rig)."""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Zeitplan(unittest.TestCase):
    def test_cron_line_for_weekly_run_with_hourly_retries_and_state(self):
        from beschaffung import zeitplan
        plan = json.loads((ROOT / 'beschaffung' / 'quellen.json').read_text())['zeitplan']
        self.assertEqual(plan['wochenlauf'], 'Mo 07:30-21:30')
        lines = zeitplan.lines_for(ROOT, '/home/user/zustand', plan, python='/usr/bin/python3')
        self.assertEqual(len(lines), 3)
        week = lines[-1]
        self.assertTrue(week.startswith('30 7-21 * * 1 AF060_STATE=/home/user/zustand /usr/bin/python3 -I -B '), week)
        self.assertIn('client.py wochenlauf >> /home/user/zustand/wochenlauf.log 2>&1', week)
        self.assertTrue(all(line.endswith(zeitplan.MARK) for line in lines))       # wird beim nächsten Einrichten ersetzt
        self.assertEqual(zeitplan.wochenlauf_line(ROOT, '/z', 'So 08:15'), zeitplan.wochenlauf_line(ROOT, '/z', 'So 08:15'))
        self.assertTrue(zeitplan.wochenlauf_line(ROOT, '/z', 'So 08:15', python='p').startswith('15 8 * * 0 '))
        self.assertIsNone(zeitplan.wochenlauf_line(ROOT, '/z', None))
        self.assertEqual(len(zeitplan.lines_for(ROOT, '/z', {'uhrzeiten': ['06:40']})), 1)


class Wochenlauf(unittest.TestCase):
    def test_state_decides_new_run_catch_up_or_nothing(self):
        import client
        from autonomy.common import VERSION
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertEqual(client.weekly_state(state, '2026-KW49'), 'neu')
            (state / 'selected-sources-plan.json').write_text(json.dumps({'week': '2026-KW49', 'selection_method': 'stichprobe'}))
            (state / 'complete.json').write_text(json.dumps({'version': VERSION}))
            self.assertEqual(client.weekly_state(state, '2026-KW49'), 'neu')              # nur Stichprobe: ganze Woche fehlt
            (state / 'selected-sources-plan.json').write_text(json.dumps({'week': '2026-KW49', 'selection_method': 'alle'}))
            self.assertEqual(client.weekly_state(state, '2026-KW49'), 'pruefen')          # Rig war aus: Bildprüfung nachholen
            (state / 'complete.json').write_text(json.dumps({'version': VERSION, 'bildpruefung': {'rig': True}}))
            self.assertEqual(client.weekly_state(state, '2026-KW49'), 'fertig')
            self.assertEqual(client.weekly_state(state, '2026-KW50'), 'neu')              # neue Woche

    def test_weekly_run_requests_new_selection_without_jetson(self):
        import os
        import client
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with unittest.mock.patch.object(client, 'STATE', state), unittest.mock.patch.object(client, 'main') as main, \
                    unittest.mock.patch.dict(os.environ, {}, clear=False):
                self.assertEqual(client.weekly_run(), 'neu')
                main.assert_called_once()
                self.assertTrue((state / 'neue-auswahl-angefordert').is_file())
                self.assertEqual(os.environ['AF_ALLE_SEITEN'], '1')
                self.assertEqual(os.environ['AF_OHNE_JETSON'], '1')                     # Jetson macht tagsüber Spracherkennung
            with unittest.mock.patch.object(client, 'STATE', state), unittest.mock.patch.object(client, 'main') as main, \
                    unittest.mock.patch.object(client, 'weekly_state', return_value='fertig'), \
                    unittest.mock.patch.dict(os.environ, {}, clear=False):
                self.assertEqual(client.weekly_run(), 'fertig')
                main.assert_not_called()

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


if __name__ == '__main__':
    unittest.main()
