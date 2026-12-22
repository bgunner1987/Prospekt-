"""Seitenblick (0.9.32): ganze Seite mit nummerierten Preisen ans Rig, Auswertung gegen die Referenz (simuliertes Ollama)."""
import hashlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None

from angebote import rig  # noqa: E402
from angebote import seitenblick as SB  # noqa: E402


class Grundlagen(unittest.TestCase):
    def test_codes_never_use_s_or_x_alone(self):
        c = SB.codes(30)
        self.assertEqual(len(set(c)), 30)
        self.assertNotIn('S', c)
        self.assertNotIn('X', c)
        self.assertEqual(c[:3], ['A', 'B', 'C'])
        self.assertEqual(c[24], 'AA')

    def test_page_question_schema_and_answer_check(self):
        F = rig._fragen()
        q = {'art': 'seite', 'preise': [{'nr': '1', 'text': '1,99 €'}, {'nr': '2', 'text': '7,99 €'}],
             'optionen': [{'key': 'A', 'text': 'Butter'}, {'key': 'B', 'text': 'Pfanne'}]}
        self.assertIn('#2: 7,99 €', F.question(q))
        self.assertIn('B: Pfanne', F.question(q))
        schema = F.schema(q)
        self.assertEqual(schema['required'], ['1', '2'])
        self.assertEqual(schema['properties']['1']['enum'], ['A', 'B', 'S', 'X'])
        self.assertEqual(F.parse('{"1": "A", "2": "S"}', q), {'1': 'A', '2': 'S'})
        for bad in ('{"1": "A"}', '{"1": "A", "2": "C"}', '{"1": "A", "2": "X", "3": "B"}'):
            with self.assertRaises(ValueError):
                F.parse(bad, q)

    def test_items_merge_offer_price_with_price_field(self):
        page = {'preisfelder': [{'cents': 799, 'box': [100, 100, 140, 120], 'gestrichen': False},
                                {'cents': 899, 'box': [100, 60, 130, 75], 'gestrichen': True}],
                'angebote': [{'preis_cent': 799, 'preis_box': [100.2, 100, 140, 120.4], 'text_box': [10, 90, 90, 120],
                              'name': 'Wandleuchte', 'beschreibung': 'je St.', 'status': 'unsicher',
                              'kandidaten': [{'text': 'Wandleuchte je St.', 'box': [10, 90, 90, 120]},
                                             {'text': 'Karaffen', 'box': [200, 90, 260, 120]}],
                              'preis_kandidaten': [{'cents': 799, 'box': [100, 100, 140, 120]}]}],
                'beschreibungen_ohne_preis': [{'text': 'Partyspiele', 'box': [300, 300, 380, 320]}]}
        prices, texts, rows = SB.items(page, 842)
        self.assertEqual([(p['nr'], p['cents'], p['gestrichen']) for p in prices], [('1', 899, True), ('2', 799, False)])
        self.assertEqual([(t['code'], t['text']) for t in texts], [('A', 'Wandleuchte je St.'), ('B', 'Karaffen'), ('C', 'Partyspiele')])
        self.assertEqual([(r['t']['code'], r['p']['nr']) for r in rows], [('A', '2')])


def answer_by_names(table):
    """Antwort des simulierten Modells: Preis -> Beschreibung nach Namen (table: Betrag -> Wort in der Beschreibung)."""
    def pick(data):
        text = data['messages'][-1]['content']
        prices = dict(re.findall(r'^#(\d+): (.+)$', text, re.M))
        options = dict(re.findall(r'^([A-Z]{1,2}): (.+)$', text, re.M))
        out = {}
        for nr, amount in prices.items():
            word = table.get(amount)
            out[nr] = next((k for k, v in options.items() if word and word in v), 'X')
        return out
    return pick


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class Messlauf(unittest.TestCase):
    def setUp(self):
        from test_bildpruefung import flyer
        from test_rig import FakeOllama
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        pdf = self.state / 'x.pdf'
        flyer(pdf)
        sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
        target = self.state / 'archiv' / '2026-KW49' / 'TEST' / (sha[:16] + '.pdf')
        target.parent.mkdir(parents=True)
        pdf.rename(target)
        self.pages = [{'referenz': 'test.json', 'haendler': 'TEST', 'seite': 1, 'sha256': sha}]
        self.fake = FakeOllama(models=['qwen3-vl:32b-instruct'])
        right = answer_by_names({'1,99 €': 'Markenbutter', '19,99 €': 'Bratpfanne', '24,99 €': 'Kochtopf'})
        swapped = answer_by_names({'1,99 €': 'Markenbutter', '19,99 €': 'Kochtopf', '24,99 €': 'Bratpfanne'})
        self.fake.picker = lambda data: (right if data['model'].startswith('qwen3-vl') else swapped)(data)
        self.env = {'AF_RIG': self.fake.url, 'AF_RIG_SEITENBLICK': '1'}
        self.refs = {('test.json', 'TEST', 1): [{'name': 'Markenbutter', 'preis': 199}, {'name': 'Bratpfanne', 'preis': 1999},
                                               {'name': 'Kochtopf', 'preis': 2499}]}

    def tearDown(self):
        self.fake.close()
        self.tmp.cleanup()

    def run_main(self):
        orig = SB.plan
        with patch.object(SB, 'plan', lambda state, f, pages=None, say=print: orig(state, f, pages=self.pages, say=say)), \
                patch.object(rig, '_reference_offers', lambda index: self.refs):
            return rig.main(self.state, lambda: fitz, env=self.env)

    def test_whole_page_goes_to_two_models_and_is_judged_against_the_reference(self):
        self.assertTrue(self.run_main())
        d = self.state / 'rig' / 'seitenblick'
        self.assertEqual(self.fake.pulls, ['gemma4:31b'])
        self.assertEqual(len(self.fake.chats), 2)  # eine Seite, zwei Modelle
        chat = self.fake.chats[0]
        self.assertEqual(chat['options']['num_ctx'], SB.NUM_CTX)
        self.assertEqual(sorted(chat['format']['properties']), ['1', '2', '3'])
        self.assertIn('MAGENTA', chat['messages'][0]['content'])
        report = json.loads((d / 'auswertung.json').read_text())
        good, bad = report['modelle']['qwen3-vl:32b-instruct'], report['modelle']['gemma4:31b']
        self.assertEqual((good['zeilen']['r'], good['zeilen']['r_ja'], good['zeilen']['f']), (2, 2, 0))   # Pfanne, Topf offen
        self.assertEqual((good['paare']['richtig'], good['paare']['falsch']), (3, 0))
        self.assertEqual((bad['zeilen']['r_ja'], bad['zeilen']['r_anders_falsch']), (0, 2))
        self.assertEqual(report['paare']['qwen3-vl:32b-instruct + gemma4:31b']['r_uneinig'], 2)
        text = (d / 'auswertung.txt').read_text()
        self.assertIn('Offene richtige Zeilen: bestätigt 2 von 2', text)
        self.assertIn('#2 19,99 € · Leser: B ✓ „Bratpfanne', text)
        self.assertEqual(json.loads((self.state / 'rig' / 'status.json').read_text())['zustand'], 'fertig')
        self.assertFalse((self.state / 'rig' / 'plan.json').exists())   # die Bildprüfungs-Messung bleibt unberührt
        # Neustart: Seitenbilder und Antworten bleiben, keine Seite wird erneut gefragt
        self.assertTrue(self.run_main())
        self.assertEqual(len(self.fake.chats), 2)

    def test_page_image_has_magenta_prices_and_blue_descriptions(self):
        with fitz.open(next((self.state / 'archiv').rglob('*.pdf'))) as doc:
            page = doc[0]
            from angebote.pdfleser import read_document
            result = read_document(doc, [1], 'TEST', preisfelder=True)['seiten'][0]
            prices, texts, rows = SB.items(result, page.rect.height)
            self.assertEqual(sorted(p['cents'] for p in prices), [199, 1999, 2499])
            pix = fitz.Pixmap(SB.render(fitz, page, prices, texts, edge=400))
        samples, n = pix.samples, pix.n
        colors = [tuple(samples[i:i + 3]) for i in range(0, len(samples), n * 3)]
        self.assertTrue(any(r > 200 and g < 80 and b > 200 for r, g, b in colors))   # Magenta
        self.assertTrue(any(r < 60 and 40 < g < 140 and b > 200 for r, g, b in colors))   # Blau


if __name__ == '__main__':
    unittest.main()
