"""0.6.0: Textnormalisierung, exklusive Zuordnung, Widersprüche, Wochenabruf.

Der Wochenabruf wird gegen einen lokalen Testserver geprüft, der einen
Händlerauftritt nachbildet (Startseite -> Prospektseite -> PDF bzw. JSON-Seitenliste).
"""
import hashlib
import itertools
import json
import random
import sys
import tempfile
import threading
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from autonomy import textnorm  # noqa: E402
from autonomy.assignment import solve, contradictions, hungarian  # noqa: E402
from autonomy.ledger import line_readings, expand_lines  # noqa: E402
from beschaffung import abruf, woche  # noqa: E402

try:
    import pymupdf as fitz
except ImportError:
    import fitz


def line(ident, text, box, score=.99):
    return {'id': ident, 'text': text, 'box': list(box), 'score': score}


class TextNormTests(unittest.TestCase):
    def test_superscript_cents_become_one_amount(self):
        lines = [line('a', '1.', (110, 2415, 285, 2582)), line('b', '19', (245, 2433, 425, 2562)),
                 line('c', '(1 | = 1.19)', (86, 2326, 336, 2388))]
        out = textnorm.assemble_superscripts(lines, body=40)
        merged = [l for l in out if l.get('origin') == 'assembled_superscript']
        self.assertEqual([l['text'] for l in merged], ['1.19'])
        parts = {l['id'] for l in out if l.get('superscript_part_of')}
        self.assertEqual(parts, {'a', 'b'})
        readings, ignored = line_readings(expand_lines(out), 40)
        values = sorted(r['value_cents'] for r in readings)
        self.assertNotIn(19, values, 'Hochgestellte Cents dürfen kein eigener Preis von 0,19 € werden')
        self.assertIn(119, values)

    def test_small_neighbour_number_is_not_superscript(self):
        # Gleich hohe Zahl rechts neben einem Betrag ist kein hochgestellter Cent-Teil.
        lines = [line('a', '2.', (100, 100, 200, 300)), line('b', '49', (210, 100, 330, 300))]
        self.assertFalse([l for l in textnorm.assemble_superscripts(lines, 40) if l.get('origin')])

    def test_dash_cents(self):
        out = textnorm.assemble_superscripts([line('a', '-99', (1901, 3126, 2095, 3236))], body=40)
        self.assertEqual(out[0]['text'], '-.99')

    def test_litre_confusions(self):
        self.assertEqual(textnorm.normalize_text('(1 | = 1.19)'), '(1 l = 1.19)')
        self.assertEqual(textnorm.normalize_text('3,8 % Fett, 1-I-Packung'), '3,8 % Fett, 1-l-Packung')
        self.assertEqual(textnorm.normalize_text('1,5 I Flasche'), '1,5 l Flasche')
        self.assertEqual(textnorm.normalize_text('Größe M, 2 Stück'), 'Größe M, 2 Stück')

    def test_role_uses_split_row_words(self):
        lines = [line('o', 'ohne', (702, 641, 839, 699)), line('p', 'App 0.99', (807, 635, 1027, 701))]
        readings, _ = line_readings(expand_lines(lines), 40)
        self.assertEqual([(r['value_cents'], r['role']) for r in readings], [(99, 'sale_price')])


class AssignmentTests(unittest.TestCase):
    def test_hungarian_matches_bruteforce(self):
        rng = random.Random(7)
        for n in range(1, 6):
            for _ in range(20):
                cost = [[rng.randint(-9, 9) for _ in range(n)] for _ in range(n)]
                choice = hungarian(cost)
                got = sum(cost[i][choice[i]] for i in range(n))
                best = min(sum(cost[i][p[i]] for i in range(n)) for p in itertools.permutations(range(n)))
                self.assertEqual(got, best)

    def test_exclusive_assignment_frees_neighbour(self):
        # Greedy: beide Preise wählen 'rote_bete'. Exklusiv: Kartoffelpreis geht an Kartoffeln.
        scores = {('p_kartoffel', 'rote_bete'): 4.0, ('p_kartoffel', 'kartoffel'): 3.6,
                  ('p_bete', 'rote_bete'): 6.0, ('p_bete', 'kartoffel'): .5}
        best, total = solve(scores, ['p_kartoffel', 'p_bete'], ['kartoffel', 'rote_bete'])
        self.assertEqual(best, {'p_kartoffel': 'kartoffel', 'p_bete': 'rote_bete'})
        self.assertAlmostEqual(total, 9.6)

    def test_weak_candidate_stays_open(self):
        best, _ = solve({('p', 'd'): .9}, ['p'], ['d'])
        self.assertIsNone(best['p'])


def page_with(prices, descriptions, **extra):
    page = {'id': 's1', 'width': 1000, 'height': 1000, 'prices': prices, 'descriptions': descriptions,
            'rows': [], 'obligations': [], 'variant_groups': [], 'objects': []}
    page.update(extra)
    return page


def price(ident, value, role, box, desc=None):
    return {'id': ident, 'value_cents': value, 'role': role, 'box': box, 'description_id': desc, 'flags': []}


class ContradictionTests(unittest.TestCase):
    def test_description_with_two_sale_prices(self):
        page = page_with([price('a', 499, 'sale_price', [0, 0, 50, 50], 'd1'), price('b', 99, 'sale_price', [60, 0, 110, 50], 'd1')],
                         [{'id': 'd1', 'box': [0, 60, 200, 100], 'text': 'Rote Bete 500 g'}])
        kinds = [c['kind'] for c in contradictions(page)]
        self.assertIn('mehrere_verkaufspreise', kinds)

    def test_old_price_not_higher_and_free_neighbours(self):
        page = page_with([price('a', 199, 'sale_price', [0, 0, 50, 50], 'd1'), price('b', 149, 'old_price', [0, 55, 50, 70], 'd1'),
                          price('c', 299, 'sale_price', [400, 0, 450, 50])],
                         [{'id': 'd1', 'box': [0, 80, 200, 120], 'text': 'Butter'}, {'id': 'd2', 'box': [400, 80, 600, 120], 'text': 'Käse'}])
        kinds = sorted(c['kind'] for c in contradictions(page))
        self.assertEqual(kinds, ['freier_preis_neben_freier_beschreibung', 'streichpreis_nicht_hoeher'])

    def test_surplus_prices_next_to_empty_description(self):
        # Mineralwasser erhielt die App- und ohne-App-Preise der Roten Bete darunter.
        page = page_with([price('a', 19, 'app_price', [0, 0, 50, 50], 'wasser'), price('b', 49, 'sale_price', [0, 55, 50, 70], 'wasser'),
                          price('c', 50, 'app_price', [0, 300, 50, 350], 'wasser'), price('d', 99, 'sale_price', [0, 355, 50, 370], 'wasser')],
                         [{'id': 'wasser', 'box': [0, 100, 200, 150], 'text': 'Mineralwasser'}, {'id': 'bete', 'box': [0, 250, 200, 290], 'text': 'Rote Bete'}])
        kinds = sorted(c['kind'] for c in contradictions(page))
        self.assertEqual(kinds, ['mehrere_app_preise', 'mehrere_verkaufspreise', 'ueberzaehlige_preise_neben_leerer_beschreibung'])

    def test_variants_are_not_a_contradiction(self):
        page = page_with([price('a', 999, 'sale_price', [0, 0, 50, 50], 'd1'), price('b', 1299, 'sale_price', [0, 60, 50, 110], 'd1')],
                         [{'id': 'd1', 'box': [0, 120, 200, 160], 'text': 'Pfanne'}],
                         variant_groups=[{'id': 'd1-group', 'variants': [{'sale_price_ids': ['a'], 'reference_price_ids': []},
                                                                          {'sale_price_ids': ['b'], 'reference_price_ids': []}],
                                          'starting_prices': []}])
        self.assertEqual(contradictions(page), [])


def flyer(retailer, pages, marker='', without_offers=(1, 4)):
    with fitz.open() as doc:
        for i in range(1, pages + 1):
            page = doc.new_page(width=300, height=420)
            page.insert_text((20, 30), f'{retailer} Angebote gültig vom 24.11. bis 29.11.2026', fontsize=8)
            if i in without_offers:
                # Titel-/Rezeptseite: kein einziger Preis.
                page.insert_text((20, 60), f'Seite {i} Rezept: Weihnachtsplätzchen backen {marker if i == pages else ""}', fontsize=8)
            else:
                page.insert_text((20, 60), f'Seite {i} Butter 250 g 1.89 (1 kg = 7.56) Milch 1 l 1.19 Käse -.99 {marker if i == pages else ""}', fontsize=8)
            page.draw_rect(fitz.Rect(20, 80 + i * 5, 200, 300), color=(0, 0, 1), fill=(i / pages, .2, .3))
        return doc.tobytes(garbage=4, deflate=True, no_new_id=True)


class FakeOCR:
    """Schnell-OCR-Ersatz für Seiten ohne PDF-Text: liefert vier Preise."""
    def __call__(self, array, **kw):
        import types
        if array.mean() > 180:
            # Überwiegend weiße Seite ohne gedruckte Preise (Titel/Rezept): nichts gefunden.
            return types.SimpleNamespace(boxes=None, txts=[], scores=[])
        texts = ['1.99', '2.49', '(1 kg = 3.98)', '-.79']
        boxes = [__import__('numpy').array([[10, 10 + 30 * i], [90, 10 + 30 * i], [90, 35 + 30 * i], [10, 35 + 30 * i]]) for i in range(4)]
        return types.SimpleNamespace(boxes=boxes, txts=texts, scores=[.99] * 4)


class FakeRetailer:
    def __init__(self):
        self.files = {}
        files = self.files

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body, kind = files.get(self.path, (None, None))
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class WeeklyFetchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.site = FakeRetailer()
        b = self.site.base
        self.site.files['/penny/'] = (f'<html><a href="/penny/prospekt-kw48">Zum Prospekt</a><a href="/impressum">Impressum</a></html>'.encode(), 'text/html')
        self.site.files['/penny/prospekt-kw48'] = (f'<html><script>var pdf = "{b}/files/penny-kw48.pdf";</script></html>'.encode(), 'text/html')
        self.site.files['/files/penny-kw48.pdf'] = (flyer('PENNY', 8), 'application/pdf')
        imgs = []
        from PIL import Image
        import io
        for i in range(5):
            buf = io.BytesIO()
            Image.new('RGB', (900, 1300), (40 * i, 100, 200)).save(buf, 'JPEG')
            self.site.files[f'/lidl/img/{i}.jpg'] = (buf.getvalue(), 'image/jpeg')
            imgs.append({'number': i + 1, 'image': f'{b}/lidl/img/{i}.jpg', 'thumb': f'{b}/lidl/img/{i}.jpg?t=1'})
        self.site.files['/lidl/'] = (b'<html><a href="/lidl/api/flyer?id=kw48" class="flyer">Prospekt ansehen</a></html>', 'text/html')
        self.site.files['/lidl/api/flyer?id=kw48'] = (json.dumps({'flyer': {'title': 'LIDL KW48', 'pages': imgs}}).encode(), 'application/json')
        self.config = self.state / 'quellen.json'
        self.config.write_text(json.dumps({'haendler': {
            'PENNY': {'start': [b + '/penny/'], 'hosts': ['127.0.0.1'], 'erkennung': ['penny'], 'min_seiten': 4},
            'LIDL': {'start': [b + '/lidl/'], 'hosts': ['127.0.0.1'], 'erkennung': ['lidl'], 'min_seiten': 4},
            'REWE': {'start': [b + '/rewe/'], 'hosts': ['127.0.0.1'], 'erkennung': ['rewe']}}}))

    def tearDown(self):
        self.site.close()
        self.tmp.cleanup()

    def fetcher(self, hosts, max_requests=30):
        return abruf.Fetcher(hosts, max_requests=max_requests, sleep=0, verify=lambda url, allowed: url)

    def run_week(self):
        return woche.run(self.state, self.config, fitz=fitz, fetcher_factory=self.fetcher, log=lambda *_: None)

    def test_downloads_archives_and_creates_job(self):
        report = self.run_week()
        self.assertEqual(report['haendler']['PENNY']['status'], 'neu')
        self.assertEqual(report['haendler']['LIDL']['status'], 'neu')
        self.assertEqual(report['haendler']['REWE']['status'], 'keine_quelle')
        self.assertEqual(report['haendler']['LIDL']['bildfolgen'][0]['seiten'], 5)
        pdf = report['haendler']['PENNY']['pdfs'][0]
        self.assertEqual((pdf['valid_from'], pdf['valid_to']), ('2026-11-24', '2026-11-29'))
        self.assertEqual(report['neue_seiten'], 13)
        job = json.loads(next((self.state / 'auftraege').glob('*.json')).read_text())
        picks = woche.select(job, 'stichprobe', 3)
        self.assertEqual(sorted({p['retailer'] for p in picks}), ['LIDL', 'PENNY'])
        self.assertEqual(len(picks), 6)
        self.assertNotIn(1, [p['pdf_page_1based'] for p in picks], 'Titelseite nicht in der Stichprobe')
        # Zweiter Abruf derselben Woche: nichts Neues, kein neuer Auftrag.
        again = self.run_week()
        self.assertEqual(again['neue_seiten'], 0)
        self.assertEqual(again['haendler']['PENNY']['status'], 'bekannt')
        self.assertEqual(again['haendler']['LIDL']['status'], 'bekannt')

    def test_image_sequence_identity_independent_of_time(self):
        import time
        first = self.run_week()
        time.sleep(1.1)
        again = self.run_week()
        self.assertEqual(again['haendler']['LIDL']['status'], 'bekannt')
        self.assertEqual(again['unveraenderte_seiten'], 0)
        a = abruf.images_to_pdf([self.site.files['/lidl/img/0.jpg'][0]] * 2)
        time.sleep(1.1)
        self.assertEqual(a, abruf.images_to_pdf([self.site.files['/lidl/img/0.jpg'][0]] * 2))
        self.assertNotIn('auftrag', again)

    def test_changed_flyer_reprocesses_only_changed_pages(self):
        self.run_week()
        self.site.files['/files/penny-kw48.pdf'] = (flyer('PENNY', 8, marker='NEU: Gouda 2.79'), 'application/pdf')
        report = self.run_week()
        self.assertEqual(report['neue_seiten'], 1)
        self.assertEqual(report['unveraenderte_seiten'], 7)

    def test_rejects_wrong_retailer_and_foreign_hosts(self):
        self.site.files['/files/penny-kw48.pdf'] = (flyer('NETTO', 8), 'application/pdf')
        report = self.run_week()
        self.assertEqual(report['haendler']['PENNY']['abgelehnt'][0]['grund'], 'Händlername nicht im Prospekttext')
        with self.assertRaises(abruf.FetchError):
            abruf.check_https('https://evil.example/x.pdf', ['penny.de'])
        with self.assertRaises(abruf.FetchError):
            abruf.check_https('http://www.penny.de/x.pdf', ['penny.de'])
        with self.assertRaises(abruf.FetchError):
            abruf.check_https('https://192.168.178.1/x.pdf', None)
        self.assertEqual(abruf.check_https('https://www.penny.de/a.pdf', ['penny.de']), 'https://www.penny.de/a.pdf')

    def test_weekly_sources_render_frozen_selection(self):
        import quellen
        self.run_week()
        result = quellen.prepare_weekly_sources(ROOT, self.state, None, fetch=lambda *a, **k: {'haendler': {}}, engine_factory=FakeOCR)
        self.assertEqual(result['mode'], 'weekly_download')
        # Standard 'stichprobe': je Händler 3 Angebotsseiten (nie Titel- oder Rezeptseite).
        self.assertEqual(len(result['pages']), 6)
        penny = sorted(p['page'] for p in result['pages'] if p['retailer'] == 'PENNY')
        self.assertEqual(len(penny), 3)
        self.assertFalse({1, 4} & set(penny), 'Titel- und Rezeptseite ohne Preise dürfen nicht gewählt werden')
        files = sorted(p.name for p in (self.state / 'work/inputs').glob('seite-*.jpg'))
        self.assertEqual(len(files), 6)
        plan = json.loads((self.state / 'selected-sources-plan.json').read_text())
        self.assertTrue(plan['selection_frozen_before_inference'])
        again = quellen.prepare_weekly_sources(ROOT, self.state, None, fetch=lambda *a, **k: self.fail('kein erneuter Abruf'), engine_factory=FakeOCR)
        self.assertEqual([p['sha256'] for p in again['pages']], [p['sha256'] for p in result['pages']])


    def test_weekly_sources_all_pages_via_own_config(self):
        import quellen
        self.run_week()
        (self.state / 'quellen-eigene.json').write_text(json.dumps({'auswahl': {'modus': 'alle'}}))
        result = quellen.prepare_weekly_sources(ROOT, self.state, None, fetch=lambda *a, **k: {'haendler': {}}, engine_factory=FakeOCR)
        # 'alle': alle Angebotsseiten (PENNY 8 - Titel - Rezeptseite = 6, LIDL 5 Bildseiten).
        self.assertEqual(len(result['pages']), 11)
        penny = sorted(p['page'] for p in result['pages'] if p['retailer'] == 'PENNY')
        self.assertEqual(penny, [2, 3, 5, 6, 7, 8])


class LinkExtractionTests(unittest.TestCase):
    def test_alt_texts_ids_and_flags_are_not_links(self):
        # Muster aus dem ersten echten Abruf auf dem Pi (ALDI Nord / Lidl).
        html = ('<html><img alt="Entdecke alle ALDI Nord Prospekte online: ALDI Aktuell" data-title="Alle ALDI Nord Prospekte online blättern">'
                '<input id="search-box-input-field" data-label="Search Filter"><div data-app="app-id=1238611143" data-flag="true" '
                'data-id="69e68ef1-031c-48f1-a21c-3f4ae72b4a47" data-layer="dataLayerNext"></div>'
                '<a href="/karriere/prospekt-jobs.html">Jobs</a><a href="/angebote.html">Angebote</a>'
                '<a href="/prospekte/aldi-aktuell-kw48.html">ALDI Aktuell ansehen</a>'
                '<a href="https://aldi-nord.publitas.com/kw48/">Prospekt blättern</a></html>').encode()
        pdfs, follow, _ = abruf.extract(html, 'https://www.aldi-nord.de/prospekte.html', 'text/html')
        self.assertEqual(follow[:2], ['https://www.aldi-nord.de/prospekte/aldi-aktuell-kw48.html', 'https://aldi-nord.publitas.com/kw48/'])
        self.assertIn('https://www.aldi-nord.de/angebote.html', follow)
        self.assertFalse([u for u in follow if ' ' in u or 'search-box' in u or u.endswith(('/true', '/dataLayerNext'))])
        self.assertNotIn('https://www.aldi-nord.de/karriere/prospekt-jobs.html', follow)

    def test_http_error_status_and_foreign_hosts_are_reported(self):
        site = FakeRetailer()
        try:
            site.files['/start'] = (b'<a href="https://elsewhere.example/prospekt.pdf">PDF</a><a href="/prospekt">Prospekt</a>', 'text/html')
            fetcher = abruf.Fetcher(['127.0.0.1'], sleep=0, verify=lambda url, allowed: abruf.check_https(url.replace('http://', 'https://'), allowed))
            fetcher.verify = lambda url, allowed: url if url.startswith(site.base) else abruf.check_https(url, allowed)
            found = abruf.discover({'start': [site.base + '/start']}, fetcher)
            self.assertIn('elsewhere.example', found['fremde_hosts'])
            self.assertEqual([a.get('status') for a in fetcher.log], [200, 404])
        finally:
            site.close()

    def test_own_sources_file_extends_package_config(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / 'quellen-eigene.json').write_text(json.dumps({'haendler': {
                'EDEKA': {'start': ['https://www.edeka-markt.example/handzettel.pdf'], 'hosts': ['edeka-markt.example']},
                'NETTO': {'aktiv': True}}}))
            config = woche.load_config(state)
            self.assertEqual(config['haendler']['EDEKA']['start'][0], 'https://www.edeka-markt.example/handzettel.pdf')
            self.assertIn('edeka.de', config['haendler']['EDEKA']['hosts'])
            self.assertIn('edeka-markt.example', config['haendler']['EDEKA']['hosts'])
            self.assertTrue(config['haendler']['NETTO']['aktiv'])


class RealSiteTests(unittest.TestCase):
    """Muster aus dem zweiten echten Abruf auf dem Pi (26.11.2026)."""

    def test_teaser_image_makes_enclosing_link_a_candidate(self):
        html = (b'<a href="/angebote/produkte/pepsi">Pepsi</a>'
                b'<a href="/aktuell/wochenangebote"><img src="https://cdn.penny.de/dam/prospekt_KW_48.png" alt="Zum Prospekt"></a>')
        _, follow, _ = abruf.extract(html, 'https://www.penny.de/angebote', 'text/html')
        self.assertEqual(follow[0], 'https://www.penny.de/aktuell/wochenangebote')
        self.assertFalse([u for u in follow if u.endswith('.png')], 'Bilddateien sind keine Seiten')

    def test_special_flyers_and_assets_are_not_followed(self):
        html = (b'<a href="/l/prospekte/spielwarenmagazin-2026/ar/0">Spielwaren</a>'
                b'<a href="/l/prospekte/lidl-connect-tarifflyer/ar/0">Tarife</a>'
                b'<a href="/l/prospekte/urlaubmithund-29-07-2026/ar/0">Urlaub</a>'
                b'<a href="/l/prospekte/aktionsprospekt-23-11-2026-28-11-2026/ar/0">Aktionsprospekt</a>'
                b'<script src="https://esi.leaflets.schwarz/assets/build/3836.7031ca38.js"></script>')
        _, follow, _ = abruf.extract(html, 'https://www.lidl.de/c/online-prospekte/s10005610', 'text/html')
        self.assertEqual(follow, ['https://www.lidl.de/l/prospekte/aktionsprospekt-23-11-2026-28-11-2026/ar/0'])

    def test_api_template_and_small_image_sequence(self):
        site = FakeRetailer()
        try:
            b = site.base
            from PIL import Image
            import io
            small = io.BytesIO()
            Image.new('RGB', (180, 250)).save(small, 'JPEG')
            site.files['/lidl/'] = (b'<a href="/l/prospekte/aktionsprospekt-kw48/ar/0">Aktionsprospekt</a>', 'text/html')
            site.files['/l/prospekte/aktionsprospekt-kw48/ar/0'] = (b'<html>Viewer</html>', 'text/html')
            pages = [{'image': f'{b}/thumb/{i}.jpg'} for i in range(6)]
            site.files['/api/flyer?id=aktionsprospekt-kw48'] = (json.dumps({'flyer': {'pages': pages}}).encode(), 'application/json')
            for i in range(6):
                site.files[f'/thumb/{i}.jpg'] = (small.getvalue(), 'image/jpeg')
            with tempfile.TemporaryDirectory() as folder:
                state = Path(folder)
                (state / 'q.json').write_text(json.dumps({'haendler': {'LIDL': {
                    'start': [b + '/lidl/'], 'hosts': ['127.0.0.1'], 'erkennung': ['lidl'], 'min_seiten': 4,
                    'api': [{'muster': '/l/prospekte/([^/?#]+)/', 'url': b + '/api/flyer?id={0}'}]}}}))
                report = woche.run(state, state / 'q.json', fitz=fitz, log=lambda *_: None,
                                   fetcher_factory=lambda hosts, max_requests=30: abruf.Fetcher(hosts, max_requests=max_requests, sleep=0, verify=lambda u, a: u))
                e = report['haendler']['LIDL']
                self.assertEqual(e['api_versuche'], [b + '/api/flyer?id=aktionsprospekt-kw48'])
                self.assertEqual(e['status'], 'keine_quelle')
                self.assertIn('Bildfolge zu klein', e['abgelehnt'][0]['grund'])
        finally:
            site.close()

    def test_legacy_thumbnail_and_special_flyer_pages_are_not_selected(self):
        import quellen
        self.assertFalse(quellen._usable_flyer_page({'source_url': 'bilder:https://imgproxy.leaflets.schwarz/x'}))
        self.assertTrue(quellen._usable_flyer_page({'source_url': 'bilder:https://imgproxy.leaflets.schwarz/x', 'bildhoehe': 1800}))
        self.assertFalse(quellen._usable_flyer_page({'source_url': 'https://x/a.pdf', 'prospekt_url': 'https://www.aldi-nord.de/prospekte/aldi-reisen.html'}))
        self.assertTrue(quellen._usable_flyer_page({'source_url': 'https://prd.an-pcm.com/dam/prospekte/leaflet-kw48.pdf',
                                                    'prospekt_url': 'https://magazine.aldi-nord.de/aldi-nord/aldi-aktuell/2026/2026cw48'}))


class FlyerKindTests(unittest.TestCase):
    def test_weekly_food_flyer_vs_travel_and_tariff(self):
        from beschaffung.einordnung import classify
        food = ['Speisekartoffeln festkochend 2,5-kg-Beutel (1 kg = 2.00) 4.99 Butter 250 g (1 kg = 7.56) 1.89',
                'Frische Hähnchenbrust 600 g (1 kg = 9.98) Bio Vollmilch 1 l Joghurt mild Gouda jung Bananen Tomaten']
        travel = ['ALDI Reisen: 7 Übernachtungen im Hotel mit Halbpension, Flug ab Hamburg, p. P. im Doppelzimmer 899.- '
                  'Rundreise Kreuzfahrt Reiseziel Mallorca, Anreise samstags, All-inclusive Urlaub 1299.-']
        tariff = ['LIDL Connect Tarif: 10 GB Datenvolumen, Flatrate Telefonie, 5G, SIM-Karte, Prepaid 9.99 Smartphone Tarife Tarifoptionen']
        self.assertEqual(classify(food)['art'], 'wochenprospekt')
        self.assertEqual(classify(travel)['art'], 'sonderprospekt')
        self.assertEqual(classify(tariff)['art'], 'sonderprospekt')
        self.assertEqual(classify(['']) ['art'], 'unbekannt')

    def test_travel_pdf_is_rejected_on_fetch_even_with_neutral_name(self):
        with fitz.open() as doc:
            for i in range(6):
                page = doc.new_page(width=300, height=420)
                page.insert_text((10, 30), 'ALDI Reisen Hotel Übernachtung Halbpension p. P. Flug Urlaub Reiseziel Kreuzfahrt 899.-', fontsize=6)
            raw = doc.tobytes()
        meta, reason = woche.check_pdf(fitz, raw, {'erkennung': ['aldi'], 'min_seiten': 4})
        self.assertIsNone(meta)
        self.assertIn('Sonderprospekt laut Inhalt', reason)


class WebOfferTests(unittest.TestCase):
    def offers(self, html, url='https://www.penny.de/angebote'):
        from beschaffung.angebotsliste import extract_offers
        return sorted((o['artikel'], o['preis_cent'], o.get('streichpreis_cent'), o.get('grundpreis_cent'), o['beleg']['methode'], o['strukturiert'])
                      for o in extract_offers(html.encode(), url))

    def test_json_ld_product_and_item_list(self):
        html = """<script type="application/ld+json">{"@type":"ItemList","itemListElement":[
          {"@type":"ListItem","item":{"@type":"Product","name":"Bio Vollmilch 3,8 %","brand":{"name":"Weihenstephan"},
           "offers":{"@type":"Offer","price":"1.19","priceCurrency":"EUR","priceValidUntil":"2026-11-29"}}},
          {"@type":"ListItem","item":{"@type":"Product","name":"Butter","offers":[{"price":1.89}]}}]}</script>"""
        self.assertEqual(self.offers(html), [('Butter', 189, None, None, 'json-ld', True),
                                             ('Weihenstephan Bio Vollmilch 3,8 %', 119, None, None, 'json-ld', True)])

    def test_embedded_page_data_with_nested_price_objects(self):
        html = """<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"offers":[
          {"title":"Speisekartoffeln festkochend","price":{"value":4.99},"oldPrice":5.99,"grammage":"2,5-kg-Beutel (1 kg = 2,00)"},
          {"title":"Rote Bete","price":"0,99","packageSize":"500 g"}]}}}</script>"""
        self.assertEqual(self.offers(html), [('Rote Bete', 99, None, None, 'seitendaten', True),
                                             ('Speisekartoffeln festkochend', 499, 599, 200, 'seitendaten', True)])

    def test_data_attribute_json_and_microdata(self):
        html = """<div data-product='{"productName":"Gouda jung","price":2.79,"basePrice":"1 kg = 6,98"}'></div>
          <div itemscope itemtype="https://schema.org/Product"><span itemprop="name">Tomaten</span>
          <div itemprop="offers" itemscope itemtype="https://schema.org/Offer"><meta itemprop="price" content="1.29"></div></div>"""
        self.assertEqual(self.offers(html), [('Gouda jung', 279, None, 698, 'datenattribut', True), ('Tomaten', 129, None, None, 'microdata', True)])

    def test_tiles_are_only_heuristic(self):
        html = """<ul><li class="product-tile"><h3 class="product-tile__title">Mineralwasser still</h3>
          <span class="product-tile__price">-.49</span></li>
          <li class="product-tile"><h3 class="product-tile__title">Kaffee Crema</h3><span class="product-tile__price"><b>12.</b><sup>99</sup></span></li></ul>"""
        self.assertEqual(self.offers(html), [('Kaffee Crema', 1299, None, None, 'kachel', False), ('Mineralwasser still', 49, None, None, 'kachel', False)])

    def test_offer_pages_are_crawled_and_stored(self):
        import datenbank
        site = FakeRetailer()
        try:
            b = site.base
            site.files['/angebote'] = (b'<a href="/angebote/obst-gemuese">Obst</a><a href="/karriere/angebote">Jobs</a>'
                                       b'<script type="application/ld+json">{"@type":"Product","name":"Butter","offers":{"price":"1.89"}}</script>', 'text/html')
            site.files['/angebote/obst-gemuese'] = (b'<script type="application/ld+json">[{"@type":"Product","name":"Bananen","offers":{"price":"1.49"}}]</script>', 'text/html')
            from beschaffung import angebotsliste
            offers, report = angebotsliste.collect({'angebotsseiten': [b + '/angebote']}, abruf.Fetcher(['127.0.0.1'], sleep=0, verify=lambda u, a: u))
            self.assertEqual(sorted(o['artikel'] for o in offers), ['Bananen', 'Butter'])
            self.assertEqual(len(report['seiten']), 2, 'Karriere-Link wird nicht verfolgt')
            with tempfile.TemporaryDirectory() as folder:
                datenbank.import_web_offers(folder, 'PENNY', offers, week='2026-KW48')
                hits = datenbank.search(folder, ['banane'], current=False)
                self.assertEqual([(h['haendler'], h['preis_cent'], h['status'], h['quelle']) for h in hits], [('PENNY', 149, 'bestaetigt', 'webseite')])
        finally:
            site.close()


class DatabaseTests(unittest.TestCase):
    def test_cross_check_confirms_and_reports_gaps(self):
        import datenbank
        with tempfile.TemporaryDirectory() as folder:
            with datenbank.connect(folder) as db:
                datenbank.upsert(db, {'woche': '2026-KW48', 'haendler': 'PENNY', 'artikel': 'Butter mild gesäuert', 'preis_cent': 189,
                                      'status': 'offen', 'quelle': 'prospekt', 'prospekt_pdf': 'x', 'prospekt_seite': 3})
                datenbank.upsert(db, {'woche': '2026-KW48', 'haendler': 'PENNY', 'artikel': 'Gouda jung', 'preis_cent': 279,
                                      'status': 'offen', 'quelle': 'prospekt', 'prospekt_pdf': 'x', 'prospekt_seite': 3})
            datenbank.import_web_offers(folder, 'PENNY', [
                {'artikel': 'Butter', 'preis_cent': 189, 'strukturiert': True, 'url': 'u1'},
                {'artikel': 'Gouda jung', 'preis_cent': 299, 'strukturiert': True, 'url': 'u2'},
                {'artikel': 'Bananen', 'preis_cent': 149, 'strukturiert': True, 'url': 'u3'}], week='2026-KW48')
            result = datenbank.abgleich(folder)['2026-KW48 PENNY']
            self.assertEqual((result['uebereinstimmend'], result['nur_webseite']), (1, 2), 'anderer Preis (Gouda) ist keine Bestätigung')
            rows = {r['artikel']: r for r in datenbank.search(folder, [], current=False) if r['quelle'] == 'prospekt'}
            self.assertEqual(rows['Butter mild gesäuert']['status'], 'bestaetigt')
            self.assertEqual(rows['Gouda jung']['status'], 'offen')

    def test_records_from_analysis_variants_and_status(self):
        import datenbank
        report = {'pages': [{'retailer': 'REWE', 'printed_page': 8, 'metadata': {'valid_from': '2026-11-23', 'valid_to': '2026-11-28', 'original_pdf_sha256': 'p'},
                             'descriptions': [{'id': 'd1', 'reading_rows': [{'text': 'Edelstahl-Pfanne'}], 'quantities': [], 'unit_prices': []},
                                              {'id': 'd2', 'reading_rows': [{'text': 'Butter'}], 'quantities': [{'amount': '0.25', 'unit': 'kg'}],
                                               'unit_prices': [{'per_unit_cents': 756, 'unit': 'kg'}]}],
                             'rows': [{'description_id': 'd1', 'text': 'Pfanne', 'status': 'pending', 'price_ids': [],
                                       'variant_group': {'product_title': 'Edelstahl-Pfanne', 'variants': [
                                           {'id': 'v1', 'label': 'Ø 20 cm', 'sale_price_cents': 999, 'reference_price_cents': 1499, 'status': 'auto_validated', 'sale_price_ids': [], 'reference_price_ids': []},
                                           {'id': 'v2', 'label': 'Ø 24 cm', 'sale_price_cents': 1299, 'reference_price_cents': None, 'status': 'pending', 'sale_price_ids': [], 'reference_price_ids': []}]}},
                                      {'description_id': 'd2', 'text': 'Butter mild', 'status': 'auto_validated', 'price_ids': ['a'],
                                       'without_app': [{'value_cents': 189}], 'with_app': [{'value_cents': 149}], 'reference': [], 'bonus': []}],
                             'unlinked_prices': [], 'prices': []}]}
        records = datenbank.records_from_analysis(report)
        summary = sorted((r['artikel'], r['variante'], r['preis_cent'], r.get('app_preis_cent'), r.get('streichpreis_cent'), r['status'], r['woche']) for r in records)
        self.assertEqual(summary, [('Butter', None, 189, 149, None, 'bestaetigt', '2026-KW48'),
                                   ('Edelstahl-Pfanne', 'Ø 20 cm', 999, None, 1499, 'bestaetigt', '2026-KW48'),
                                   ('Edelstahl-Pfanne', 'Ø 24 cm', 1299, None, None, 'offen', '2026-KW48')])


class PortalTests(unittest.TestCase):
    """Nachbildung der live geprüften Strukturen (weekli-Ortsseite, kaufDA-Ortsseite, iPaper)."""

    def brochure_page(self, base, code, retailer, pages, zip_code, title='Angebote ab 23.11.', download=True):
        obj = {'id': 1, 'distributorName': retailer, 'numPages': pages, 'title': title, 'distributionCode': code,
               'validFrom': '2026-11-23T00:00:00+01:00', 'validTo': '2099-11-28T23:59:00+01:00',
               'pageZoomImageURL': f'{base}/img/{code}/2200x2200/{{page}}.jpg',
               'storeDetails': {'zip': zip_code, 'city': 'Bleckede', 'shortAddress': f'Teststr. 1, {zip_code} Bleckede'}}
        if download:
            obj['downloadURL'] = f'{base}/api/brochure/download?brochure={code}'
        return f'<html><script>\n\t\tvar brochureObj = {json.dumps(obj)};\n\t\tvar pageNumber = 1;</script></html>'.encode()

    def test_weekli_city_page_local_flyers_truncated_pdf_and_soll_list(self):
        site = FakeRetailer()
        try:
            b = site.base
            site.files['/bleckede'] = (b'<a href="/prospekt/a2-b1-c11-rewe">REWE</a><a href="/prospekt/a2-b1-c27-edeka-other">EDEKA</a>'
                                       b'<a href="/prospekt/a2-b1-c13-penny">PENNY</a><a href="/prospekt/a2-b1-c7-spiel">Kaufland</a>', 'text/html')
            site.files['/prospekt/a2-b1-c11-rewe'] = (self.brochure_page(b, 'a2-b1-c11-rewe', 'REWE', 8, '21354'), 'text/html')
            site.files['/prospekt/a2-b1-c27-edeka-other'] = (self.brochure_page(b, 'a2-b1-c27-edeka-other', 'EDEKA', 6, '29575'), 'text/html')
            site.files['/prospekt/a2-b1-c13-penny'] = (self.brochure_page(b, 'a2-b1-c13-penny', 'PENNY', 5, '21354'), 'text/html')
            site.files['/prospekt/a2-b1-c7-spiel'] = (self.brochure_page(b, 'a2-b1-c7-spiel', 'Kaufland', 5, '21354', 'Spielwarenflyer'), 'text/html')
            site.files['/api/brochure/download?brochure=a2-b1-c11-rewe'] = (flyer('REWE', 8), 'application/pdf')
            whole = flyer('PENNY', 5)
            site.files['/api/brochure/download?brochure=a2-b1-c13-penny'] = (whole[:len(whole) // 2], 'application/pdf')  # abgeschnitten
            from PIL import Image
            import io
            for i in range(1, 6):
                buf = io.BytesIO()
                Image.new('RGB', (1500, 2200), (30 * i, 90, 140)).save(buf, 'JPEG')
                site.files[f'/img/a2-b1-c13-penny/2200x2200/{i:04d}.jpg'] = (buf.getvalue(), 'image/jpeg')
            next_data = json.dumps({'props': {'pageProps': {'brochures': [
                {'type': 'BROCHURE', 'id': 1, 'title': 'Dein Markt', 'pageCount': 8, 'publisher': {'name': 'REWE'},
                 'validFrom': '2026-11-22T23:00:00.000+0000', 'validUntil': '2026-11-28T22:00:00.000+0000'},
                {'type': 'BROCHURE', 'id': 2, 'title': 'Wer günstig will', 'pageCount': 5, 'publisher': {'name': 'Penny'},
                 'validFrom': '2026-11-22T23:00:00.000+0000', 'validUntil': '2026-11-28T22:00:00.000+0000'}]}}})
            site.files['/kaufda/Bleckede'] = (f'<script id="__NEXT_DATA__" type="application/json">{next_data}</script>'.encode(), 'text/html')
            with tempfile.TemporaryDirectory() as folder:
                state = Path(folder)
                (state / 'q.json').write_text(json.dumps({
                    'standort': {'plz': ['21354']},
                    'portale': {'weekli': {'aktiv': True, 'url': b + '/bleckede', 'hosts': ['127.0.0.1']},
                                'kaufda': {'aktiv': True, 'url': b + '/kaufda/Bleckede', 'hosts': ['127.0.0.1']}},
                    'haendler': {'REWE': {'namen': ['REWE'], 'erkennung': ['rewe'], 'min_seiten': 4, 'start': []},
                                 'EDEKA': {'namen': ['EDEKA'], 'erkennung': ['edeka'], 'min_seiten': 4, 'start': []},
                                 'PENNY': {'namen': ['PENNY', 'Penny'], 'erkennung': ['penny'], 'min_seiten': 4, 'start': []}}}))
                failed = []

                class Flaky(abruf.Fetcher):
                    def get(self, url, limit=abruf.MAX_PAGE_BYTES):
                        if url.endswith('/0003.jpg') and not any(f.endswith('.jpg') for f in failed):
                            failed.append(url)
                            raise abruf.FetchError('URLError: Verbindung zurückgesetzt')
                        raw, final, kind = super().get(url, limit)
                        if url.endswith('brochure=a2-b1-c11-rewe') and 'rewe' not in failed:
                            failed.append('rewe')  # erster Abruf: Portal erzeugt das PDF noch und bricht ab
                            return raw[:len(raw) // 2], final, kind
                        return raw, final, kind
                factory = lambda hosts, max_requests=30: Flaky(hosts, max_requests=max_requests, sleep=0, verify=lambda u, a: u)
                report = woche.run(state, state / 'q.json', fitz=fitz, fetcher_factory=factory, log=lambda *_: None)
                self.assertEqual(len([f for f in failed if f.endswith('.jpg')]), 1, 'ein Seitenbild fällt einmal aus und wird erneut geladen')
                h = report['haendler']
                self.assertEqual([p['pages'] for p in h['REWE']['pdfs']], [8])
                self.assertNotIn('bildfolgen', h['REWE'], 'abgeschnittenes PDF wird erneut geladen, nicht durch Bilder ersetzt')
                self.assertTrue(any('Versuch 1' in a['grund'] for a in h['REWE']['abgelehnt']))
                self.assertTrue(any('Versuch 3' in a['grund'] for a in h['PENNY']['abgelehnt']), 'dauerhaft abgeschnitten -> nach 3 Versuchen Bilder')
                self.assertEqual(h['REWE']['soll_abgleich']['fehlend'], [])
                self.assertEqual(h['EDEKA']['status'], 'keine_quelle', 'EDEKA aus anderem Ort (29575) wird nicht geladen')
                self.assertEqual([p['pages'] for p in h['PENNY']['pdfs']], [5], 'abgeschnittenes PDF -> Seitenbilder')
                self.assertEqual(h['PENNY']['bildfolgen'][0]['bildhoehe'], 2200)
                self.assertEqual(h['PENNY']['pdfs'][0]['valid_from'], '2026-11-23')
                self.assertEqual(report['portale']['kaufda']['soll_prospekte'], 2)
                again = woche.run(state, state / 'q.json', fitz=fitz, fetcher_factory=factory, log=lambda *_: None)
                self.assertEqual(again['haendler']['REWE']['status'], 'bekannt')
                self.assertEqual(again['neue_seiten'], 0, 'bekannte Portalprospekte werden nicht erneut geladen')
                grund = [a['grund'] for a in again['haendler']['PENNY']['abgelehnt']]
                self.assertEqual(len(grund), 1, 'nur Bilder archiviert: Original-PDF einmal erneut versuchen')
                self.assertIn('Seitenbilder bleiben', grund[0])
                bilder = h['PENNY']['pdfs'][0]['sha256']
                site.files['/api/brochure/download?brochure=a2-b1-c13-penny'] = (whole, 'application/pdf')  # Portal ist fertig
                third = woche.run(state, state / 'q.json', fitz=fitz, fetcher_factory=factory, log=lambda *_: None)
                neu = third['neue_pdfs']
                self.assertEqual(len(neu), 1, 'das vollständige PDF ersetzt die Bilder')
                index = json.loads((state / 'archiv' / 'index.json').read_text())
                self.assertEqual(index['pdfs'][bilder]['ersetzt_durch'], neu[0])
                self.assertEqual(index['pdfs'][neu[0]]['valid_from'], '2026-11-23')
                import quellen
                seiten = [p for p in quellen._week_pages(state, fitz)['seiten'] if p['retailer'] == 'PENNY']
                self.assertEqual({p['pdf_sha256'] for p in seiten}, {neu[0]}, 'Bildseiten zählen nicht mehr')
                fourth = woche.run(state, state / 'q.json', fitz=fitz, fetcher_factory=factory, log=lambda *_: None)
                self.assertEqual((fourth['neue_pdfs'], fourth['haendler']['PENNY']['abgelehnt']), ([], []), 'danach kein weiterer Versuch')
        finally:
            site.close()

    def test_kaufda_dates_are_german_local_dates(self):
        from beschaffung.portale import _iso
        self.assertEqual(_iso('2026-11-22T23:00:00.000+0000'), '2026-11-23')
        self.assertEqual(_iso('2026-11-28T22:00:00.000+0000'), '2026-11-28')
        self.assertEqual(_iso('2026-06-21T22:00:00.000+0000'), '2026-06-22', 'Sommerzeit')

    def test_ipaper_viewer_offers_pdf_download(self):
        html = b'<html><script>{"modules":{"hasDownloadPdf":true},"cdn":"https://cdn.ipaper.io/iPaper/Papers/x/"}</script></html>'
        site = FakeRetailer()
        try:
            site.files['/aldi-nord/aldi-aktuell/2026/2026cw48/'] = (html, 'text/html')
            site.files['/aldi-nord/aldi-aktuell/2026/2026cw48/GetPDF.ashx'] = (flyer('ALDI', 6), 'application/pdf')
            fetcher = abruf.Fetcher(['127.0.0.1'], sleep=0, verify=lambda u, a: u)
            found = abruf.discover({'start': [site.base + '/aldi-nord/aldi-aktuell/2026/2026cw48/']}, fetcher)
            self.assertEqual([u.rsplit('/', 1)[-1] for u, _, _ in found['pdfs']], ['GetPDF.ashx'])
        finally:
            site.close()


class ReselectionTests(unittest.TestCase):
    def test_select_skips_pages_without_offers_and_spreads(self):
        pages = [{'retailer': 'LIDL', 'pdf_sha256': 'a' * 64, 'pdf_page_1based': n} for n in range(1, 21)]
        offers = {3, 4, 9, 10, 11, 16, 17}
        calls = []

        def density(page):
            calls.append(page['pdf_page_1based'])
            return 12 if page['pdf_page_1based'] in offers else 0
        chosen = woche.select({'seiten': pages}, 'stichprobe', 3, density=density)
        numbers = [p['pdf_page_1based'] for p in chosen]
        self.assertEqual(len(numbers), 3)
        self.assertTrue(set(numbers) <= offers)
        self.assertGreater(max(numbers) - min(numbers), 5, 'Auswahl soll über den Prospekt verteilt sein')
        self.assertLess(len(calls), 20, 'Dichte nur bis genug Angebotsseiten gefunden sind')
        again = woche.select({'seiten': pages}, 'stichprobe', 3, done={('a' * 64, n) for n in numbers}, density=density)
        self.assertFalse({p['pdf_page_1based'] for p in again} & set(numbers))
        self.assertTrue({p['pdf_page_1based'] for p in again} <= offers)

    def test_used_pages_fill_up_when_no_fresh_offer_pages_remain(self):
        pages = [{'retailer': 'LIDL', 'pdf_sha256': 'a' * 64, 'pdf_page_1based': n} for n in range(1, 11)]
        offers = {2, 5, 8}
        notes = []
        chosen = woche.select({'seiten': pages}, 'stichprobe', 3, done={('a' * 64, n) for n in range(1, 11)},
                              density=lambda p: 12 if p['pdf_page_1based'] in offers else 0, log=notes.append)
        self.assertEqual({p['pdf_page_1based'] for p in chosen}, offers)
        self.assertIn('davon 3 schon früher verwendet', notes[0])
        mixed = woche.select({'seiten': pages}, 'stichprobe', 3, done={('a' * 64, 2), ('a' * 64, 5)},
                             density=lambda p: 12 if p['pdf_page_1based'] in offers else 0)
        self.assertEqual({p['pdf_page_1based'] for p in mixed}, offers)  # erst die neue Seite 8, dann zwei bekannte

    def test_whole_week_mode_from_start_block(self):
        import quellen
        self.assertEqual(quellen.selection_choice({'auswahl': {'modus': 'stichprobe'}}, env={})['modus'], 'stichprobe')
        self.assertEqual(quellen.selection_choice({'auswahl': {'modus': 'stichprobe'}}, env={'AF_ALLE_SEITEN': '1'})['modus'], 'alle')
        pages = [{'retailer': 'LIDL', 'pdf_sha256': 'a' * 64, 'pdf_page_1based': n} for n in range(1, 6)]
        self.assertEqual(len(woche.select({'seiten': pages}, 'alle', 3, done=(), density=lambda p: 12)), 5)

    def test_retailer_without_offer_pages_contributes_nothing(self):
        pages = [{'retailer': 'ROSSMANN', 'pdf_sha256': 'b' * 64, 'pdf_page_1based': n} for n in range(1, 6)]
        self.assertEqual(woche.select({'seiten': pages}, 'stichprobe', 3, density=lambda p: 1), [])

    def test_density_from_pdf_text_and_cache(self):
        import quellen
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            pdf = state / 'p.pdf'
            pdf.write_bytes(flyer('PENNY', 5))
            page = {'pdf_sha256': 'c' * 64, 'pdf_path': str(pdf), 'pdf_page_1based': 2, 'retailer': 'PENNY'}
            self.assertGreaterEqual(quellen.offer_density(fitz, page, state), 4)
            title = dict(page, pdf_page_1based=1)
            self.assertEqual(quellen.offer_density(fitz, title, state), 0)
            self.assertEqual(quellen.offer_density(fitz, dict(title, pdf_page_1based=4), state, FakeOCR), 0, 'Rezeptseite ohne Preise')
            image_pdf = state / 'bild.pdf'
            with fitz.open() as doc:
                page_obj = doc.new_page(width=300, height=420)
                page_obj.draw_rect(fitz.Rect(0, 0, 300, 420), color=(.2, .2, .5), fill=(.2, .2, .5))
                image_pdf.write_bytes(doc.tobytes())
            image_page = {'pdf_sha256': 'e' * 64, 'pdf_path': str(image_pdf), 'pdf_page_1based': 1, 'retailer': 'LIDL'}
            self.assertEqual(quellen.offer_density(fitz, image_page, state, FakeOCR), 4, 'Schnell-OCR, wenn die Seite keinen Text hat')
            cached = json.loads((state / 'angebotsdichte.json').read_text())
            self.assertEqual(cached['e' * 64 + ':1']['methode'], 'schnell_ocr')

    def test_archive_run_keeps_knowledge_and_marks_pages_used(self):
        import laufwechsel
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            self.assertIsNone(laufwechsel.archive_run(state))
            for name in ('analysis.json', 'status.json', 'dataset-ready.json', 'cpu-ready.json', 'process-cpu.json'):
                (state / name).write_text('{}')
            for folder_name in ('work', 'ocr-checkpoints', 'archiv', 'auftraege', 'python-pakete', 'fresh-checkpoints'):
                (state / folder_name).mkdir()
            (state / 'verwendete-seiten.json').write_text('[]')
            (state / 'selected-sources-plan.json').write_text(json.dumps({'pages': [
                {'retailer': 'PENNY', 'pdf_sha256': 'd' * 64, 'pdf_page_1based': 7}]}))
            (state / laufwechsel.REQUEST).write_text('{}')
            dest = laufwechsel.archive_run(state)
            left = sorted(p.name for p in state.iterdir())
            self.assertEqual(left, ['archiv', 'auftraege', 'fresh-checkpoints', 'fruehere-laeufe', 'python-pakete', 'verwendete-seiten.json'])
            self.assertTrue((dest / 'analysis.json').is_file() and (dest / 'ocr-checkpoints').is_dir())
            used = json.loads((state / 'verwendete-seiten.json').read_text())
            self.assertEqual(used, [{'pdf_sha256': 'd' * 64, 'pdf_page_1based': 7, 'retailer': 'PENNY'}])
            self.assertIsNone(laufwechsel.archive_run(state), 'nur auf ausdrückliche Anforderung')

    def test_week_pages_merge_all_jobs_of_newest_week(self):
        import quellen
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / 'auftraege').mkdir()
            pdf = state / 'x.pdf'
            pdf.write_bytes(b'%PDF-1.4')
            def job(name, week, retailer, n):
                (state / 'auftraege' / name).write_text(json.dumps({'id': name, 'woche': week, 'seiten': [
                    {'retailer': retailer, 'pdf_sha256': retailer * 4, 'pdf_path': str(pdf), 'pdf_page_1based': i} for i in range(1, n + 1)]}))
            job('0.json', '2026-KW46', 'ALT', 5)
            job('a.json', '2026-KW47', 'VORWOCHE', 3)  # schon am Wochenende davor abgerufen, gilt ab Montag
            job('b.json', '2026-KW48', 'PENNY', 4)
            job('c.json', '2026-KW48', 'REWE', 2)
            merged = quellen._week_pages(state)
            self.assertEqual(merged['woche'], '2026-KW48')
            self.assertEqual(sorted({p['retailer'] for p in merged['seiten']}), ['PENNY', 'REWE', 'VORWOCHE'])
            self.assertEqual(len(merged['seiten']), 9)


class JetsonJobSwitchTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / 'jetson'))
        import install
        self.install = install
        self.tmp = tempfile.TemporaryDirectory()
        self.var = Path(self.tmp.name)
        (self.var / 'results').mkdir()
        (self.var / 'results' / 'bericht.json').write_text('{}')
        (self.var / 'checkpoints-qwen').mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, **report):
        (self.var / 'report.json').write_text(json.dumps(dict({'id': 'alt' * 10, 'status': 'done', 'restoration': {'needed': False}}, **report)))

    def test_finished_job_is_archived_checkpoints_kept(self):
        from unittest.mock import patch
        self.write()
        with patch.object(self.install, 'VAR', self.var), patch.object(self.install, 'active', return_value=False):
            self.assertEqual(self.install.retire(json.loads((self.var / 'report.json').read_text())), {})
        self.assertFalse((self.var / 'report.json').exists())
        archived = list((self.var / 'fruehere').iterdir())
        self.assertEqual(len(archived), 1)
        self.assertTrue((archived[0] / 'results' / 'bericht.json').is_file())
        self.assertTrue((self.var / 'checkpoints-qwen').is_dir(), 'Modell-Speicherpunkte bleiben erhalten')

    def test_running_job_is_stopped_but_pending_restoration_blocks(self):
        from unittest.mock import patch
        self.write(status='running')
        states = iter([True, False])
        calls = []

        def stop(args, **kw):
            calls.append(args)
            self.write(status='paused', restoration={'needed': True})
            return None
        with patch.object(self.install, 'VAR', self.var), patch.object(self.install, 'active', side_effect=lambda unit: next(states)), \
                patch.object(self.install.subprocess, 'run', side_effect=stop):
            with self.assertRaises(ValueError):
                self.install.retire(json.loads((self.var / 'report.json').read_text()))
        self.assertEqual(calls, [['systemctl', 'stop', self.install.UNIT]])
        self.assertTrue((self.var / 'report.json').exists(), 'bei ausstehender Whisper-Wiederherstellung nichts verschieben')


class VisionPlanScopeTests(unittest.TestCase):
    def test_targeted_scope_skips_clean_rows(self):
        from autonomy.refine import vision_plan
        page = {'id': 's1', 'image': 'x' * 64, 'width': 1000, 'height': 1000, 'descriptions': [],
                'prices': [{'id': 'p1', 'box': [10, 10, 50, 50], 'value_cents': 99}],
                'rows': [{'id': 'd1', 'box': [0, 0, 100, 100], 'price_ids': ['p1'], 'description_id': 'd1'},
                         {'id': 'd2', 'box': [500, 500, 600, 600], 'price_ids': [], 'description_id': 'd2'}],
                'obligations': [{'id': 'd2', 'kind': 'description', 'box': [500, 500, 600, 600], 'reasons': ['description_without_price']}],
                'widersprueche': []}
        full = vision_plan({'pages': [page]}, 'voll')
        targeted = vision_plan({'pages': [page]}, 'gezielt')
        self.assertEqual(targeted['scope'], 'gezielt')
        self.assertLess(len(targeted['tasks']), len(full['tasks']))
        kinds = [t['kind'] for t in targeted['tasks']]
        self.assertEqual(kinds.count('object_scan'), 0)
        self.assertEqual([t['description_id'] for t in targeted['tasks'] if t['kind'] == 'association'], ['d2'])


if __name__ == '__main__':
    unittest.main()


class PaketwechselTests(unittest.TestCase):
    """Ein neues Programmpaket darf nie den Lauf (Seiten, Ergebnis) eines anderen Pakets weiterzeigen."""

    def old_run(self, state):
        (state / 'archiv').mkdir(parents=True)
        (state / 'archiv' / 'x.pdf').write_bytes(b'%PDF-')
        (state / 'angebote.db').write_bytes(b'db')
        (state / 'verwendete-seiten.json').write_text('[]')
        (state / 'complete.json').write_text(json.dumps({'version': '0.6.0', 'outcome': 'exhausted'}))
        (state / 'index.html').write_text('<h1>alter Lauf: LIDL S. 3, 17, 30</h1>')
        (state / 'selected-sources-plan.json').write_text(json.dumps({'pages': [
            {'retailer': 'LIDL', 'pdf_sha256': 'a' * 64, 'pdf_page_1based': n} for n in (3, 17, 30)]}))
        (state / 'work').mkdir()

    def test_new_package_archives_old_run_without_marking_pages(self):
        import laufwechsel
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            self.old_run(state)
            self.assertTrue(laufwechsel.foreign_run(state, '0.7.0', 'p1'), 'Lauf ohne Paketkennung gehört einem früheren Paket')
            dest = laufwechsel.archive_run(state, reason='Neues Programmpaket 0.7.0', force=True, mark_used=False)
            for name in ('complete.json', 'index.html', 'selected-sources-plan.json', 'work'):
                self.assertFalse((state / name).exists(), name)
                self.assertTrue((dest / name).exists(), name)
            for name in ('archiv', 'angebote.db', 'verwendete-seiten.json'):
                self.assertTrue((state / name).exists(), name + ' bleibt erhalten')
            self.assertEqual(json.loads((state / 'verwendete-seiten.json').read_text()), [],
                             'Seiten des alten Laufs bleiben für den neuen Programmstand wählbar')
            laufwechsel.claim_run(state, '0.7.0', 'p1')
            (state / 'dataset-ready.json').write_text('{}')
            self.assertFalse(laufwechsel.foreign_run(state, '0.7.0', 'p1'), 'gleiches Paket setzt seinen Lauf fort')
            self.assertTrue(laufwechsel.foreign_run(state, '0.7.0', 'p2'), 'neu gebautes Paket gleicher Version')
            self.assertTrue(laufwechsel.foreign_run(state, '0.7.1', 'p1'))

    def test_fresh_state_and_reselection_unchanged(self):
        import laufwechsel
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            self.assertFalse(laufwechsel.foreign_run(state, '0.7.0', 'p1'), 'ohne Lauf nichts zu archivieren')
            self.assertIsNone(laufwechsel.archive_run(state), 'ohne Anforderung und ohne force bleibt alles')
            self.old_run(state)
            (state / laufwechsel.REQUEST).touch()
            laufwechsel.archive_run(state)
            used = json.loads((state / 'verwendete-seiten.json').read_text())
            self.assertEqual(sorted(u['pdf_page_1based'] for u in used), [3, 17, 30], 'Neuauswahl markiert wie bisher')

    def test_client_start_checks_package_before_resuming(self):
        source = (ROOT / 'client.py').read_text()
        main = source[source.index('def main():'):]
        self.assertLess(main.index('foreign_run(STATE,RELEASE,code)'), main.index("done=read(STATE/'complete.json',{})"),
                        'Paketprüfung vor der Fertig-Prüfung, sonst zeigt ein neues Paket das alte Ergebnis')
        self.assertLess(main.index('claim_run(STATE,RELEASE,code)'), main.index('prepare_weekly_sources(ROOT,STATE,progress)'))

    def test_release_version_is_visible_everywhere(self):
        import build
        import util
        self.assertRegex(util.RELEASE, r'^\d+\.\d+\.\d+$')
        self.assertNotEqual(util.RELEASE, '0.6.0')
        block = build.startblock('f' * 64)
        self.assertIn(f"RELEASE='{util.RELEASE}'", block)
        self.assertIn(f'Angebotsfinder {util.RELEASE} starten', block)
        self.assertNotIn('@RELEASE@', block)
        for name in ('core/server.py', 'autonomy/ui.py', 'build.py', 'client.py', 'start.py'):
            text = (ROOT / name).read_text()
            self.assertNotIn('· 0.6.0', text, name)
            self.assertNotIn('060.zip', text, name)

    def test_current_link_points_to_started_package(self):
        import start
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            for name in ('0.7.0-aaaa', '0.7.1-bbbb'):
                (base / name).mkdir()
            with unittest.mock.patch.object(start, 'STATE', base / 'zustand'):
                for name in ('0.7.0-aaaa', '0.7.1-bbbb'):
                    with unittest.mock.patch.object(start, 'ROOT', base / name):
                        link = start.link_current()
                    self.assertEqual(link.resolve(), (base / name).resolve())
                with unittest.mock.patch.object(start, 'ROOT', Path(folder + '-anders') / 'x'):
                    self.assertIsNone(start.link_current(), 'nur im eigenen Projektordner')


class StrichpreisTests(unittest.TestCase):
    """Echter Absturz 0.7.0 auf dem Pi: Grundpreise unter 1 € werden als „-.89“ gedruckt."""

    def test_unit_price_below_one_euro_with_dash(self):
        from autonomy.ledger import MONEY, money_cents, select_descriptions
        self.assertEqual([money_cents(m) for m in MONEY.finditer('(1 kg = -.89) statt 2.- jetzt 1.49')], [89, 200, 149])
        desc = {'id': 'd', 'box': [50, 100, 400, 200], 'text': 'Speisekartoffeln festkochend je 2,5-kg-Beutel (1 kg = -.64)',
                'ad_strength': 3, 'quantities': [], 'unit_prices': [], 'reading_rows': [], 'text_ids': []}
        kept, _ = select_descriptions([desc], {'width': 1000, 'objects': []}, [])
        self.assertEqual([(u['unit'], u['per_unit_cents']) for u in kept[0]['unit_prices']], [('kg', 64.0)])

    def test_variants_and_price_pipeline_accept_dash_euros(self):
        from autonomy.variants import attach  # noqa: F401  (Modul lädt money_cents)
        from ocr.price_pipeline import money_values
        self.assertIn(99, money_values('nur -.99'))

    def test_failed_page_does_not_stop_the_run(self):
        from autonomy import pipeline
        page = {'id': 's1', 'image': 'a' * 64, 'width': 1000, 'height': 1000, 'retailer': 'REWE', 'objects': [],
                'container_candidates': [], 'descriptions': [], 'prices': []}
        try:
            raise ValueError("invalid literal for int() with base 10: '-'")
        except ValueError as exc:
            failed = pipeline._failed_page(page, {'lines': [], 'text_height': 40}, exc)
        self.assertEqual(failed['analysefehler']['art'], 'ValueError')
        self.assertIn('test_060.py', failed['analysefehler']['ort'])
        self.assertEqual([o['kind'] for o in failed['obligations']], ['analysefehler'], 'Seite bleibt offen, nicht still leer')


class DiagnoseTests(unittest.TestCase):
    """Kurzdiagnose bleibt verschickbar (Pi: 1,1 GB bei ~280 Seiten), Vollversion nur auf Abruf."""

    def test_compact_bundle_bounded_and_full_bundle_complete(self):
        import os
        import zipfile
        from autonomy import pipeline
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / 'input').mkdir()
            for i in range(1, 41):
                (state / 'input' / f'seite-{i}.jpg').write_bytes(os.urandom(1024 ** 2))
            (state / 'ocr-checkpoints').mkdir()
            (state / 'ocr-checkpoints' / 'x.json').write_text('{}')
            (state / 'work' / 'inputs').mkdir(parents=True)
            (state / 'work' / 'inputs' / 'seite-1.pdf').write_bytes(b'%PDF-' + os.urandom(1024))
            (state / 'fehler.json').write_text(json.dumps({'fehler': "invalid literal for int() with base 10: '-'", 'ort': 'ledger.py:328'}))
            (state / 'cpu.log').write_bytes(b'x' * (2 * 1024 ** 2) + b'\nLETZTE ZEILE\n')
            path = pipeline.bundle(state, state / 'work', code_root=ROOT)
            self.assertEqual(path.name, 'Selbstpruefung_Diagnose.zip')
            self.assertLess(path.stat().st_size, 30 * 1024 ** 2)
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
                manifest = json.loads(z.read('manifest.json'))
                self.assertIn('fehler.json', names)
                self.assertTrue(z.read('protokolle/cpu.log').endswith(b'LETZTE ZEILE\n'), 'Protokollende enthalten')
                self.assertIn('input/seite-1.jpg', names)
                self.assertIn('input/seite-40.jpg', manifest['ausgelassen_zu_gross'])
                self.assertFalse(any(n.startswith(('quellen/', 'ocr-checkpoints/')) for n in names))
                self.assertEqual(manifest['umfang'], 'kurz')
            full = pipeline.bundle(state, state / 'work', code_root=ROOT, full=True)
            with zipfile.ZipFile(full) as z:
                names = set(z.namelist())
                self.assertIn('input/seite-40.jpg', names)
                self.assertIn('quellen/seite-1.pdf', names)
                self.assertIn('ocr-checkpoints/x.json', names)


class JetsonAuftragTests(unittest.TestCase):
    """Alle Angebotsseiten einer Woche (~280 Seiten à 2,5 MB) passen in einen Auftrag; nichts liegt komplett im RAM."""

    def make(self, state):
        import os
        from util import digest
        work = state / 'work'
        (work / 'inputs').mkdir(parents=True)
        pages = []
        for i in range(1, 6):
            (work / 'inputs' / f'seite-{i}.jpg').write_bytes(os.urandom(300 * 1024))
            pages.append({'file': f'seite-{i}.jpg'})
        (work / 'inputs' / 'input.json').write_text(json.dumps(pages))
        (work / 'testplan.json').write_text(json.dumps({'pages': pages, 'models': {}}))
        plan = json.dumps({'tasks': [{'id': f't{i}', 'original': f'seite-{i}.jpg'} for i in (1, 3, 5)]})
        (state / 'vision-plan.json').write_text(plan)
        (state / 'cpu-ready.json').write_text(json.dumps({'plan_sha256': digest(plan.encode())}))
        return work

    def test_stream_package_unpack_and_tamper_detection(self):
        import zipfile
        import client
        sys.path.insert(0, str(ROOT / 'jetson'))
        import install
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            work = self.make(state)
            with unittest.mock.patch.multiple(client, STATE=state, WORK=work):
                path, sha = client.package()
                again, sha2 = client.package()
                self.assertEqual(sha, sha2, 'Auftrag ist reproduzierbar (feste Zeitstempel)')
                with unittest.mock.patch.object(client, 'JOB_LIMIT', 1024):
                    with self.assertRaisesRegex(ValueError, r'zu groß \(\d+ MB, Grenze 0 MB\)'):
                        client.package()
            with zipfile.ZipFile(path) as z:
                self.assertEqual(z.getinfo('seite-3.jpg').compress_type, zipfile.ZIP_STORED)
                self.assertNotIn('seite-2.jpg', z.namelist())
            with path.open('rb') as handle:
                manifest = install.unpack(handle, state / 'staging')
            self.assertEqual((state / 'staging' / 'seite-5.jpg').read_bytes(), (work / 'inputs' / 'seite-5.jpg').read_bytes())
            self.assertIn('install.py', manifest)
            raw = bytearray(path.read_bytes())
            marker = (work / 'inputs' / 'seite-3.jpg').read_bytes()[1000:1032]
            index = raw.find(marker)
            raw[index] ^= 0xFF
            tampered = state / 'kaputt.zip'
            tampered.write_bytes(bytes(raw))
            with tampered.open('rb') as handle, self.assertRaises((ValueError, zipfile.BadZipFile)):
                install.unpack(handle, state / 'staging2')


class VerwendeteSeitenTests(unittest.TestCase):
    """0.7.0 markierte ~280 Seiten schon vor dem Absturz als verwendet; 0.7.1 muss sie wieder auswählen können."""

    def test_unfinished_run_of_old_package_releases_its_pages(self):
        import laufwechsel
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            pages = [{'retailer': 'REWE', 'pdf_sha256': 'r' * 64, 'pdf_page_1based': n} for n in (2, 3, 4)]
            (state / 'selected-sources-plan.json').write_text(json.dumps({'pages': pages}))
            (state / 'dataset-ready.json').write_text('{}')
            older = {'retailer': 'LIDL', 'pdf_sha256': 'l' * 64, 'pdf_page_1based': 7}
            (state / 'verwendete-seiten.json').write_text(json.dumps(pages + [older]))
            laufwechsel.archive_run(state, reason='Neues Programmpaket', force=True, mark_used=False, release_unfinished=True)
            self.assertEqual(json.loads((state / 'verwendete-seiten.json').read_text()), [older])

    def test_client_no_longer_marks_pages_while_preparing(self):
        source = (ROOT / 'client.py').read_text()
        self.assertNotIn("used+=[{'pdf_sha256'", source)
        self.assertIn("mark_used=(STATE/'complete.json').is_file()", source)

    def test_newest_page_analysis_replaces_older_database_rows(self):
        import datenbank
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            with datenbank.connect(state) as db:
                datenbank.upsert(db, {'quelle': 'prospekt', 'haendler': 'REWE', 'prospekt_pdf': 'p' * 64, 'prospekt_seite': 4,
                                      'artikel': 'Erasc0 Eintopf (alt gelesen)', 'preis_cent': 199, 'lauf': 'alt', 'status': 'offen'})
            report = {'pages': [{'retailer': 'REWE', 'printed_page': 4, 'metadata': {'original_pdf_sha256': 'p' * 64},
                                 'descriptions': [{'id': 'd', 'text': 'Erasco Eintopf je 800-g-Dose'}],
                                 'rows': [{'description_id': 'd', 'text': 'Erasco Eintopf je 800-g-Dose', 'status': 'auto_validated',
                                           'without_app': [{'value_cents': 199}]}]}]}
            datenbank.import_analysis(state, report, lauf='neu')
            with datenbank.connect(state) as db:
                rows = db.execute("SELECT artikel, lauf FROM angebote").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][1], 'neu')
