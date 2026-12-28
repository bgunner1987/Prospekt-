"""PDF-Angebotsleser: künstliche Prospektseiten mit bekannten Angeboten (Textebene wie bei echten PDFs)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover - auf dem Pi über die private PDF-Laufzeit vorhanden
    fitz = None

from angebote import pdfleser as L


def page_with(items, width=600, height=800):
    """items: (x, y, text, size, bold)"""
    doc = fitz.open()
    page = doc.new_page(width=width, height=height)
    for x, y, text, size, bold in items:
        page.insert_text((x, y), text, fontsize=size, fontname='hebo' if bold else 'helv')
    return doc


def offers(doc, pages=(1,)):
    return [o for s in L.read_document(doc, list(pages), 'TEST')['seiten'] for o in s['angebote']]


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class PreisSchrift(unittest.TestCase):
    def test_euro_and_superscript_cents(self):
        doc = page_with([(100, 200, '1.', 40, True), (133, 182, '49', 26, True)])
        prices = L.big_prices(L.read_spans(doc[0]), 8.0, [])
        self.assertEqual([p['cents'] for p in prices], [149])

    def test_edeka_cents_above_the_dot(self):
        # Euro groß, Cent klein über dem Punkt: x-Reihenfolge "0", "59", "." darf nicht stören
        doc = page_with([(100, 200, '0', 64, True), (140, 165, '59', 34, True), (138, 200, '.', 34, True)])
        prices = L.big_prices(L.read_spans(doc[0]), 8.0, [])
        self.assertEqual([p['cents'] for p in prices], [59])

    def test_whole_euro_and_dash(self):
        doc = page_with([(100, 200, '229.-', 40, True), (300, 200, '4. 99*', 40, True)])
        prices = sorted(p['cents'] for p in L.big_prices(L.read_spans(doc[0]), 8.0, []))
        self.assertEqual(prices, [499, 22900])


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class Zuordnung(unittest.TestCase):
    def grid(self):
        items = []
        for col, (name, qty, unit, euro) in enumerate([('Skyr Natur', '500 g', '1 kg = 2,22', '1.11'),
                                                        ('Quark Magerstufe', '500 g', '1 kg = 1,76', '0.88'),
                                                        ('Pasta', '500 g', '1 kg = 1,18', '0.59')]):
            x = 30 + col * 190
            items += [(x, 100, name, 9, True), (x, 112, 'versch. Sorten', 8, False), (x, 124, qty, 8, False),
                      (x, 136, unit, 8, False), (x + 70, 175, euro, 30, True)]
        return page_with(items)

    def test_arithmetic_confirms_each_offer(self):
        result = {o['name'].split()[0]: o for o in offers(self.grid())}
        self.assertEqual({k: v['preis_cent'] for k, v in result.items()}, {'Skyr': 111, 'Quark': 88, 'Pasta': 59})
        for o in result.values():
            self.assertEqual(o['status'], 'bestaetigt', o)
            self.assertIn('rechenprobe', o['pruefungen'])

    def test_contradicting_unit_price_is_never_confirmed(self):
        doc = page_with([(30, 100, 'Skyr Natur', 9, True), (30, 112, '500 g', 8, False), (30, 124, '1 kg = 9,99', 8, False),
                         (100, 165, '1.11', 30, True)])
        (o,) = offers(doc)
        self.assertEqual(o['status'], 'unsicher')
        self.assertIn('rechenprobe_widerspricht', o['gruende'])

    def test_dates_are_no_prices(self):
        doc = page_with([(30, 40, 'Ab Mo. 23.11.', 9, True), (30, 100, 'Skyr Natur', 9, True), (30, 112, '500 g', 8, False),
                         (30, 124, '1 kg = 2,22', 8, False), (100, 165, '1.11', 30, True)])
        self.assertEqual([o['preis_cent'] for o in offers(doc)], [111])


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class Sonderfaelle(unittest.TestCase):
    def test_ab_price_with_variant_prices_in_text(self):
        doc = page_with([(30, 100, 'Kochgeschirr', 9, True), (30, 112, 'Geschmiedeter Stahl', 8, False),
                         (30, 124, '• Pfanne, Ø ca. 20 cm, je Stück 9.99', 8, False),
                         (30, 136, '• Pfanne, Ø ca. 24 cm, je Stück 12.99', 8, False),
                         (30, 148, '• Pfanne, Ø ca. 28 cm, je Stück 14.99', 8, False),
                         (230, 120, 'ab', 9, True), (250, 140, '9.99', 30, True)])
        (o,) = offers(doc)
        self.assertEqual(o['preis_art'], 'ab')
        self.assertEqual([v['cents'] for v in o['varianten']], [999, 1299, 1499])
        self.assertIn('ab_preis_gleich_guenstigster_variante', o['pruefungen'])
        self.assertTrue(all('Pfanne' in v['variante'] for v in o['varianten']))

    def test_price_without_app_in_text_makes_big_price_the_app_price(self):
        doc = page_with([(30, 100, 'MÜLLER Milchreis', 9, True), (30, 112, 'je 200 g (1 kg = 1.95)', 8, False),
                         (30, 124, 'ohne PENNY App 0.99', 8, False), (30, 136, '(1 kg = 4.95)', 8, False),
                         (180, 150, '0.39', 30, True)])
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['app_preis_cent']), (99, 39))

    def test_items_with_own_prices_next_to_shared_description(self):
        # Kaufland: Einzelartikel mit eigenem Preis im Text, gemeinsamer Text "Taschen" am ab-Preis
        doc = page_with([(30, 100, 'Schultertasche', 7, True), (30, 108, 'ca. 4,7 l', 7, False), (30, 116, 'je 7.99*', 8, True),
                         (200, 100, 'Gymbag', 7, True), (200, 108, 'ca. 10 l', 7, False), (200, 116, 'je 4.99*', 8, True),
                         (380, 200, 'Taschen', 7, True), (380, 208, 'aus Polyester', 7, False), (470, 200, 'ab', 8, True),
                         (470, 225, '4.99', 30, True)])
        names = {o['name']: o['preis_cent'] for o in offers(doc)}
        self.assertEqual(names.get('Schultertasche ca. 4,7 l'), 799)
        self.assertEqual(names.get('Gymbag ca. 10 l'), 499)


if __name__ == '__main__':
    unittest.main()


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class Wochentabelle(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_table_csv_html_and_database(self):
        import json
        doc = page_with([(30, 100, 'Skyr Natur', 9, True), (30, 112, '500 g', 8, False), (30, 124, '1 kg = 2,22', 8, False),
                         (100, 165, '1.11', 30, True), (300, 100, 'Weihnachtswichtel', 9, True), (300, 112, 'je Stück', 8, False),
                         (380, 165, '4.99', 30, True)])
        image_only = fitz.open()
        image_only.new_page()
        pdf, empty = self.state / 'p.pdf', self.state / 'leer.pdf'
        doc.save(pdf)
        image_only.save(empty)
        plan = {'plan_id': 'x', 'week': '2026-KW48', 'pages': [
            {'retailer': 'PENNY', 'pdf_path': str(pdf), 'pdf_page_1based': 1, 'pdf_sha256': 'a' * 64, 'valid_from': '2026-11-23', 'valid_to': '2026-11-28'},
            {'retailer': 'LIDL', 'pdf_path': str(empty), 'pdf_page_1based': 1, 'pdf_sha256': 'b' * 64}]}
        (self.state / 'selected-sources-plan.json').write_text(json.dumps(plan))
        from angebote.wochentabelle import build
        summary = build(self.state, fitz)
        self.assertEqual(summary['artikel'], 2)
        # Skyr per Rechenprobe bestätigt; der Wichtel (je Stück, kein Grundpreis) nur über die Lage -> wahrscheinlich
        self.assertEqual((summary['bestaetigt'], summary['wahrscheinlich']), (1, 1))
        data = json.loads((self.state / 'angebotstabelle.json').read_text())
        skyr = next(r for r in data['angebote'] if r['artikel'].startswith('Skyr'))
        self.assertEqual((skyr['preis_cent'], skyr['grundpreis_einheit']), (111, 'kg'))
        self.assertTrue(any('ohne Textebene' in o['grund'] and o['haendler'] == 'LIDL' for o in data['offen_fuer_bildpruefung']))
        csv_text = (self.state / 'angebotstabelle.csv').read_text(encoding='utf-8-sig')
        self.assertIn('Skyr Natur', csv_text)
        self.assertIn('1,11', csv_text)
        self.assertIn('2,22 €/kg', csv_text)
        page = (self.state / 'angebotstabelle.html').read_text()
        self.assertIn('2 Angebote', page)  # nur verlässliche Zeilen, keine Abschnitte "unsicher"/"offen"
        self.assertNotIn('Unsicher', page)
        # 0.9.9: Unsichere Zeilen ohne klaren Widerspruch erscheinen mit „bitte prüfen“ hinter dem Artikel
        data['angebote'][0]['status'] = 'unsicher'
        from angebote.wochentabelle import write_outputs
        write_outputs(self.state, data)
        csv_text = (self.state / 'angebotstabelle.csv').read_text(encoding='utf-8-sig')
        self.assertIn(data['angebote'][0]['artikel'] + ' – bitte prüfen', csv_text)
        self.assertIn('bitte prüfen', (self.state / 'angebotstabelle.html').read_text())
        # Vermutlich falsch (beide Bildmodelle sehen einen anderen Artikel): weder Tabelle noch CSV, nur Diagnose-CSV
        data['angebote'][0]['gruende'] = ['bildpruefung_anderer_artikel']
        write_outputs(self.state, data)
        self.assertNotIn(data['angebote'][0]['artikel'][:12], (self.state / 'angebotstabelle.csv').read_text(encoding='utf-8-sig'))
        self.assertIn(data['angebote'][0]['artikel'][:12], (self.state / 'angebotstabelle-alle.csv').read_text(encoding='utf-8-sig'))
        build(self.state, fitz)
        import datenbank
        with datenbank.connect(self.state) as db:
            got = {r['artikel'][:10]: (r['preis_cent'], r['status'], r['quelle']) for r in db.execute('SELECT * FROM angebote')}
        self.assertEqual(got['Skyr Natur'], (111, 'bestaetigt', 'prospekt_pdf'))
        self.assertEqual(got['Weihnachts'][1], 'offen')
        # Ein zweiter Lauf derselben Seite ersetzt die Zeilen statt sie zu verdoppeln
        build(self.state, fitz)
        with datenbank.connect(self.state) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM angebote WHERE quelle='prospekt_pdf'").fetchone()[0], 2)


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class FundeAusDerPiTabelle(unittest.TestCase):
    """Fehlerbilder aus der ersten echten Pi-Tabelle (0.8.0, KW48)."""

    def test_struck_old_price_in_badge_is_not_part_of_main_price(self):
        # EDEKA S. 28: viel Kleingedrucktes -> kleine Grundschrift; "4.79" (15 pt) neben "2" "." "29" darf nicht verschmelzen
        items = [(30, 100, 'Frosta Pfannengerichte', 9, True), (30, 112, '400 - 500 g', 8, False), (30, 124, '1 kg = 5,72 - 4,58', 8, False),
                 (100, 200, '2', 64, True), (125, 195, '.', 34, True), (128, 172, '29', 34, True), (140, 200, '4.79', 15, True)]
        items += [(20, 700 + i * 8, 'Kleingedrucktes ' * 8, 5, False) for i in range(12)]
        (o,) = offers(page_with(items))
        self.assertEqual((o['preis_cent'], o['streichpreis_cent']), (229, 479))

    def test_diagonal_strike_marks_old_price(self):
        # 0.9.31, REWE KW52 S. 30: alter Preis „8.99“ schräg rot durchgestrichen über „Aktion 7.99“. Bisher galten beide als
        # Angebote; die Leuchte bekam 8,99, und die 7,99 wanderte zu den Karaffen daneben.
        def page(strike):
            doc = page_with([(30, 100, 'Hedura Akku-Wandleuchte', 9, True), (30, 112, 'je St.', 8, False),
                             (150, 60, '8.99', 25, True), (140, 110, 'Aktion', 13, True), (140, 160, '7.99', 41, True),
                             (330, 100, 'sodastream Glas-Karaffen', 9, True), (330, 112, 'je Pckg.', 8, False),
                             (450, 160, '17.99', 41, True)])
            if strike:
                doc[0].draw_line((142, 62), (210, 40), color=(.8, .08, .09), width=1.5)
            return doc
        self.assertEqual(sorted(o['preis_cent'] for o in offers(page(False))), [799, 899, 1799])   # ohne Linie: zwei Preise
        got = {o['name'].split()[0]: (o['preis_cent'], o.get('streichpreis_cent')) for o in offers(page(True))}
        self.assertEqual(got, {'Hedura': (799, 899), 'sodastream': (1799, None)})

    def test_diagonal_line_beside_a_price_is_no_strike(self):
        segs = [(100, 160, 50, 100, 60, 160, 40)]                    # schräge Linie oberhalb des Betrags
        self.assertFalse(L.is_struck([110, 55, 150, 80], segs))
        self.assertTrue(L.is_struck([110, 40, 150, 62], segs))
        self.assertFalse(L.is_struck([110, 40, 130, 62], [(40, 300, 51, 40, 60, 300, 40)]))   # viel länger als der Betrag

    def test_imprint_is_no_description(self):
        for text in ('REWE Markt GmbH, Domstr. 20 in 50668 Köln, Namen und Anschrift der Partnermärkte findest du unter',
                     'Unser Unternehmen ist Bio-zertifiziert durch DE-ÖKO-006.',
                     'Vertragspartner: Vodafone GmbH („Vodafone“; Ferdinand-Braun-Platz 1, 40549 Düsseldorf'):
            self.assertTrue(L.LEGAL.search(text), text)
        for text in ('Tupperware Gefrierdosen-Set 2x ca. 400 ml je Set', 'Kerrygold Original Irische Butter 250 g'):
            self.assertFalse(L.LEGAL.search(text), text)

    def test_multibuy_hint_is_no_item(self):
        doc = page_with([(30, 100, 'BÄCKERKRÖNUNG Karottenkrüstchen', 9, True), (30, 112, 'je 3 Stück', 8, False),
                         (30, 124, 'Einzelpreis', 8, False), (30, 136, 'je Stück 0.49', 8, False),
                         (30, 160, '3 KAUFEN', 12, True), (30, 172, 'ENTSPRICHT 0.33 JE STÜCK', 7, True),
                         (170, 160, '1.00', 30, True)])
        result = offers(doc)
        self.assertEqual([(o['preis_cent'], o['name'].split()[0]) for o in result], [(100, 'BÄCKERKRÖNUNG')])

    def test_superscript_in_unit_is_no_app_footnote(self):
        # ALDI: "Rolle (m² = 0.28)" neben dem Preis; Fußnote "2 x sehr gut … App Bonus" ist keine App-Fußnote
        doc = page_with([(30, 100, 'HOME CREATION', 8, False), (30, 114, 'Geschenkpapier', 12, True),
                         (30, 126, 'Rolle (m', 8, False), (62, 123, '2', 4.7, False), (64, 126, ' = 0.28)', 8, False),
                         (90, 150, '0.99', 30, True), (20, 790, '2 x sehr gut (937 Punkte). 3. App Bonus für Jahres-Paket', 5, False)])
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['app_preis_cent']), (99, None))

    def test_quantity_badge_is_not_the_name(self):
        doc = page_with([(30, 90, '240 g', 19, True), (30, 104, 'CURRYSTAR', 10, False), (30, 120, 'Currywurst XXL', 15, False),
                         (30, 132, 'Rostbratwurst; 240-g-Packung (kg = 6.21)', 8, False), (200, 140, '1.49', 30, True)])
        (o,) = offers(doc)
        self.assertTrue(o['name'].startswith('CURRYSTAR'), o['name'])
        self.assertIn('rechenprobe', o['pruefungen'])

    def test_lidl_plus_label_belongs_to_the_price_below(self):
        doc = page_with([(30, 100, 'SILVERCREST', 9, True), (30, 112, 'Gusseisen-Pizzaplatte', 9, True), (30, 124, 'Je Stück', 8, False),
                         (200, 70, '-35%', 14, True), (250, 70, '19.99', 8, False), (200, 100, '12.99', 22, True),
                         (200, 118, 'Mit Lidl Plus', 8, True), (200, 130, '-50%', 14, True), (200, 165, '9.99', 30, True)])
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['app_preis_cent'], o['streichpreis_cent']), (1299, 999, 1999))

    def test_repeated_badge_and_headline_are_no_descriptions(self):
        doc = page_with([(250, 60, 'Traditionelle Backkunst.', 22, True), (250, 84, 'Lecker und günstig', 18, True),
                         (30, 200, 'Romana Salatherzen', 8, True), (30, 210, 'Kl. I, je 2-Stück-Packung', 7, False),
                         (130, 170, '0.79', 22, True),
                         (30, 400, 'Aus Schleswig-Holstein', 7, True), (130, 420, '0.69', 22, True),
                         (30, 460, 'Deutscher Weißkohl', 8, True), (30, 470, 'Kl. I, je kg', 7, False),
                         (30, 600, 'Aus Schleswig-Holstein', 7, True), (130, 620, '0.99', 22, True),
                         (30, 660, 'Deutscher Wirsing', 8, True), (30, 670, 'Kl. I, je kg', 7, False)])
        names = {o['preis_cent']: o['name'] for o in offers(doc)}
        self.assertTrue(names[79].startswith('Romana'), names)
        self.assertTrue(names[69].startswith('Deutscher Weißkohl'), names)
        self.assertTrue(names[99].startswith('Deutscher Wirsing'), names)


class KauflandPostleitzahl(unittest.TestCase):
    def test_retailer_specific_postcode_is_accepted(self):
        from beschaffung import portale
        brochures = [{'haendler': 'Kaufland', 'plz': '21339', 'titel': 'Angebote ab 23.11.', 'url': 'u', 'gueltig_bis': '2099-01-01'}]
        self.assertEqual(portale.select_for_retailer(brochures, ['Kaufland'], {'21354'}), [])
        self.assertEqual(len(portale.select_for_retailer(brochures, ['Kaufland'], {'21354', '21339'})), 1)
        import json
        config = json.loads((ROOT / 'beschaffung/quellen.json').read_text())
        self.assertIn('21339', config['haendler']['KAUFLAND']['plz'])


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class FundeAusDerZweitenPiTabelle(unittest.TestCase):
    """Fehlerbilder aus der Pi-Tabelle 0.8.1 (KW48, 13 neue Seiten)."""

    def test_lidl_plus_with_normal_price_in_text(self):
        doc = page_with([(30, 100, 'MIRACEL', 9, True), (30, 112, 'WHIP', 9, True), (30, 124, 'Versch. Sorten.', 7, False),
                         (30, 134, 'Je 500 ml', 7, False), (30, 144, '1 l = 2.98', 7, False), (30, 154, 'Normalpreis:', 7, False),
                         (30, 164, '2.65; 1 kg = 5.30', 7, False), (140, 112, 'Mit Lidl Plus', 7, True), (140, 160, '1.49', 30, True),
                         # Nachbarangebot mit höherem Preis direkt daneben darf den App-Preis nicht übernehmen
                         (330, 100, 'MILBONA Milch', 9, True), (330, 112, 'Je 12x 1 l; 1 l = -.71', 7, False), (420, 160, '8.50', 30, True)])
        got = {o['name'].split()[0]: (o['preis_cent'], o['app_preis_cent']) for o in offers(doc)}
        self.assertEqual(got['MIRACEL'], (265, 149))
        self.assertEqual(got['MILBONA'], (850, None))

    def test_unit_price_list_is_no_normal_price(self):
        doc = page_with([(30, 100, 'NESTLÉ', 9, True), (30, 112, 'Cerealien', 9, True), (30, 124, 'Je 1/1,05 kg/900 g', 7, False),
                         (30, 134, '1 kg = 5.99/5.70/6.66', 7, False), (150, 110, 'UVP', 7, False), (150, 120, '6.99', 7, False),
                         (150, 160, '5.99', 30, True)])
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['app_preis_cent']), (599, None))

    def test_slash_lists_and_liter(self):
        self.assertTrue(L.arithmetic(249, 'Je 60/100 g 1 kg = 41.50/24.90'))
        self.assertTrue(L.arithmetic(299, '200 / 300 ml 1 L = 14,95 / 9,96'))
        self.assertTrue(L.arithmetic(1999, '0,7-L-Flasche (Liter = 28.56)'))
        self.assertFalse(L.arithmetic(2499, '0,7-L-Flasche (Liter = 28.56)'))

    def test_release_levels(self):
        self.assertEqual(L.freigabe(['rechenprobe', 'eindeutige_lage'], []), 'bestaetigt')
        self.assertEqual(L.freigabe(['eindeutige_lage', 'rabatt_passt'], []), 'wahrscheinlich')
        self.assertEqual(L.freigabe(['rechenprobe'], ['zuordnung_knapp']), 'unsicher')


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class FundeAusDerDrittenPiTabelle(unittest.TestCase):
    """Fehlerbilder aus der Pi-Tabelle 0.8.2 (KW48, 14 neue Seiten)."""

    def test_app_price_with_side_column_further_away(self):
        # PENNY Gourmetschinken: "ohne PENNY / App 1.89" steht 20 pt rechts neben der Beschreibung
        doc = page_with([(17, 370, 'MÜHLENHOF', 7.5, True), (17, 379, 'Gourmetschinken', 7.5, True), (17, 388, 'Hinterschinken, geräuchert,', 7.5, False),
                         (17, 397, 'je 150 g', 7.5, False), (17, 406, '(1 kg = 9.93)', 7.5, False),
                         (128, 390, 'ohne PENNY', 7.5, False), (128, 399, 'App 1.89', 7.5, False), (128, 408, '(1 kg = 12.60)', 7.5, False),
                         (200, 398, '1.49', 22, True)])
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['app_preis_cent']), (189, 149))

    def test_guard_when_app_hint_cannot_be_attached(self):
        # Hinweis "ohne PENNY App 1.89" nahe am Preis, aber nicht in der Beschreibung: nie "bestätigt"
        doc = page_with([(17, 370, 'MÜHLENHOF Gourmetschinken', 7.5, True), (17, 380, 'je 150 g (1 kg = 9.93)', 7.5, False),
                         (240, 360, 'ohne PENNY App 1.89', 7.5, False), (175, 398, '1.49', 22, True)])
        result = offers(doc)
        o = next(o for o in result if o['preis_cent'] in (149, 189))
        if o['app_preis_cent'] is None:
            self.assertNotEqual(o['status'], 'bestaetigt', o)

    def test_quantity_after_equals_sign_counts(self):
        self.assertTrue(L.arithmetic(188, 'je 6 St. = 117 - 129-g-Packg. (1 kg = 14.58 - 16.07)'))
        self.assertTrue(L.arithmetic(149, 'je 380 g, Abtropfgewicht = 150 g (1 kg = 9.93)'))

    def test_amount_directly_after_abbreviation(self):
        self.assertEqual([c for c, _, _ in L.money_values('je Pckg.7.99')], [799])
        self.assertEqual(L.money_values('1.999,00'), [])


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class FundeAusDerViertenPiTabelle(unittest.TestCase):
    """Fehlerbilder aus der Pi-Tabelle 0.8.3 (KW48, 18 neue Seiten)."""

    def test_xtra_unit_line_is_no_app_label(self):
        # Kaufland: "XTRA: (1 kg = 7.11)" gehört zum Nachbarartikel; das Olivenöl hat keinen Kartenpreis
        doc = page_with([(30, 100, 'K-CLASSIC', 8, True), (30, 110, 'Natives Olivenöl extra', 8, True),
                         (30, 120, 'je 750-ml-Fl. (1 l = 5.92)', 6, False), (150, 150, '5.99', 9, False), (100, 180, '4.44', 34, True),
                         (230, 175, 'XTRA: (1 kg = 7.11)', 6, False)])
        o = next(o for o in offers(doc) if 'Olivenöl' in o['name'])
        self.assertEqual((o['preis_cent'], o['app_preis_cent']), (444, None))

    def test_app_price_split_over_three_lines(self):
        # PENNY Pandoro: "ohne" / "PENNY" / "App 6.49" links neben dem App-Preis 5.99
        doc = page_with([(30, 100, 'DOUCEUR', 8, True), (30, 110, 'Pandoro', 8, True), (30, 120, 'Classico', 8, True), (30, 130, 'je 1 kg', 7, False),
                         (95, 112, 'ohne', 7, False), (95, 121, 'PENNY', 7, False), (95, 130, 'App 6.49', 7, False), (150, 130, '5.99', 26, True)])
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['app_preis_cent']), (649, 599))

    def test_price_after_je_quantity_is_item_price(self):
        line = {'text': 'je 230 g 5.49, UVP 6.99', 'box': [0, 0, 100, 10], 'prev_text': 'Bunter Teller*'}
        roles = {a['cents']: a['role'] for a in L.amount_roles(line, [])}
        self.assertEqual(roles, {549: 'artikelpreis', 699: 'streichpreis'})
        line = {'text': 'je 24 x 0,33/20 x 0,5-l-Fl.-Kasten', 'box': [0, 0, 100, 10]}
        self.assertNotIn('artikelpreis', [a['role'] for a in L.amount_roles(line, [])])

    def test_uppercase_slogan_is_no_description(self):
        doc = page_with([(330, 700, 'COMET', 7, True), (330, 708, 'Mega-Bengalmix', 7, True), (330, 716, 'je Packg.', 6, False),
                         (430, 715, '2.99', 22, True), (69, 740, '45 MILLIONEN 6.400 PRODUKT-', 9, True), (69, 750, 'KATEGORIEN PRODUKTE', 9, True)],
                        height=780)
        (o,) = offers(doc)
        self.assertTrue(o['name'].startswith('COMET'), o['name'])


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class FundeAusDerFuenftenPiTabelle(unittest.TestCase):
    """Fehlerbilder aus der Pi-Tabelle 0.8.4 (KW48, 16 neue Seiten)."""

    def test_two_columns_in_one_text_block_are_separated(self):
        # ALDI: "Gänsekeule" (rechts) und "Wildlachsfilet" (links) stehen in einem PDF-Textblock verzahnt
        doc = fitz.open()
        page = doc.new_page(width=480, height=800)
        text = [(255, 340, 'Gänsekeule', 13), (255, 356, 'Hafermast; HKL A;', 8), (29, 365, 'Wild', 13), (255, 366, '2 Stück; versch.', 8),
                (255, 376, 'Gewichte; z. B. 800 g', 8), (29, 380, 'lachsfilet', 13), (255, 386, '(kg = 24.99)', 8),
                (29, 396, 'in Blätterteig', 13), (29, 410, 'Mit Dillsauce oder', 8), (29, 420, 'Blattspinat; je', 8),
                (29, 430, '2 Stück; 300-g-', 8), (29, 440, 'Packung (kg = 9.97)', 8)]
        tw = fitz.TextWriter(page.rect)
        font = fitz.Font('helv')
        for x, y, t, size in text:
            tw.append((x, y), t, font=font, fontsize=size)
        tw.write_text(page)  # ein einziger Textblock wie im Original
        page.insert_text((150, 420), '2.99', fontsize=40)
        page.insert_text((360, 420), '19.99', fontsize=40)
        got = {o['preis_cent']: o['name'] + ' ' + o['beschreibung'] for o in offers(doc)}
        self.assertIn('Wild', got[299])
        self.assertNotIn('Gänsekeule', got[299])
        self.assertIn('Gänsekeule', got[1999])

    def test_date_without_trailing_dot_is_no_old_price(self):
        doc = page_with([(30, 100, 'DELUXE', 8, True), (30, 110, 'Macadamia', 8, True), (30, 120, 'Je 120/130 g', 7, False),
                         (30, 130, '1 kg = 24.92/23.00', 7, False), (100, 150, '2.99', 30, True), (175, 150, 'Ab So. 15.11', 7, False)])
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['streichpreis_cent']), (299, None))

    def test_app_only_price_with_rebate_gives_normal_price(self):
        # EDEKA: "APP-PREIS 0,40 € Rabatt 0.99" ohne gedruckten Normalpreis -> 1.39
        doc = page_with([(30, 100, 'Arla', 9, True), (30, 112, 'Kærgården', 9, True), (30, 124, 'versch. Sorten', 8, False), (30, 136, '200 g', 8, False),
                         (30, 170, 'APP-PREIS', 12, True), (30, 184, '0,40 EUR Rabatt', 8, True), (40, 220, '0.99', 30, True), (40, 240, '1 kg = 4,95', 6, False)])
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['app_preis_cent']), (139, 99))
        self.assertIn('normalpreis_aus_app_rabatt', o['pruefungen'])

    def test_date_with_unicode_minus(self):
        self.assertEqual(L.amount_roles({'text': 'Aktionszeitraum vom 9.11.−14.11.2026', 'box': [0, 0, 1, 1]}, []), [])


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class FundeAusDerSechstenPiTabelle(unittest.TestCase):
    """Fehlerbilder aus der Pi-Tabelle 0.8.5 (KW48, 17 neue Seiten)."""

    def test_thousands_separator_in_gram_quantities(self):
        # ALDI "2.000-g-Packung (kg = 5.00)" zu 9.99; PENNY "je 1.240 g (1 kg = 1.12)" zu 1.39
        self.assertTrue(L.arithmetic(999, 'grillfertig; 2.000-g-Packung (kg = 5.00)'))
        self.assertTrue(L.arithmetic(139, 'Mit Wild, je 1.240 g (1 kg = 1.12)'))
        self.assertTrue(L.arithmetic(229, 'je 1.5 kg (1 kg = 1.53)'))  # Dezimalpunkt bei kg bleibt

    def test_soft_hyphen_joins_without_space(self):
        lines = [{'text': 'Amaryllis', 'size': 10, 'bold': True, 'box': [30, 90, 80, 100]},
                 {'text': 'im Weih', 'size': 10, 'bold': True, 'box': [30, 102, 70, 112], 'soft': True},
                 {'text': 'nachtsglas', 'size': 10, 'bold': True, 'box': [30, 114, 80, 124]},
                 {'text': 'Je Stück', 'size': 8, 'bold': False, 'box': [30, 126, 70, 134]}]
        self.assertEqual(L.split_name(lines), ('Amaryllis im Weihnachtsglas', 'Je Stück'))

    def test_lowest_price_footnote_is_no_offer(self):
        lines = L.lines_of(L.read_spans(page_with([(10, 700, '*Gleichzeitig niedrigster Gesamtpreis der letzten 30 Tage: Junge Pute HKL A,', 5, False)])[0]), set())
        line = {'text': 'tiefgefroren, mit Innereien, 3,0 - 5,4 kg: 31.23 €', 'box': [10, 705, 120, 710], 'prev_text': lines[0]['text']}
        self.assertEqual([a['role'] for a in L.amount_roles(line, [])], ['hinweis'])

    def test_item_price_in_own_frame_below_description(self):
        # Kaufland: "-50% UVP 19.99" / "je 9.99*" als eigener Mini-Rahmen unter der Beschreibung
        doc = fitz.open()
        page = doc.new_page(width=480, height=800)
        for x, y, t, size in [(30, 100, 'LEIFHEIT', 7), (30, 108, 'Fensterwischer', 7), (30, 116, 'Bezug aus Mikrofaser,', 6), (30, 124, 'Breite ca. 32 cm', 6)]:
            page.insert_text((x, y), t, fontsize=size, fontname='hebo' if size == 7 else 'helv')
        page.insert_text((32, 140), '-50% UVP 19.99', fontsize=6)
        page.insert_text((30, 150), 'je9.99*', fontsize=6)
        (o,) = offers(doc)
        self.assertEqual((o['preis_cent'], o['streichpreis_cent']), (999, 1999))
        self.assertIn('Fensterwischer', o['name'])

    def test_short_picture_label_loses_against_description(self):
        doc = page_with([(30, 100, 'MÜHLENHOF', 8, True), (30, 110, 'Frische Chicken-Wings', 8, True), (30, 120, 'Gewürzt, Paprika,', 7, False),
                         (30, 130, 'je 1.000-g-Packung', 7, False), (150, 160, 'Geschnitten', 8, True), (150, 170, 'ideal als Schnitzel', 8, True),
                         (200, 135, '3.99', 30, True)])
        (o,) = offers(doc)
        self.assertIn('Chicken-Wings', o['name'])


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class FundeAusDerSiebtenPiTabelle(unittest.TestCase):
    """Fehlerbilder aus der Pi-Tabelle 0.9.1 (Prospekte ab 30.11.)."""

    def test_one_price_for_two_articles_confirmed_by_unit_prices(self):
        # ALDI: Orangen 1-kg-Netz (kg = 1.99) und Clementinen 750-g-Netz (kg = 2.65) teilen sich 1.99
        doc = page_with([(30, 100, 'Orangen', 10, True), (30, 112, 'Klasse 2; Spanien; 1-kg-Netz', 7, False), (30, 122, '(kg = 1.99)', 7, False),
                         (30, 180, 'Clementinen', 10, True), (30, 192, 'Klasse 2; Spanien; 750-g-Netz', 7, False), (30, 202, '(kg = 2.65)', 7, False),
                         (150, 200, '1.99', 30, True)])
        got = {o['name']: (o['preis_cent'], o['status']) for o in offers(doc)}
        self.assertEqual(got.get('Orangen'), (199, 'bestaetigt'))
        self.assertEqual(got.get('Clementinen'), (199, 'bestaetigt'))

    def test_coincidental_unit_price_match_is_not_a_shared_price(self):
        # REWE: Milchschnitte 5 x 28 g (1 kg = 14.21) ergibt zufällig 1.99 – den Preis des Mandeldrinks daneben
        doc = page_with([(30, 100, 'Alpro Mandeldrink', 10, True), (30, 112, 'Ungesüßt, je 1-l-Packg.', 7, False),
                         (150, 120, '1.99', 30, True),
                         (30, 180, 'Kinder Milchschnitte', 10, True), (30, 192, 'je 5 x 28-g-Pckg. (1 kg = 14.21)', 7, False)])
        rows = [o for o in offers(doc) if o['preis_cent'] == 199]
        self.assertEqual(len(rows), 1)
        self.assertNotIn('gemeinsamer_preis', rows[0]['pruefungen'])

    def test_badge_lines_are_no_product_names(self):
        lines = [{'text': 'Weitere', 'size': 9, 'bold': True, 'box': [30, 90, 60, 98]},
                 {'text': 'Varianten erhältlich', 'size': 9, 'bold': True, 'box': [30, 100, 90, 108]},
                 {'text': 'CRIVIT', 'size': 9, 'bold': True, 'box': [30, 112, 60, 120]},
                 {'text': 'Winter-Funktionsstrümpfe', 'size': 9, 'bold': True, 'box': [30, 122, 120, 130]},
                 {'text': 'Je Paar', 'size': 7, 'bold': False, 'box': [30, 132, 60, 138]}]
        name, details = L.split_name(lines)
        self.assertTrue(name.startswith('CRIVIT Winter-Funktionsstrümpfe'))
        self.assertTrue(L.BADGE_BLOCK.match('Im Aufsteller in der Filiale und an der Kasse erhältlich.'))
        self.assertTrue(L.BADGE_BLOCK.match('Gutes für alle.'))
        self.assertFalse(L.BADGE_BLOCK.match('Multimedia-Zubehör Versch. Modelle; Stück'))

    def test_second_size_below_price_becomes_variant(self):
        doc = page_with([(30, 100, 'GARDENLINE', 8, False), (30, 112, 'Nordmanntanne', 12, True), (30, 124, 'Pyramidal gewachsen; Stück', 7, False),
                         (30, 136, 'Ca. 150–175 cm hoch', 7, False), (30, 170, '16.99', 30, True),
                         (30, 182, 'Ca. 175–200 cm hoch', 7, False), (30, 214, '23.99', 30, True)])
        got = {o['preis_cent']: o['name'] for o in offers(doc)}
        self.assertIn('Nordmanntanne', got[1699] + ' ' + next(o['beschreibung'] for o in offers(doc) if o['preis_cent'] == 1699))
        self.assertIn('Nordmanntanne', got[2399] + ' ' + next(o['beschreibung'] for o in offers(doc) if o['preis_cent'] == 2399))
        self.assertIn('200 cm', got[2399])

    def test_price_without_text_does_not_displace_a_good_match(self):
        # Ablehnungsoption der Zuordnung: Ein Preis ohne eigenen Text (Grafik "ab 3.99") darf "Knusperlen 2.99" nicht auf einen fernen Text schieben
        doc = page_with([(30, 300, 'FERRERO Duplo', 8, True), (30, 310, 'Knusperlen', 8, True), (30, 320, 'je 97,5 g', 7, False),
                         (30, 360, '2.99', 30, True), (450, 60, '3.99', 30, True),
                         (30, 600, 'Ritter Sport Tanne', 8, True), (30, 610, 'je 115 g (1 kg = 34.70)', 7, False)], width=600, height=800)
        got = {o['preis_cent']: o['name'] for o in offers(doc)}
        self.assertIn('Knusperlen', got.get(299, ''))


@unittest.skipIf(fitz is None, 'PyMuPDF fehlt')
class FundeAusDerNeuntenPiTabelle(unittest.TestCase):
    """Ausgeblendete, aber richtige Zeilen der Pi-Tabelle 0.9.6 (Rig-Prüfung, 30.11.)."""

    def test_quantity_range_is_not_a_variant_price(self):
        # EDEKA Maggi: "für 0,75 - 1 L" ist eine Mengenspanne, kein Preis 0.75 (sonst ab_preis_passt_nicht_zu_varianten)
        doc = page_with([(30, 100, 'Maggi Guten Appetit-Suppe', 10, True), (30, 112, 'versch. Sorten, für 0,75 - 1 L', 7, False),
                         (30, 122, '1 L = 1,05 - 0,79', 7, False), (150, 130, '0.79', 30, True)])
        row = next(o for o in offers(doc) if o['preis_cent'] == 79)
        self.assertEqual(row['varianten'], [])
        self.assertEqual(row['status'], 'bestaetigt')

    def test_lidl_kg_price_is_a_unit_price(self):
        # Lidl, Ware nach Gewicht: "Ca. 500 g, kg-Preis = 5.98" ist der Grundpreis (Rechenprobe), keine Variante
        doc = page_with([(30, 100, 'Bergkäse am Stück', 10, True), (30, 112, 'Gekühlt. Ca. 500 g', 7, False),
                         (30, 122, 'kg-Preis = 5.98', 7, False), (150, 130, '2.99', 30, True)])
        row = next(o for o in offers(doc) if o['preis_cent'] == 299)
        self.assertEqual(row['varianten'], [])
        self.assertIn('rechenprobe', row['pruefungen'])
        self.assertAlmostEqual(row['grundpreis'][0][0], 5.98)

    def test_far_text_in_same_row_is_proposed_for_the_image_check(self):
        # PENNY Silikonartikel: Name links unten, Preis rechts unten, breites Bild dazwischen, keine Zuordnung gefunden
        block = lambda box, text: {'box': box, 'text': text, 'named': True, 'lines': []}  # noqa: E731
        group = lambda box: {'price': {'box': box, 'cents': 399}}  # noqa: E731
        blocks = [block([17, 753, 111, 800], 'Silikonartikel für Kinder • 6-teiliges Strohhalme-Set je Stück/Set'),
                  block([420, 600, 520, 640], 'LED-Lampe LAVA Tornado-Glitter')]
        self.assertEqual(L.row_partners([group([402, 757, 446, 784])], blocks, {}), {0: 0})
        # ein anderer Preis dazwischen: der nähere Preis bekommt den Text, der fernere nicht
        self.assertEqual(L.row_partners([group([402, 757, 446, 784]), group([200, 760, 240, 790])], blocks, {}), {1: 0})
        # Text schon vergeben: kein Vorschlag
        self.assertEqual(L.row_partners([group([402, 757, 446, 784])], blocks, {5: [blocks[0]]}), {})
