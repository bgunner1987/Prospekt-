import copy
import importlib.util
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT));sys.path.insert(0, str(ROOT/'ocr'))
from PIL import Image, ImageDraw
import fresh
from autonomy.common import digest, read


class FreshNinePages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.folder = Path(self.tmp.name)
        self.code = self.folder/'code';self.state = self.folder/'state';self.inputs = self.state/'work/inputs'
        self.inputs.mkdir(parents=True)
        for name in ('ocr_engine.py', 'price_pipeline.py', 'panels.py', 'runtime.json'):
            target = self.code/'ocr'/name;target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT/'ocr'/name, target)
        spec = importlib.util.spec_from_file_location('fresh_test_parser', ROOT/'ocr/price_pipeline.py')
        parser = importlib.util.module_from_spec(spec);spec.loader.exec_module(parser)
        def analyze(image, lines):
            # These tests exercise seed/resume contracts and real text/price
            # parsing. Visual contour detection is independent and needs the
            # pinned OpenCV runtime, deliberately not downloaded by this suite.
            panels = SimpleNamespace(visible_panels=lambda image: [], select_panel=lambda *args: None)
            with patch.object(parser, 'global_rules', return_value=[]), patch.dict(sys.modules, {'panels': panels}):
                return parser.analyze(image, lines)
        self.analyze = analyze
        (self.code/'seed').mkdir();(self.code/'seed/observations.json').write_text('{"pages":[{"id":"OLD_ANSWER_DO_NOT_IMPORT"}]}')
        self.pages = []
        for i in range(1, 10):
            image = Image.new('RGB', (600, 900), (240-i, 240, 240));draw = ImageDraw.Draw(image)
            draw.text((40, 60), f'Neue Ware {i}', fill='black');draw.text((40, 110), 'je 500 g', fill='black')
            draw.rectangle((210, 250, 390, 360), fill='#ef2525');draw.text((230, 280), '12.34', fill='white')
            path = self.inputs/f'seite-{i}.jpg';image.save(path)
            self.pages.append({'file': path.name, 'pdf_file': f'seite-{i}.pdf', 'sha256': digest(path.read_bytes()),
                               'width': 600, 'height': 900, 'retailer': 'UNSEEN', 'page': i+40})
        self.calls = 0;self.events = []
    def tearDown(self):self.tmp.cleanup()
    def reader(self, engine, image, cache, sha, progress):
        self.calls += 1;progress(0, 7);progress(7, 7)
        return [{'text': text, 'box': box, 'score': .99, 'view': 0} for text, box in [
            ('Neue unbekannte Ware', [40, 60, 280, 80]), ('Sorte sichtbar', [40, 85, 280, 105]),
            ('je 500 g', [40, 110, 230, 130]), ('1 kg = 24.68', [40, 135, 250, 155]),
            ('12.34', [220, 260, 380, 350]), ('Andere Größe, je Stück 15.67', [40, 400, 330, 420])]]
    def progress(self, text, **details):self.events.append((text, details))
    def run_fresh(self, pages=None):
        with patch.object(fresh, '_load_tools', return_value=(object(), self.reader, self.analyze)) as loader:
            result = fresh.prepare_observations(self.code, self.state, self.pages if pages is None else pages, self.progress)
        return result, loader
    def test_nine_new_pages_have_correct_shapes_and_keep_small_inline_prices(self):
        work, loader = self.run_fresh();self.assertEqual(self.calls, 9);self.assertEqual(loader.call_count, 1)
        base = read(work/'seed/baseline.json');obs = read(work/'seed/observations.json')
        self.assertEqual(len(base['pages']), 9);self.assertEqual(len(obs['pages']), 9)
        self.assertFalse(base['ocr_reused_old_pages']);self.assertFalse(obs['old_assignments_imported'])
        self.assertEqual(obs['observations'], [])
        for i, (b, p) in enumerate(zip(base['pages'], obs['pages']), 1):
            self.assertEqual(p['id'], 's'+str(i));self.assertEqual(p['printed_page'], i+40)
            self.assertEqual(b['sha256'], self.pages[i-1]['sha256']);self.assertEqual(p['image'], b['sha256'])
            self.assertEqual(p['objects'], []);self.assertIn(1234, [v['value_cents'] for v in p['prices']])
            self.assertTrue(all(v['origin']=='large_anchor' for v in p['prices']))
            self.assertTrue(p['descriptions']);self.assertIn('panel_candidates', p['page_pattern'])
            self.assertTrue(any('15.67' in v['text'] for v in read(work/'seed/ocr-merged'/f'seite-{i}.json')['lines']))
    def test_completed_resume_loads_no_engine_and_preserves_seed_identity(self):
        work, _ = self.run_fresh();before = {n:(work/'seed'/n).read_bytes() for n in ('baseline.json', 'observations.json')}
        with patch.object(fresh, '_load_tools', side_effect=AssertionError('No fresh engine on resume')):
            fresh.prepare_observations(self.code, self.state, self.pages, self.progress)
        for n, data in before.items():self.assertEqual((work/'seed'/n).read_bytes(), data)
        self.assertTrue(all(p['mode']=='checkpoint_reused' for p in read(work/'fresh-run.json')['pages']))
    def test_wrong_sha_is_rejected_before_engine_load(self):
        pages = copy.deepcopy(self.pages);pages[0]['sha256'] = '0'*64
        with patch.object(fresh, '_load_tools', side_effect=AssertionError('Validate first')):
            with self.assertRaisesRegex(ValueError, 'Quellprüfsumme'):
                fresh.prepare_observations(self.code, self.state, pages, self.progress)
    def test_duplicate_original_is_rejected(self):
        shutil.copy2(self.inputs/'seite-1.jpg', self.inputs/'seite-9.jpg');pages = copy.deepcopy(self.pages)
        pages[-1]['sha256'] = pages[0]['sha256']
        with self.assertRaisesRegex(ValueError, 'doppelt'):self.run_fresh(pages)
    def test_changed_page_set_does_not_overwrite_existing_run(self):
        self.run_fresh();pages = copy.deepcopy(self.pages);pages[0]['page'] = 999
        with self.assertRaisesRegex(ValueError, 'überschrieben'):self.run_fresh(pages)
    def test_protocol_change_uses_distinct_checkpoint_namespace(self):
        self.run_fresh()
        with (self.code/'ocr/price_pipeline.py').open('a') as stream:stream.write('\n# Changed protocol\n')
        self.run_fresh();self.assertEqual(self.calls, 18)
        self.assertEqual(len(list((self.state/'fresh-checkpoints').glob('*/page.json'))), 18)
    def test_native_text_is_separate_and_not_an_ocr_vote(self):
        pages = copy.deepcopy(self.pages)
        pages[0]['native_pdf_lines'] = [{'text':'12.34', 'box':[220,260,380,350], 'score':1.0}]
        work, _ = self.run_fresh(pages);native = read(work/'seed/native-text/seite-1.json')['lines'][0]
        self.assertEqual(native['engine'], 'pdf_text');self.assertFalse(native['counts_as_independent_ocr'])
        self.assertTrue(all(v['engine']=='ppocr' for v in read(work/'seed/ocr-merged/seite-1.json')['lines']))
    def test_partial_resume_skips_completed_pages(self):
        calls = []
        def interrupted(*args):
            calls.append(1)
            if len(calls)==5:raise RuntimeError('Synthetic interruption')
            return self.reader(*args)
        with patch.object(fresh, '_load_tools', return_value=(object(), interrupted, self.analyze)):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic interruption'):
                fresh.prepare_observations(self.code, self.state, self.pages, self.progress)
        self.assertEqual(len(list((self.state/'fresh-checkpoints').glob('*/page.json'))), 4)
        self.run_fresh();self.assertEqual(self.calls, 9)
    def test_inputs9_fallback_copies_byte_identical_originals(self):
        shutil.move(str(self.inputs), str(self.state/'work/inputs9'))
        self.run_fresh()
        for page in self.pages:self.assertEqual(digest((self.inputs/page['file']).read_bytes()), page['sha256'])
        self.assertEqual(len(read(self.inputs/'input.json')), 9)
    def test_fresh_seed_is_consumable_by_the_real_price_ledger(self):
        from autonomy.pipeline import initialize, analyse
        work, _ = self.run_fresh()
        initialize(work, self.state)
        report = analyse(work, self.state)
        self.assertEqual(len(report['pages']), 9)
        self.assertEqual(report['totals']['original_anchors'], 9)
        self.assertTrue(report['all_original_anchors_retained'])
        for page in report['pages']:
            self.assertTrue(any(p['value_cents']==1234 for p in page['prices']))


if __name__ == '__main__':unittest.main()
