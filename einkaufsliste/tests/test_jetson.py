import datetime
import fcntl
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from hilfen import BEISPIEL, PROGRAMM, FakeHA, FakeOllama

import einkauf
import jetson_textfragen as jt
import ki

HEUTE = datetime.date(2026, 12, 1)
MODELL = 'qwen3.5:4b-q4_K_M'


def aufgabe(i, prompt='Auf der Einkaufsliste steht: "Butter".\nWelche dieser Angebote …\nA: Kerrygold Butter\nB: Meggle Butter'):
    return {'id': f'p-{i}', 'system': 'JSON', 'prompt': prompt, 'max_tokens': 100}


class JetsonSchutzpruefungen(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ollama = FakeOllama()
        self.sperre = self.tmp / 'angebotsfinder-jetson.lock'
        self.sperre.write_text('')
        self.bericht = self.tmp / 'report.json'
        self.meminfo = self.tmp / 'meminfo'
        self.speicher(6000)

    def tearDown(self):
        self.ollama.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def speicher(self, mib):
        self.meminfo.write_text(f'MemTotal: 7800000 kB\nMemFree: 100 kB\nMemAvailable: {mib * 1024} kB\n')

    def anfrage(self, n=2, **extra):
        a = {'modell': MODELL, 'budget_s': 60, 'min_frei_mib': 5000, 'sperrzeiten': ['01:55-04:15'], 'aufgaben': [aufgabe(i) for i in range(n)]}
        a.update(extra)
        return a

    def fuehre(self, anfrage=None, **kw):
        optionen = dict(ollama=self.ollama.url, auf_jetson=True, sperre=str(self.sperre), bericht=str(self.bericht),
                        meminfo=str(self.meminfo), uhr=12 * 60, jobs=[])
        optionen.update(kw)
        return jt.ausfuehren(anfrage or self.anfrage(), **optionen)

    def test_alles_frei_antworten_und_danach_entladen(self):
        e = self.fuehre()
        self.assertEqual(e['status'], 'ok', e)
        self.assertEqual(set(e['antworten']), {'p-0', 'p-1'})
        self.assertEqual(self.ollama.entladen, [MODELL])
        self.assertTrue(e['diagnose']['sperre_gehalten'])
        anfrage = self.ollama.chats[0]
        self.assertEqual((anfrage['format'], anfrage['think'], anfrage['options']['temperature']), ('json', False, 0))
        with open(self.sperre) as f:  # Sperre ist wieder frei
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_sperrzeit_und_zeitfenster(self):
        self.assertIn('Sperrzeit', self.fuehre(uhr=2 * 60 + 30)['grund'])
        self.assertIn('Sperrzeit', self.fuehre(self.anfrage(sperrzeiten=['23:00-01:00']), uhr=0)['grund'])
        e = self.fuehre(self.anfrage(erlaubt=['22:00-06:00']), uhr=12 * 60)
        self.assertIn('erlaubten Zeitfenster', e['grund'])
        self.assertEqual(self.fuehre(self.anfrage(erlaubt=['22:00-06:00']), uhr=23 * 60)['status'], 'ok')
        self.assertEqual(self.ollama.chats.__len__(), 2)

    def test_paperless_arbeitet(self):
        e = self.fuehre(jobs=['paperless-import.service'])
        self.assertEqual(e['status'], 'uebersprungen')
        self.assertIn('Paperless', e['grund'])
        self.assertEqual(self.ollama.chats, [])

    def test_bildpruefung_des_angebotsfinders_laeuft(self):
        with open(self.sperre) as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            e = self.fuehre()
        self.assertIn('Bildprüfung', e['grund'])
        self.assertEqual(self.ollama.chats, [])

    def test_ohne_sperrdatei_entscheidet_der_bericht(self):
        self.sperre.unlink()
        self.bericht.write_text(json.dumps({'status': 'paused'}))
        self.assertIn('paused', self.fuehre()['grund'])
        self.bericht.write_text(json.dumps({'status': 'done'}))
        self.assertEqual(self.fuehre()['status'], 'ok')
        self.bericht.unlink()
        self.assertEqual(self.fuehre()['status'], 'ok')

    def test_sprachwiederherstellung_offen(self):
        self.bericht.write_text(json.dumps({'status': 'restoration_pending'}))
        self.assertIn('Spracherkennung', self.fuehre()['grund'])

    def test_ollama_aus_modell_fehlt_fremdes_modell(self):
        self.assertIn('Ollama läuft gerade nicht', self.fuehre(ollama='http://127.0.0.1:9')['grund'])
        self.ollama.modelle = ['gemma4:e2b-it-qat']
        self.assertIn('nicht vorhanden', self.fuehre()['grund'])
        self.ollama.modelle = [MODELL, 'gemma4:e2b-it-qat']
        self.ollama.geladen = ['gemma4:e2b-it-qat']
        e = self.fuehre()
        self.assertIn('anderes Modell', e['grund'])
        self.assertEqual(self.ollama.entladen, [])

    def test_zu_wenig_speicher_neben_whisper(self):
        self.speicher(3100)
        e = self.fuehre()
        self.assertIn('Zu wenig freier Speicher (3100 MiB', e['grund'])
        self.assertEqual(self.ollama.chats, [])
        self.ollama.geladen = [MODELL]  # schon geladen: kein zusätzlicher Speicher nötig
        self.assertEqual(self.fuehre()['status'], 'ok')
        self.assertEqual(self.ollama.entladen, [], 'ein vorher geladenes Modell wird nicht von uns entladen')

    def test_speicher_wird_knapp_waehrend_der_fragen(self):
        self.ollama.geladen = [MODELL]
        self.speicher(500)
        e = self.fuehre()
        self.assertIn('Speicher wird knapp', e['grund'])

    def test_nur_pruefen_laedt_kein_modell(self):
        e = self.fuehre(self.anfrage(nur_pruefen=True))
        self.assertEqual(e['status'], 'bereit')
        self.assertEqual(self.ollama.chats, [])

    def test_modell_ohne_denkmodus(self):
        self.ollama.ohne_think = True
        e = self.fuehre()
        self.assertEqual(e['status'], 'ok')
        self.assertNotIn('think', self.ollama.chats[-1])

    def test_zeitbudget(self):
        e = self.fuehre(self.anfrage(n=3, budget_s=-5))  # Budget wird auf mindestens 10 s gesetzt
        self.assertEqual(e['status'], 'ok')
        start = jt.time.monotonic
        try:
            werte = iter([0, 0, 100, 100, 100, 100, 100])
            jt.time.monotonic = lambda: next(werte, 100)
            e = self.fuehre(self.anfrage(n=3, budget_s=10))
        finally:
            jt.time.monotonic = start
        self.assertEqual(e['status'], 'teilweise')
        self.assertIn('Zeitbudget', e['grund'])

    def test_ungueltige_anfragen(self):
        self.assertEqual(self.fuehre(self.anfrage(modell='qwen; rm -rf /'))['status'], 'fehler')
        self.assertEqual(self.fuehre(self.anfrage(aufgaben='x'))['status'], 'fehler')


class SshWeg(unittest.TestCase):
    """Der Pi übergibt das Programm per ssh an python3 auf dem Jetson; hier spielt ein Ersatz-ssh den Jetson."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ollama = FakeOllama()
        ssh = self.tmp / 'ssh'
        ssh.write_text(f"""#!{sys.executable}
import json, os, subprocess, sys
programm = sys.stdin.read()
with open({str(self.tmp / 'aufruf.json')!r}, 'w') as f:
    json.dump({{'argv': sys.argv[1:], 'programm': programm}}, f)
programm = programm.replace("OLLAMA = 'http://127.0.0.1:11434'", "OLLAMA = " + repr(os.environ['FAKE_OLLAMA']))
programm = programm.replace("SPERRE = '/run/angebotsfinder-jetson.lock'", "SPERRE = '/gibt/es/nicht.lock'")
programm = programm.replace("BERICHT = '/var/lib/angebotsfinder-mehrseiten-060/report.json'", "BERICHT = '/gibt/es/nicht.json'")
befehl = sys.argv[-1].split()
sys.exit(subprocess.run([sys.executable] + befehl[1:], input=programm, text=True).returncode)
""")
        ssh.chmod(ssh.stat().st_mode | stat.S_IEXEC)
        self.alter_pfad = os.environ['PATH']
        os.environ['PATH'] = f'{self.tmp}{os.pathsep}{self.alter_pfad}'
        os.environ['FAKE_OLLAMA'] = self.ollama.url

    def tearDown(self):
        os.environ['PATH'] = self.alter_pfad
        os.environ.pop('FAKE_OLLAMA', None)
        self.ollama.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_programm_ueber_ssh(self):
        (self.tmp / 'ssh.json').write_text(json.dumps({'options': ['-i', '/home/user/.ssh/jetson', '-o', 'StrictHostKeyChecking=yes']}))
        einst = dict(einkauf.STANDARD['ki'], ssh_datei=str(self.tmp / 'ssh.json'), min_frei_mib=1, sperrzeiten=[],
                     angebotsfinder_status=str(self.tmp / 'status.json'))
        e = ki.ausfuehren([aufgabe(1)], einst)
        self.assertEqual(e['status'], 'ok', e)
        self.assertIn('p-1', e['antworten'])
        aufruf = json.loads((self.tmp / 'aufruf.json').read_text())
        self.assertEqual(aufruf['argv'][:4], ['-i', '/home/user/.ssh/jetson', '-o', 'StrictHostKeyChecking=yes'])
        self.assertIn('BatchMode=yes', aufruf['argv'])
        self.assertEqual(aufruf['argv'][-2:], ['user@192.168.178.210', 'python3 -I -B -'])
        self.assertTrue(aufruf['programm'].rstrip().endswith(')') and '\nhaupt(' in aufruf['programm'])

    def test_angebotsfinder_auf_dem_pi_meldet_bildpruefung(self):
        (self.tmp / 'status.json').write_text(json.dumps({'stage': 'vision', 'state': 'running', 'updated': __import__('time').time()}))
        einst = dict(einkauf.STANDARD['ki'], angebotsfinder_status=str(self.tmp / 'status.json'))
        e = ki.ausfuehren([aufgabe(1)], einst)
        self.assertEqual(e['status'], 'uebersprungen')
        self.assertFalse((self.tmp / 'aufruf.json').exists(), 'ssh darf gar nicht erst aufgerufen werden')

    def test_ssh_fehler(self):
        (self.tmp / 'ssh').write_text('#!/bin/sh\necho "Permission denied (publickey)." >&2\nexit 255\n')
        einst = dict(einkauf.STANDARD['ki'], ssh_optionen=['-o', 'X=1'], angebotsfinder_status=str(self.tmp / 'x.json'))
        with self.assertRaises(ki.KIFehler) as ctx:
            ki.ausfuehren([aufgabe(1)], einst)
        self.assertIn('Permission denied', str(ctx.exception))


class Antworten(unittest.TestCase):
    def test_strenge_pruefung(self):
        w = ki.Wissen()
        aufgaben = ki.aufgaben_bauen({'begriffe': [{'schluessel': 'wc rollen', 'eintrag': 'WC-Rollen'}],
                                      'pruefen': [{'schluessel': 'butter', 'eintrag': 'Butter',
                                                   'angebote': [{'key': 'k1', 'text': 'Kerrygold'}, {'key': 'k2', 'text': 'Erdnussbutter'},
                                                                {'key': 'k3', 'text': 'Meggle'}]}],
                                      'einordnen': [{'key': 'e1', 'text': 'Hakle'}, {'key': 'e2', 'text': 'Kram'}]})
        self.assertEqual([a['art'] for a in aufgaben], ['begriff', 'pruefen', 'einordnen'])
        antworten = {aufgaben[0]['id']: '```json\n{"oberbegriff": "Toilettenpapier", "suchwoerter": ["Toilettenpapier", "<script>", 5]}\n```',
                     aufgaben[1]['id']: '{"A": {"passt": "ja", "kurz": "Kerrygold"}, "B": {"passt": false, "kurz": "x"}, "C": "vielleicht"}',
                     aufgaben[2]['id']: 'Hier ist die Antwort: {"1": ["Toilettenpapier", "Klopapier", "Hygiene", "zu viel"], "2": []}'}
        z = ki.antworten_auswerten(aufgaben, antworten, w, 'test')
        self.assertEqual(z, {'begriffe': 1, 'urteile': 2, 'einordnungen': 1, 'ungueltig': 0})
        self.assertEqual(w.begriffe['wc rollen']['suchwoerter'], ['Toilettenpapier'])
        self.assertEqual(w.einordnungen['e1']['begriffe'], ['Toilettenpapier', 'Klopapier', 'Hygiene'])
        urteile = sorted(w.urteile.values(), key=lambda u: u['passt'])
        self.assertEqual([(u['passt'], u['kurz']) for u in urteile], [(False, None), (True, 'Kerrygold')])
        self.assertEqual(ki.antworten_auswerten(aufgaben[:1], {aufgaben[0]['id']: 'kein json'}, w)['ungueltig'], 1)

    def test_wissen_speichern_und_aufraeumen(self):
        tmp = Path(tempfile.mkdtemp())
        w = ki.Wissen(tmp / 'w.json')
        w.begriffe['alt'] = {'zeit': 0}
        w.begriffe['neu'] = {'zeit': __import__('time').time()}
        w.aufraeumen()
        w.speichern()
        self.assertEqual(list(ki.Wissen(tmp / 'w.json').begriffe), ['neu'])
        shutil.rmtree(tmp)


class KreislaufMitJetson(unittest.TestCase):
    """Liste -> offene Fragen -> Jetson (hier: nachgebautes Ollama) -> Wissen -> bessere Liste."""

    def test_ganzer_kreislauf(self):
        tmp = Path(tempfile.mkdtemp())
        csv = tmp / 'angebotstabelle.csv'
        csv.write_text(BEISPIEL.read_text(encoding='utf-8-sig') +
                       'Kaufland;31;Softie Comfort;;3-lagig, 8 x 150 Blatt;2,79;;;;;2026-11-27;2026-12-03;wahrscheinlich;;;\n', encoding='utf-8')
        ha, ollama = FakeHA(['Butter', 'WC-Rollen', 'Klopapier']), FakeOllama()
        try:
            umg = einkauf.Umgebung(tmp / 'zustand')
            umg.cfg['homeassistant'].update(url=ha.url, token='geheim')
            umg.cfg['angebote']['dateien'] = [str(csv)]
            umg.cfg['ki'].update(aktiv=True, weg='ollama', ollama_url=ollama.url, sperrzeiten=[],
                                 angebotsfinder_status=str(tmp / 'kein-status.json'))
            ausgabe = []
            einkauf.lauf(umg, heute=HEUTE, ausgabe=ausgabe.append)
            self.assertEqual(ha.text()[1], 'WC-Rollen')            # unbekannt, noch ohne Jetson
            self.assertNotIn('Softie', ha.text()[2])               # kein Stichwort im Namen
            self.assertIn('Meggle', ha.text()[0])
            fragen = json.loads((umg.zustand / 'ki-fragen.json').read_text())
            self.assertEqual([f['eintrag'] for f in fragen['begriffe']], ['WC-Rollen'])
            self.assertEqual(len(fragen['einordnen']), 34)

            orig_lauf = einkauf.lauf
            einkauf.lauf = lambda u, **kw: orig_lauf(u, heute=HEUTE, **kw)
            try:
                stand = einkauf.ki_lauf(umg, ausgabe=ausgabe.append)
            finally:
                einkauf.lauf = orig_lauf
            self.assertEqual(stand['status'], 'ok', stand)
            self.assertGreater(stand['neu']['einordnungen'], 30)
            self.assertEqual(ollama.entladen, [MODELL], 'selbst geladenes Modell wird danach entladen')
            text = ha.text()
            self.assertNotIn('Meggle', text[0])                    # Jetson: passt nicht
            self.assertTrue(text[1].startswith('WC-Rollen / '), text[1])   # Jetson: Oberbegriff Toilettenpapier
            self.assertIn('Softie', text[2])                       # Jetson: als Toilettenpapier eingeordnet
            # Danach: keine offenen Begriffs- und Einordnungsfragen mehr
            einkauf.lauf(umg, heute=HEUTE, ausgabe=ausgabe.append)
            fragen = json.loads((umg.zustand / 'ki-fragen.json').read_text())
            self.assertEqual((fragen['begriffe'], fragen['einordnen']), ([], []))
            self.assertEqual(einkauf.ki_lauf(umg, ausgabe=ausgabe.append)['status'], 'ok')  # nur noch neue Prüfungen
        finally:
            ha.stop()
            ollama.stop()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_ausgeschaltet(self):
        tmp = Path(tempfile.mkdtemp())
        umg = einkauf.Umgebung(tmp)
        self.assertEqual(einkauf.ki_lauf(umg, ausgabe=lambda *_: None)['status'], 'aus')
        shutil.rmtree(tmp)


if __name__ == '__main__':
    unittest.main()
