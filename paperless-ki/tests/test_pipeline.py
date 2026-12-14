"""Kompletter Ablauf gegen simuliertes Paperless und simuliertes Ollama (echte HTTP-Aufrufe)."""
import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import paperless_ki  # noqa: E402
from pki import config  # noqa: E402
from tests import fakes  # noqa: E402

STADTWERKE = """Stadtwerke Lüneburg GmbH · Am Sande 1 · 21335 Lüneburg
Herrn Max Muster, Heideweg 5, 21337 Lüneburg
Lüneburg, 15.03.2024
Jahresabrechnung Strom 2023 - Kundennummer 4711
Für den Zeitraum 01.01.2023 bis 31.12.2023 berechnen wir 812,40 EUR. Zahlbar bis 05.04.2024."""
WERBUNG = """Herrn Max Muster
Heideweg 5, 21337 Lüneburg
Gewinnspiel! Sie haben gewonnen. Rufen Sie an."""
PRAXIS = """Hausarztpraxis Dr. Sommer, Bahnhofstr. 3, 21335 Lüneburg
Herrn Max Muster
Rechnung Nr. 2024-118 vom 02.05.2024 nach GOÄ
Beratung, Untersuchung: 46,92 EUR"""
SPARKASSE = """Sparkasse
Kontoauszug 3/2024 vom 31.03.2024
Max Muster, IBAN DE12 2405 0110 0000 1234 56"""

ANSWERS = {
    'Kundennummer 4711': {'analyse': 'Stromrechnung der Stadtwerke an Max Muster.', 'korrespondent': 'Stadtwerke Lüneburg GmbH',
                          'korrespondent_sicherheit': 'hoch', 'dokumenttyp': 'Rechnung', 'dokumenttyp_sicherheit': 'hoch',
                          'datum': '2024-03-15', 'datum_text': '15.03.2024', 'tags': ['Strom', 'bezahlt'],
                          'titel': 'Jahresabrechnung Strom 2023'},
    'Gewinnspiel': {'analyse': 'Werbung.', 'korrespondent': 'Max Muster', 'korrespondent_sicherheit': 'mittel',
                    'dokumenttyp': 'Werbung', 'dokumenttyp_sicherheit': 'niedrig', 'datum': '', 'datum_text': '',
                    'tags': [], 'titel': 'Gewinnspiel'},
    'GOÄ': {'analyse': 'Arztrechnung.', 'korrespondent': 'Hausarztpraxis Dr. Sommer', 'korrespondent_sicherheit': 'hoch',
            'dokumenttyp': 'Rechnung', 'dokumenttyp_sicherheit': 'hoch', 'datum': '2024-05-02', 'datum_text': '02.05.2024',
            'tags': ['Gesundheit'], 'titel': 'Arztrechnung Mai 2024'},
    'Kontoauszug 3/2024': {'analyse': 'Kontoauszug.', 'korrespondent': 'Sparkasse', 'korrespondent_sicherheit': 'hoch',
                           'dokumenttyp': 'Kontoauszug', 'dokumenttyp_sicherheit': 'hoch', 'datum': '2024-03-31',
                           'datum_text': '31.03.2024', 'tags': [], 'titel': 'Kontoauszug 3/2024'},
}


class Pipeline(unittest.TestCase):
    legacy = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.paperless = fakes.FakePaperless(legacy_dates=self.legacy)
        self.on_chat = None
        self.control_reply = None
        self.selftest_answer = None
        self.ollama = fakes.FakeOllama(self.respond)
        p = self.paperless
        self.ids = {
            'stadtwerke': p.add('correspondents', 'Stadtwerke Lüneburg'),
            'spk_lg': p.add('correspondents', 'Sparkasse Lüneburg'),
            'spk_hb': p.add('correspondents', 'Sparkasse Harburg-Buxtehude'),
            'rechnung': p.add('document_types', 'Rechnung'),
            'vertrag': p.add('document_types', 'Vertrag'),
            'inbox': p.add('tags', 'Posteingang', is_inbox_tag=True),
            'strom': p.add('tags', 'Strom'),
            'haus': p.add('tags', 'Haus'),
            'bezahlt': p.add('tags', 'bezahlt'),
        }
        i = self.ids
        p.add_doc(1, 'Stromabrechnung 2022', 'Stadtwerke Lüneburg Jahresabrechnung 2022', tags=[i['strom']],
                  correspondent=i['stadtwerke'], document_type=i['rechnung'], created='2023-03-10')
        p.add_doc(11, 'Scan_0011', STADTWERKE, tags=[i['inbox']], created='2024-03-20')
        p.add_doc(12, 'Scan_0012', WERBUNG, tags=[i['inbox']])
        p.add_doc(13, 'Scan_0013', PRAXIS, tags=[i['inbox']])
        p.add_doc(14, 'Scan_0014', SPARKASSE, tags=[i['inbox']])
        p.similar = {11: [1, 12]}
        p.suggest = {11: {'correspondents': [i['stadtwerke']], 'tags': [i['strom']], 'document_types': [], 'dates': []}}
        self.write_config()
        self.old_home = config.HOME
        config.HOME = self.home
        os.environ['PAPERLESS_KI_CONFIG'] = str(self.home / 'config.json')

    def tearDown(self):
        config.HOME = self.old_home
        os.environ.pop('PAPERLESS_KI_CONFIG', None)
        self.paperless.close()
        self.ollama.close()
        self.tmp.cleanup()

    def write_config(self, **extra):
        value = {'paperless_url': self.paperless.url, 'paperless_token': fakes.TOKEN, 'ollama_url': self.ollama.url,
                 'ssh_tunnel': {'aktiv': False}, 'wol': {'wrapper': ''}, 'seitenbild': False,
                 'eigene_namen': ['Max Muster'], 'bereit_warten_sekunden': 1, **extra}
        path = self.home / 'config.json'
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    def respond(self, body):
        answer = self.answer(body)
        match = re.search(r'Kontrollwort: (\w+)', body['messages'][0]['content'])
        if match and 'kontrolle' in body['format']['properties']:
            answer = {'kontrolle': self.control_reply or match[1], **answer}
        return answer

    def answer(self, body):
        if self.on_chat:
            self.on_chat(body)
        user = body['messages'][1]['content']
        if 'Stadtwerke Musterstadt' in user:  # Selbsttest zu Beginn jedes Laufs
            return self.selftest_answer or {**ANSWERS['Kundennummer 4711'], 'korrespondent': 'Stadtwerke Musterstadt',
                                            'datum': '2025-03-12', 'datum_text': '12.03.2025'}
        if user == 'Setze ok auf true.':
            return {'ok': True}
        if 'Balken' in user:
            return {'farbe': 'schwarz'}
        if 'Vorhandene Korrespondenten:' in user:  # Rueckfrage bei mehrdeutigem Namen
            line = next(l for l in user.splitlines() if 'Sparkasse Lüneburg' in l)
            return {'wahl': int(line.split(':')[0]), 'grund': 'Lüneburg passt zur Adresse.'}
        for marker, answer in ANSWERS.items():
            if marker in user:
                return answer
        raise AssertionError('Unbekanntes Dokument im Prompt')

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = paperless_ki.main(list(args))
        return code, out.getvalue()

    def chats(self):
        return [b for path, b in self.ollama.requests if path == '/api/chat']

    def doc(self, ident):
        return self.paperless.docs[ident]

    def patches(self, ident=None):
        return [w for w in self.paperless.writes if w[0] == 'PATCH' and (ident is None or w[1] == ident)]

    # -- Tests -------------------------------------------------------------------
    def test_preview_writes_nothing_and_reports(self):
        code, out = self.cli('pruefen')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.paperless.writes, [])
        self.assertIn('ERGEBNIS: 4 bearbeitet, davon 3 vollständig, 1 zur Prüfung', out)
        runs = list((self.home / 'laeufe').glob('*-vorschau'))
        self.assertEqual(len(runs), 1)
        self.assertTrue((runs[0] / 'bericht.html').read_text().startswith('<!doctype html>'))
        prompt = next(b for b in self.chats() if 'Kundennummer 4711' in b['messages'][1]['content'])
        text = prompt['messages'][1]['content']
        self.assertIn('Stromabrechnung 2022', text)          # Beispiel aus dem eigenen Archiv
        self.assertIn('Stadtwerke Lüneburg', text)           # Kandidat aus dem Katalog
        self.assertNotIn('Scan_0012', text.split('<<<')[0])  # Posteingang ist kein Beispiel
        self.assertIn('Max Muster', prompt['messages'][0]['content'])
        self.assertEqual(prompt['options']['num_ctx'], 8192)
        self.assertFalse(prompt['think'])
        unloads = [b for p, b in self.ollama.requests if p == '/api/generate']
        self.assertEqual(unloads[-1]['keep_alive'], 0)

    def test_run_files_documents_and_remembers_them(self):
        code, out = self.cli('lauf')
        self.assertEqual(code, 0, out)
        i, tags = self.ids, {r['name']: r['id'] for r in self.paperless.objects['tags'].values()}
        d11 = self.doc(11)
        self.assertEqual(d11['correspondent'], i['stadtwerke'])
        self.assertEqual(d11['document_type'], i['rechnung'])
        self.assertEqual(d11['created'], '2024-03-15')
        self.assertEqual(d11['title'], 'Jahresabrechnung Strom 2023')
        self.assertEqual(sorted(d11['tags']), sorted([i['strom'], tags['GPT']]))  # Posteingang entfernt
        d12 = self.doc(12)
        self.assertIsNone(d12['correspondent'])
        self.assertEqual(sorted(d12['tags']), sorted([i['inbox'], tags['GPT'], tags['GPT-Unklar']]))
        d13 = self.doc(13)
        new = {r['name']: r for r in self.paperless.objects['correspondents'].values()}
        self.assertEqual(d13['correspondent'], new['Hausarztpraxis Dr. Sommer']['id'])
        self.assertEqual(new['Hausarztpraxis Dr. Sommer']['matching_algorithm'], 6)
        self.assertIn(tags['Gesundheit'], d13['tags'])
        d14 = self.doc(14)
        self.assertEqual(d14['correspondent'], i['spk_lg'])  # Rueckfrage beantwortet
        types = {r['name']: r['id'] for r in self.paperless.objects['document_types'].values()}
        self.assertEqual(d14['document_type'], types['Kontoauszug'])
        self.assertEqual(len(self.patches()), 4)
        # Zweiter Lauf: nichts mehr offen, Jetson wird nicht gefragt.
        before = len(self.chats())
        code, out = self.cli('lauf')
        self.assertIn('Keine neuen Dokumente', out)
        self.assertEqual(len(self.chats()), before)

    def test_rollback_restores_and_removes_unused_new_objects(self):
        before = {k: dict(v) for k, v in self.paperless.docs.items()}
        self.cli('lauf')
        code, out = self.cli('rueckgaengig', '--objekte-loeschen')
        self.assertEqual(code, 0, out)
        for ident in (11, 12, 13, 14):
            for field in ('title', 'correspondent', 'document_type', 'created'):
                self.assertEqual(self.doc(ident)[field], before[ident][field], (ident, field))
            self.assertEqual(sorted(self.doc(ident)['tags']), sorted(before[ident]['tags']))
        names = {r['name'] for r in self.paperless.objects['correspondents'].values()}
        self.assertNotIn('Hausarztpraxis Dr. Sommer', names)
        self.assertIn('Rücknahme: 4 Dokumente wiederhergestellt', out)

    def test_rollback_leaves_documents_edited_afterwards(self):
        self.cli('lauf')
        self.paperless.edit(11, title='Von Hand korrigiert')
        code, out = self.cli('rueckgaengig')
        self.assertEqual(self.doc(11)['title'], 'Von Hand korrigiert')
        self.assertIn('#11: inzwischen anders bearbeitet', out)

    def test_document_edited_during_analysis_is_not_touched(self):
        def edit(body):
            if 'Kundennummer 4711' in body['messages'][1]['content']:
                self.paperless.edit(11, title='Benutzer war schneller')
        self.on_chat = edit
        code, out = self.cli('lauf', '--ids', '11')
        self.assertEqual(self.patches(11), [])
        self.assertEqual(self.doc(11)['title'], 'Benutzer war schneller')
        self.assertIn('zwischenzeitlich geändert', out)

    def test_page_image_falls_back_to_text_when_rejected(self):
        self.write_config(seitenbild=True, bild_max_px=512)
        self.paperless.files[11] = fakes.tiny_pdf('Stadtwerke')
        self.ollama.reject_images = True
        code, out = self.cli('pruefen', '--ids', '11')
        self.assertEqual(code, 0, out)
        attempts = [b for b in self.chats() if 'Kundennummer 4711' in b['messages'][1]['content']]
        self.assertTrue(attempts[0]['messages'][1].get('images'))
        import base64
        self.assertTrue(base64.b64decode(attempts[0]['messages'][1]['images'][0]).startswith(b'\x89PNG'))
        self.assertNotIn('images', attempts[1]['messages'][1])
        self.assertIn('Seitenbild abgelehnt', out)

    def test_doctor_checks_paperless_model_and_page_image(self):
        code, out = self.cli('doktor')
        self.assertEqual(code, 0, out)
        self.assertIn('[ok] Seitenbild-Test', out)
        self.assertTrue(json.loads((self.home / 'doktor.json').read_text())['bild_ok'])
        self.ollama.reject_images = True
        code, out = self.cli('doktor')
        self.assertIn('[--] Seitenbild nicht möglich', out)
        self.assertFalse(json.loads((self.home / 'doktor.json').read_text())['bild_ok'])
        self.assertEqual(self.paperless.writes, [])

    def test_lost_control_word_retries_with_less_text(self):
        seen = []

        def lose_first(body):
            if 'Kundennummer 4711' in body['messages'][1]['content']:
                seen.append(len(body['messages'][1]['content']))
                self.control_reply = 'FALSCH' if len(seen) == 1 else None
        self.paperless.docs[11]['content'] = STADTWERKE + '\n' + '\n'.join(
            f'{d:02d}.03.2024 Verbrauch Zähler 4711-{d} {d * 13},{d:02d} kWh {d * 3},{d:02d} EUR' for d in range(1, 29)) * 40
        self.on_chat = lose_first
        code, out = self.cli('lauf', '--ids', '11')
        self.assertEqual(code, 0, out)
        self.assertEqual(len(seen), 2)
        self.assertLess(seen[1], seen[0])
        self.assertIn('Antwort ohne Kontrollwort', out)
        self.assertEqual(self.doc(11)['correspondent'], self.ids['stadtwerke'])
        report = json.loads(next((self.home / 'laeufe').glob('*-lauf/bericht.json')).read_text())
        self.assertTrue(report['dokumente'][0]['statistik']['wiederholt'])

    def test_unusable_answers_leave_the_document_untouched(self):
        def broken(body):
            if 'Kundennummer 4711' in body['messages'][1]['content']:
                self.control_reply = 'FALSCH'
            else:
                self.control_reply = None
        self.on_chat = broken
        code, out = self.cli('lauf', '--ids', '11,13')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.patches(11), [])                 # kein GPT-Unklar, kein Schreiben
        self.assertEqual(len(self.patches(13)), 1)             # das naechste Dokument laeuft normal
        self.assertIn('Kontrollwort fehlt auch beim zweiten Versuch', out)
        code, out = self.cli('bericht', '--id', '11')
        self.assertIn('Rohantwort des Modells', out)
        self.assertIn('FALSCH', out)

    def test_failed_selftest_touches_no_document(self):
        self.selftest_answer = {**ANSWERS['Gewinnspiel'], 'korrespondent': '', 'datum': ''}
        code, out = self.cli('lauf')
        self.assertEqual(code, 75, out)
        self.assertIn('Selbsttest des Modells auf dem Jetson fehlgeschlagen', out)
        self.assertEqual(self.paperless.writes, [])
        self.assertFalse(any('Kundennummer 4711' in b['messages'][1]['content'] for b in self.chats()))

    def test_report_explains_each_decision(self):
        self.cli('lauf')
        code, out = self.cli('bericht')
        self.assertEqual(code, 0, out)
        self.assertIn('#12 "Scan_0012" -> pruefen', out)
        self.assertIn('Modell nennt den Empfänger', out)
        self.assertIn('prompt_tokens=1234', out)
        self.assertIn('"korrespondent": "Max Muster"', out)

    def window_around_now(self, before, after):
        from pki import window
        now = window.now('Europe/Berlin')
        start, end = now + dt.timedelta(minutes=before), now + dt.timedelta(minutes=after)
        self.write_config(zeitfenster=f'{start:%H:%M}-{end:%H:%M}')

    def test_scheduled_run_outside_the_window_does_not_wake_the_jetson(self):
        self.window_around_now(60, 120)
        os.environ['PAPERLESS_KI_ZEITPLAN'] = '1'
        try:
            code, out = self.cli('lauf')
        finally:
            del os.environ['PAPERLESS_KI_ZEITPLAN']
        self.assertEqual(code, 0, out)
        self.assertIn('Außerhalb des Paperless-Zeitfensters', out)
        self.assertEqual(self.ollama.requests, [])
        code, out = self.cli('pruefen', '--ids', '11')  # von Hand: kein Fensterzwang
        self.assertTrue(self.chats())

    def test_scheduled_run_stops_before_the_window_closes(self):
        self.window_around_now(-30, 5)
        os.environ['PAPERLESS_KI_ZEITPLAN'] = '1'
        try:
            code, out = self.cli('lauf')
        finally:
            del os.environ['PAPERLESS_KI_ZEITPLAN']
        self.assertEqual(code, 0, out)
        self.assertIn('Zeitfenster endet gleich', out)
        self.assertEqual(self.patches(), [])

    def test_abort_reason_is_kept_in_the_report_and_status(self):
        self.write_config(ollama_url='http://127.0.0.1:9')
        self.cli('lauf')
        report = json.loads(next((self.home / 'laeufe').glob('*-lauf/bericht.json')).read_text())
        self.assertIn('nicht erreichbar', report['zusammenfassung']['abbruch'])
        code, out = self.cli('status')
        self.assertIn('ABBRUCH', out)
        self.assertIn('Der tägliche Lauf ist nicht aktiv', out)

    def test_unreachable_jetson_is_temporary(self):
        self.write_config(ollama_url='http://127.0.0.1:9')
        code, out = self.cli('lauf')
        self.assertEqual(code, 75, out)
        self.assertEqual(self.paperless.writes, [])

    def test_missing_model_is_reported(self):
        self.ollama.models = ['llama3:8b']
        code, out = self.cli('pruefen')
        self.assertEqual(code, 1)
        self.assertIn('nicht installiert', out)

    def test_insecure_config_permissions_are_refused(self):
        (self.home / 'config.json').chmod(0o644)
        code, out = self.cli('status')
        self.assertEqual(code, 1)
        self.assertIn('chmod 600', out)


class LegacyDatePipeline(Pipeline):
    """Aeltere Paperless-Versionen: Datum wird ueber created_date geschrieben."""
    legacy = True

    def test_run_files_documents_and_remembers_them(self):
        self.cli('lauf', '--ids', '11')
        self.assertEqual(self.patches(11)[0][2]['created_date'], '2024-03-15')
        self.assertEqual(self.doc(11)['created_date'], '2024-03-15')


if __name__ == '__main__':
    unittest.main()
