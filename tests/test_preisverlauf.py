"""Preisverlauf aus der Datenbank, Prüfprotokoll der nicht bestätigten Zeilen, gleiche Abgleichdateien wie Home Assistant."""
import datetime
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from angebote import preisverlauf  # noqa: E402
from angebote.wochentabelle import ohne_artikel, tier, to_html  # noqa: E402


def zeile(db, key, woche, haendler, artikel, preis, gp, von, bis, status='bestaetigt'):
    db.execute("INSERT INTO angebote(schluessel,woche,haendler,artikel,preis_cent,grundpreis_cent,grundpreis_einheit,status,quelle,"
               "gueltig_von,gueltig_bis) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (key, woche, haendler, artikel, preis, gp, 'kg' if gp else None, status, 'prospekt_pdf', von, bis))


class Preisverlauf(unittest.TestCase):
    def test_cheapest_per_week_by_unit_price_and_best_so_far(self):
        import datenbank
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with datenbank.connect(state) as db:
                zeile(db, 'a', '2026-KW47', 'LIDL', 'Meggle Feine Butter', 166, 664, '2026-11-16', '2026-11-21')
                zeile(db, 'b', '2026-KW49', 'ALDI_NORD', 'Deutsche Markenbutter', 219, 876, '2026-11-30', '2026-12-05')
                zeile(db, 'c', '2026-KW49', 'PENNY', 'Kerrygold Original Irische Butter', 249, 996, '2026-11-30', '2026-12-05')
                zeile(db, 'd', '2026-KW49', 'REWE', 'Erdnussbutter Crunchy', 199, 568, '2026-11-30', '2026-12-05')
                zeile(db, 'e', '2026-KW49', 'REWE', 'Buttermilch', 69, 138, '2026-11-30', '2026-12-05')
            v = preisverlauf.verlauf(preisverlauf.angebote_aus_db(state), heute=datetime.date(2026, 12, 1))
            butter = v['Butter']
            self.assertEqual([w['woche'] for w in butter['wochen']], ['2026-KW49', '2026-KW47'])
            self.assertEqual(butter['wochen'][0]['artikel'], 'Deutsche Markenbutter')   # günstigster Grundpreis der Woche
            self.assertEqual(butter['bestes']['preis'], 166)
            self.assertEqual(butter['aktuell']['preis'], 219)
            alle = {w['artikel'] for w in butter['wochen']} | {butter['bestes']['artikel']}
            self.assertFalse(any('Erdnuss' in a or 'milch' in a for a in alle))   # Erdnussbutter, Buttermilch gehören nicht dazu
            self.assertGreater(preisverlauf.schreiben(state, heute=datetime.date(2026, 12, 1)), 0)
            page = (state / 'preisverlauf.html').read_text()
            self.assertIn('Meggle Feine Butter', page)
            self.assertIn('Kerrygold', page)   # freie Suche nach Marken

    def test_history_by_calendar_week_with_gaps_and_without_duplicates(self):
        import datenbank
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with datenbank.connect(state) as db:
                zeile(db, 'a', '2026-KW47', 'LIDL', 'Meggle Feine Butter', 166, 664, '2026-11-16', '2026-11-21')
                zeile(db, 'b', '2026-KW48', 'ALDI_NORD', 'Vollmilch 3,5 %', 99, 99, '2026-11-23', '2026-11-28')
                zeile(db, 'c', '2026-KW49', 'PENNY', 'Kerrygold Original Irische Butter', 249, 996, '2026-11-30', '2026-12-05')
                zeile(db, 'd', '2026-KW49', 'PENNY', 'Kerrygold Original Irische Butter', 249, 996, '2026-11-30', '2026-12-05')
            v = preisverlauf.verlauf(preisverlauf.angebote_aus_db(state), heute=datetime.date(2026, 12, 1))
            wochen = v['Butter']['wochen']
            self.assertEqual([w['woche'] for w in wochen], ['2026-KW49', '2026-KW48', '2026-KW47'])
            self.assertTrue(wochen[1].get('leer'))                                  # KW 48: kein Butterangebot
            self.assertEqual(preisverlauf.wochen_text('2026-KW49'), 'KW 49 · 30.11.–05.12.2026')
            preisverlauf.schreiben(state, heute=datetime.date(2026, 12, 1))
            page = (state / 'preisverlauf.html').read_text()
            self.assertIn('KW 49 · 30.11.–05.12.2026', page)
            self.assertIn('kein Angebot', page)
            alle = json.loads(page.split(', A=', 1)[1].split(', W=', 1)[0])
            self.assertEqual(sum(1 for x in alle if 'Kerrygold' in x['a']), 1)      # doppelt erfasst, einmal gelistet
            # Suchbegriffe vom Rig zählen auch im Preisverlauf: „Kerrygold“ ohne das Wort Butter
            from angebote import rig
            with datenbank.connect(state) as db:
                zeile(db, 'e', '2026-KW48', 'NETTO', 'Kerrygold', 199, 796, '2026-11-23', '2026-11-28')
            (state / 'rig').mkdir(exist_ok=True)
            (state / 'rig' / 'suchbegriffe.json').write_text(json.dumps({rig._tag_key({'artikel': 'Kerrygold', 'beschreibung': ''}): ['Butter']}))
            v = preisverlauf.verlauf(preisverlauf.angebote_aus_db(state), heute=datetime.date(2026, 12, 1))
            self.assertEqual(v['Butter']['wochen'][1]['artikel'], 'Kerrygold')

    def test_reference_prices_only_from_the_product_itself(self):
        import datenbank
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with datenbank.connect(state) as db:
                def z(key, artikel, preis, gp, streich=None, einheit='kg'):
                    db.execute("INSERT INTO angebote(schluessel,woche,haendler,artikel,preis_cent,grundpreis_cent,grundpreis_einheit,"
                               "streichpreis_cent,status,quelle) VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (key, '2026-KW49', 'LIDL', artikel, preis, gp, einheit, streich, 'bestaetigt', 'prospekt_pdf'))
                z('a', 'Zwiebeln', 149, 149)
                z('b', 'Speisezwiebeln, aus Norddeutschland', 199, 99, 249)
                z('c', 'Frisches Hähnchen-Gyros mit Zwiebeln', 399, 748)            # etwas mit Zwiebeln: zählt nicht
                z('d', 'Mini-Roma-Rispentomaten', 222, 740)
                z('e', 'Romatomaten', 199, 265)
                z('f', 'Mini Pflaumen Tomaten', 149, 596, 4900)                    # „statt 49,00“: Lesefehler
                z('g', 'Tomaten, gestreift', 299, 9999)                            # Ausreißer
                z('h', 'Kerrygold Butter', 199, 796)                               # nur ein Angebot: kein Richtpreis
            liste = preisverlauf.preisliste(preisverlauf.angebote_aus_db(state))
            self.assertEqual(liste['Zwiebeln']['anzahl'], 2)
            self.assertEqual(liste['Zwiebeln']['angebot'], 124)                     # Median 0,99 / 1,49 €/kg
            self.assertEqual(liste['Zwiebeln']['normal'], None)                    # nur ein Normalpreis: Median aus einem
            self.assertEqual(liste['Tomaten']['anzahl'], 3)
            self.assertIsNone(liste['Tomaten']['normal'])
            self.assertNotIn('Butter', liste)
            self.assertEqual((liste['Zwiebeln']['wochen_vorher'], liste['Zwiebeln']['bestpreis_vorher']), (0, None))  # nur KW 49
            preisverlauf.schreiben(state, heute=datetime.date(2026, 12, 1))
            csv_text = (state / 'preisliste.csv').read_text(encoding='utf-8-sig')
            self.assertIn('Zwiebeln;kg;', csv_text)
        self.assertIn("'preisliste.csv'", (ROOT / 'core' / 'server.py').read_text())

    def test_best_price_of_earlier_weeks(self):
        import datenbank
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with datenbank.connect(state) as db:
                zeile(db, 'a', '2026-KW47', 'LIDL', 'Zwiebeln', 149, 149, '2026-11-16', '2026-11-21')
                zeile(db, 'b', '2026-KW48', 'ALDI_NORD', 'Speisezwiebeln', 99, 99, '2026-11-23', '2026-11-28')
                zeile(db, 'c', '2026-KW49', 'PENNY', 'Zwiebeln', 79, 79, '2026-11-30', '2026-12-05')
            liste = preisverlauf.preisliste(preisverlauf.angebote_aus_db(state))
            self.assertEqual((liste['Zwiebeln']['bestpreis_vorher'], liste['Zwiebeln']['wochen_vorher']), (99, 2))

    def test_server_serves_price_history(self):
        self.assertIn("'preisverlauf.html'", (ROOT / 'core' / 'server.py').read_text())

    @unittest.skipUnless((ROOT / 'custom_components').is_dir(), 'Integration liegt nicht im Pi-Paket (nur im Repository)')
    def test_matching_files_identical_to_home_assistant_integration(self):
        for name in ('abgleich.py', 'angebotsdatei.py', 'begriffe.json'):
            a = (ROOT / 'angebote' / 'einkauf' / name).read_bytes()
            b = (ROOT / 'custom_components' / 'angebote_wunschliste' / name).read_bytes()
            self.assertEqual(hashlib.sha256(a).hexdigest(), hashlib.sha256(b).hexdigest(), name)


class Pruefprotokoll(unittest.TestCase):
    def test_rows_without_article_name_are_hidden(self):
        for junk in ('1,00 € Rabatt2)', 'Ø: ca. 24 cm, ca. 7 L', '4 x je 150 -180-g-Dose (1 kg = 7.50 -9.00)', ''):
            self.assertTrue(ohne_artikel(junk), junk)
        for real in ('Öl', 'Eier', 'Telefon', "M&M'S Peanut", 'FRICO Gouda jung'):
            self.assertFalse(ohne_artikel(real), real)
        self.assertEqual(tier({'status': 'unsicher', 'gruende': ['zuordnung_knapp'], 'artikel': '1,00 € Rabatt2)'}), 'nein')

    def test_html_lists_reasons_for_unconfirmed_rows(self):
        base = {'haendler': 'PENNY', 'seite': 43, 'beschreibung': '', 'variante': None, 'preis_cent': 1499, 'app_preis_cent': None,
                'streichpreis_cent': None, 'grundpreis': [], 'gueltig_von': '2026-11-30', 'gueltig_bis': '2026-12-05', 'pruefungen': []}
        rows = [dict(base, artikel='Original-Tamagotchi', status='unsicher', gruende=['zuordnung_knapp'],
                     bildpruefung='4 von 6 Antworten bestätigen, 2 widersprechen'),
                dict(base, artikel='1,00 € Rabatt2)', status='unsicher', gruende=['zuordnung_knapp']),
                dict(base, artikel='Butter', status='bestaetigt', gruende=[])]
        page = to_html(rows, [], {})
        self.assertIn('Warum nicht bestätigt? (2 Zeilen: 1 ausgeblendet, 1 bitte prüfen)', page)
        self.assertIn('Zuordnung nicht eindeutig', page)
        self.assertIn('kein Artikelname erkannt', page)
        self.assertIn('4 von 6 Antworten bestätigen', page)
        self.assertIn('preisverlauf.html', page)


if __name__ == '__main__':
    unittest.main()
