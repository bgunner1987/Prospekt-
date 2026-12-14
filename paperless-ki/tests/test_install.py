"""Installer in einem Wegwerf-Benutzerverzeichnis gegen simuliertes Paperless."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pki import config  # noqa: E402
from tests import fakes  # noqa: E402

PACKAGE = Path(__file__).resolve().parent.parent


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.paperless = fakes.FakePaperless()
        self.paperless.add('tags', 'Posteingang', is_inbox_tag=True)
        self.paperless.add('tags', 'Max')
        old = self.home / 'paperless-lokal-v4.1'
        old.mkdir()
        (old / 'v6').mkdir()
        (old / 'v6' / 'daily-config.json').write_text(json.dumps({'format': 'paperless-daily-v1', 'hour': 2, 'minute': 30}))
        (old / 'paperless_config.json').write_text(json.dumps({
            'config_version': 1, 'PAPERLESS_URL': self.paperless.url, 'PAPERLESS_TOKEN': fakes.TOKEN,
            'PAPERLESS_REVIEW_USER_IDS': '3', 'OLLAMA_URL': 'http://x', 'OLLAMA_MODEL': 'y'}))

    def tearDown(self):
        self.paperless.close()
        self.tmp.cleanup()

    def install(self, *args):
        env = {**os.environ, 'HOME': str(self.home), 'PAPERLESS_KI_TEST_ROOT': '1'}
        env.pop('PAPERLESS_KI_CONFIG', None)
        return subprocess.run([sys.executable, '-B', str(PACKAGE / 'install.py'), '--ja',
                               '--jetson', 'niemand@127.0.0.1', *args],
                              env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=240)

    def test_fresh_install_takes_over_old_access_and_writes_schedule(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target = self.home / 'paperless-ki'
        for name in ('paperless_ki.py', 'pki/run.py', 'README.md'):
            self.assertTrue((target / name).is_file(), name)
        path = target / 'config.json'
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        cfg = json.loads(path.read_text())
        self.assertEqual(cfg['paperless_token'], fakes.TOKEN)
        self.assertIn('Der bisherige 6.x-Tagesplan startete um 02:30 Uhr', result.stdout)
        self.assertEqual(cfg['eigene_namen'], ['Max Muster'])        # aus dem Paperless-Benutzerprofil
        self.assertEqual(cfg['personen_tags'], ['Max'])
        self.assertEqual(cfg['berechtigungen_user_ids'], [3])
        self.assertEqual(cfg['ssh_tunnel']['ziel'], 'niemand@127.0.0.1')
        config.validate(config._merge(config.DEFAULTS, cfg))
        if shutil.which('ssh-keygen'):
            self.assertTrue((target / 'jetson_tunnel_key').is_file())
            self.assertIn('Zeile', result.stdout)  # Tunnel nicht moeglich -> Hinweis mit Schluesselzeile
        service = (self.home / '.config/systemd/user/paperless-ki.service').read_text()
        self.assertIn('paperless_ki.py lauf', service)
        self.assertIn('RestartPreventExitStatus=1', service)
        timer = (self.home / '.config/systemd/user/paperless-ki.timer').read_text()
        self.assertIn('OnCalendar=*-*-* 02:30:00 Europe/Berlin', timer)  # alte 6.x-Zeit, deutsche Zeit
        self.assertEqual(cfg['uhrzeit'], '02:30')
        self.assertIn('Environment=PAPERLESS_KI_ZEITPLAN=1', service)
        # Ein nicht aktivierbarer Zeitplan wird laut gemeldet, nicht still uebergangen.
        self.assertTrue('ZEITPLAN AKTIV' in result.stdout or '!! ZEITPLAN NICHT AKTIV' in result.stdout)
        self.assertEqual(self.paperless.writes, [])               # Installation schreibt nichts nach Paperless

    def test_update_keeps_config_state_and_backs_up_program(self):
        self.install()
        target = self.home / 'paperless-ki'
        (target / 'arbeitsstand.sqlite3').write_text('stand')
        before = (target / 'config.json').read_text()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((target / 'config.json').read_text(), before)
        self.assertEqual((target / 'arbeitsstand.sqlite3').read_text(), 'stand')
        self.assertTrue(list(target.glob('.sicherung-*/pki/run.py')))
        self.assertIn('Nur aktualisiert', result.stdout)           # Jetson/Ollama nicht angefasst
        self.assertIn('Täglichen Lauf um 02:30 Uhr (Europe/Berlin) aktivieren', result.stdout)  # Update richtet Zeitplan ein

    def test_update_moves_a_daytime_start_into_the_night_window(self):
        self.install()
        path = self.home / 'paperless-ki' / 'config.json'
        cfg = json.loads(path.read_text())
        cfg['uhrzeit'] = '08:30'
        path.write_text(json.dumps(cfg))
        result = self.install()
        self.assertIn('außerhalb des Paperless-Fensters', result.stdout)
        self.assertEqual(json.loads(path.read_text())['uhrzeit'], '02:30')
        self.assertNotIn('Diagnose', result.stdout)


if __name__ == '__main__':
    unittest.main()
