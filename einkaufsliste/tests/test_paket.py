import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from hilfen import BEISPIEL, FakeHA

import paket

OPENER = build_opener(ProxyHandler({}))


class Startblock(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / 'home'
        self.home.mkdir()
        self.zip, self.sha, _ = paket.bauen(self.tmp / 'dist')
        self.bin = self.tmp / 'bin'
        self.bin.mkdir()
        crontab = self.bin / 'crontab'
        crontab.write_text(f'#!/bin/sh\nif [ "$1" = "-l" ]; then cat {self.tmp}/cron 2>/dev/null; exit 0; fi\ncat > {self.tmp}/cron\n')
        crontab.chmod(crontab.stat().st_mode | stat.S_IEXEC)
        self.ha = FakeHA(['Butter', 'Brot'])

    def tearDown(self):
        self.ha.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def einstellungen(self):
        z = self.home / 'einkaufsliste-angebote' / 'zustand'
        z.mkdir(parents=True)
        (z / 'einstellungen.json').write_text(json.dumps({
            'homeassistant': {'url': self.ha.url, 'token': 'geheim', 'liste': 'todo.einkaufsliste'},
            'angebote': {'dateien': [str(BEISPIEL)], 'vorschau_tage': 400}}))

    def starten(self, hochladen=None):
        block = paket.startblock(self.sha).replace("os.geteuid()==0", "False")  # Testumgebung läuft als root
        env = dict(os.environ, HOME=str(self.home), EK_BIND='127.0.0.1', PATH=f'{self.bin}{os.pathsep}{os.environ["PATH"]}')
        p = subprocess.Popen(['bash', '-c', block], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                             stdin=subprocess.DEVNULL)
        zeilen = []
        antworten = []

        def lesen():
            for zeile in p.stdout:
                zeilen.append(zeile)
                if zeile.startswith('ZIP HIER HOCHLADEN: ') and hochladen:
                    url = zeile.split(': ', 1)[1].strip()
                    for daten in hochladen:
                        try:
                            with OPENER.open(Request(url, data=daten, method='POST'), timeout=30) as r:
                                antworten.append((r.status, json.loads(r.read())))
                        except HTTPError as exc:
                            antworten.append((exc.code, json.loads(exc.read())))
        t = threading.Thread(target=lesen)
        t.start()
        p.wait(timeout=120)
        t.join(timeout=10)
        p.stdout.close()
        return p.returncode, ''.join(zeilen), antworten

    def test_installieren_aktualisieren_und_erneut_starten(self):
        self.einstellungen()
        code, text, antworten = self.starten(hochladen=[b'kein zip', self.zip.read_bytes()])
        self.assertEqual(code, 0, text)
        self.assertEqual(antworten[0][0], 400)
        self.assertIn('Einkaufsliste_', antworten[0][1]['error'])
        self.assertEqual(antworten[1], (200, {'ok': True}))
        basis = self.home / 'einkaufsliste-angebote'
        ziel = basis / f'{paket.VERSION}-{self.sha[:10]}'
        self.assertEqual(os.readlink(basis / 'aktuell'), ziel.name)
        self.assertTrue((ziel / 'einkauf.py').is_file())
        self.assertIn('Vorhandene Einstellungen werden übernommen.', text)
        self.assertIn('FERTIG.', text)
        cron = (self.tmp / 'cron').read_text()
        self.assertIn(str(basis / 'aktuell' / 'einkauf.py'), cron)
        self.assertIn('# einkaufsliste-angebote', cron)
        self.assertTrue(self.ha.text()[0].startswith('Butter / '), self.ha.text())
        # zweiter Start: Paket liegt im Zwischenspeicher, kein Upload nötig
        code, text, _ = self.starten()
        self.assertEqual(code, 0, text)
        self.assertNotIn('ZIP HIER HOCHLADEN', text)
        self.assertEqual(cron.count('einkaufsliste-angebote/aktuell'), (self.tmp / 'cron').read_text().count('einkaufsliste-angebote/aktuell'))

    def test_veraenderte_datei_wird_abgelehnt(self):
        self.einstellungen()
        code, text, antworten = self.starten(hochladen=[self.zip.read_bytes()])
        self.assertEqual(code, 0, text)
        ziel = self.home / 'einkaufsliste-angebote' / f'{paket.VERSION}-{self.sha[:10]}'
        (ziel / 'abgleich.py').write_text('# verändert\n')
        code, text, _ = self.starten()
        self.assertEqual(code, 2)
        self.assertIn('Programmdatei verändert: abgleich.py', text)

    def test_ohne_terminal_klare_meldung(self):
        code, text, _ = self.starten(hochladen=[self.zip.read_bytes()])
        if code == 0:  # es gibt ein Terminal (lokaler Testlauf): dann lief die Einrichtung interaktiv
            return
        self.assertEqual(code, 2)
        self.assertTrue('einrichten' in text, text)

    def test_paket_inhalt_und_manifest(self):
        with zipfile.ZipFile(self.zip) as z:
            namen = set(z.namelist())
            manifest = json.loads(z.read('manifest.json'))
        for pflicht in ('einkauf.py', 'abgleich.py', 'begriffe.json', 'jetson_textfragen.py', 'README.md', 'SCHNITTSTELLE.md',
                        'homeassistant/dashboard-ansicht.yaml', 'beispiele/angebotstabelle-beispiel.csv', 'tests/test_abgleich.py',
                        'wunschliste.py', 'homeassistant/automation-wunsch-im-angebot.yaml', 'CHANGELOG.md', 'ARCHITEKTUR.md'):
            self.assertIn(pflicht, namen)
        self.assertFalse(any('__pycache__' in n or n.startswith(('.', 'dist/')) for n in namen), sorted(namen))
        self.assertEqual(set(manifest['files']) | {'manifest.json'}, namen)
        # deterministisch: zweimal bauen ergibt dieselbe Prüfsumme
        self.assertEqual(paket.bauen(self.tmp / 'dist2')[1], self.sha)


if __name__ == '__main__':
    unittest.main()
