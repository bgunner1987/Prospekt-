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

    def test_offer_with_only_an_app_price_gets_no_number(self):
        # 0.9.33: Wochentabelle mit allen Seiten – Angebote ohne normalen Preis (nur App-/Kartenpreis) brachen den Seitenblick ab
        page = {'preisfelder': [{'cents': 299, 'box': [100, 100, 140, 120], 'gestrichen': False}],
                'angebote': [{'preis_cent': None, 'app_preis_cent': 199, 'preis_box': [100, 200, 140, 220], 'text_box': [10, 190, 90, 220],
                              'name': 'Kaffee', 'beschreibung': '', 'status': 'unsicher', 'kandidaten': [],
                              'preis_kandidaten': [{'cents': None, 'box': [100, 200, 140, 220]}]}],
                'beschreibungen_ohne_preis': []}
        prices, texts, rows = SB.items(page, 842)
        self.assertEqual([p['cents'] for p in prices], [299])
        self.assertEqual(rows, [])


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


QWEN, GEMMA = 'qwen3-vl:32b-instruct', 'gemma4:31b'


def synthetic(n_pages, wrong_reasons=('zuordnung_knapp',), wrong_other=False):
    """Seiten mit je zwei richtigen offenen Zeilen (A 1,00 €, B 2,00 €) und auf der letzten Seite eine falsche Zeile
    (C 3,00 € beim Werbespruch). Liefert die Zeilen, wie evaluate sie für _week_choice baut."""
    rows = []
    for i in range(n_pages):
        names = {'A': f'Artikel{i}a', 'B': f'Artikel{i}b', 'C': 'Riesenauswahl zum kleinen Preis'}
        refs = [{'name': names['A'], 'preis': 100}, {'name': names['B'], 'preis': 200}, {'name': f'Artikel{i}c', 'preis': 300}]
        zeilen = [{'code': 'A', 'nr': '1', 'preis_cent': 100, 'artikel': names['A'], 'beschreibung': '', 'status': 'unsicher',
                   'gruende': ['zuordnung_knapp']},
                  {'code': 'B', 'nr': '2', 'preis_cent': 200, 'artikel': names['B'], 'beschreibung': '', 'status': 'wahrscheinlich',
                   'gruende': []}]
        if i == n_pages - 1:
            zeilen.append({'code': 'C', 'nr': '3', 'preis_cent': 300, 'artikel': names['C'], 'beschreibung': '', 'status': 'unsicher',
                           'gruende': list(wrong_reasons)})
        info = {'haendler': 'TEST', 'seite': i + 1, 'texte': names, 'zeilen': zeilen}
        judge = SB._judge(refs)
        for r in zeilen:
            ok = r['code'] != 'C'
            rows.append({'tid': f's{i:03d}', 'row': r, 'ok': ok, 'open': True, 'judge': judge, 'info': info,
                         'sonntag': {'richtig': ok, 'ok': False, 'anders': wrong_other and not ok}})
    return rows


class Sonntagsregel(unittest.TestCase):
    """0.9.33: Der Seitenblick prüft sonntags nur mit, wenn er auf den Referenzseiten keine falsche Zeile zusätzlich bestätigt."""

    states = {QWEN: {'sekunden_je_antwort': 10.6}, GEMMA: {'sekunden_je_antwort': 83.1}}
    sunday = {'richtig': 1, 'je_zeile': True}

    def choose(self, rows, answer):
        return SB._week_choice(rows, [GEMMA, QWEN], answer, self.states, self.sunday)

    @staticmethod
    def reader(model, tid):
        return {'1': 'A', '2': 'B', '3': 'C'}   # jedes Modell nennt die Beschreibung des Lesers, auch bei der falschen Zeile

    def test_extra_wrong_confirmation_keeps_it_off(self):
        lines, week = self.choose(synthetic(80), self.reader)
        self.assertFalse(week['aktiv'])
        self.assertEqual(week['grund'], 'bestätigt 1 falsche Zeile(n) zusätzlich')
        self.assertIn('nicht geeignet: bestätigt 1 falsche Zeile(n) zusätzlich', '\n'.join(lines))

    def test_switched_on_when_one_model_rejects_the_wrong_row(self):
        def answer(model, tid):
            return {'1': 'A', '2': 'B', '3': 'X' if model == GEMMA else 'C'}
        lines, week = self.choose(synthetic(80), answer)
        self.assertTrue(week['aktiv'])
        self.assertEqual(week['modelle'], [QWEN, GEMMA])   # das schnellere Modell zuerst
        self.assertEqual(week['zusaetzlich_richtig'], 160)
        option = week['optionen'][0]
        self.assertEqual((option['gegenproben'], option['gegenproben_bestaetigt']), (160, 0))
        self.assertIn('Zeilen mit Bildprüfung: richtige bestätigt 160 von 160 (Sonntagsregel allein 0) · falsche bestätigt 0 von 1', '\n'.join(lines))

    def test_rows_the_week_never_gives_to_the_page_view_do_not_count(self):
        # wie PENNY „ab 1.99“ neben „Weihnachtsbaum-Deko … 2.99“ (21.12.): die Beschreibung nennt einen anderen Preis
        self.assertTrue(self.choose(synthetic(80, wrong_reasons=('ab_preis_passt_nicht_zu_varianten',)), self.reader)[1]['aktiv'])
        # die Bildprüfung sieht einhellig einen anderen Artikel: sonntags ausgeblendet, der Seitenblick bestätigt sie nicht
        self.assertTrue(self.choose(synthetic(80, wrong_other=True), self.reader)[1]['aktiv'])

    def test_needs_enough_counter_cases_and_a_per_row_measurement(self):
        def answer(model, tid):
            return {'1': 'A', '2': 'B', '3': 'X'}
        self.assertEqual(self.choose(synthetic(20), answer)[1]['grund'], f'nur 40 Gegenproben (mindestens {rig.MIN_COUNTER})')
        week = SB._week_choice(synthetic(80), [GEMMA, QWEN], answer, self.states, {'richtig': 1})
        self.assertEqual(week[1]['grund'], 'keine Bildprüfungs-Messung mit Urteil je Zeile zum Vergleich')

    def test_counter_cases_catch_a_model_that_pairs_neighbours(self):
        def answer(model, tid):
            return {'1': 'A', '2': 'A', '3': 'X'}   # gibt den Preis von B der Beschreibung A
        week = self.choose(synthetic(80), answer)[1]
        self.assertFalse(week['aktiv'])
        self.assertTrue(week['grund'].startswith('Gegenproben: 95-%-Obergrenze'))

    def test_setting_follows_the_measurement_unless_set_in_the_start_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            self.assertEqual(SB.weekly_setting(state, {}), ([], 'noch keine Seitenblick-Messung'))
            d = state / 'rig' / 'seitenblick'
            d.mkdir(parents=True)
            (d / 'auswertung.json').write_text(json.dumps({'woche': {'aktiv': True, 'modelle': [QWEN, GEMMA], 'grund': 'nach Messung'}}))
            self.assertEqual(SB.weekly_setting(state, {}), ([QWEN, GEMMA], 'nach Messung'))
            self.assertEqual(SB.weekly_setting(state, {'AF_RIG_SEITENBLICK_WOCHE': '0'})[0], [])
            (d / 'auswertung.json').write_text(json.dumps({'woche': {'aktiv': False, 'grund': 'kein Modellpaar geeignet'}}))
            self.assertEqual(SB.weekly_setting(state, {}), ([], 'kein Modellpaar geeignet'))
            self.assertEqual(SB.weekly_setting(state, {'AF_RIG_SEITENBLICK_WOCHE': '1'})[0], list(SB.MODELS))

    def test_candidates_are_rows_open_only_because_of_the_layout(self):
        row = {'status': 'unsicher', 'gruende': ['zuordnung_knapp'], 'preis_box': [1, 1, 2, 2], 'text_box': [1, 1, 2, 2], 'pdf_path': 'x.pdf'}
        self.assertTrue(SB.candidate(row))
        self.assertTrue(SB.candidate(dict(row, gruende=['zuordnung_knapp', 'bildpruefung_widerspricht'])))
        self.assertFalse(SB.candidate(dict(row, gruende=['zuordnung_knapp', 'bildpruefung_anderer_artikel'])))
        self.assertFalse(SB.candidate(dict(row, gruende=['ab_preis_passt_nicht_zu_varianten'])))
        self.assertFalse(SB.candidate(dict(row, status='bestaetigt', gruende=[])))
        self.assertFalse(SB.candidate(dict(row, variante='rot')))
        self.assertFalse(SB.candidate(dict(row, text_box=None)))


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class Woche(unittest.TestCase):
    """0.9.33: Seitenblick nach der Bildprüfung der Wochentabelle."""

    def setUp(self):
        from test_bildpruefung import flyer
        from test_rig import FakeOllama
        from angebote.wochentabelle import build
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        pdf = self.state / 'test.pdf'
        flyer(pdf)
        (self.state / 'selected-sources-plan.json').write_text(json.dumps({'plan_id': 't', 'pages': [
            {'retailer': 'TEST', 'pdf_path': str(pdf), 'pdf_page_1based': 1, 'valid_from': '2026-11-30', 'valid_to': '2026-12-05'}]}))
        self.build = lambda: build(self.state, fitz)
        self.build()
        self.fake = FakeOllama(models=[QWEN, GEMMA])
        self.right = answer_by_names({'1,99 €': 'Markenbutter', '19,99 €': 'Bratpfanne', '24,99 €': 'Kochtopf'})
        self.env = {'AF_RIG': self.fake.url, 'AF_RIG_SEITENBLICK_WOCHE': '1'}

    def tearDown(self):
        self.fake.close()
        self.tmp.cleanup()

    def rows(self):
        return {r['preis_cent']: r for r in json.loads((self.state / 'angebotstabelle.json').read_text())['angebote']}

    def test_both_models_confirm_the_open_rows_of_the_page(self):
        before = self.rows()
        self.assertTrue(SB.candidate(before[1999]) and SB.candidate(before[2499]))
        self.assertFalse(SB.candidate(before[199]))                     # Butter: Rechenprobe, schon bestätigt
        self.fake.picker = self.right
        summary = SB.weekly(self.state, fitz, env=self.env, say=lambda t: None)
        after = self.rows()
        for cents in (1999, 2499):
            self.assertEqual(after[cents]['status'], 'bestaetigt')
            self.assertIn('seitenblick', after[cents]['pruefungen'])
            self.assertEqual(after[cents]['gruende'], [])
        self.assertEqual([c['model'] for c in self.fake.chats], [QWEN, GEMMA])   # eine Seite, zwei Modelle
        self.assertEqual(self.fake.chats[0]['options']['num_ctx'], SB.NUM_CTX)
        sb = summary['bildpruefung']['seitenblick']
        self.assertEqual((sb['hochgestuft'], sb['gesamt'], sb['seiten'], sb['zeilen']), (2, 2, 1, 2))
        self.assertEqual(summary['bestaetigt'], 3)
        self.assertIn('Kochtopf', (self.state / 'angebotstabelle.csv').read_text(encoding='utf-8-sig'))
        self.assertFalse(rig.priority_active(self.state))
        # Neuer Lauf (Tabelle neu gebaut): alle Antworten aus dem Speicher
        self.build()
        SB.weekly(self.state, fitz, env=self.env, say=lambda t: None)
        self.assertEqual(len(self.fake.chats), 2)
        self.assertEqual(self.rows()[2499]['status'], 'bestaetigt')

    def test_a_row_needs_both_models(self):
        swapped = answer_by_names({'1,99 €': 'Markenbutter', '19,99 €': 'Kochtopf', '24,99 €': 'Bratpfanne'})
        self.fake.picker = lambda data: (self.right if data['model'] == QWEN else swapped)(data)
        summary = SB.weekly(self.state, fitz, env=self.env, say=lambda t: None)
        self.assertEqual(summary['bildpruefung']['seitenblick']['hochgestuft'], 0)
        self.assertNotEqual(self.rows()[1999]['status'], 'bestaetigt')

    def test_second_model_only_sees_pages_the_first_confirmed_something_on(self):
        self.fake.picker = answer_by_names({})   # erstes Modell: zu keinem Preis passt eine Beschreibung
        SB.weekly(self.state, fitz, env=self.env, say=lambda t: None)
        self.assertEqual([c['model'] for c in self.fake.chats], [QWEN])

    def test_off_without_measurement(self):
        self.assertIsNone(SB.weekly(self.state, fitz, env={'AF_RIG': self.fake.url}, say=lambda t: None))
        self.assertEqual(self.fake.chats, [])


if __name__ == '__main__':
    unittest.main()
