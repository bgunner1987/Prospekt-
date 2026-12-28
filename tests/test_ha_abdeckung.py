"""Randfälle der Integrationsmodule, die der Alltag selten trifft (Integration Quality Scale, Silver: über 95 %
Testabdeckung): Suche und Treffer, Angebotsdatei, Listeneinträge, Wunschliste, Kürzen und Ersatzfassungen."""
import datetime
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if importlib.util.find_spec('homeassistant') is None:
    # ohne Home Assistant: nur die Rechenmodule laden, nicht das __init__.py der Integration (wie rechenkern.py)
    for _name in ('custom_components', 'custom_components.angebote_wunschliste'):
        sys.modules[_name] = types.ModuleType(_name)
        sys.modules[_name].__path__ = [str(ROOT / _name.replace('.', '/'))]

from custom_components.angebote_wunschliste import abgleich as A  # noqa: E402
from custom_components.angebote_wunschliste import angebotsdatei as D  # noqa: E402
from custom_components.angebote_wunschliste import listeneintrag as L  # noqa: E402
from custom_components.angebote_wunschliste import logik, wunschliste as W  # noqa: E402

HEUTE = datetime.date(2026, 12, 9)  # Mittwoch
WB = A.Woerterbuch.laden()


def angebot(artikel, haendler='PENNY', preis=199, **kw):
    kw.setdefault('gueltig_von', HEUTE - datetime.timedelta(days=2))
    kw.setdefault('gueltig_bis', HEUTE + datetime.timedelta(days=3))
    return D.Angebot(haendler=haendler, artikel=artikel, preis_cent=preis, **kw)


def vorschlag(kurz='Landliebe Landmilch', haendler='Kaufland', preis=99, app=88, von=None, status='unsicher', **kw):
    return A.Vorschlag(kurz=kurz, haendler=haendler, preis_cent=preis, app_preis_cent=app, grundpreis=kw.get('gp'),
                       artikel=kw.get('artikel', 'Landliebe Landmilch'), gueltig_von=von, gueltig_bis=kw.get('bis'),
                       status=status, ki=None, angebot_schluessel=kw.get('schluessel', 'k1'),
                       bestpreis=kw.get('bestpreis', False))


def treffer(text, angebote, heute=HEUTE):
    return logik.wunsch_treffer(text, angebote, WB, heute, {}, logik.haendler_index(angebote))


class Kuerzen(unittest.TestCase):
    def test_entry_is_cut_to_100_characters_step_by_step(self):
        kopf = '03. W: LANDLIEBE Haltbare Milch 3,5 %'
        v = vorschlag(von=HEUTE + datetime.timedelta(days=5), bestpreis=True)
        voll = L.text_mit_zusatz(kopf, [v], HEUTE, max_gesamt=200)
        self.assertEqual(voll, kopf + ' / *Landliebe Landmilch Kaufland 0,99 (App 0,88) ab Mo (unsicher)')
        self.assertEqual(len(voll), 102)                                  # so stand es im Protokoll
        text = L.text_mit_zusatz(kopf, [v], HEUTE)
        self.assertEqual(text, kopf + ' / *Kaufland 0,99 (App 0,88) ab Mo (unsicher)')  # ohne Kurzname
        self.assertLessEqual(len(text), 100)
        self.assertEqual(L.text_mit_zusatz(kopf, [v], HEUTE, max_gesamt=71), kopf + ' / *Kaufland 0,99 ab Mo (unsicher)')
        self.assertEqual(L.text_mit_zusatz(kopf, [v], HEUTE, max_gesamt=60), kopf + ' / *Kaufland 0,99 ab Mo')
        self.assertEqual(L.text_mit_zusatz(kopf, [v], HEUTE, max_gesamt=45), kopf)  # nichts passt: nur der Kopf
        self.assertEqual(L.text_mit_zusatz(kopf, [], HEUTE), kopf)
        zwei = [vorschlag(kurz='', status='', app=None), vorschlag(kurz='', haendler='Lidl', status='', app=None)]
        self.assertEqual(L.text_mit_zusatz('W: Milch', zwei, HEUTE), 'W: Milch / Kaufland 0,99 · Lidl 0,99')
        self.assertEqual(L.text_mit_zusatz('W: Milch', zwei, HEUTE, max_gesamt=30), 'W: Milch / Kaufland 0,99')

    def test_simple_form_for_rejected_texts(self):
        t = '03. W: LANDLIEBE Haltbare Milch 3,5 % / *Landliebe Landmilch Kaufland 0,99 (App 0,88) ab Mo (unsicher)'
        self.assertEqual(logik.einfacher_text(t), '03. W: LANDLIEBE Haltbare Milch 3,5 Prozent / Kaufland 0,99')
        self.assertEqual(logik.einfacher_text(t, eigen=False), '03. W: LANDLIEBE Haltbare Milch 3,5 %')
        self.assertEqual(logik.einfacher_text('W: Kaffee ☕ <Bohnen> / Tchibo Rewe 4,99'), 'W: Kaffee Bohnen / Rewe 4,99')
        lang = 'W: ' + 'Sehr langer Wunsch ' * 5
        self.assertEqual(logik.einfacher_text(lang + '/ Penny 1,99'), 'W: Sehr langer Wunsch Sehr langer Wunsch Sehr langer Wunsch')
        self.assertEqual(logik.einfacher_text('W: Milch / ohne Preis'), 'W: Milch')

    def test_error_chain_and_kind(self):
        class Http(Exception):
            def __init__(self, status):
                super().__init__(f'{status}')
                self.status = status

        def kette(*fehler):
            try:
                raise fehler[0]
            except Exception as e1:
                try:
                    raise fehler[1] from e1
                except Exception as e2:
                    return e2
        self.assertEqual(logik.schreibfehler(kette(Http(400), RuntimeError('x')))[1], 'abgelehnt')
        self.assertEqual(logik.schreibfehler(kette(Http(401), RuntimeError('x')))[1], 'anmeldung')
        self.assertEqual(logik.schreibfehler(kette(Http(429), RuntimeError('x')))[1], 'sonst')
        self.assertEqual(logik.schreibfehler(kette(TimeoutError(), RuntimeError('x'))),
                         ('RuntimeError: x ← TimeoutError', 'sonst'))
        try:  # ohne „from“: der Zusammenhang zählt auch
            try:
                raise Http(413)
            except Http:
                raise RuntimeError('beim Speichern')
        except RuntimeError as e:
            self.assertEqual(logik.schreibfehler(e)[1], 'abgelehnt')


class Angebotsdatei(unittest.TestCase):
    def test_prices_dates_and_cells(self):
        for text, cent in (('1,99', 199), ('1.99 €', 199), ('-.99', 99), ('2,-', 200), ('1.234,50', 123450),
                           ('', None), (None, None), ('abc', None), ('200000', None)):
            self.assertEqual(D.euro_cent(text), cent, text)
        self.assertEqual(D.datum('2026-12-09'), HEUTE)
        self.assertEqual(D.datum('9.12.26'), HEUTE)
        self.assertEqual(D.datum('31.2.2026'), None)
        self.assertEqual(D.datum('morgen'), None)
        self.assertEqual(D.datum(''), None)
        self.assertEqual(D.datum('9.12.').month, 12)
        self.assertEqual(D.wochen_ende('2026-KW50'), datetime.date(2026, 12, 12))
        self.assertEqual(D.wochen_ende('2026-KW60'), None)
        self.assertEqual(D.wochen_ende('KW50'), None)
        self.assertEqual(D._zelle("'=SUMME(A1)"), '=SUMME(A1)')
        self.assertEqual(D._dekodieren('Käse'.encode('cp1252')), 'Käse')
        a = angebot('Gouda', variante='jung', beschreibung='am Stück')
        self.assertEqual(a.anzeige_text, 'Gouda | jung | am Stück')
        self.assertEqual(len(a.text_schluessel), 16)

    def test_read_files_and_filter_current(self):
        kopf = 'Händler;Artikel;Preis €;Grundpreis;Woche;Status;Suchbegriffe\n'
        with tempfile.TemporaryDirectory() as tmp:
            gut = Path(tmp, 'woche.csv')
            gut.write_text(kopf + 'PENNY;Butter;1,99;8,88 €/kg;2026-KW50;bestaetigt;Butter|Milchprodukte\n'
                                  ';;;;;;\nPENNY;(Preis ohne Gewähr);1,00;;;;\nLIDL;Milch;kein Preis;;;;\n',
                           encoding='utf-8')
            kaputt = Path(tmp, 'kaputt.csv')
            kaputt.write_text('a;b;c\n1;2;3\n', encoding='utf-8')
            leer = Path(tmp, 'leer.csv')
            leer.write_text('', encoding='utf-8')
            angebote, bericht = D.alle_lesen([gut, gut, kaputt, leer, Path(tmp, 'fehlt.csv')])
        self.assertEqual([a.artikel for a in angebote], ['Butter'])
        self.assertEqual(angebote[0].suchbegriffe, ['Butter', 'Milchprodukte'])
        self.assertEqual(angebote[0].gueltig_bis, datetime.date(2026, 12, 12))
        self.assertEqual([b['status'] for b in bericht], ['ok', 'ok', 'fehler', 'ok', 'fehlt'])
        self.assertEqual(bericht[1]['neu'], 0)                         # doppelt: zählt einmal
        alt = D.Angebot('PENNY', 'Alt', 100, datei='alt.csv')
        ohne = D.Angebot('PENNY', 'Neu', 100, datei='neu.csv')
        spaet = angebot('Später', gueltig_von=HEUTE + datetime.timedelta(days=9))
        vorbei = angebot('Vorbei', gueltig_bis=HEUTE - datetime.timedelta(days=1))
        unsicher = angebot('Unsicher', status='unsicher')
        drin = D.aktuelle([alt, ohne, spaet, vorbei, unsicher], HEUTE, datei_alter={'alt.csv': 10, 'neu.csv': 1})
        self.assertEqual([a.artikel for a in drin], ['Neu'])


class SucheUndTreffer(unittest.TestCase):
    def test_store_named_in_entry_filters_offers(self):
        angebote = [angebot('Einweghandschuhe Gr. M', 'ALDI_NORD', 149), angebot('Einweghandschuhe', 'LIDL', 129)]
        _, vs = treffer('Handschuhe Aldi', angebote)
        self.assertEqual({v.haendler for v in vs}, {'Aldi'})
        self.assertEqual(A.haendler_aus_eintrag('Aldi', {'aldi'}), ('Aldi', {'aldi'}))

    def test_without_word_and_numbers_are_ignored(self):
        s = A.suche_bauen('Müsli ohne Zucker 2x', WB)
        self.assertNotIn('zucker', s.schluessel)
        self.assertEqual(A.suche_bauen('ohne 500', WB).terme, [])

    def test_compound_and_unknown_words_with_ai_answer(self):
        s = A.suche_bauen('Butter Kekse', WB)
        self.assertTrue(s.begriff or s.art == 'kompositum')
        s = A.suche_bauen('Quarkbällchen', WB, {'suchwoerter': ['quarkbaellchen', 'berliner'], 'nicht': ['schoko*'],
                                                'oberbegriff': 'Gebäck'})
        self.assertTrue(s.unbekannt and 'berliner' in s.terme and s.nicht)
        self.assertEqual(A._modifikator_varianten('kinder')[:2], ['kinder', 'kind'])
        self.assertIn('rind', A._modifikator_varianten('rinds'))

    def test_word_match_levels_and_extras(self):
        self.assertEqual(A.wort_treffer('tomaten', 'tomate'), 3)
        self.assertEqual(A.wort_treffer('kaese', 'bergkaese'), 2)
        self.assertEqual(A.wort_treffer('tomaten', 'kirschtomate'), 2)
        self.assertEqual(A.wort_treffer('butter', 'brot'), 0)
        self.assertTrue(A._extra_passt('fettarm', ['fettarme']))
        self.assertTrue(A._extra_passt('butter', ['butterkekse']))
        self.assertTrue(A._extra_passt('rind', ['jungrind']))
        self.assertTrue(A._extra_passt('fettarme', ['fettarm']))
        self.assertFalse(A._extra_passt('fettarm', ['fett']))

    def test_own_vocabulary_extends_known_term(self):
        with tempfile.TemporaryDirectory() as tmp:
            eigen = Path(tmp, 'eigene.json')
            eigen.write_text('{"begriffe": [{"name": "Butter", "woerter": ["Weidebutter2"], "unterarten": ["Meggle2"],'
                             ' "nicht": ["erdnussbutter2"], "abteilung": "kuehlregal"}]}', encoding='utf-8')
            wb = A.Woerterbuch.laden(eigen)
        b = next(x for x in wb.begriffe if x.name == 'Butter')
        self.assertIn('weidebutter2', b.woerter)
        self.assertIn('meggle2', b.unterarten)
        self.assertEqual(A._begriff_von('Butter', wb), 'Butter')
        self.assertIsNone(A._begriff_von('Quarkbällchen', wb))

    def test_store_names_own_and_unknown(self):
        self.assertEqual(A.haendler_name('PENNY', {'PENNY': 'Penny-Markt'}), 'Penny-Markt')
        self.assertEqual(A.haendler_name('penny', {'PENNY': 'P'}), 'P')

    def test_rig_search_terms_do_not_count_for_other_products(self):
        tuecher = angebot('Regina Küchentücher 4 Rollen', suchbegriffe=['Toilettenpapier'])
        papier = angebot('Hakle Toilettenpapier 3-lagig', 'LIDL', 399)
        _, vs = treffer('Toilettenpapier', [tuecher, papier])
        self.assertEqual([v.haendler for v in vs], ['Lidl'])

    def test_ai_verdict_hides_or_strengthens_offers(self):
        class Wissen:
            def __init__(self, urteile):
                self.urteile = urteile

            def urteil(self, suche, a):
                return self.urteile.get(a.artikel)

            def einordnung(self, a):
                return None
        rocher = angebot('Ferrero Rocher 200 g')
        kuesschen = angebot('Ferrero Küsschen', 'REWE', 249)
        s = A.suche_bauen('Ferrero Rocher', WB)
        tr = A.treffer_finden(s, [rocher, kuesschen], WB, {}, Wissen({'Ferrero Rocher 200 g': {'passt': True, 'kurz': 'Rocher'},
                                                                         'Ferrero Küsschen': {'passt': False}}))
        self.assertEqual([(t.angebot.artikel, t.ki, t.staerke) for t in tr], [('Ferrero Rocher 200 g', True, 2)])
        self.assertEqual(A.kurzname(tr[0], s), 'Rocher')

    def test_upcoming_cheaper_offer_shown_in_addition_and_list_lines(self):
        heute = angebot('Kerrygold Original Irische Butter', 'PENNY', 222)
        morgen = angebot('Kerrygold Original Irische Butter', 'LIDL', 199, gueltig_von=HEUTE + datetime.timedelta(days=1),
                         app_preis_cent=189, grundpreis_cent=796, grundpreis_einheit='kg')
        teurer = angebot('Kerrygold Original Irische Butter', 'REWE', 249, gueltig_von=HEUTE + datetime.timedelta(days=1))
        s, vs = treffer('Butter', [heute, morgen, teurer])
        self.assertEqual([v.haendler for v in vs[:2]], ['Penny', 'Lidl'])
        zeile = vs[1].zeile(HEUTE)
        self.assertIn('mit App 1,89 €', zeile)
        self.assertIn('ab Do 10.12.', zeile)
        self.assertIn('bis Sa 12.12.', zeile)
        weit = vorschlag(von=HEUTE + datetime.timedelta(days=9), status='')
        self.assertIn('ab 18.12.', weit.text(HEUTE))
        self.assertEqual(A.zusatztext([vorschlag(status='', app=None)] * 3, HEUTE, max_zeichen=40),
                         'Landliebe Landmilch Kaufland 0,99')
        self.assertEqual(len(A.auswaehlen(s, A.treffer_finden(s, [heute, morgen, teurer], WB, {}), max_anzahl=1,
                                          heute=HEUTE)), 1)


class Wunschliste(unittest.TestCase):
    def test_own_entry_recognised_after_restart_and_wish_entries(self):
        namen = {'Penny', 'Kaufland'}
        self.assertTrue(L.ist_unser_zusatz('Kerrygold Penny 1,99 · Kaufland 0,99 ab Mo (unsicher)', namen))
        self.assertFalse(L.ist_unser_zusatz('lecker', namen))
        self.assertFalse(L.ist_unser_zusatz('Penny 1,99', set()))
        self.assertEqual(L.ursprung('Salz / Pfeffer / Bad Reichenhaller Penny 0,79', None, {}, ' / ', namen),
                         'Salz / Pfeffer')
        self.assertEqual(L.ursprung('Butter / Penny 1,99', 'u1', {'u1': {'geschrieben': 'Butter / Penny 1,99',
                                                                         'original': 'Butter'}}, ' / ', namen), 'Butter')
        self.assertEqual(L.neuer_text('Butter', '', ' / '), 'Butter')
        self.assertEqual(L.neuer_text('Butter', 'x' * 300, ' / '), 'Butter')
        self.assertTrue(W.ist_wunsch_eintrag({'uid': 'x', 'summary': '03. W: Milch'}, {}, 'W: '))
        self.assertTrue(W.ist_wunsch_eintrag({'uid': 'x', 'summary': 'Milch'}, {'w': {'uid': 'x'}}, 'W: '))

    def test_wish_already_on_list_changed_by_hand_or_removed(self):
        a = angebot("M&M'S Peanut")
        wuensche = [{'uid': 'w1', 'summary': "M&M's"}]
        ergebnisse = {'w1': treffer("M&M's", [a])}
        einst = {'praefix': 'W: ', 'max_vorschlaege': 2}
        akt, neu, _ = W.planen(wuensche, ergebnisse, {}, {}, einst, HEUTE, {a.schluessel})
        self.assertEqual([x.art for x in akt], ['hinzufuegen'])
        text = akt[0].text
        # schon normal auf der Liste: kein zweiter Eintrag
        akt, _, ueb = W.planen(wuensche, ergebnisse, {}, {}, einst, HEUTE, {a.schluessel}, normale_schluessel=['mms'])
        self.assertEqual(akt, [])
        self.assertTrue(ueb[0]['doppelt'])
        # steht schon so da (uid verloren): übernehmen statt verdoppeln
        akt, neu2, _ = W.planen(wuensche, ergebnisse, {'e9': {'uid': 'e9', 'summary': text}}, {}, einst, HEUTE, {a.schluessel})
        self.assertEqual(akt, [])
        self.assertEqual(neu2['w1']['uid'], 'e9')
        # von Hand geändert: gehört euch; Wunsch gelöscht: eigener Eintrag wird weggeräumt
        g = {'w1': dict(neu['w1'], uid='e1', geschrieben=text, angebote=[a.schluessel])}
        akt, neu3, _ = W.planen(wuensche, ergebnisse, {'e1': {'uid': 'e1', 'summary': text + ' lecker'}}, g, einst, HEUTE,
                                {a.schluessel})
        self.assertEqual(akt, [])
        self.assertEqual(neu3['w1']['erledigt'], [a.schluessel])
        akt, _, _ = W.planen([], {}, {'e1': {'uid': 'e1', 'summary': text}}, g, einst, HEUTE, {a.schluessel})
        self.assertEqual([(x.art, x.uid) for x in akt], [('entfernen', 'e1')])


if __name__ == '__main__':
    unittest.main()
