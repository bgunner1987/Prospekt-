"""Bildprüfung der Zuordnungen: Prüfplan auf dem Pi, Fragen auf dem Jetson (simuliertes Modell), Auswertung."""
import csv
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'jetson'))

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None

from angebote import bildpruefung as B


def flyer(path):
    """Drei Artikel: Butter (Rechenprobe), Pfanne und Topf (ohne Grundpreis, dicht nebeneinander)."""
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    for x, y, text, size, bold in [
            (30, 100, 'Markenbutter', 10, True), (30, 112, 'mild gesäuert', 8, False), (30, 124, '250 g', 8, False),
            (30, 136, '1 kg = 7,96', 8, False), (110, 175, '1.99', 30, True),
            (30, 300, 'Bratpfanne', 10, True), (30, 312, 'Aluguss, Ø ca. 28 cm', 8, False), (30, 324, 'Je Stück', 8, False),
            (200, 300, 'Kochtopf', 10, True), (200, 312, 'Edelstahl, Ø ca. 20 cm', 8, False), (200, 324, 'Je Stück', 8, False),
            (120, 380, '19.99', 30, True), (290, 380, '24.99', 30, True)]:
        page.insert_text((x, y), text, fontsize=size, fontname='hebo' if bold else 'helv')
    doc.save(path)


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class PruefplanUndAuswertung(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        pdf = self.state / 'test.pdf'
        flyer(pdf)
        (self.state / 'selected-sources-plan.json').write_text(json.dumps({'plan_id': 't', 'pages': [
            {'retailer': 'TEST', 'pdf_path': str(pdf), 'pdf_page_1based': 1, 'valid_from': '2026-11-30', 'valid_to': '2026-12-05'}]}))
        from angebote.wochentabelle import build
        build(self.state, fitz)
        self.table = json.loads((self.state / 'angebotstabelle.json').read_text())
        self.job, self.files = B.plan(self.state, fitz, gegenpruefung=True)
        self.saved = json.loads((self.state / 'bildpruefung-plan.json').read_text())

    def tearDown(self):
        self.tmp.cleanup()

    def row_of(self, cents):
        return next(r for r in self.table['angebote'] if r['preis_cent'] == cents)

    def task_of(self, cents):
        return next(t for t in self.job['tasks'] if self.saved['index'][t['id']]['preis_cent'] == cents)

    def answers(self, task, pick):
        """pick(question) -> Antwort; je zwei Modelle."""
        return [{'aufgabe': task['id'], 'frage': q['id'], 'modell': m, 'antwort': pick(q), 'status': 'observed'}
                for m in ('gemma4:e2b-it-qat', 'qwen3.5:4b-q4_K_M') for q in task['fragen']]

    def test_plan_has_marked_crops_and_three_questions(self):
        self.assertEqual(self.row_of(199)['status'], 'bestaetigt')
        task = self.task_of(1999)
        self.assertEqual([(q['id'], q['runde']) for q in task['fragen']], [('p1', 0), ('p2', 0), ('n1', 1)])
        self.assertEqual([(q['id'], q['runde']) for q in self.task_of(199)['fragen']], [('p1', 0), ('p2', 1), ('n1', 1)])
        p1, p2 = task['fragen'][0], task['fragen'][1]
        own = lambda q: next(o['text'] for o in q['optionen'] if o['key'] == q['erwartet'])
        self.assertIn('Bratpfanne', own(p1))
        self.assertEqual(own(p1), own(p2))
        self.assertNotEqual(p1['erwartet'], p2['erwartet'])  # verschobene Reihenfolge
        self.assertGreaterEqual(len(p1['optionen']), 2)      # echte Alternative statt Ja-Frage
        pix = fitz.Pixmap(self.files[p1['bild']])
        samples = pix.samples
        magenta = sum(1 for i in range(0, len(samples), 3) if samples[i] > 230 and samples[i + 1] < 40 and samples[i + 2] > 230)
        self.assertGreater(magenta, 100)
        self.assertEqual(self.task_of(199)['weiter'], 'uneinig')

    def test_unanimous_answers_promote_layout_only_rows(self):
        task = self.task_of(1999)
        report = {'antworten': self.answers(task, lambda q: q['erwartet'])}
        before = self.row_of(1999)['status']
        self.assertNotEqual(before, 'bestaetigt')
        summary = B.apply(self.state, report)
        table = json.loads((self.state / 'angebotstabelle.json').read_text())
        row = next(r for r in table['angebote'] if r['preis_cent'] == 1999)
        self.assertEqual(row['status'], 'bestaetigt')
        self.assertIn('bildpruefung', row['pruefungen'])
        self.assertEqual(summary['bildpruefung']['hochgestuft'], 1)
        text = (self.state / 'angebotstabelle.csv').read_text(encoding='utf-8-sig')
        header, *lines = list(csv.reader(io.StringIO(text), delimiter=';'))
        self.assertEqual(header[-3:], ['Bildprüfung', 'Anzeige', 'Suchbegriffe'])
        self.assertTrue(any('6 von 6 Antworten bestätigen' in l[-3] for l in lines))

    def test_position_bias_does_not_promote(self):
        task = self.task_of(1999)
        B.apply(self.state, {'antworten': self.answers(task, lambda q: 'A')})  # Modell wählt immer die erste Antwort
        table = json.loads((self.state / 'angebotstabelle.json').read_text())
        row = next(r for r in table['angebote'] if r['preis_cent'] == 1999)
        self.assertNotEqual(row['status'], 'bestaetigt')

    def test_disagreement_only_annotates(self):
        task = self.task_of(1999)
        before = self.row_of(1999)
        other = lambda q: next(o['key'] for o in q['optionen'] if o['key'] != q['erwartet'])
        B.apply(self.state, {'antworten': self.answers(task, other)})
        table = json.loads((self.state / 'angebotstabelle.json').read_text())
        row = next(r for r in table['angebote'] if r['preis_cent'] == 1999)
        self.assertEqual((row['status'], row['gruende']), (before['status'], before['gruende']))
        self.assertIn('widersprechen', row['bildpruefung'])

    def test_one_missing_model_does_not_promote(self):
        task = self.task_of(1999)
        answers = [a for a in self.answers(task, lambda q: q['erwartet']) if a['modell'].startswith('qwen')]
        B.apply(self.state, {'antworten': answers})
        table = json.loads((self.state / 'angebotstabelle.json').read_text())
        self.assertNotEqual(next(r for r in table['angebote'] if r['preis_cent'] == 1999)['status'], 'bestaetigt')

    def test_confirmed_row_is_demoted_only_if_both_models_disagree_in_both_orders(self):
        task = self.task_of(199)
        other = lambda q: next(o['key'] for o in q['optionen'] if o['key'] != q['erwartet']) if len(q['optionen']) > 1 else 'X'
        mixed = self.answers(task, lambda q: q['erwartet'] if q['id'] == 'p2' else other(q))
        B.apply(self.state, {'antworten': mixed})
        table = json.loads((self.state / 'angebotstabelle.json').read_text())
        self.assertEqual(next(r for r in table['angebote'] if r['preis_cent'] == 199)['status'], 'bestaetigt')
        self.tearDown()
        self.setUp()
        task = self.task_of(199)
        B.apply(self.state, {'antworten': self.answers(task, other)})
        table = json.loads((self.state / 'angebotstabelle.json').read_text())
        row = next(r for r in table['angebote'] if r['preis_cent'] == 199)
        self.assertEqual(row['status'], 'unsicher')
        self.assertIn('bildpruefung_widerspricht', row['gruende'])

    def test_confirmed_rows_are_skipped_without_cross_check(self):
        (self.state / 'bildpruefung-plan.json').unlink()
        job, _ = B.plan(self.state, fitz, gegenpruefung=False)
        index = json.loads((self.state / 'bildpruefung-plan.json').read_text())['index']
        self.assertEqual({v['preis_cent'] for v in index.values()}, {1999, 2499})
        self.assertTrue(all(t['weiter'] == 'einig' for t in job['tasks']))

    def test_changed_table_is_rejected(self):
        (self.state / 'angebotstabelle.json').write_text(json.dumps(self.table) + ' ')
        with self.assertRaises(ValueError):
            B.apply(self.state, {'antworten': []})


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class RigRegeln(unittest.TestCase):
    """0.9.30: Regeln der Rig-Prüfung und der eigene App-Preis in der Gegenfrage."""

    task = {'id': 'z0000', 'fragen': [{'id': 'p1', 'erwartet': 'A', 'runde': 0, 'optionen': []},
                                      {'id': 'p2', 'erwartet': 'B', 'runde': 0, 'optionen': []},
                                      {'id': 'n1', 'erwartet': 'C', 'runde': 1, 'auch': ['A'], 'optionen': []}]}

    @staticmethod
    def said(model, p1, p2, n1):
        return [{'modell': model, 'frage': q, 'antwort': a, 'status': 'observed'} for q, a in (('p1', p1), ('p2', p2), ('n1', n1))]

    def test_app_price_counts_as_own_price(self):
        # PENNY 4,44 (App 3,99): wer zur Beschreibung 3,99 nennt, nennt keinen fremden Preis
        prices = [{'cents': 444, 'eigen': True}, {'cents': 399, 'eigen': False}, {'cents': 199, 'eigen': False}]
        self.assertEqual(B.app_keys(prices, 399), ['B'])
        self.assertEqual(B.app_keys(prices, None), [])
        self.assertEqual(B.app_keys(prices, 444), [])                 # der eigene Preis ist schon „erwartet“
        self.assertTrue(B.verdict(self.task, self.said('a', 'A', 'B', 'A') + self.said('b', 'A', 'B', 'X'), ['a', 'b'])['rig_ok'])
        self.assertFalse(B.verdict(self.task, self.said('a', 'A', 'B', 'B') + self.said('b', 'A', 'B', 'C'), ['a', 'b'])['rig_ok'])

    def test_rules(self):
        n_wrong = self.said('a', 'A', 'B', 'B') + self.said('b', 'A', 'B', 'C')     # a nennt einen fremden Preis
        p_wrong = self.said('a', 'A', 'C', 'C') + self.said('b', 'A', 'B', 'C')     # a wählt in p2 eine fremde Beschreibung
        self.assertFalse(B.verdict(self.task, n_wrong, ['a', 'b'])['rig_ok'])
        self.assertTrue(B.verdict(self.task, n_wrong, ['a', 'b'], regel='gegenfrage_einer')['rig_ok'])
        self.assertFalse(B.verdict(self.task, self.said('a', 'A', 'B', 'B') + self.said('b', 'A', 'B', 'B'), ['a', 'b'],
                                   regel='gegenfrage_einer')['rig_ok'])
        self.assertFalse(B.verdict(self.task, p_wrong, ['a', 'b'], regel='gegenfrage_einer')['rig_ok'])
        self.assertFalse(B.verdict(self.task, p_wrong, ['a', 'b', 'c'], regel='zwei_von_drei')['rig_ok'])   # c hat nicht geantwortet
        three = p_wrong + self.said('c', 'A', 'B', 'X')
        self.assertTrue(B.verdict(self.task, three, ['a', 'b', 'c'], regel='zwei_von_drei')['rig_ok'])
        self.assertEqual(B.verdict(self.task, three, ['a', 'b', 'c'])['rig_einzeln'],
                         {'a': (False, True), 'b': (True, True), 'c': (True, True)})
        self.assertFalse(B.rig_rule([]))
        self.assertEqual([B.rig_rule([(True, True)], r) for r in B.RULES], [True, True, False])


class Ausschnitt(unittest.TestCase):
    """0.9.28: Auf dem Rig steht jede Antwortmöglichkeit im Bild, große Ausschnitte bleiben lesbar."""

    def test_keep_puts_far_options_into_the_crop(self):
        mark = [100, 100, 140, 120]                       # 20 pt hoch: Reichweite 90 pt
        near, far = [150, 100, 200, 120], [400, 300, 480, 330]
        before = B.region(mark, [near, far], 1000, 1000)
        self.assertLess(before[2], far[0])                # bisher fehlte die weit entfernte Beschreibung (REWE)
        after = B.region(mark, [near, far], 1000, 1000, keep=[near, far])
        self.assertTrue(after[0] <= mark[0] and after[1] <= mark[1] and after[2] >= far[2] and after[3] >= far[3])
        self.assertEqual(B.region(mark, [near], 1000, 1000, keep=[near]), B.region(mark, [near], 1000, 1000))

    def test_min_zoom_enlarges_only_large_crops(self):
        doc = fitz.open()
        page = doc.new_page(width=1000, height=1000)
        width = lambda raw: fitz.Pixmap(raw).width  # noqa: E731
        big, small, mark = [0, 0, 800, 400], [0, 0, 300, 200], [10, 10, 50, 30]
        self.assertEqual(width(B.crop(fitz, page, big, mark, edge=896)), 896)
        self.assertEqual(width(B.crop(fitz, page, big, mark, edge=896, min_zoom=2.0, max_edge=1344)), 1344)
        self.assertEqual(width(B.crop(fitz, page, [0, 0, 600, 300], mark, edge=896, min_zoom=2.0, max_edge=1344)), 1200)
        self.assertEqual(B.crop(fitz, page, small, mark, edge=896, min_zoom=2.0, max_edge=1344),
                         B.crop(fitz, page, small, mark, edge=896))   # kleine Ausschnitte unverändert (Antworten bleiben gültig)


class JetsonAnmeldung(unittest.TestCase):
    """Unbeaufsichtigter Start: Passwort nur aus der Umgebung, nie in Befehlszeile oder Datei."""

    def test_password_goes_via_askpass_and_sudo_stdin(self):
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'AF060_STATE': tmp, 'AF_JETSON_PASSWORT': 'geheim-123'}):
            import importlib
            import util
            importlib.reload(util)
            import client
            importlib.reload(client)
            calls = []

            def run(args, **kw):
                calls.append((args, kw))
                return subprocess.CompletedProcess(args, 0, 'ok', '')
            admin = types.SimpleNamespace(options=['-o', 'BatchMode=yes', '-o', 'ControlPath=/tmp/x'])
            zipf = Path(tmp) / 'auftrag.zip'
            zipf.write_bytes(b'zip')
            with patch.object(client.subprocess, 'run', side_effect=run), patch.object(client, 'launch'):
                client.start_jetson(None, admin, zipf, 'a' * 64)
            self.assertTrue(all('geheim-123' not in ' '.join(map(str, a)) for a, _ in calls))
            self.assertTrue(all('BatchMode=yes' not in a for a, _ in calls))
            self.assertTrue(all(kw['env']['SSH_ASKPASS_REQUIRE'] == 'force' for _, kw in calls))
            sudo = [(a, kw) for a, kw in calls if any('sudo -S' in str(x) for x in a)]
            self.assertEqual(len(sudo), 1)
            self.assertEqual(sudo[0][1]['input'], 'geheim-123\n')
            helper = Path(tmp) / '.jetson-askpass'
            self.assertNotIn('geheim-123', helper.read_text())
            out = subprocess.run([str(helper)], capture_output=True, text=True, env={'AF_JETSON_PASSWORT': 'geheim-123'}).stdout
            self.assertEqual(out, 'geheim-123\n')
        importlib.reload(util)  # Zustandspfad der übrigen Tests wiederherstellen
        importlib.reload(client)


class JetsonFragen(unittest.TestCase):
    """Fragelogik des Jetson-Teils mit simuliertem Modell (wie tests/test_jetson.py)."""

    def setUp(self):
        import zuordnung as z
        from common import atomic, digest
        self.z = z
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.app, self.var = root / 'app', root / 'var'
        self.app.mkdir()
        self.var.mkdir()
        expected = json.loads((ROOT / 'testplan.json').read_text())['models']
        self.models = [{'name': n, 'digest': d} for n, d in expected.items()]
        atomic(self.app / 'testplan.json', {'models': expected})
        img = b'\xff\xd8synthetic'
        (self.app / 'z0000-p.jpg').write_bytes(img)
        (self.app / 'z0000-n.jpg').write_bytes(img + b'n')
        def q(qid, rnd, art, bild, want):
            names = ['Kochtopf', 'Bratpfanne'] if qid == 'p2' else ['Bratpfanne', 'Kochtopf']  # p2: verschobene Reihenfolge
            return {'id': qid, 'art': art, 'bild': bild, 'sha256': digest((self.app / bild).read_bytes()), 'runde': rnd,
                    'optionen': [{'key': k, 'text': t} for k, t in zip('AB', names)], 'erwartet': want}
        tasks = [{'id': 'z0000', 'weiter': 'einig', 'fragen': [q('p1', 0, 'preis', 'z0000-p.jpg', 'A'), q('p2', 1, 'preis', 'z0000-p.jpg', 'B'),
                                                               q('n1', 1, 'name', 'z0000-n.jpg', 'A')]},
                 {'id': 'z0001', 'weiter': 'uneinig', 'fragen': [q('p1', 0, 'preis', 'z0000-p.jpg', 'B'), q('p2', 1, 'preis', 'z0000-p.jpg', 'A'),
                                                                 q('n1', 1, 'name', 'z0000-n.jpg', 'B')]},
                 {'id': 'z0002', 'weiter': 'einig', 'fragen': [q('p1', 0, 'preis', 'z0000-p.jpg', 'B'), q('p2', 1, 'preis', 'z0000-p.jpg', 'A'),
                                                               q('n1', 1, 'name', 'z0000-n.jpg', 'B')]}]
        atomic(self.app / 'vision-plan.json', {'art': 'zuordnung', 'tasks': tasks})
        self.statefile = self.var / 'report.json'
        atomic(self.statefile, {'id': 'job-1', 'restoration': {'needed': False}, 'status': 'queued'})
        self.calls = []
        out = self.var / 'results'

        def request(state, guard, key, phase, path, payload, seconds):
            self.calls.append(payload)
            if payload['messages'][0]['content'] == z.lifecycle.CONTROL:
                return {'message': {'content': json.dumps({'digits': json.loads((out / 'control.json').read_text())['expected']})}, 'done_reason': 'stop'}, 6000, {}
            text = payload['messages'][1]['content']
            # Simuliertes Modell: wählt immer "Bratpfanne", egal an welcher Stelle sie steht
            key_ = next(line.split(':')[0] for line in text.splitlines() if line.endswith('Bratpfanne'))
            return {'message': {'content': json.dumps({'answer': key_})}, 'done_reason': 'stop'}, 6000, {}

        def restore(state, *a):
            state['restoration'].update(needed=False)
            return True
        schedule = types.SimpleNamespace(voice_allowed=lambda: True)
        control = types.SimpleNamespace(settings=lambda: {'enabled': True})
        self.patches = [patch.object(z, 'APP', self.app), patch.object(z, 'OUT', out), patch.object(z, 'CACHE', self.var / 'cz'),
                        patch.object(z.h, 'VAR', self.var), patch.object(z.h, 'STATE', self.statefile),
                        patch.object(z.h, 'modules', return_value=(object(), control, schedule)),
                        patch.object(z.h, 'voice_precondition'), patch.object(z.base, 'prepare_models', side_effect=lambda st, *a: self.models),
                        patch.object(z.h, 'acquire_gpu'), patch.object(z.h, 'enable_vision_override'), patch.object(z.base, 'unload_between'),
                        patch.object(z.h, 'restore', side_effect=restore), patch.object(z.h, 'monitored_request', side_effect=request),
                        patch.object(z.base, 'OUT', out), patch.object(z.base, 'APP', ROOT / 'jetson')]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def test_second_round_only_where_it_can_change_the_result(self):
        self.z.run()
        report = json.loads((self.var / 'results' / 'bericht.json').read_text())
        self.assertEqual(report['status'], 'done')
        asked = sorted((a['aufgabe'], a['frage'], a['modell'][:4]) for a in report['antworten'])
        # z0000 ('einig'): Runde 0 passt -> p2 und n1 folgen. z0001 ('uneinig'): Runde 0 widerspricht -> p2, n1 folgen auch.
        self.assertEqual(len(asked), 13)
        # z0002 ('einig'): das erste Modell widerspricht -> das zweite wird nicht mehr gefragt, keine zweite Runde
        self.assertEqual([a for a in asked if a[0] == 'z0002'], [('z0002', 'p1', sorted(m['name'] for m in self.models)[0][:4])]
                         if self.models[0]['name'] < self.models[1]['name'] else [a for a in asked if a[0] == 'z0002'])
        self.assertEqual(len([a for a in asked if a[0] == 'z0002']), 1)
        by = {(a['aufgabe'], a['frage'], a['modell'][:4]): a['antwort'] for a in report['antworten']}
        self.assertEqual(by[('z0000', 'p2', 'qwen')], 'B')  # dieselbe Pfanne an anderer Stelle
        prompts = [c['messages'][1]['content'] for c in self.calls if c['messages'][0]['content'] != self.z.lifecycle.CONTROL]
        self.assertTrue(all('X: none of these' in p for p in prompts))
        self.assertTrue(all(c.get('format', {}).get('properties', {}).get('answer', {}).get('enum') == ['A', 'B', 'X']
                            for c in self.calls if c['messages'][0]['content'] != self.z.lifecycle.CONTROL))

    def test_resume_uses_checkpoints_without_new_requests(self):
        self.z.run()
        n = len(self.calls)
        state = json.loads(self.statefile.read_text())
        state['status'] = 'interrupted'
        self.statefile.write_text(json.dumps(state))
        self.z.run()
        self.assertEqual(len(self.calls), n)

    def test_invalid_reply_is_recorded_not_guessed(self):
        self.assertRaises(ValueError, self.z.parse, '{"answer": "D"}', {'optionen': [{'key': 'A'}, {'key': 'B'}]})
        self.assertEqual(self.z.parse('{"answer": "X"}', {'optionen': [{'key': 'A'}]}), 'X')


if __name__ == '__main__':
    unittest.main()


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class Messlauf(unittest.TestCase):
    def test_plan_from_archived_reference_pages(self):
        import hashlib
        from angebote import messlauf as M
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            pdf = state / 'x.pdf'
            flyer(pdf)
            sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
            target = state / 'archiv' / '2026-KW49' / 'TEST' / (sha[:16] + '.pdf')
            target.parent.mkdir(parents=True)
            pdf.rename(target)
            job, files = M.plan(state, fitz, pages=[{'haendler': 'TEST', 'seite': 1, 'sha256': sha}])
            self.assertTrue(job['messlauf'])
            arts = {q['art'] for t in job['tasks'] for q in t['fragen']}
            self.assertEqual(arts, {'foto', 'lesen', 'name'})
            self.assertTrue(all(t['weiter'] == 'nie' for t in job['tasks']))
            confirmed = [t for t in job['tasks'] if len(t['fragen']) == 2]  # Butter (Rechenprobe): ohne 896er-Frage
            self.assertEqual(len(confirmed), 1)
            saved = json.loads((state / 'messlauf-plan.json').read_text())
            self.assertEqual(set(saved['index']), {t['id'] for t in job['tasks']})
            # Foto-Ausschnitt: Text ist abgedeckt (überwiegend weiß, keine dunklen Schriftzeichen mehr)
            pix = fitz.Pixmap(files[job['tasks'][0]['id'] + '-f.jpg'])
            dark = sum(1 for i in range(0, len(pix.samples), 3) if pix.samples[i] < 80)
            self.assertLess(dark, 50)
            self.assertEqual(M.plan(state, fitz, pages=[{'haendler': 'TEST', 'seite': 1, 'sha256': '0' * 64}]), (None, {}))

    def test_free_answer_parsing(self):
        import zuordnung as z
        self.assertEqual(z.parse('{"antwort": " Lindt Weihnachtsmann "}', {'art': 'lesen', 'optionen': []}), 'Lindt Weihnachtsmann')
        self.assertRaises(ValueError, z.parse, '{"antwort": ""}', {'art': 'foto', 'optionen': []})
        self.assertEqual(z.schema({'art': 'foto', 'optionen': []})['required'], ['antwort'])
