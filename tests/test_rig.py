"""Rig-Messung: Suche im Heimnetz, Laden der Modelle, Fragen, Fortsetzen, Auswertung (simuliertes Ollama)."""
import http.server
import ipaddress
import json
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None

from angebote import rig  # noqa: E402
from angebote import bildpruefung as B  # noqa: E402
from unittest.mock import patch  # noqa: E402


class FakeOllama:
    """Kleines Ollama: /api/version, /api/tags, /api/pull (Strom), /api/chat, /api/ps, /api/generate, /api/delete."""

    def __init__(self, models=(), no_think=(), full_disk=()):
        self.models = {m: {'name': m, 'digest': 'sha256:' + m.replace(':', '') * 2, 'size': 5 * 10**9,
                           'details': {'parameter_size': '27B', 'quantization_level': 'Q4_K_M'}} for m in models}
        self.no_think, self.full_disk = set(no_think), set(full_disk)
        self.digest_fail = {}  # Modell -> so oft „digest mismatch“ beim Laden
        self.vram = 1.0  # Anteil im Grafikspeicher laut /api/ps
        self.reject_first = 0  # so viele Bildfragen mit HTTP 400 „Failed to load image“ ablehnen
        self.crash = 0  # so viele Fragen mit HTTP 500 beantworten (llama-server abgestürzt, 21.12.)
        self.unloads = []  # entladene Modelle (keep_alive 0)
        self.reject_jpeg = set()  # Modelle, die JPEG ablehnen und PNG lesen (Ollama 0.40, llama.cpp-Weg, 21.12.)
        self.formats = []  # Bildformat je angenommener Frage
        self.picker = None  # picker(chat-Anfrage) -> Antwort-Dict; sonst erste Option bzw. fester Text
        self.chats, self.pulls, self.deleted = [], [], []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, data, lines=None):
                body = b''.join(json.dumps(x).encode() + b'\n' for x in lines) if lines else json.dumps(data).encode()
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def body(self):
                return json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')

            def do_GET(self):
                if self.path == '/api/version':
                    return self.reply(200, {'version': '0.13.0'})
                if self.path == '/api/tags':
                    return self.reply(200, {'models': list(outer.models.values())})
                if self.path == '/api/ps':
                    return self.reply(200, {'models': [{'name': m, 'model': m, 'size': 6 * 10**9, 'size_vram': int(6 * 10**9 * outer.vram)}
                                                       for m in outer.models]})
                self.reply(404, {'error': 'nicht gefunden'})

            def do_DELETE(self):
                name = self.body()['model']
                outer.deleted.append(name)
                outer.models.pop(name, None)
                outer.full_disk.clear()
                self.reply(200, {})

            def do_POST(self):
                data = self.body()
                if self.path == '/api/pull':
                    outer.pulls.append(data['model'])
                    if data['model'] in outer.full_disk:
                        return self.reply(200, None, lines=[{'status': 'pulling manifest'}, {'error': 'write: no space left on device'}])
                    if outer.digest_fail.get(data['model']):
                        outer.digest_fail[data['model']] -= 1
                        return self.reply(200, None, lines=[{'status': 'pulling manifest'}, {'error': 'digest mismatch, file must be '
                                                            'downloaded again: want sha256:4c7f, got sha256:8455'}])
                    if data['model'].startswith('gibtsnicht'):
                        return self.reply(200, None, lines=[{'error': 'pull model manifest: file does not exist'}])
                    outer.models[data['model']] = {'name': data['model'], 'digest': 'sha256:' + 'ab' * 32, 'size': 7 * 10**9, 'details': {}}
                    return self.reply(200, None, lines=[{'status': 'pulling manifest'}, {'status': 'pulling', 'total': 100, 'completed': 50},
                                                        {'status': 'success'}])
                if self.path == '/api/generate':
                    if data.get('keep_alive') == 0:
                        outer.unloads.append(data['model'])
                    return self.reply(200, {'done': True})
                if self.path == '/api/chat':
                    if data['model'] in outer.no_think and 'think' in data:
                        return self.reply(400, {'error': f'"{data["model"]}" does not support thinking'})
                    if outer.crash:
                        outer.crash -= 1
                        return self.reply(500, {'error': 'llama-server process has terminated: error loading model: '
                                                         'vk::Queue::submit: ErrorDeviceLost'})
                    if outer.reject_first:
                        outer.reject_first -= 1
                        return self.reply(400, {'error': 'Failed to load image or audio file'})
                    import base64
                    head = base64.b64decode((data['messages'][-1].get('images') or [''])[0])[:4]
                    if data['model'] in outer.reject_jpeg and head[:2] == b'\xff\xd8':
                        return self.reply(400, {'error': 'Failed to load image or audio file'})
                    if head:
                        outer.formats.append('png' if head == b'\x89PNG' else 'jpeg' if head[:2] == b'\xff\xd8' else 'anders')
                    outer.chats.append(data)
                    schema = data['format']
                    if outer.picker:
                        content = outer.picker(data)
                    elif 'antwort' in schema['properties']:
                        content = {'antwort': 'Bratpfanne Aluguss'}
                    else:
                        content = {'answer': schema['properties']['answer']['enum'][0]}
                    return self.reply(200, {'message': {'role': 'assistant', 'content': json.dumps(content)}, 'total_duration': 2 * 10**9,
                                            'load_duration': 0, 'prompt_eval_count': 900, 'eval_count': 6})
                self.reply(404, {'error': 'nicht gefunden'})

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Verbindung(unittest.TestCase):
    def setUp(self):
        self.fake = FakeOllama(models=['qwen3.5:27b'], no_think=['mistral-small3.2:24b'])

    def tearDown(self):
        self.fake.close()

    def test_normalize(self):
        self.assertEqual(rig.normalize('192.168.178.50'), 'http://192.168.178.50:11434')
        self.assertEqual(rig.normalize('http://rig:8080/'), 'http://rig:8080')

    def test_discover_finds_ollama_in_own_network_except_jetson_and_self(self):
        port = int(self.fake.url.rsplit(':', 1)[1])
        nets = [('127.0.0.2', ipaddress.ip_network('127.0.0.0/30'))]
        found = rig.discover(networks=nets, port=port)
        self.assertEqual(found, [(self.fake.url, '0.13.0')])
        self.assertEqual(rig.discover(exclude=('127.0.0.1',), networks=nets, port=port), [])

    def test_find_rig_prefers_af_rig(self):
        url, version, found = rig.find_rig({'AF_RIG': self.fake.url})
        self.assertEqual((url, version), (self.fake.url, '0.13.0'))
        self.assertEqual(rig.find_rig({'AF_RIG': 'http://127.0.0.1:1'})[0], None)

    def test_chat_retries_without_think_for_models_without_thinking(self):
        reply = rig.chat(self.fake.url, 'mistral-small3.2:24b', 's', 'u', b'\xff\xd8', {'type': 'object', 'properties': {'answer': {'enum': ['A']}}}, 8, 30)
        self.assertEqual(json.loads(reply['message']['content']), {'answer': 'A'})
        self.assertNotIn('think', self.fake.chats[-1])

    def test_pull_retries_after_damaged_download(self):
        fake = FakeOllama()
        try:
            fake.digest_fail['qwen3-vl:32b-instruct'] = 2
            said = []
            rig.pull(fake.url, 'qwen3-vl:32b-instruct', said.append, pause=0)
            self.assertEqual(fake.pulls.count('qwen3-vl:32b-instruct'), 3)
            self.assertIn('Prüfsumme falsch', said[0])
            fake.digest_fail['x:1'] = 9
            with self.assertRaisesRegex(rig.PullError, 'Prüfsumme falsch'):
                rig.pull(fake.url, 'x:1', said.append, attempts=2, pause=0)
        finally:
            fake.close()

    def test_pull_streams_progress_and_reports_unknown_model(self):
        said = []
        rig.pull(self.fake.url, 'gemma4:31b', said.append)
        self.assertIn('gemma4:31b', rig.tags(self.fake.url))
        self.assertRaises(rig.PullError, rig.pull, self.fake.url, 'gibtsnicht:1b', said.append)

    def test_upper_bound(self):
        self.assertAlmostEqual(rig.upper_bound(0, 300), 1 - .05 ** (1 / 300), places=4)
        self.assertLess(rig.upper_bound(1, 500), .01)
        self.assertEqual(rig.upper_bound(0, 0), 1.0)


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class Messung(unittest.TestCase):
    def setUp(self):
        import hashlib
        from test_bildpruefung import flyer
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        pdf = self.state / 'x.pdf'
        flyer(pdf)
        sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
        target = self.state / 'archiv' / '2026-KW49' / 'TEST' / (sha[:16] + '.pdf')
        target.parent.mkdir(parents=True)
        pdf.rename(target)
        self.pages = [{'referenz': None, 'haendler': 'TEST', 'seite': 1, 'sha256': sha}]
        self.fake = FakeOllama(models=['qwen3.5:27b'])
        self.env = {'AF_RIG': self.fake.url, 'AF_RIG_MODELLE': 'qwen3.5:27b,gemma4:31b,gibtsnicht:1b'}

    def tearDown(self):
        self.fake.close()
        self.tmp.cleanup()

    def run_main(self):
        orig = rig.plan
        rig.plan = lambda state, f, pages=None, say=print: orig(state, f, pages=self.pages, say=say)
        try:
            return rig.main(self.state, lambda: fitz, env=self.env)
        finally:
            rig.plan = orig

    def test_whole_measurement_resumes_without_asking_twice(self):
        self.assertTrue(self.run_main())
        job = json.loads((self.state / 'rig' / 'plan.json').read_text())
        questions = sum(len(t['fragen']) for t in job['tasks'])
        self.assertEqual(len(self.fake.chats), 2 * questions)  # zwei ladbare Modelle
        self.assertEqual(self.fake.pulls, ['gemma4:31b', 'gibtsnicht:1b'])
        arts = {q['art'] for t in job['tasks'] for q in t['fragen']}
        self.assertEqual(arts, {'preis', 'name', 'lesen'})
        self.assertTrue(all(c['options']['num_ctx'] == 4096 and len(c['messages'][1]['images']) == 1 for c in self.fake.chats))
        states = json.loads((self.state / 'rig' / 'modelle.json').read_text())
        self.assertEqual(states['qwen3.5:27b']['zustand'], 'fertig')
        self.assertEqual(states['qwen3.5:27b']['im_grafikspeicher'], 1.0)
        self.assertEqual(states['gibtsnicht:1b']['zustand'], 'nicht_geladen')
        report = json.loads((self.state / 'rig' / 'auswertung.json').read_text())
        self.assertEqual(set(report['modelle']), {'qwen3.5:27b', 'gemma4:31b'})
        self.assertIn('qwen3.5:27b + gemma4:31b', report['paare'])
        self.assertIn('Regel p1+p2+n1', (self.state / 'rig' / 'auswertung.txt').read_text())
        status = json.loads((self.state / 'rig' / 'status.json').read_text())
        self.assertEqual(status['zustand'], 'fertig')
        # Neustart: Plan und Antworten bleiben, keine Frage wird erneut gestellt
        before = len(self.fake.chats)
        self.assertTrue(self.run_main())
        self.assertEqual(len(self.fake.chats), before)

    def test_interrupted_answers_file_resumes_where_it_stopped(self):
        job = rig.plan(self.state, fitz, pages=self.pages, say=lambda t: None)
        info = rig.measure_model(self.state, self.fake.url, 'qwen3.5:27b', job, lambda t: None)
        self.assertEqual(info['zustand'], 'fertig')
        path = rig._answers_path(self.state / 'rig', 'qwen3.5:27b')
        lines = path.read_text().splitlines()
        path.write_text('\n'.join(lines[:2]) + '\n{"key": "abgebro')  # Stromausfall mitten in der Zeile
        states = json.loads((self.state / 'rig' / 'modelle.json').read_text())
        states['qwen3.5:27b']['zustand'] = 'laeuft'
        (self.state / 'rig' / 'modelle.json').write_text(json.dumps(states))
        before = len(self.fake.chats)
        rig.measure_model(self.state, self.fake.url, 'qwen3.5:27b', job, lambda t: None)
        self.assertEqual(len(self.fake.chats) - before, len(lines) - 2)

    def test_new_reference_page_shifts_task_numbers_but_answers_stay_with_their_image(self):
        # 20.12.: 145 statt 144 Referenzseiten im Archiv; die Antworten landeten bei fremden Aufgaben
        import hashlib
        job_a = rig.plan(self.state, fitz, pages=self.pages, say=lambda t: None)
        rig.measure_model(self.state, self.fake.url, 'qwen3.5:27b', job_a, lambda t: None)
        asked = len(self.fake.chats)
        doc = fitz.open()
        page = doc.new_page(width=600, height=800)
        for x, y, text, size in [(30, 300, 'Grillzange', 10), (30, 312, 'Edelstahl, 40 cm', 8), (200, 300, 'Grillrost', 10),
                                 (200, 312, 'verchromt, 60 cm', 8), (120, 380, '7.99', 30), (290, 380, '12.99', 30)]:
            page.insert_text((x, y), text, fontsize=size, fontname='hebo' if size == 10 else 'helv')
        neu = self.state / 'neu.pdf'
        doc.save(neu)
        sha = hashlib.sha256(neu.read_bytes()).hexdigest()
        target = self.state / 'archiv' / '2026-KW51' / 'NEU' / (sha[:16] + '.pdf')
        target.parent.mkdir(parents=True)
        neu.rename(target)
        job_b = rig.plan(self.state, fitz, pages=[{'referenz': None, 'haendler': 'NEU', 'seite': 1, 'sha256': sha}] + self.pages,
                         say=lambda t: None)
        new_tasks = len(job_b['tasks']) - len(job_a['tasks'])
        self.assertGreater(new_tasks, 0)
        old_sha = {(t['id'], q['id']): q['sha256'] for t in job_a['tasks'] for q in t['fragen']}
        mapped = rig.plan_answers(rig.rig_dir(self.state), 'qwen3.5:27b', job_b)
        self.assertEqual(len(mapped), sum(len(t['fragen']) for t in job_a['tasks']))
        for t in job_b['tasks']:
            for q in t['fragen']:
                a = mapped.get((t['id'], q['id']))
                if a:
                    self.assertEqual(old_sha[(a['aufgabe'], a['frage'])], q['sha256'])   # dasselbe Bild, dieselbe Frage
        self.assertTrue(any(a['aufgabe'] != tid for (tid, _), a in mapped.items()))       # Nummern haben sich verschoben
        # Messung mit dem neuen Plan fragt nur die neue Seite
        info = rig.measure_model(self.state, self.fake.url, 'qwen3.5:27b', job_b, lambda t: None)
        self.assertEqual(len(self.fake.chats) - asked, sum(len(t['fragen']) for t in job_b['tasks'][:new_tasks]))
        self.assertEqual(info['antworten'], sum(len(t['fragen']) for t in job_b['tasks']))
        # Auswertung: jede offene Zeile hat ihre eigenen Antworten
        report = rig.evaluate(self.state)
        self.assertEqual(report['modelle']['qwen3.5:27b']['offene_zeilen_fertig'], report['offen'])

    def test_unconfirmed_listing_names_model_and_rejecting_question(self):
        # 0.9.27: rig/nicht_bestaetigt.txt – je richtiger, nicht bestätigter Zeile: welches Sonntagsmodell welche Frage ablehnt
        from unittest.mock import patch
        job = rig.plan(self.state, fitz, pages=self.pages, say=lambda t: None)
        F = rig._fragen()
        lookup = {(q['sha256'], F.question(q)): (t['id'], q) for t in job['tasks'] for q in t['fragen']}
        index = job['index']
        opened = [t for t in job['tasks'] if index[t['id']]['status'] != 'bestaetigt']
        options = lambda t, qid: next(q for q in t['fragen'] if q['id'] == qid)['optionen']  # noqa: E731
        p_bad = next(t['id'] for t in opened if len(options(t, 'p1')) > 1)
        n_bad = next(t['id'] for t in opened if t['id'] != p_bad and len(options(t, 'n1')) > 1)
        wrong = {'gemma4:31b': (p_bad, 'p1'), 'qwen3.5:27b': (n_bad, 'n1')}   # jedes Modell bestätigt eine der zwei Zeilen

        def ask(url, model, system, user, image, fmt, num_predict, timeout, say, **kw):
            tid, q = lookup[(rig._sha(image), user)]
            if q['art'] == 'lesen':
                content = {'antwort': index[tid]['kandidaten'][index[tid]['eigener_kandidat']]}
            elif (tid, q['id']) == wrong[model]:
                content = {'answer': next(o['key'] for o in q['optionen'] if o['key'] != q['erwartet'])}
            elif model == 'qwen3.5:27b' and (tid, q['id']) == (p_bad, 'n1'):
                content = {'answer': 'X'}                                   # „keiner passt“ lehnt sonntags nicht ab
            else:
                content = {'answer': q['erwartet']}
            return {'message': {'content': json.dumps(content)}, 'total_duration': 1, 'load_duration': 0}
        offers = {(None, 'TEST', 1): [{'name': i['artikel'], 'preis': i['preis_cent']} for i in index.values()]}  # alle richtig
        with patch.object(rig, 'ask', ask), patch.object(rig, 'residency', lambda url, model: (1.0, 10**9)), \
                patch.object(rig, 'ensure_model', lambda state, url, model, say: {'digest': 'sha256:' + 'cd' * 32}), \
                patch.object(rig, '_reference_offers', lambda idx: offers):
            for model in ('gemma4:31b', 'qwen3.5:27b'):
                self.assertEqual(rig.measure_model(self.state, 'http://rig', model, job, lambda t: None)['zustand'], 'fertig')
            report = rig.evaluate(self.state)
        summary = report['nicht_bestaetigt']
        self.assertEqual(set(summary['modelle']), {'qwen3.5:27b', 'gemma4:31b'})
        self.assertEqual(set(summary['nicht_bestaetigt']), {p_bad, n_bad})
        self.assertEqual(summary['abgelehnt_von'], {'nur gemma4:31b': 1, 'nur qwen3.5:27b': 1})
        self.assertEqual(summary['fragen'], {'p1': {'zeilen': 1, 'qwen3.5:27b': 0, 'gemma4:31b': 1},
                                             'n1': {'zeilen': 1, 'qwen3.5:27b': 1, 'gemma4:31b': 0}})
        self.assertEqual((summary['falsch'], summary['falsch_bestaetigt']), (0, 0))
        text = (self.state / 'rig' / 'nicht_bestaetigt.txt').read_text()
        self.assertIn('Abgelehnt von: nur gemma4:31b 1 · nur qwen3.5:27b 1', text)
        block = text.split(f'\n{p_bad} · ', 1)[1].split('\n\n', 1)[0]
        q = next(q for q in next(t for t in job['tasks'] if t['id'] == p_bad)['fragen'] if q['id'] == 'p1')
        chosen = next(o for o in q['optionen'] if o['key'] != q['erwartet'])
        self.assertIn(f"p1 ✗ {chosen['key']} „{rig._short(chosen['text'], 45)}“ statt {q['erwartet']}", block)
        self.assertRegex(block, r'qwen3\.5:27b +p1 ✓.* · n1 ✓ \(X\)')
        n = next(q for q in next(t for t in job['tasks'] if t['id'] == n_bad)['fragen'] if q['id'] == 'n1')
        other = next(o for o in n['optionen'] if o['key'] != n['erwartet'])
        self.assertIn(f"n1 ✗ {other['key']} {other['text']} statt {n['erwartet']}", text)
        self.assertIn('rig/nicht_bestaetigt.txt', (self.state / 'rig' / 'auswertung.txt').read_text())

    def test_counter_cases_and_sunday_rules(self):
        # 0.9.30: Gegenproben aus vorhandenen Antworten und jede Sonntagsregel mit jedem Paar / jeder Dreiergruppe
        job = rig.plan(self.state, fitz, pages=self.pages, say=lambda t: None)
        F = rig._fragen()
        lookup = {(q['sha256'], F.question(q)): (t['id'], q) for t in job['tasks'] for q in t['fragen']}
        index = job['index']
        pan, pot = sorted((t for t in index if index[t]['status'] != 'bestaetigt'), key=lambda t: index[t]['preis_cent'])
        own = lambda tid: index[tid]['kandidaten'][index[tid]['eigener_kandidat']]  # noqa: E731

        def ask(url, model, system, user, image, fmt, num_predict, timeout, say, **kw):
            tid, q = lookup[(rig._sha(image), user)]
            answer = q['erwartet']
            if q['art'] == 'lesen':
                return {'message': {'content': json.dumps({'antwort': own(tid)})}, 'total_duration': 1, 'load_duration': 0}
            if model == 'qwen3.5:27b' and (tid, q['id']) == (pan, 'n1'):   # nennt zur Pfanne den Preis des Topfs
                answer = next(k for k, c in q['preis'].items() if c == index[pot]['preis_cent'])
            if model == 'mistral-small3.2:24b':                               # sieht überall die Pfanne, Gegenfrage „keiner“
                answer = 'X' if q['art'] == 'name' else next(o['key'] for o in q['optionen'] if o['text'] == own(pan))
            return {'message': {'content': json.dumps({'answer': answer})}, 'total_duration': 1, 'load_duration': 0}
        offers = {(None, 'TEST', 1): [{'name': i['artikel'], 'preis': i['preis_cent']} for i in index.values()]}  # alle richtig
        models = ('gemma4:31b', 'qwen3.5:27b', 'mistral-small3.2:24b')
        with patch.object(rig, 'ask', ask), patch.object(rig, 'residency', lambda url, model: (1.0, 10**9)), \
                patch.object(rig, 'ensure_model', lambda state, url, model, say: {'digest': 'sha256:' + 'cd' * 32}), \
                patch.object(rig, '_reference_offers', lambda idx: offers), patch.object(rig, 'MIN_COUNTER', 1), \
                patch.object(rig, 'MAX_COUNTER', 1.0):
            for model in models:
                self.assertEqual(rig.measure_model(self.state, 'http://rig', model, job, lambda t: None)['zustand'], 'fertig')
            report = rig.evaluate(self.state)
        self.assertEqual(report['gegenproben'], 2)                            # Pfanne zum Topfpreis, Topf zum Pfannenpreis
        got = {(tuple(x['modelle']), x['regel']): (x['bestaetigt_richtig'], x['gegenproben_bestaetigt']) for x in report['sonntagsregeln']}
        g, q, m = models
        self.assertEqual(got[((g,), 'einzeln')], (2, 0))
        self.assertEqual(got[((m,), 'einzeln')], (1, 1))                      # mistral bestätigt „Pfanne zum Topfpreis“
        self.assertEqual(got[((g, q), 'streng')], (1, 0))
        self.assertEqual(got[((g, q), 'gegenfrage_einer')], (2, 0))
        self.assertEqual(got[((g, m), 'streng')], (1, 0))
        self.assertEqual(got[((g, q, m), 'zwei_von_drei')], (2, 0))
        self.assertEqual(len(got), 3 + 3 * 2 + 1)
        # Gleichstand bei 2 Bestätigungen: die einfachere Regel (gegenfrage_einer vor zwei_von_drei)
        self.assertEqual((report['sonntag']['modelle'], report['sonntag']['regel']), ([g, q], 'gegenfrage_einer'))
        self.assertEqual(report['nicht_bestaetigt']['nicht_bestaetigt_anzahl'], 0)
        # 0.9.33: Urteil je offene Zeile für die Seitenblick-Regel [bestätigt, alle sehen dieselbe andere Beschreibung]
        self.assertEqual(report['sonntag']['zeilen'], {pan: [True, False], pot: [True, False]})
        text = (self.state / 'rig' / 'auswertung.txt').read_text()
        self.assertIn('Gegenproben: 2 künstlich falsche Zeilen', text)
        self.assertIn(f'→ {g} + {q} · jedes Modell beide Preisfragen, Gegenfrage bei einem: 2 von 2 richtigen bestätigt', text)
        self.assertIn(f'{m} · ein Modell alle Fragen: 1 von 2 richtigen bestätigt · falsch bestätigt: 0 von 0 echten, 1 von 2 Gegenproben', text)
        self.assertNotIn('Paar ', text)                                       # fertige Paare nur noch bei den Sonntagsregeln
        self.assertIn('Regel: jedes Modell beide Preisfragen, Gegenfrage bei einem', (self.state / 'rig' / 'nicht_bestaetigt.txt').read_text())

    def test_reference_crops_keep_every_answer_option(self):
        # 0.9.28: bei 19 der 54 nicht bestätigten Zeilen fehlte die richtige Beschreibung im Bild
        from unittest.mock import patch
        calls, orig = [], B.region

        def spy(mark, others, pw, ph, keep=()):
            calls.append((list(others), list(keep)))
            return orig(mark, others, pw, ph, keep=keep)
        with patch.object(B, 'region', spy):
            rig.plan(self.state, fitz, pages=self.pages, say=lambda t: None)
        self.assertTrue(calls)
        self.assertTrue(all(others == keep for others, keep in calls))

    def test_full_disk_removes_only_measured_models_this_tool_pulled(self):
        d = rig.rig_dir(self.state)
        job = rig.plan(self.state, fitz, pages=self.pages, say=lambda t: None)
        rig.measure_model(self.state, self.fake.url, 'gemma4:31b', job, lambda t: None)   # selbst geladen und fertig
        self.fake.full_disk.add('qwen2.5vl:72b')
        rig.ensure_model(self.state, self.fake.url, 'qwen2.5vl:72b', lambda t: None)
        self.assertEqual(self.fake.deleted, ['gemma4:31b'])                               # nie das vom Benutzer geladene qwen3.5
        self.assertIn('qwen2.5vl:72b', json.loads((d / 'gezogen.json').read_text()))


class Suche(unittest.TestCase):
    def test_keeps_searching_until_rig_is_up_and_gives_up_after_deadline(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            calls = []

            def find(env):
                calls.append(1)
                return (None, None, []) if len(calls) < 3 else ('http://rig:11434', '0.13.0', [])
            with patch.object(rig, 'find_rig', find), patch.object(rig, 'plan', lambda *a, **k: {'tasks': [], 'fehlende_seiten': []}):
                self.assertFalse(rig.main(Path(tmp), lambda: None, env={'AF_RIG_SUCHPAUSE': '0'}))
            self.assertEqual(len(calls), 3)
            self.assertIn('Referenzseiten', json.loads((Path(tmp) / 'rig' / 'status.json').read_text())['text'])
            with patch.object(rig, 'find_rig', lambda env: (None, None, [])):
                self.assertFalse(rig.main(Path(tmp), lambda: None, env={'AF_RIG_WARTEN_STUNDEN': '0'}))
            self.assertIn('Kein Rig gefunden', json.loads((Path(tmp) / 'rig' / 'status.json').read_text())['text'])


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class Wochenpruefung(unittest.TestCase):
    """Die Wochentabelle wird auf dem Rig geprüft: Rig-Regel hochstufen, Widerspruch ausblenden."""

    def setUp(self):
        from test_bildpruefung import flyer
        from angebote.wochentabelle import build
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        pdf = self.state / 'test.pdf'
        flyer(pdf)
        (self.state / 'selected-sources-plan.json').write_text(json.dumps({'plan_id': 't', 'pages': [
            {'retailer': 'TEST', 'pdf_path': str(pdf), 'pdf_page_1based': 1, 'valid_from': '2026-11-30', 'valid_to': '2026-12-05'}]}))
        build(self.state, fitz)
        self.fake = FakeOllama(models=['qwen3.5:27b'])

    def tearDown(self):
        self.fake.close()
        self.tmp.cleanup()

    def rows(self):
        return {r['preis_cent']: r for r in json.loads((self.state / 'angebotstabelle.json').read_text())['angebote']}

    def test_rig_promotes_own_answers_and_hides_contradicted_rows(self):
        def picker(data):
            text = data['messages'][1]['content']
            keys = data['format']['properties']['answer']['enum']
            if 'Which price' in text:
                return {'answer': 'X'}  # Gegenfrage: "nicht erkennbar" ist erlaubt
            pan = next((line[0] for line in text.splitlines() if line[:2] in ('A:', 'B:', 'C:') and 'Bratpfanne' in line), keys[0])
            return {'answer': pan}   # Preisfrage: immer die Bratpfanne
        self.fake.picker = picker
        self.fake.reject_jpeg = {'qwen3.5:27b'}   # 0.9.26: Ollama 0.40 liest für dieses Modell kein JPEG – PNG geht
        self.addCleanup(rig._png_models.clear)
        self.addCleanup(rig.use_png, None)
        before = self.rows()
        self.assertNotEqual(before[1999]['status'], 'bestaetigt')
        calls, orig = [], B.region

        def spy(mark, others, pw, ph, keep=()):
            calls.append(list(others) == list(keep))
            return orig(mark, others, pw, ph, keep=keep)
        with patch.object(B, 'region', spy):
            summary = rig.weekly_check(self.state, fitz, env={'AF_RIG': self.fake.url}, say=lambda t: None)
        self.assertTrue(calls and all(calls))                         # 0.9.28: jede Antwortmöglichkeit im Bild
        self.assertEqual(set(self.fake.formats), {'png'})
        after = self.rows()
        self.assertEqual(after[1999]['status'], 'bestaetigt')          # Pfanne: beide Reihenfolgen eigene Beschreibung
        self.assertIn('bildpruefung', after[1999]['pruefungen'])
        self.assertNotEqual(after[2499]['status'], 'bestaetigt')       # Topf: Modell wählt die Pfanne -> nicht bestätigt
        self.assertIn('bildpruefung_anderer_artikel', after[2499]['gruende'])  # in beiden Reihenfolgen -> vermutlich falsch
        from angebote.wochentabelle import tier
        self.assertEqual(tier(after[2499]), 'nein')
        self.assertEqual(summary['bildpruefung']['regel'], 'rig')
        self.assertEqual(summary['bildpruefung']['modelle'], ['qwen3.5:27b'])
        self.assertFalse(rig.priority_active(self.state))             # Vorrang wieder freigegeben
        # Neustart: alle Antworten aus dem Speicher, keine neue Anfrage
        asked = len(self.fake.chats)
        build_again = __import__('angebote.wochentabelle', fromlist=['build']).build
        build_again(self.state, fitz)
        rig.weekly_check(self.state, fitz, env={'AF_RIG': self.fake.url}, say=lambda t: None)
        self.assertEqual(len(self.fake.chats), asked)

    def test_second_model_checks_every_row_the_first_confirmed(self):
        # 0.9.7: das zweite Modell bekam nur einen zufälligen Teil der Zeilen, die das erste bestätigt hatte
        self.fake.models['gemma4:31b'] = {'name': 'gemma4:31b', 'digest': 'sha256:' + 'cd' * 32, 'size': 1, 'details': {}}

        def own(data):
            text = data['messages'][1]['content']
            if 'Which price' in text:
                return {'answer': 'X'}
            # immer die eigene Beschreibung: die Option, deren Text in der Tabelle zur markierten Zeile gehört, ist
            # hier nicht bekannt – deshalb antwortet der Test mit der erwarteten Option aus dem Prüfplan
            return {'answer': self.expected.pop(0)}
        plan = __import__('angebote.bildpruefung', fromlist=['plan'])
        job, _ = plan.plan(self.state, fitz, edge=896, frame=6)
        rows = len(job['tasks'])
        self.expected = [q['erwartet'] for t in job['tasks'] for q in t['fragen'] if q['art'] == 'preis'] * 2
        self.fake.picker = own
        rig.weekly_check(self.state, fitz, env={'AF_RIG': self.fake.url, 'AF_RIG_PRUEFMODELLE': 'gemma4:31b,qwen3.5:27b'}, say=lambda t: None)
        asked = {m: len({c['messages'][1]['content'] for c in self.fake.chats if c['model'] == m}) for m in ('gemma4:31b', 'qwen3.5:27b')}
        per_row = sum(len(t['fragen']) for t in job['tasks']) // rows
        self.assertEqual(sum(1 for c in self.fake.chats if c['model'] == 'qwen3.5:27b'), sum(1 for c in self.fake.chats if c['model'] == 'gemma4:31b'))
        self.assertGreaterEqual(asked['qwen3.5:27b'], 1)
        self.assertEqual(sum(r['status'] == 'bestaetigt' and 'bildpruefung' in r['pruefungen'] for r in self.rows().values()), rows)
        self.assertGreater(per_row, 0)

    def test_unreachable_rig_raises(self):
        self.assertRaises(rig.RigGone, rig.weekly_check, self.state, fitz, env={'AF_RIG': 'http://127.0.0.1:1'}, say=lambda t: None)

    def run_rule(self, env, wrong):
        """Wochenprüfung mit Modellen, die alles richtig beantworten außer wrong[modell] = (Preis der Zeile, Frage).
        Liefert {Modell: {Preis der Zeile, zu der es gefragt wurde}}."""
        asked = {}

        def ask(url, model, system, user, image, fmt, num_predict, timeout, say, **kw):
            saved = json.loads((self.state / 'bildpruefung-plan.json').read_text())
            tid, q = next((t['id'], q) for t in saved['plan']['tasks'] for q in t['fragen']
                          if q['sha256'] == rig._sha(image) and rig._fragen().question(q) == user)
            cents = saved['index'][tid]['preis_cent']
            asked.setdefault(model, set()).add(cents)
            answer = q['erwartet']
            if wrong.get(model) == (cents, q['id']):
                answer = next(o['key'] for o in q['optionen'] if o['key'] not in (q['erwartet'], *(q.get('auch') or ())))
            return {'message': {'content': json.dumps({'answer': answer})}}
        with patch.object(rig, 'ask', ask), \
                patch.object(rig, 'ensure_model', lambda state, url, model, say: {'digest': 'sha256:' + 'cd' * 32}):
            summary = rig.weekly_check(self.state, fitz, env=dict(env, AF_RIG=self.fake.url), say=lambda t: None)
        return asked, summary

    def test_two_of_three_asks_third_model_only_where_the_first_two_disagree(self):
        asked, summary = self.run_rule({'AF_RIG_PRUEFMODELLE': 'gemma4:31b,qwen3.5:27b,mistral-small3.2:24b'},
                                       {'qwen3.5:27b': (1999, 'p2')})
        self.assertEqual(asked, {'gemma4:31b': {1999, 2499}, 'qwen3.5:27b': {1999, 2499}, 'mistral-small3.2:24b': {1999}})
        self.assertEqual(summary['bildpruefung']['pruefregel'], 'zwei_von_drei')
        rows = self.rows()
        self.assertEqual((rows[1999]['status'], rows[2499]['status']), ('bestaetigt', 'bestaetigt'))

    def test_answer_by_one_model_asks_second_model_where_first_passed_both_price_questions(self):
        env = {'AF_RIG_PRUEFMODELLE': 'gemma4:31b,qwen3.5:27b', 'AF_RIG_PRUEFREGEL': 'gegenfrage_einer'}
        asked, summary = self.run_rule(env, {'gemma4:31b': (1999, 'n1')})
        self.assertEqual(asked, {'gemma4:31b': {1999, 2499}, 'qwen3.5:27b': {1999, 2499}})   # streng: qwen nur 2499
        self.assertEqual(summary['bildpruefung']['pruefregel'], 'gegenfrage_einer')
        self.assertEqual(self.rows()[1999]['status'], 'bestaetigt')

    def stored(self):
        path = rig.rig_dir(self.state) / 'woche' / 'qwen3.5_27b.jsonl'
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.is_file() else []

    def test_single_crash_is_retried_and_not_stored(self):
        # 0.9.29: llama-server stürzt einmal ab (21.12.: vk::Queue) -> Modell entladen, Pause, dieselbe Frage noch einmal
        self.fake.crash = 1
        said = []
        with patch.object(rig, 'WEEK_RETRY_PAUSE', 0):
            summary = rig.weekly_check(self.state, fitz, env={'AF_RIG': self.fake.url}, say=said.append)
        self.assertIsNotNone(summary)
        self.assertEqual(self.fake.unloads, ['qwen3.5:27b'])
        self.assertTrue(any('Ausfall auf dem Rig' in t for t in said))
        records = self.stored()
        self.assertTrue(records)
        self.assertTrue(all(r['status'] == 'observed' for r in records))
        self.assertFalse(any('HTTP 500' in str(r.get('fehler')) for r in records))

    def test_lasting_crash_stops_check_and_next_run_asks_the_rest(self):
        # 0.9.29: bis 0.9.28 wurde jeder Ausfall als ungültige Antwort gespeichert – nach einem Absturz am Sonntag blieben
        # alle übrigen Fragen der Woche ungefragt. Jetzt: anhalten, nichts davon speichern, der nächste Lauf fragt weiter.
        plan = __import__('angebote.bildpruefung', fromlist=['plan'])
        job, _ = plan.plan(self.state, fitz, edge=896, frame=6)
        total = sum(len(t['fragen']) for t in job['tasks'])
        self.assertGreater(total, 3)

        calls = {'n': 0}
        orig = rig.ask

        def crash_after_two(*a, **k):
            calls['n'] += 1
            if calls['n'] > 2:
                raise rig.ModelFailure('HTTP 500: {"error":"timed out waiting for llama-server to start - "}')
            return orig(*a, **k)
        with patch.object(rig, 'WEEK_RETRY_PAUSE', 0), patch.object(rig, 'ask', crash_after_two):
            with self.assertRaises(rig.RigCrash) as caught:
                rig.weekly_check(self.state, fitz, env={'AF_RIG': self.fake.url}, say=lambda t: None)
        self.assertIn('nächste Wochenlauf', str(caught.exception))
        self.assertIsInstance(caught.exception, rig.ModelFailure)
        self.assertFalse(rig.priority_active(self.state))             # Vorrang auch nach dem Abbruch frei
        self.assertEqual(calls['n'], 4)                               # zwei Antworten, dann Ausfall + ein neuer Versuch
        self.assertEqual([r['status'] for r in self.stored()], ['observed', 'observed'])
        asked = len(self.fake.chats)
        summary = rig.weekly_check(self.state, fitz, env={'AF_RIG': self.fake.url}, say=lambda t: None)
        self.assertIsNotNone(summary)
        self.assertEqual(len(self.fake.chats) - asked, total - 2)     # nur die übrigen Fragen
        self.assertEqual(len(self.stored()), total)

    def test_image_rejection_is_stored_and_old_crash_records_are_asked_again(self):
        # HTTP 400 hängt am Bild und bleibt gespeichert; ein bis 0.9.28 gespeicherter Ausfall wird neu gefragt
        rig.weekly_check(self.state, fitz, env={'AF_RIG': self.fake.url}, say=lambda t: None)
        records = self.stored()
        records[0].update(status='invalid_reply', antwort=None, fehler='HTTP 500: {"error":"llama-server process has terminated"}')
        records[1].update(status='invalid_reply', antwort=None, fehler='HTTP 400: {"error":"Failed to load image or audio file"}')
        path = rig.rig_dir(self.state) / 'woche' / 'qwen3.5_27b.jsonl'
        path.write_text(''.join(json.dumps(r) + '\n' for r in records), encoding='utf-8')
        asked = len(self.fake.chats)
        rig.weekly_check(self.state, fitz, env={'AF_RIG': self.fake.url}, say=lambda t: None)
        self.assertEqual(len(self.fake.chats) - asked, 1)
        latest = {r['key']: r for r in self.stored()}
        self.assertEqual(latest[records[0]['key']]['status'], 'observed')
        self.assertEqual(latest[records[1]['key']]['status'], 'invalid_reply')

    def test_transient_errors(self):
        for text in ('HTTP 500: {"error":"llama-server process has terminated: error loading model: vk::Queue::s"}',
                     'HTTP 500: {"error":"timed out waiting for llama-server to start - "}', 'HTTP 502: Bad Gateway',
                     'Dreimal keine Antwort innerhalb der Zeitgrenze'):
            self.assertTrue(rig.transient(text), text)
        for text in ('HTTP 400: {"error":"Failed to load image or audio file"}', 'Expecting value: line 1 column 1 (char 0)',
                     'Anfrage abgelehnt', '', None):
            self.assertFalse(rig.transient(text), text)


class Suchbegriffe(unittest.TestCase):
    """0.9.13: einmal je Woche vergibt das Rig Einkaufsbegriffe je Artikel (Kerrygold Original -> Butter)."""

    def setUp(self):
        from test_bildpruefung import flyer
        from angebote.wochentabelle import build
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        pdf = self.state / 'test.pdf'
        flyer(pdf)
        (self.state / 'selected-sources-plan.json').write_text(json.dumps({'plan_id': 't', 'pages': [
            {'retailer': 'TEST', 'pdf_path': str(pdf), 'pdf_page_1based': 1, 'valid_from': '2026-11-30', 'valid_to': '2026-12-05'}]}))
        build(self.state, fitz)
        self.fake = FakeOllama(models=['qwen3.5:27b'])

        def tags(data):
            self.assertIn('Einkaufszettel', data['messages'][0]['content'])
            self.assertNotIn('images', data['messages'][1])
            out = {}
            for line in data['messages'][1]['content'].splitlines():
                n, text = line.split(': ', 1)
                out[n] = (['Pfanne', 'Bratpfanne', ' Pfanne '] if 'pfanne' in text.lower() else
                          ['Kochtopf', 'Topf'] if 'topf' in text.lower() else [])
            return out
        self.fake.picker = tags

    def tearDown(self):
        self.fake.close()
        self.tmp.cleanup()

    def table(self):
        return json.loads((self.state / 'angebotstabelle.json').read_text())

    def test_tags_go_into_table_and_csv_and_are_cached_across_weeks(self):
        from angebote.wochentabelle import build, visible
        neu = rig.suchbegriffe_ergaenzen(self.state, env={'AF_RIG': self.fake.url}, say=lambda t: None)
        rows = [r for r in self.table()['angebote'] if visible(r)]
        self.assertEqual(neu, len({(r['artikel'], r['beschreibung'][:80]) for r in rows}))
        pan = next(r for r in rows if 'pfanne' in r['artikel'].lower())
        self.assertEqual(pan['suchbegriffe'], ['Pfanne', 'Bratpfanne'])           # bereinigt, ohne Doppelte
        csv_text = (self.state / 'angebotstabelle.csv').read_text(encoding='utf-8-sig')
        self.assertIn('Suchbegriffe', csv_text.splitlines()[0])
        self.assertIn('Pfanne|Bratpfanne', csv_text)
        self.assertEqual(self.table()['zusammenfassung']['suchbegriffe']['modell'], 'qwen3.5:27b')
        self.assertFalse(rig.priority_active(self.state))
        # Nächste Woche, Rig aus: dieselben Artikel behalten ihre Begriffe aus dem Speicher
        asked = len(self.fake.chats)
        build(self.state, fitz)
        self.assertIn('Pfanne|Bratpfanne', (self.state / 'angebotstabelle.csv').read_text(encoding='utf-8-sig'))
        self.assertEqual(rig.suchbegriffe_ergaenzen(self.state, env={'AF_RIG': self.fake.url}, say=lambda t: None), 0)
        self.assertEqual(len(self.fake.chats), asked)                              # nichts doppelt gefragt

    def test_dead_model_is_retried_then_replaced(self):
        """0.9.37 (28.12.): „timed out waiting for llama-server to start“ – nicht jede Anfrage einzeln ins Leere laufen lassen."""
        env = {'AF_RIG': self.fake.url, 'AF_RIG_PRUEFMODELLE': 'qwen3-vl:32b-instruct,gemma4:31b'}
        for name in ('qwen3-vl:32b-instruct', 'gemma4:31b'):
            self.fake.models[name] = dict(self.fake.models['qwen3.5:27b'], name=name)
        real, asked, dead = rig.text_chat, [], {'qwen3-vl:32b-instruct', 'gemma4:31b', 'qwen3.5:27b'}

        def chat(url, model, *a, **k):
            asked.append(model)
            if model in dead:
                raise rig.ModelFailure('HTTP 500: {"error":"timed out waiting for llama-server to start - "}')
            return real(url, model, *a, **k)
        with patch.object(rig, 'WEEK_RETRY_PAUSE', 0), patch.object(rig, 'text_chat', chat):
            self.assertRaises(rig.RigCrash, rig.suchbegriffe_ergaenzen, self.state, env=env, say=lambda t: None)
            self.assertEqual(asked, ['qwen3-vl:32b-instruct'] * 2 + ['gemma4:31b'] * 2 + ['qwen3.5:27b'] * 2)
            self.assertFalse(rig.priority_active(self.state))
            asked.clear()
            dead.discard('gemma4:31b')
            self.assertGreater(rig.suchbegriffe_ergaenzen(self.state, env=env, say=lambda t: None), 0)
        self.assertEqual(asked[:3], ['qwen3-vl:32b-instruct'] * 2 + ['gemma4:31b'])
        self.assertEqual(self.table()['zusammenfassung']['suchbegriffe']['modell'], 'gemma4:31b')
        self.assertIn('Pfanne|Bratpfanne', (self.state / 'angebotstabelle.csv').read_text(encoding='utf-8-sig'))

    def test_unreachable_rig_raises_and_table_stays(self):
        before = (self.state / 'angebotstabelle.csv').read_bytes()
        self.assertRaises(rig.RigGone, rig.suchbegriffe_ergaenzen, self.state, env={'AF_RIG': 'http://127.0.0.1:1'}, say=lambda t: None)
        self.assertEqual((self.state / 'angebotstabelle.csv').read_bytes(), before)

    def test_known_rig_remembers_address_for_cron_run_without_af_rig(self):
        self.assertEqual(rig.known_rig(self.state, {'AF_RIG': self.fake.url}), self.fake.url)
        self.assertEqual(json.loads((self.state / 'rig' / 'adresse.json').read_text())['rig'], self.fake.url)
        self.assertEqual(rig.known_rig(self.state, {}), self.fake.url)            # crontab: kein AF_RIG


class KaputtesModell(unittest.TestCase):
    def test_broken_model_is_detected_from_saved_and_new_answers(self):
        bad = {'status': 'invalid_reply', 'fehler': 'HTTP 500: {"error":"cudaMalloc failed: out of memory"}'}
        good = {'status': 'observed', 'antwort': 'A'}
        self.assertIsNone(rig._broken([bad] * 19))
        self.assertIn('cudaMalloc failed', rig._broken([bad] * 15 + [good] * 5))
        self.assertIsNone(rig._broken([bad] * 5 + [good] * 15))

    @unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
    def test_measurement_skips_model_that_only_fails(self):
        import hashlib
        from test_bildpruefung import flyer
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            pdf = state / 'x.pdf'
            flyer(pdf)
            sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
            target = state / 'archiv' / 'W' / 'T' / (sha[:16] + '.pdf')
            target.parent.mkdir(parents=True)
            pdf.rename(target)
            pages = [{'referenz': None, 'haendler': 'TEST', 'seite': 1, 'sha256': sha}]
            fake = FakeOllama(models=['kaputt:1'])
            fake.picker = lambda data: {'falsch': 1}  # Antwort im falschen Format -> ungültig
            orig = rig.CONFIRMED_SAMPLE
            rig.CONFIRMED_SAMPLE = 1
            try:
                job = rig.plan(state, fitz, pages=pages * 4, say=lambda t: None)
                questions = sum(len(t['fragen']) for t in job['tasks'])
                self.assertGreater(questions, 25)
                info = rig.measure_model(state, fake.url, 'kaputt:1', job, lambda t: None)
                self.assertEqual(info['zustand'], 'abgebrochen')
                self.assertIn('ungültig', info['grund'])
                self.assertLessEqual(len(fake.chats), 20)
                # Neustart: das Modell bleibt übersprungen, keine neue Anfrage
                asked = len(fake.chats)
                rig.measure_model(state, fake.url, 'kaputt:1', job, lambda t: None)
                self.assertEqual(len(fake.chats), asked)
                # 0.9.21: ausdrücklich neu verlangt (vierte Grafikkarte): ungültige Antworten werden neu gefragt
                fake.picker = None
                said = []
                info = rig.measure_model(state, fake.url, 'kaputt:1', job, said.append, retry=True)
                self.assertEqual(info['zustand'], 'fertig')
                self.assertEqual(len(fake.chats), asked + questions)
                self.assertTrue(any('neuer Versuch' in t for t in said))
                answers = rig.load_answers(rig.rig_dir(state), 'kaputt:1')
                self.assertTrue(all(a['status'] == 'observed' for a in answers.values()))
                # fertig gemessen: auch ein erneuter Versuch fragt nichts mehr
                rig.measure_model(state, fake.url, 'kaputt:1', job, lambda t: None, retry=True)
                self.assertEqual(len(fake.chats), asked + questions)
            finally:
                rig.CONFIRMED_SAMPLE = orig
                fake.close()

    @unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
    def test_rejected_image_on_first_question_does_not_abort_model(self):
        # 20.12.: gemma4 und qwen3.5 sollten fehlende Fragen nachholen; die erste Anfrage bekam HTTP 400
        # „Failed to load image or audio file“, und das ganze Modell galt als abgebrochen
        import hashlib
        from test_bildpruefung import flyer
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            pdf = state / 'x.pdf'
            flyer(pdf)
            sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
            target = state / 'archiv' / 'W' / 'T' / (sha[:16] + '.pdf')
            target.parent.mkdir(parents=True)
            pdf.rename(target)
            fake = FakeOllama(models=['g:1'])
            fake.reject_first = 1
            try:
                job = rig.plan(state, fitz, pages=[{'referenz': None, 'haendler': 'TEST', 'seite': 1, 'sha256': sha}], say=lambda t: None)
                questions = sum(len(t['fragen']) for t in job['tasks'])
                info = rig.measure_model(state, fake.url, 'g:1', job, lambda t: None)
                self.assertEqual(info['zustand'], 'fertig')
                self.assertEqual(info['antworten'], questions - 1)
                self.assertEqual(info['im_grafikspeicher'], 1.0)              # gemessen bei der ersten echten Antwort
                answers = list(rig.load_answers(rig.rig_dir(state), 'g:1').values())
                bad = [a for a in answers if a['status'] != 'observed']
                self.assertEqual(len(bad), 1)
                self.assertTrue(bad[0]['bild'].endswith('.jpg'))
                note = rig._invalid_note(answers)
                self.assertIn('davon 1 ungültig', note)
                self.assertIn('Failed to load image', note)
                self.assertIn(bad[0]['bild'], note)
                # dauerhaft abgelehnt (z. B. Modell ohne Bildverarbeitung): nach fünf Ablehnungen in Folge Abbruch
                fake.reject_first = 10**6
                info = rig.measure_model(state, fake.url, 'h:1', job, lambda t: None)
                self.assertEqual(info['zustand'], 'abgebrochen')
                self.assertIn('HTTP 400', info['grund'])
            finally:
                fake.close()

    @unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
    def test_model_rejecting_jpeg_gets_the_same_image_as_png(self):
        # 21.12.: Ollama 0.40.19 lehnte für gemma4 und qwen3.5 jedes JPEG ab („failed to decode buffer as either
        # image/audio/video“); beide Modelle brachen nach fünf Ablehnungen ab. qwen3-vl las dieselben Bilder.
        import base64
        import hashlib
        from test_bildpruefung import flyer
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            pdf = state / 'x.pdf'
            flyer(pdf)
            sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
            target = state / 'archiv' / 'W' / 'T' / (sha[:16] + '.pdf')
            target.parent.mkdir(parents=True)
            pdf.rename(target)
            fake = FakeOllama(models=['jpegnein:1', 'jpegja:1'])
            fake.reject_jpeg = {'jpegnein:1'}
            try:
                rig.use_png(fitz)
                job = rig.plan(state, fitz, pages=[{'referenz': None, 'haendler': 'TEST', 'seite': 1, 'sha256': sha}], say=lambda t: None)
                questions = sum(len(t['fragen']) for t in job['tasks'])
                info = rig.measure_model(state, fake.url, 'jpegnein:1', job, lambda t: None)
                self.assertEqual((info['zustand'], info['antworten']), ('fertig', questions))
                self.assertEqual(fake.formats, ['png'] * questions)            # nach der ersten Ablehnung gleich PNG
                sent = base64.b64decode(fake.chats[0]['messages'][-1]['images'][0])
                jpeg = (rig.rig_dir(state) / 'bilder' / job['tasks'][0]['fragen'][0]['bild']).read_bytes()
                self.assertEqual(fitz.Pixmap(sent).samples, fitz.Pixmap(jpeg).samples)   # dieselben Bildpunkte
                fake.formats.clear()
                info = rig.measure_model(state, fake.url, 'jpegja:1', job, lambda t: None)
                self.assertEqual(set(fake.formats), {'jpeg'})                  # wer JPEG liest, bekommt weiter JPEG
                # Schlüssel unverändert: die gespeicherten Antworten gelten, nichts wird neu gefragt
                asked = len(fake.chats)
                rig.measure_model(state, fake.url, 'jpegnein:1', job, lambda t: None, retry=True)
                self.assertEqual(len(fake.chats), asked)
                # ohne Umwandler (kein PyMuPDF): Ablehnung wie bisher als ungültige Antwort
                rig._png_models.discard('jpegnein:1')
                rig.use_png(None)
                with self.assertRaises(rig.ModelFailure):
                    rig.chat(fake.url, 'jpegnein:1', 's', 'u', jpeg, {'type': 'object', 'properties': {'answer': {'enum': ['A']}}}, 8, 30)
            finally:
                rig.use_png(None)
                rig._png_models.clear()
                fake.close()

    @unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
    def test_model_partly_on_cpu_is_aborted(self):
        import hashlib
        from test_bildpruefung import flyer
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            pdf = state / 'x.pdf'
            flyer(pdf)
            sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
            target = state / 'archiv' / 'W' / 'T' / (sha[:16] + '.pdf')
            target.parent.mkdir(parents=True)
            pdf.rename(target)
            fake = FakeOllama(models=['gross:1'])
            fake.vram = .85   # z. B. qwen3.5:27b-q8_0 (30 GB) passt nicht ganz in 36 GB
            try:
                job = rig.plan(state, fitz, pages=[{'referenz': None, 'haendler': 'TEST', 'seite': 1, 'sha256': sha}], say=lambda t: None)
                info = rig.measure_model(state, fake.url, 'gross:1', job, lambda t: None)
                self.assertEqual(info['zustand'], 'abgebrochen')
                self.assertIn('85 % im Grafikspeicher', info['grund'])
                self.assertEqual(len(fake.chats), 1)
            finally:
                fake.close()

    def test_only_explicitly_listed_models_are_retried(self):
        seen = {}
        job = {'tasks': [{'id': 't', 'fragen': [{'id': 'q'}]}], 'kennung': 'k', 'fehlende_seiten': []}
        with tempfile.TemporaryDirectory() as tmp, \
                unittest.mock.patch.object(rig, 'find_rig', return_value=('http://rig:11434', '0.13.0', [])), \
                unittest.mock.patch.object(rig, 'plan', return_value=job), \
                unittest.mock.patch.object(rig, 'evaluate', return_value={}), \
                unittest.mock.patch.object(rig, 'unload'), \
                unittest.mock.patch.object(rig, 'measure_model', side_effect=lambda st, u, m, j, say, retry=False: seen.update({m: retry}) or {}):
            rig.main(Path(tmp), lambda: None, env={'AF_RIG_MODELLE': 'qwen3-vl:32b-instruct,qwen3.5:27b-q8_0'})
            self.assertEqual(seen, {'qwen3-vl:32b-instruct': True, 'qwen3.5:27b-q8_0': True})
            seen.clear()
            rig.main(Path(tmp), lambda: None, env={})
            self.assertEqual(set(seen.values()), {False})                  # Standardliste: Abgebrochene bleiben übersprungen
            self.assertEqual(list(seen), list(rig.MODELS))


class Vorrang(unittest.TestCase):
    def test_priority_pauses_measurement_only_while_owner_lives(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertFalse(rig.priority_active(state))
            rig.claim_priority(state)
            self.assertTrue(rig.priority_active(state))
            (state / 'rig' / 'vorrang.json').write_text(json.dumps({'zeit': __import__('time').time(), 'pid': 999999}))
            self.assertFalse(rig.priority_active(state))             # Prozess gibt es nicht mehr
            rig.claim_priority(state)
            rig.release_priority(state)
            self.assertFalse(rig.priority_active(state))

    def test_check_models_from_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertEqual(rig.check_models(state, env={})[0], ['qwen3.5:27b'])
            rule = lambda ok, bad: {'regeln': {'woche': {'bestaetigt_richtig': ok, 'bestaetigt_falsch': bad, 'richtige_zeilen': 400,  # noqa: E731
                                                          'fehlerquote': bad / max(1, ok + bad)}}, 'offene_zeilen_fertig': 410}
            (state / 'rig' / 'auswertung.json').write_text(json.dumps({'offen': 412, 'modelle': {
                'a:1': rule(380, 1), 'b:1': rule(390, 9), 'c:1': rule(300, 0), 'd:1': dict(rule(399, 0), offene_zeilen_fertig=50)}}))
            self.assertEqual(rig.check_models(state, env={})[0], ['a:1', 'c:1'])     # b zu viele Fehler, d nicht fertig gemessen
            self.assertEqual(rig.check_models(state, env={'AF_RIG_PRUEFMODELLE': 'x:1, y:2'})[0], ['x:1', 'y:2'])
            # 0.9.22: das Paar mit den meisten gemeinsamen Bestätigungen, nicht die zwei besten Einzelmodelle
            pair = lambda ok, bad=0: {'bestaetigt_richtig': ok, 'bestaetigt_falsch': bad, 'richtige_zeilen': 400}  # noqa: E731
            models = {'gemma4:31b': rule(368, 0), 'qwen3.5:27b': rule(357, 0), 'qwen3.5:27b-q8_0': rule(358, 0), 'b:1': rule(390, 9)}
            paare = {'qwen3.5:27b + gemma4:31b': pair(352), 'gemma4:31b + qwen3.5:27b-q8_0': pair(349),
                     'qwen3.5:27b + qwen3.5:27b-q8_0': pair(340), 'gemma4:31b + b:1': pair(380, 2)}
            (state / 'rig' / 'auswertung.json').write_text(json.dumps({'offen': 412, 'modelle': models, 'paare': paare}))
            chosen, why = rig.check_models(state, env={})
            self.assertEqual((chosen, why), (['gemma4:31b', 'qwen3.5:27b'], 'bestes Paar nach Messung auf den Referenzseiten'))
            paare['gemma4:31b + qwen3.5:27b-q8_0'] = pair(352)                           # Gleichstand: bessere Einzelmodelle
            (state / 'rig' / 'auswertung.json').write_text(json.dumps({'offen': 412, 'modelle': models, 'paare': paare}))
            self.assertEqual(rig.check_models(state, env={})[0], ['gemma4:31b', 'qwen3.5:27b-q8_0'])
            # 0.9.23: zwei Fassungen desselben Modells sind kein Paar (20.12.: qwen3.5 + q8 hatte die meisten)
            paare['qwen3.5:27b + qwen3.5:27b-q8_0'] = pair(370)
            (state / 'rig' / 'auswertung.json').write_text(json.dumps({'offen': 412, 'modelle': models, 'paare': paare}))
            self.assertEqual(rig.check_models(state, env={})[0], ['gemma4:31b', 'qwen3.5:27b-q8_0'])
            # ohne Paarwerte: die zwei besten Einzelmodelle verschiedener Familien
            (state / 'rig' / 'auswertung.json').write_text(json.dumps({'offen': 412, 'modelle': {
                'qwen3.5:27b-q8_0': rule(390, 0), 'qwen3.5:27b': rule(389, 0), 'gemma4:31b': rule(300, 0)}}))
            self.assertEqual(rig.check_models(state, env={})[0], ['qwen3.5:27b-q8_0', 'gemma4:31b'])
            self.assertEqual(rig.family('qwen3.5:27b-q8_0'), rig.family('qwen3.5:27b'))

    def test_check_plan_picks_rule_by_measurement_and_counter_tests(self):
        rule = lambda ok: {'regeln': {'woche': {'bestaetigt_richtig': ok, 'bestaetigt_falsch': 0, 'richtige_zeilen': 409,  # noqa: E731
                                                 'fehlerquote': 0}}, 'offene_zeilen_fertig': 414}
        entry = lambda ms, r, ok, ub, n=405, bad=0: {'modelle': ms, 'regel': r, 'bestaetigt_richtig': ok, 'bestaetigt_falsch': bad,  # noqa: E731
                                                     'richtige_zeilen': 409, 'gegenproben': n, 'gegenproben_obergrenze_95': ub}
        g, q, v, q8 = 'gemma4:31b', 'qwen3.5:27b', 'qwen3-vl:32b-instruct', 'qwen3.5:27b-q8_0'
        models = {g: rule(386), q: rule(372), v: rule(370), q8: rule(380)}
        table = [entry([g, q], 'streng', 364, .0074), entry([q, g], 'gegenfrage_einer', 380, .012),
                 entry([g, q, v], 'zwei_von_drei', 384, .025),       # zu viele Gegenproben bestätigt
                 entry([g], 'einzeln', 386, .009),                    # nie ein Modell allein
                 entry([g, q8], 'gegenfrage_einer', 385, .01, bad=0) | {'modelle': [q, q8]},  # dieselbe Familie
                 entry([g, v], 'gegenfrage_einer', 383, .01, bad=5)]  # über 1 % echte Fehler
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            write = lambda t: (state / 'rig' / 'auswertung.json').write_text(json.dumps(  # noqa: E731
                {'offen': 414, 'modelle': models, 'paare': {f'{g} + {q}': {'bestaetigt_richtig': 364, 'richtige_zeilen': 409}},
                 'sonntagsregeln': t}))
            rig.rig_dir(state)
            write(table)
            self.assertEqual(rig.check_plan(state, env={}), ([g, q], 'gegenfrage_einer', 'beste Regel nach Messung und Gegenproben auf den Referenzseiten'))
            table[2]['gegenproben_obergrenze_95'] = .015
            write(table)
            self.assertEqual(rig.check_plan(state, env={})[:2], ([g, q, v], 'zwei_von_drei'))
            self.assertEqual(rig.check_models(state, env={})[0], [g, q, v])
            write([dict(x, gegenproben=80) for x in table])         # zu wenige Gegenproben: wie bisher das beste Paar, streng
            self.assertEqual(rig.check_plan(state, env={})[:2], ([g, q], 'streng'))
            self.assertEqual(rig.check_plan(state, env={'AF_RIG_PRUEFMODELLE': 'a:1,b:1,c:1'})[:2], (['a:1', 'b:1', 'c:1'], 'zwei_von_drei'))
            self.assertEqual(rig.check_plan(state, env={'AF_RIG_PRUEFMODELLE': 'a:1,b:1', 'AF_RIG_PRUEFREGEL': 'gegenfrage_einer'})[1],
                             'gegenfrage_einer')
            self.assertEqual(rig.check_plan(state, env={'AF_RIG_PRUEFMODELLE': 'a:1,b:1', 'AF_RIG_PRUEFREGEL': 'quatsch'})[1], 'streng')
            self.assertNotEqual(rig.family('qwen3-vl:32b-instruct'), rig.family('qwen3.5:27b'))


class Auswertung(unittest.TestCase):
    def test_collective_reference_rows_are_neutral(self):
        offers = [{'name': 'kochtopf', 'preis': 1999, 'sammel': True}, {'name': 'wokpfanne', 'preis': 1999}]
        info = {'artikel': 'Kochtopf', 'beschreibung': 'aus Aluminium', 'preis_cent': 1999, 'app_preis_cent': None,
                'kandidaten': ['Kochtopf aus Aluminium', 'Wokpfanne'], 'eigener_kandidat': 0}
        self.assertTrue(rig.is_collective(info, offers))
        self.assertFalse(rig.truth(info, offers)[0])  # zählt nicht als richtig – und wegen is_collective auch nicht als falsch
        self.assertFalse(rig.is_collective(dict(info, preis_cent=999), offers))

    def test_truth_and_judge(self):
        offers = [{'name': 'Bratpfanne', 'preis': 1999}, {'name': 'Kochtopf', 'preis': 2499}]
        info = {'artikel': 'Kochtopf', 'beschreibung': 'Edelstahl', 'preis_cent': 1999, 'app_preis_cent': None,
                'kandidaten': ['Kochtopf Edelstahl', 'Bratpfanne Aluguss'], 'eigener_kandidat': 0}
        own_ok, alt, prices = rig.truth(info, offers)
        self.assertEqual((own_ok, alt, prices), (False, [False, True], {2499}))
        q = {'art': 'preis', 'kandidat': {'A': 1, 'B': 0}, 'erwartet': 'B'}
        self.assertEqual(rig.judge(q, 'A', info, alt, prices), 'richtig')
        self.assertEqual(rig.judge(q, 'B', info, alt, prices), 'falsch')
        self.assertEqual(rig.judge(q, 'X', info, alt, prices), 'falsch')
        n = {'art': 'name', 'preis': {'A': 1999, 'B': 2499}, 'erwartet': 'A'}
        self.assertEqual(rig.judge(n, 'B', info, alt, prices), 'richtig')
        self.assertEqual(rig.judge({'art': 'lesen'}, 'Bratpfanne aus Aluguss', info, alt, prices), 'richtig')
        self.assertEqual(rig.judge({'art': 'lesen'}, 'Weihnachtsmann', info, alt, prices), 'unklar')


class Einbindung(unittest.TestCase):
    def test_status_page_shows_rig_progress_and_run_change_keeps_it(self):
        import laufwechsel
        from autonomy.activity import snapshot
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            rig.status(state, 'messen', 'qwen3.5:27b: 10 von 100 Fragen')
            (state / 'status.json').write_text(json.dumps({'state': 'running', 'text': 'Wochenlauf'}))
            self.assertIn('Rig-Messung: qwen3.5:27b: 10 von 100 Fragen', snapshot(state)['text'])
            (state / 'complete.json').write_text('{}')
            laufwechsel.archive_run(state, force=True)
            self.assertTrue((state / 'rig' / 'status.json').is_file())
            self.assertFalse((state / 'complete.json').exists())

    def test_client_starts_rig_only_on_request(self):
        source = (ROOT / 'client.py').read_text()
        self.assertIn("os.environ.get('AF_RIG_MESSUNG')!='1'", source)
        self.assertIn("elif sys.argv[1:]==['rig']:rig_measurement()", source)
        main = source[source.index('def main():'):]
        self.assertLess(main.index('refresh_rig_evaluation()'), main.index('start_rig()'))

    def test_package_start_recomputes_evaluation_without_rig(self):
        import unittest.mock
        import client
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with unittest.mock.patch.object(client, 'STATE', state):
                self.assertIsNone(client.refresh_rig_evaluation())                 # nie gemessen: nichts
                (state / 'rig').mkdir()
                (state / 'rig' / 'plan.json').write_text('{}')
                with unittest.mock.patch.object(rig, 'evaluate', return_value={'kurz': 'Bestes Einzelmodell x'}) as ev:
                    self.assertEqual(client.refresh_rig_evaluation(), {'kurz': 'Bestes Einzelmodell x'})
                ev.assert_called_once_with(state)
                with unittest.mock.patch.object(rig, 'evaluate', side_effect=ValueError('kaputt')):
                    self.assertIsNone(client.refresh_rig_evaluation())             # hält den Start nicht auf

    def test_page_view_follows_the_rig_evaluation_and_never_stops_the_week(self):
        # 0.9.33: Seitenblick-Auswertung nach der Rig-Auswertung (braucht deren Urteil je Zeile); sonntags nach der Bildprüfung
        import unittest.mock
        import client
        from angebote import seitenblick
        main = (ROOT / 'client.py').read_text()
        main = main[main.index('def main():'):]
        self.assertLess(main.index('refresh_rig_evaluation()'), main.index('refresh_page_evaluation()'))
        self.assertLess(main.index('refresh_page_evaluation()'), main.index('start_rig()'))
        summary = {'bestaetigt': 1}
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(client, 'STATE', Path(tmp)):
            self.assertIsNone(client.refresh_page_evaluation())                   # nie gemessen: nichts
            with unittest.mock.patch.object(seitenblick, 'weekly', return_value=None):
                self.assertIs(client._seitenblick_woche(summary, None, lambda t: None), summary)
            with unittest.mock.patch.object(seitenblick, 'weekly', side_effect=KeyError('kaputt')):
                said = []
                self.assertIs(client._seitenblick_woche(summary, None, said.append), summary)   # Tabelle der Bildprüfung bleibt
                self.assertIn('Seitenblick übersprungen', said[0])
                self.assertTrue((Path(tmp) / 'seitenblick-fehler.json').is_file())
            with unittest.mock.patch.object(seitenblick, 'weekly', side_effect=rig.RigCrash('weg')):
                self.assertRaises(rig.RigCrash, client._seitenblick_woche, summary, None, lambda t: None)   # nächster Lauf setzt fort


if __name__ == '__main__':
    unittest.main()
