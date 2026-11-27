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
