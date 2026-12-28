"""Rezeptvorschläge (Angebote-Wunschliste 0.5.0): Cookidoo-Rezepte nach den Angeboten der Woche bewerten."""
import asyncio
import datetime
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if importlib.util.find_spec('homeassistant') is None:
    # ohne Home Assistant: nur die Rechenmodule laden, nicht das __init__.py der Integration (wie rechenkern.py)
    for _name in ('custom_components', 'custom_components.angebote_wunschliste'):
        sys.modules[_name] = types.ModuleType(_name)
        sys.modules[_name].__path__ = [str(ROOT / _name.replace('.', '/'))]
    # cookidoo_quelle.py nennt beide nur in Typangaben
    sys.modules['homeassistant'] = types.ModuleType('homeassistant')
    sys.modules['homeassistant.core'] = types.ModuleType('homeassistant.core')
    sys.modules['homeassistant.core'].HomeAssistant = object
    if importlib.util.find_spec('aiohttp') is None:
        sys.modules['aiohttp'] = types.ModuleType('aiohttp')
        sys.modules['aiohttp'].ClientSession = object

from custom_components.angebote_wunschliste import cookidoo_quelle, logik, rezepte  # noqa: E402

HEUTE = datetime.date(2026, 11, 30)
KOPF = ('Händler;Seite;Artikel;Variante;Beschreibung;Preis €;App-/Kartenpreis €;Streichpreis/UVP €;Rabatt %;Grundpreis;'
        'gültig von;gültig bis;Status;Prüfungen;Gründe für unsicher;Bildprüfung;Anzeige')


def tabelle(*zeilen):
    rows = [KOPF] + [f"{h};1;{a};;;{p};{app};{streich};;{gp};2026-11-30;2026-12-05;{s};;;;verlässlich"
                     for h, a, p, app, streich, s, gp in zeilen]
    return '\n'.join(rows).encode('utf-8-sig')


def rezept(rid, name, *zutaten):
    return {'id': rid, 'name': name, 'link': f'https://cookidoo.de/recipes/recipe/de-DE/{rid}', 'portionen': 4, 'zeit': 45,
            'zutaten': [{'name': n, 'menge': m} for n, m in zutaten]}


class Bewertung(unittest.TestCase):
    def setUp(self):
        raw = tabelle(('PENNY', 'Kerrygold Original Irische Butter', '2,22', '', '2,99', 'bestaetigt', '8,88 €/kg'),
                      ('LIDL', 'Speisezwiebeln 2 kg', '1,29', '', '', 'bestaetigt', '0,65 €/kg'),
                      ('ALDI_NORD', 'Schlagsahne 200 g', '0,79', '0,69', '', 'unsicher', '3,95 €/kg'),
                      ('REWE', 'Gouda jung, am Stück', '1,49', '', '2,19', 'bestaetigt', ''))
        _, self.aktuell = logik.angebote_lesen(raw, HEUTE)

    def test_most_ingredients_on_offer_first_with_sum_savings_and_missing(self):
        liste = [rezept('r2', 'Butterbrot', ('Butter', '20 g'), ('Brot', '2 Scheiben')),
                 rezept('r1', 'Zwiebelkuchen', ('Zwiebeln, halbiert', '600 g'), ('Butter, in Stücken', '50 g'),
                        ('Sahne', '200 g'), ('Salz', '1 TL'), ('Wasser', '100 g'), ('Mehl', '250 g')),
                 rezept('r3', 'Nudeln mit Pesto', ('Spaghetti', '500 g'), ('Basilikum', '1 Bund'))]
        out = rezepte.bewerten(liste, self.aktuell, HEUTE)
        self.assertEqual([r['name'] for r in out], ['Zwiebelkuchen', 'Butterbrot'])     # ohne Angebot: nicht gelistet
        z = out[0]
        self.assertEqual((z['im_angebot'], z['zutaten']), (3, 4))                      # Salz, Wasser = Vorrat
        self.assertEqual(z['ohne_angebot'], ['Mehl'])
        self.assertEqual(z['summe'], '4,20')                                           # an der Kasse: 2,22 + 1,29 + 0,69 (App)
        self.assertEqual(z['anteilig'], '1,52')    # 600 g Zwiebeln 0,39 + 50 g Butter 0,44 + 200 g Sahne 0,69 (App)
        self.assertFalse(z['anteilig_geschaetzt'])
        self.assertEqual(z['ersparnis'], '0,77')                                       # Butter 2,99 -> 2,22
        self.assertEqual([a['zutat'] for a in z['angebote']], ['Zwiebeln', 'Butter', 'Sahne'])
        self.assertTrue(z['angebote'][2]['unsicher'])
        self.assertEqual(z['link'], 'https://cookidoo.de/recipes/recipe/de-DE/r1')

    def test_more_than_one_pack_and_own_pantry(self):
        liste = [rezept('r5', 'Butterplätzchen', ('Butter', '600 g'), ('Mehl', '500 g'), ('Zucker', '200 g'), ('Eier', '2'))]
        out = rezepte.bewerten(liste, self.aktuell, HEUTE, vorrat=rezepte.vorrat_lesen('Wasser, Salz, Mehl, Zucker, Eier'))
        z = out[0]
        self.assertEqual((z['im_angebot'], z['zutaten'], z['ohne_angebot']), (1, 1, []))  # Mehl, Zucker, Eier: Vorrat
        self.assertEqual(z['angebote'][0]['text'], '3 × Kerrygold Penny 2,22')            # 600 g = drei 250-g-Packungen
        self.assertEqual((z['summe'], z['anteilig'], z['ersparnis']), ('6,66', '5,33', '2,31'))
        # ohne Menge in g/kg/ml/l: eine Packung, anteilig geschätzt
        out = rezepte.bewerten([rezept('r6', 'Sahnesoße', ('Sahne', '1 Becher'))], self.aktuell, HEUTE)
        self.assertEqual((out[0]['summe'], out[0]['anteilig'], out[0]['anteilig_geschaetzt']), ('0,69', '0,69', True))

    def test_total_and_per_portion_with_reference_prices(self):
        preise = rezepte.preisliste_lesen(('\ufeffBegriff;Einheit;Normalpreis €/Einheit;Angebotspreis typisch €/Einheit;'
                                           'Angebot günstigst €/Einheit;Angebote;zuletzt\nNudeln;kg;3,78;2,58;1,18;5;2026-KW49\n'
                                           'Zucker;kg;2,98;;2,58;2;2026-KW48\n').encode('utf-8-sig'))
        liste = [rezept('r7', 'Nudelauflauf', ('Butter', '50 g'), ('Nudeln', '500 g'), ('Zucker', '1 Prise'),
                        ('Muskat', '1 Prise'))]
        z = rezepte.bewerten(liste, self.aktuell, HEUTE, preise=preise)[0]
        self.assertEqual(z['richtpreise'], [{'zutat': 'Nudeln', 'menge': '500 g', 'preis': '1,29',
                                             'quelle': 'Prospektpreis (5 Angebote)'}])       # typischer Angebotspreis
        self.assertEqual(z['ohne_preis'], ['Zucker', 'Muskat'])                          # „1 Prise“: keine Menge in g
        self.assertEqual((z['anteilig'], z['gesamt'], z['pro_portion']), ('0,44', '1,73', '0,43'))
        self.assertFalse(z['gesamt_vollstaendig'])
        ohne = rezepte.bewerten(liste, self.aktuell, HEUTE)[0]                             # ohne Preisliste
        self.assertEqual((ohne['gesamt'], ohne['richtpreise']), ('0,44', []))

    def test_quantities(self):
        self.assertEqual(rezepte.menge_lesen('600 g'), (0.6, 'kg'))
        self.assertEqual(rezepte.menge_lesen('1 - 2 l'), (2, 'l'))
        self.assertEqual(rezepte.menge_lesen('1½ kg'), (1.5, 'kg'))
        self.assertIsNone(rezepte.menge_lesen('½ TL'))
        self.assertIsNone(rezepte.menge_lesen('2'))

    def test_ingredient_names_and_pantry(self):
        self.assertEqual(rezepte.zutat_name('Parmesan, in Stücken (3 cm)'), 'Parmesan')
        self.assertEqual(rezepte.zutat_name('Milch 3,5 %'), 'Milch 3,5 %')
        self.assertTrue(rezepte.ist_vorrat('Salz'))
        self.assertTrue(rezepte.ist_vorrat('Wasser, lauwarm'))
        self.assertFalse(rezepte.ist_vorrat('Salzbrezeln'))
        eigen = rezepte.vorrat_lesen('Wasser, Salz, Pfeffer, Öl\nEier')
        self.assertTrue(rezepte.ist_vorrat('Olivenöl', eigen))
        self.assertTrue(rezepte.ist_vorrat('Eier', eigen))
        self.assertFalse(rezepte.ist_vorrat('Brei', eigen))
        self.assertFalse(rezepte.ist_vorrat('Olivenöl'))                                # Standard: Öl zählt mit


class FakeCookidoo:
    def __init__(self):
        self.calls, self.fail_auth = [], False
        self.localization = SimpleNamespace(url='https://cookidoo.de/foundation/de-DE', language='de-DE')
        self.auth_data = SimpleNamespace(access_token='alt')
        r = lambda i, n: SimpleNamespace(id=i, name=n, total_time=2700)  # noqa: E731
        self.custom = [SimpleNamespace(id='c1', name='Ideen', chapters=[SimpleNamespace(name='', recipes=[r('r1', 'Zwiebelkuchen'), r('r2', 'Butterbrot')])])]
        self.managed = [SimpleNamespace(id='m1', name='Weihnachten', chapters=[SimpleNamespace(name='', recipes=[r('r9', 'Stollen')])])]

    async def count_custom_collections(self):
        return 1, 1

    async def get_custom_collections(self, page=0):
        return self.custom

    async def count_managed_collections(self):
        return 1, 1

    async def get_managed_collections(self, page=0):
        return self.managed

    async def refresh(self):
        self.calls.append('refresh')
        self.fail_auth = False
        self.auth_data = SimpleNamespace(access_token='neu')

    async def get_recipe_details(self, rid):
        if self.fail_auth:
            raise type('CookidooAuthException', (Exception,), {})('abgelaufen')
        self.calls.append(rid)
        zutaten = {'r1': [('Zwiebeln', '600 g'), ('Butter', '50 g')], 'r2': [('Butter', '20 g')], 'r3': [('Gouda', '100 g')]}[rid]
        return SimpleNamespace(name={'r1': 'Zwiebelkuchen', 'r2': 'Butterbrot', 'r3': 'Käsebrot'}[rid], serving_size=4,
                               total_time=2700, ingredients=[SimpleNamespace(name=n, description=m) for n, m in zutaten])


class CookidooQuelle(unittest.TestCase):
    def test_lists_cache_and_token_refresh(self):
        fake = FakeCookidoo()
        listen = asyncio.run(cookidoo_quelle.sammlungen(fake))
        self.assertEqual([(k, n, len(r)) for k, n, r in listen], [('eigen:c1', 'Ideen', 2), ('cookidoo:m1', 'Weihnachten', 1)])
        fake.fail_auth = True                                                        # Anmeldung abgelaufen
        liste, z = asyncio.run(cookidoo_quelle.rezepte_laden(fake, ['eigen:c1'], {}, jetzt=1000, pause=0))
        self.assertEqual([r['name'] for r in liste], ['Zwiebelkuchen', 'Butterbrot'])
        self.assertEqual(fake.calls, ['refresh', 'r1', 'r2'])
        self.assertEqual(liste[0]['zeit'], 45)
        self.assertEqual(liste[0]['link'], 'https://cookidoo.de/recipes/recipe/de-DE/r1')
        # innerhalb von 6 Stunden: nichts neu gefragt
        liste2, z2 = asyncio.run(cookidoo_quelle.rezepte_laden(fake, ['eigen:c1'], z, jetzt=1000 + 3600, pause=0))
        self.assertEqual((liste2, z2, fake.calls), (liste, z, ['refresh', 'r1', 'r2']))
        # später: neues Rezept in der Liste wird nachgeladen, bekannte nicht
        fake.custom[0].chapters[0].recipes.append(SimpleNamespace(id='r3', name='Käsebrot', total_time=600))
        liste3, _ = asyncio.run(cookidoo_quelle.rezepte_laden(fake, ['eigen:c1'], z, jetzt=1000 + 7 * 3600, pause=0))
        self.assertEqual([r['name'] for r in liste3], ['Zwiebelkuchen', 'Butterbrot', 'Käsebrot'])
        self.assertEqual(fake.calls, ['refresh', 'r1', 'r2', 'r3'])


if __name__ == '__main__':
    unittest.main()


class FakeAntwort:
    def __init__(self, status, daten):
        self.status, self.daten = status, daten

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f'HTTP {self.status}')

    async def json(self, content_type=None):
        return self.daten


class FakeSession:
    def __init__(self, daten):
        self.daten, self.anfragen = daten, []

    def get(self, url, headers=None):
        self.anfragen.append((url, headers['Authorization']))
        return FakeAntwort(401 if headers['Authorization'] == 'Bearer alt' else 200, self.daten)


class Merkliste(unittest.TestCase):
    def test_bookmarks_are_read_with_the_cookidoo_login_and_refreshed_token(self):
        fake = FakeCookidoo()
        session = FakeSession({'bookmarks': [{'recipe': {'id': 'r2', 'title': 'Butterbrot'}},
                                             {'recipe': {'recipeId': 'r3', 'name': 'Käsebrot'}}, {'recipe': {}}]})
        listen = asyncio.run(cookidoo_quelle.sammlungen(fake, session))
        self.assertEqual(listen[0][:2], ('merkliste', 'Merkliste'))
        self.assertEqual([(r.id, r.name) for r in listen[0][2]], [('r2', 'Butterbrot'), ('r3', 'Käsebrot')])
        self.assertEqual(session.anfragen, [('https://cookidoo.de/organize/de-DE/api/bookmark', 'Bearer alt'),
                                            ('https://cookidoo.de/organize/de-DE/api/bookmark', 'Bearer neu')])
        liste, _ = asyncio.run(cookidoo_quelle.rezepte_laden(fake, ['merkliste'], {}, jetzt=1, session=session, pause=0))
        self.assertEqual([r['name'] for r in liste], ['Butterbrot', 'Käsebrot'])

    def test_unreadable_list_keeps_saved_recipes(self):
        fake = FakeCookidoo()
        kaputt = FakeSession(None)
        kaputt.get = lambda url, headers=None: FakeAntwort(500, None)
        with self.assertRaisesRegex(RuntimeError, 'merkliste'):
            asyncio.run(cookidoo_quelle.rezepte_laden(fake, ['merkliste'], {}, jetzt=1, session=kaputt, pause=0))
