"""Reine Logik: Namensabgleich, Datumserkennung, Titel und Ablageentscheidung."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pki import config, dates, decide, names  # noqa: E402

TODAY = dt.date(2024, 7, 1)


def cfg(**extra):
    value = config._merge(config.DEFAULTS, {'paperless_token': 'x' * 12, 'eigene_namen': ['Max Muster', 'Erika Muster'],
                                            'personen_tags': ['Ole'], **extra})
    config.validate(value)
    return value


def answer(**fields):
    base = {'analyse': '', 'korrespondent': '', 'korrespondent_sicherheit': 'hoch', 'dokumenttyp': '',
            'dokumenttyp_sicherheit': 'hoch', 'datum': '', 'datum_text': '', 'tags': [], 'titel': ''}
    base.update(fields)
    return decide.normalize(base)


CATS = {
    'correspondents': [{'id': 1, 'name': 'Stadtwerke Lüneburg'}, {'id': 2, 'name': 'Telekom Deutschland GmbH'},
                       {'id': 3, 'name': 'Sparkasse Lüneburg'}, {'id': 4, 'name': 'Sparkasse Harburg-Buxtehude'},
                       {'id': 5, 'name': 'AOK Niedersachsen'}, {'id': 6, 'name': 'Vodafone'}],
    'document_types': [{'id': 10, 'name': 'Rechnung', 'document_count': 50}, {'id': 11, 'name': 'Vertrag'},
                       {'id': 12, 'name': 'Bescheid'}],
    'tags': [{'id': 20, 'name': 'Posteingang', 'is_inbox_tag': True}, {'id': 21, 'name': 'Strom'},
             {'id': 22, 'name': 'Haus'}, {'id': 23, 'name': 'bezahlt'}, {'id': 24, 'name': 'Ole'},
             {'id': 25, 'name': 'Steuer'}, {'id': 26, 'name': 'GPT'}],
}

LETTER = """Stadtwerke Lüneburg GmbH · Am Sande 1 · 21335 Lüneburg
Herrn Max Muster
Heideweg 5
21337 Lüneburg
Lüneburg, 15.03.2024
Jahresabrechnung Strom 2023
Sehr geehrter Herr Muster, für den Zeitraum 01.01.2023 bis 31.12.2023 berechnen wir ...
Zahlbar bis 05.04.2024. Amtsgericht Lüneburg HRB 1234"""


class NameTests(unittest.TestCase):
    def test_legal_forms_and_case_do_not_matter(self):
        self.assertEqual(names.similarity('Stadtwerke Lüneburg GmbH', 'stadtwerke lueneburg'), 1.0)

    def test_short_and_long_company_names(self):
        self.assertGreaterEqual(names.similarity('Telekom', 'Telekom Deutschland GmbH'), 0.9)
        self.assertGreaterEqual(names.similarity('AOK', 'AOK Niedersachsen'), 0.9)
        self.assertGreaterEqual(names.similarity('Vodafcne', 'Vodafone'), 0.85)

    def test_different_organisations_stay_apart(self):
        self.assertLess(names.similarity('Stadtwerke Hamburg', 'Stadtwerke Lüneburg'), names.MATCH)
        self.assertLess(names.similarity('Volksbank Lüneburger Heide', 'Sparkasse Lüneburg'), 0.6)

    def test_resolve(self):
        rows = CATS['correspondents']
        self.assertEqual(names.resolve('Stadtwerke Lüneburg GmbH', rows)[1]['id'], 1)
        self.assertEqual(names.resolve('Telekom', rows)[1]['id'], 2)
        status, row, candidates = names.resolve('Sparkasse', rows)
        self.assertEqual(status, 'ambiguous')
        self.assertEqual({c['id'] for c in candidates}, {3, 4})
        self.assertEqual(names.resolve('Allianz', rows)[0], 'none')

    def test_terms_tolerate_plural_and_compounds(self):
        rows = [{'id': 1, 'name': 'Kontoauszüge'}, {'id': 2, 'name': 'Rechnung'}, {'id': 3, 'name': 'Verträge'}]
        self.assertEqual(names.resolve_term('Kontoauszug', rows)[1]['id'], 1)
        self.assertEqual(names.resolve_term('Rechnungen', rows)[1]['id'], 2)
        self.assertEqual(names.resolve_term('Vertrag', rows)[1]['id'], 3)
        self.assertEqual(names.resolve_term('Stromrechnung', rows, compound=True)[1]['id'], 2)
        self.assertEqual(names.resolve_term('Stromrechnung', rows)[0], 'none')
        self.assertEqual(names.resolve_term('Bescheid', rows)[0], 'none')

    def test_text_index_tolerates_ocr_noise(self):
        index = names.TextIndex('Stadtwerke Luneburg GmbH, Rechnung')
        self.assertTrue(index.contains_name('Stadtwerke Lüneburg'))
        self.assertFalse(index.contains_name('Stadtwerke Hamburg'))

    def test_mentioned_catalogue_entries(self):
        index = names.TextIndex(LETTER)
        found = [r['id'] for r in names.mentioned(CATS['correspondents'], index)]
        self.assertEqual(found[0], 1)
        self.assertNotIn(3, found)


class BudgetTests(unittest.TestCase):
    def test_number_heavy_documents_fit_into_the_context(self):
        from pki import prompt
        head = 'Telekom Deutschland GmbH, Landgrabenweg 151, 53227 Bonn\nRechnung vom 03.12.2026\n'
        table = ''.join(f'{d % 28 + 1:02d}.11.2026 12:{d % 60:02d} Verbindung 0151{1000000 + d} 2:{d % 60:02d} min 0,{d % 90 + 10} €\n'
                        for d in range(500))
        doc = {'id': 1, 'title': 'Scan', 'tags': []}
        system, user = prompt.build(doc, CATS, cfg(), text=head + table, examples=[], suggestions={}, candidates=[],
                                    tags=CATS['tags'], control='XYZ')
        self.assertLessEqual(prompt.tokens_estimate(system + user), 8192 - prompt.OUTPUT_RESERVE)
        self.assertIn('Telekom Deutschland GmbH', user)        # Briefkopf bleibt immer drin
        self.assertTrue(system.startswith('Kontrollwort: XYZ'))
        self.assertIn('Zeichen ausgelassen', user)

    def test_digits_count_as_full_tokens(self):
        from pki import prompt
        self.assertGreater(prompt.tokens_estimate('1234567890' * 10), 100)
        self.assertLess(prompt.tokens_estimate('Rechnungsbetrag ' * 10), 60)


class WindowTests(unittest.TestCase):
    def test_night_window(self):
        from pki import window
        at = lambda h, m: dt.datetime(2026, 12, 14, h, m)
        self.assertTrue(window.inside('01:55-04:15', at(2, 5)))
        self.assertFalse(window.inside('01:55-04:15', at(8, 30)))
        self.assertFalse(window.inside('01:55-04:15', at(4, 15)))
        self.assertTrue(window.inside('23:00-02:00', at(0, 30)))
        self.assertEqual(window.end('01:55-04:15', at(2, 5)), at(4, 15))
        self.assertIsNone(window.end('01:55-04:15', at(9, 0)))
        self.assertTrue(window.inside('', at(9, 0)))

    def test_window_is_german_time_although_the_pi_runs_on_gmt(self):
        from pki import window
        utc = lambda h, m: dt.datetime(2026, 12, 15, h, m, tzinfo=dt.timezone.utc)
        self.assertTrue(window.inside('01:55-04:15', utc(2, 0)))    # 03:00 deutscher Zeit
        self.assertFalse(window.inside('01:55-04:15', utc(3, 30)))  # 04:30 deutscher Zeit
        self.assertTrue(window.inside('01:55-04:15', utc(1, 30)))   # 02:30 deutscher Zeit
        summer = dt.datetime(2026, 7, 1, 1, 0, tzinfo=dt.timezone.utc)  # 03:00 Sommerzeit
        self.assertTrue(window.inside('01:55-04:15', summer))
        close = window.end('01:55-04:15', utc(2, 0))
        self.assertEqual((close.hour, close.minute), (4, 15))
        self.assertEqual(close.astimezone(dt.timezone.utc).hour, 3)


class DateTests(unittest.TestCase):
    def test_german_formats(self):
        text = 'Datum 15.03.2024, am 3.4.24, 2024-01-05, den 7. März 2024 und 8. MÄRZ 2024, 31.02.2024'
        found = dates.find_dates(text, TODAY)
        for value in ('2024-03-15', '2024-04-03', '2024-01-05', '2024-03-07', '2024-03-08'):
            self.assertIn(dt.date.fromisoformat(value), found)
        self.assertNotIn('2024-02-31', [d.isoformat() for d in found])

    def test_parse_and_plausible(self):
        self.assertEqual(dates.parse('2024-03-15'), dt.date(2024, 3, 15))
        self.assertEqual(dates.parse('15. März 2024', TODAY), dt.date(2024, 3, 15))
        self.assertFalse(dates.plausible(dt.date(2030, 1, 1), TODAY))


class TitleAndNameRules(unittest.TestCase):
    def test_generic_titles(self):
        for title in ('Scan_20240312_0001', 'doc00123', 'BRN3C2AF4_000123', '2024-03-12 13-45-11', 'IMG_4711', ''):
            self.assertTrue(decide.generic_title(title, None), title)
        self.assertTrue(decide.generic_title('Brief Bank', 'Brief Bank.pdf'))
        for title in ('Stromabrechnung 2023', 'Kfz-Versicherung Beitrag'):
            self.assertFalse(decide.generic_title(title, 'scan.pdf'), title)

    def test_recipient_is_not_a_correspondent(self):
        own = ['Max Muster', 'Erika Muster']
        for name in ('Max Muster', 'Herrn Max Muster', 'Familie Muster', 'Erika und Max Muster'):
            self.assertTrue(decide.own_name(name, own), name)
        self.assertFalse(decide.own_name('Muster GmbH', own))
        self.assertFalse(decide.own_name('Stadtwerke Lüneburg', own))


class PlanTests(unittest.TestCase):
    def plan(self, doc=None, text=LETTER, image=False, choose=None, **fields):
        doc = doc or {'id': 1, 'title': 'Scan_0001', 'tags': [20], 'correspondent': None, 'document_type': None,
                      'created': '2024-03-20', 'original_file_name': 'Scan_0001.pdf'}
        return decide.plan(doc, CATS, cfg(), answer(**fields), text, names.TextIndex(text), image_used=image,
                           choose=choose, today=TODAY)

    def test_typical_letter_is_filed_completely(self):
        plan = self.plan(korrespondent='Stadtwerke Lüneburg GmbH', dokumenttyp='Rechnung', datum='2024-03-15',
                         datum_text='15.03.2024', tags=['Strom', 'bezahlt'], titel='Jahresabrechnung Strom 2023')
        self.assertEqual((plan['korrespondent']['aktion'], plan['korrespondent']['id']), ('setzen', 1))
        self.assertEqual(plan['dokumenttyp']['id'], 10)
        self.assertEqual(plan['datum'], {'aktion': 'setzen', 'wert': '2024-03-15', 'grund': 'Im Text belegt (vorher: 2024-03-20).'})
        self.assertEqual(plan['titel']['wert'], 'Jahresabrechnung Strom 2023')
        self.assertEqual([t['name'] for t in plan['tags']['hinzu']], ['Strom'])
        self.assertEqual(plan['tags']['verworfen'][0][0], 'bezahlt')
        self.assertTrue(plan['vollstaendig'])

    def test_recipient_answer_keeps_inbox(self):
        plan = self.plan(korrespondent='Max Muster', dokumenttyp='Rechnung')
        self.assertEqual(plan['korrespondent']['aktion'], 'offen')
        self.assertIn('Empfänger', plan['korrespondent']['grund'])
        self.assertFalse(plan['vollstaendig'])

    def test_due_date_or_invented_date_is_not_set(self):
        self.assertEqual(self.plan(datum='2024-03-16')['datum']['aktion'], 'behalten')
        self.assertEqual(self.plan(datum='2024-04-05')['datum']['aktion'], 'setzen')  # steht im Text
        self.assertEqual(self.plan(datum='2031-01-01')['datum']['aktion'], 'behalten')

    def test_new_correspondent_needs_evidence(self):
        text = LETTER.replace('Stadtwerke Lüneburg GmbH', 'Hausarztpraxis Dr. Sommer')
        plan = self.plan(text=text, korrespondent='Hausarztpraxis Dr. Sommer', dokumenttyp='Rechnung')
        self.assertEqual((plan['korrespondent']['aktion'], plan['korrespondent']['name']), ('neu', 'Hausarztpraxis Dr. Sommer'))
        plan = self.plan(text=text, korrespondent='Zahnarzt Dr. Winter', dokumenttyp='Rechnung')
        self.assertEqual(plan['korrespondent']['aktion'], 'offen')
        plan = self.plan(text=text, korrespondent='Zahnarzt Dr. Winter', dokumenttyp='Rechnung', image=True)
        self.assertEqual(plan['korrespondent']['aktion'], 'neu')  # Logo im Seitenbild, Sicherheit hoch

    def test_low_confidence_is_reported_not_written(self):
        plan = self.plan(korrespondent='Stadtwerke Lüneburg', korrespondent_sicherheit='niedrig', dokumenttyp='Rechnung')
        self.assertEqual(plan['korrespondent']['aktion'], 'offen')
        self.assertFalse(plan['vollstaendig'])

    def test_agreement_with_paperless_confirms_even_with_medium_confidence(self):
        doc = {'id': 1, 'title': 'Jahresabrechnung', 'tags': [20], 'correspondent': 1, 'document_type': 10,
               'created': '2024-03-15'}
        plan = self.plan(doc=doc, korrespondent='Stadtwerke Lüneburg', korrespondent_sicherheit='niedrig',
                         dokumenttyp='Rechnung', dokumenttyp_sicherheit='mittel', titel='Stromrechnung')
        self.assertEqual(plan['korrespondent']['aktion'], 'behalten')
        self.assertTrue(plan['vollstaendig'])
        self.assertEqual(plan['titel']['aktion'], 'behalten')  # gepflegter Titel bleibt

    def test_compound_type_maps_to_existing_base_type(self):
        plan = self.plan(korrespondent='Stadtwerke Lüneburg', dokumenttyp='Stromrechnung')
        self.assertEqual((plan['dokumenttyp']['aktion'], plan['dokumenttyp']['id']), ('setzen', 10))

    def test_new_type_and_new_tag_limits(self):
        plan = self.plan(korrespondent='Stadtwerke Lüneburg', dokumenttyp='Kündigungsbestätigung',
                         tags=['Haus', 'Energie', 'Zähler', 'Ole'])
        self.assertEqual((plan['dokumenttyp']['aktion'], plan['dokumenttyp']['name']), ('neu', 'Kündigungsbestätigung'))
        added = [(t['name'], t['neu']) for t in plan['tags']['hinzu']]
        self.assertEqual(added, [('Haus', False), ('Energie', True)])
        reasons = dict(plan['tags']['verworfen'])
        self.assertEqual(reasons['Zähler'], 'neuer Tag nicht erlaubt')
        self.assertEqual(reasons['Ole'], 'Person wird im Dokument nicht genannt')

    def test_ambiguous_name_asks_the_model(self):
        asked = []

        def choose(name, candidates):
            asked.append([c['id'] for c in candidates])
            return candidates[0]
        text = LETTER.replace('Stadtwerke Lüneburg GmbH', 'Sparkasse')
        plan = self.plan(text=text, korrespondent='Sparkasse', dokumenttyp='Rechnung', choose=choose)
        self.assertEqual(sorted(asked[0]), [3, 4])
        self.assertEqual(plan['korrespondent']['aktion'], 'setzen')

    def test_spelling_variant_is_matched_before_creating_a_duplicate(self):
        cats = {**CATS, 'correspondents': CATS['correspondents'] + [{'id': 7, 'name': 'Hausarztpraxis Dr. Sommer'}]}
        asked = []

        def choose(name, candidates):
            asked.append((name, [c['id'] for c in candidates]))
            return next((c for c in candidates if c['id'] == 7), None)
        text = 'Dr. med. Sommer, Facharzt für Allgemeinmedizin\nRechnung vom 02.05.2024'
        doc = {'id': 1, 'title': 'Scan', 'tags': [], 'created': '2024-05-02'}
        plan = decide.plan(doc, cats, cfg(), answer(korrespondent='Dr. med. Sommer', dokumenttyp='Rechnung'), text,
                           names.TextIndex(text), choose=choose, today=TODAY)
        self.assertEqual(asked[0][0], 'Dr. med. Sommer')
        self.assertIn(7, asked[0][1])
        self.assertEqual((plan['korrespondent']['aktion'], plan['korrespondent']['id']), ('setzen', 7))
        # Sagt das Modell "keiner davon", wird neu angelegt.
        plan = decide.plan(doc, cats, cfg(), answer(korrespondent='Dr. med. Sommer', dokumenttyp='Rechnung'), text,
                           names.TextIndex(text), choose=lambda n, c: None, today=TODAY)
        self.assertEqual(plan['korrespondent']['aktion'], 'neu')

    def test_ambiguous_without_choice_creates_nothing(self):
        text = LETTER.replace('Stadtwerke Lüneburg GmbH', 'Sparkasse')
        plan = self.plan(text=text, korrespondent='Sparkasse', dokumenttyp='Rechnung', choose=lambda n, c: None)
        self.assertEqual(plan['korrespondent']['aktion'], 'offen')
        self.assertFalse(plan['vollstaendig'])

    def test_existing_name_not_in_text_is_not_trusted(self):
        plan = self.plan(korrespondent='Vodafone', dokumenttyp='Rechnung')
        self.assertEqual(plan['korrespondent']['aktion'], 'offen')
        self.assertIn('nicht im Dokumenttext', plan['korrespondent']['grund'])

    def test_title_mode_never_and_always(self):
        doc = {'id': 1, 'title': 'Gepflegter Titel', 'tags': [], 'created': '2024-03-15'}
        ans = answer(titel='Neuer Titel')
        self.assertEqual(decide.title(doc, cfg(titel_setzen='nie'), ans)['aktion'], 'behalten')
        self.assertEqual(decide.title(doc, cfg(titel_setzen='immer'), ans)['aktion'], 'setzen')
        self.assertEqual(decide.title(doc, cfg(), ans)['aktion'], 'behalten')

    def test_malformed_answer_is_harmless(self):
        ans = decide.normalize({'korrespondent': 5, 'tags': 'Strom', 'korrespondent_sicherheit': 'sehr hoch'})
        self.assertEqual(ans['korrespondent'], '')
        self.assertEqual(ans['tags'], [])
        self.assertEqual(ans['korrespondent_sicherheit'], 'niedrig')


if __name__ == '__main__':
    unittest.main()
