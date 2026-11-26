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
        self.assertEqual(len(result['pages']), 6)
        penny = sorted(p['page'] for p in result['pages'] if p['retailer'] == 'PENNY')
        self.assertFalse(set(penny) & {1, 4}, 'Titel- und Rezeptseite ohne Preise dürfen nicht gewählt werden')
        files = sorted(p.name for p in (self.state / 'work/inputs').glob('seite-*.jpg'))
        self.assertEqual(len(files), 6)
        plan = json.loads((self.state / 'selected-sources-plan.json').read_text())
        self.assertTrue(plan['selection_frozen_before_inference'])
        again = quellen.prepare_weekly_sources(ROOT, self.state, None, fetch=lambda *a, **k: self.fail('kein erneuter Abruf'), engine_factory=FakeOCR)
        self.assertEqual([p['sha256'] for p in again['pages']], [p['sha256'] for p in result['pages']])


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
            self.assertEqual(quellen.offer_density(fitz, dict(title, pdf_page_1based=4), state, FakeOCR), 4, 'Schnell-OCR, wenn der PDF-Text keine Preise hat')
            cached = json.loads((state / 'angebotsdichte.json').read_text())
            self.assertEqual(cached['c' * 64 + ':4']['methode'], 'schnell_ocr')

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
            job('a.json', '2026-KW47', 'ALT', 3)
            job('b.json', '2026-KW48', 'PENNY', 4)
            job('c.json', '2026-KW48', 'REWE', 2)
            merged = quellen._week_pages(state)
            self.assertEqual(merged['woche'], '2026-KW48')
            self.assertEqual(sorted({p['retailer'] for p in merged['seiten']}), ['PENNY', 'REWE'])
            self.assertEqual(len(merged['seiten']), 6)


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
