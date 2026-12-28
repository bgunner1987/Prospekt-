"""Abgleichlogik der Home-Assistant-Integration (ohne Home Assistant; die Integration selbst: tests_ha/)."""
import datetime
import importlib.util
import sys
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

from custom_components.angebote_wunschliste import logik  # noqa: E402

HEUTE = datetime.date(2026, 11, 30)
KOPF = ('Händler;Seite;Artikel;Variante;Beschreibung;Preis €;App-/Kartenpreis €;Streichpreis/UVP €;Rabatt %;Grundpreis;'
        'gültig von;gültig bis;Status;Prüfungen;Gründe für unsicher;Bildprüfung;Anzeige')


def tabelle(*zeilen):
    rows = [KOPF]
    for h, artikel, preis, status in zeilen:
        anzeige = 'bitte prüfen' if status == 'unsicher' else 'verlässlich'
        rows.append(f"{h};1;{artikel}{' – bitte prüfen' if status == 'unsicher' else ''};;je Stück;{preis};;;;;2026-11-30;2026-12-05;"
                    f"{status};;;;{anzeige}")
    return '\n'.join(rows).encode('utf-8-sig')


def tabelle_mit_begriffen(*zeilen):
    rows = [KOPF + ';Suchbegriffe']
    for h, artikel, beschreibung, preis, begriffe in zeilen:
        rows.append(f"{h};1;{artikel};;{beschreibung};{preis};;;;;2026-11-30;2026-12-05;bestaetigt;;;;verlässlich;{begriffe}")
    return '\n'.join(rows).encode('utf-8-sig')


class Suchbegriffe(unittest.TestCase):
    """0.9.13: Spalte „Suchbegriffe“ (einmal je Woche vom Rig) – Kerrygold -> Butter, Schokolinsen -> M&M's."""

    def plan(self, wuensche, raw):
        alle, aktuell = logik.angebote_lesen(raw, HEUTE)
        aktionen, _, _ = logik.planen([{'uid': str(i), 'summary': w} for i, w in enumerate(wuensche)], {}, alle, aktuell, {},
                                      {'praefix': 'Wunsch: ', 'max_vorschlaege': 2}, HEUTE)
        return {a.text for a in aktionen if a.art == 'hinzufuegen'}

    def test_generic_wish_finds_offer_through_rig_terms(self):
        raw = tabelle_mit_begriffen(('PENNY', 'Kerrygold Original', 'Irische 250 g', '2,22', 'Butter'),
                                    ('PENNY', "M&M'S Peanut", 'versch. Sorten', '1,99', 'Schokolinsen|Schokodragees|Schokolade'),
                                    ('LIDL', 'Kerrygold Extra', '250 g', '1,99', 'Streichfett|Butterersatz'),
                                    ('ALDI_NORD', 'Choco Drops', '200 g', '1,29', ''))
        texte = self.plan(['Butter', 'Schokolinsen', "M&M's"], raw)
        self.assertIn('Wunsch: Butter / Kerrygold Penny 2,22', texte)
        self.assertFalse(any('Extra' in t for t in texte))                         # Streichfett ist keine Butter
        self.assertIn('Wunsch: Schokolinsen / M&M Penny 1,99', texte)
        self.assertIn("Wunsch: M&M's / Peanut Penny 1,99", texte)                   # spezieller Wunsch: nur dieser Artikel
        self.assertFalse(any('Choco Drops' in t for t in texte))

    def test_term_in_description_only_counts_fully_with_rig_term(self):
        # „Butter“ nur im Kleingedruckten wäre ein schwacher Treffer; der Suchbegriff vom Rig macht ihn voll gültig
        raw = tabelle_mit_begriffen(('REWE', 'Kerrygold', 'Original Irische Butter 250 g', '2,49', 'Butter'),
                                    ('REWE', 'Butterkekse', 'Leibniz 200 g', '1,11', 'Kekse'))
        texte = self.plan(['Butter'], raw)
        self.assertIn('Wunsch: Butter / Kerrygold Rewe 2,49', texte)
        self.assertFalse(any('Butterkekse' in t for t in texte))

    def test_without_terms_column_nothing_changes(self):
        raw = tabelle(('PENNY', "M&M'S Peanut", '1,99', 'bestaetigt'))
        self.assertEqual(self.plan(['Schokolinsen'], raw), set())                   # ohne Rig-Begriffe kein Treffer


class Kurzname(unittest.TestCase):
    """Spezieller Wunsch: kein irreführender Hersteller vor dem Wunschwort (gemeldet: „Duplo / Ferrero Penny 1,99 ·
    Kinder Rewe 1,99“ für „Ferrero Duplo oder Kinder Riegel“ und ein Kinder-/Duplo-Angebot)."""

    def texte(self, wuensche, *zeilen):
        alle, aktuell = logik.angebote_lesen(tabelle(*zeilen), HEUTE)
        aktionen, _, _ = logik.planen([{'uid': str(i), 'summary': w} for i, w in enumerate(wuensche)], {}, alle, aktuell, {},
                                      {'praefix': 'Wunsch: ', 'max_vorschlaege': 2}, HEUTE)
        return {a.text for a in aktionen if a.art == 'hinzufuegen'}

    def test_specific_wish_without_misleading_brand(self):
        texte = self.texte(['Duplo', 'Kinder Country', 'Ferrero Rocher', "M&M's"],
                           ('PENNY', 'Ferrero Duplo oder Kinder Riegel', '1,99', 'bestaetigt'),
                           ('REWE', 'Kinder Country oder Duplo', '1,99', 'bestaetigt'),
                           ('EDEKA', 'Kinder Country, 9 Riegel oder Bueno, 6 Riegel', '2,79', 'bestaetigt'),
                           ('PENNY', 'Ferrero Rocher 200 g', '5,55', 'bestaetigt'),
                           ('PENNY', "M&M'S Peanut", '1,99', 'bestaetigt'))
        self.assertIn('Wunsch: Duplo / Penny 1,99 · Rewe 1,99', texte)
        self.assertIn('Wunsch: Kinder Country / Rewe 1,99 · Edeka 2,79', texte)   # je Händler das günstigste
        self.assertIn('Wunsch: Ferrero Rocher / Penny 5,55', texte)
        self.assertIn("Wunsch: M&M's / Peanut Penny 1,99", texte)                   # Sorte dahinter bleibt

    def test_short_name_repeating_the_wish_is_dropped_but_brands_for_general_wishes_stay(self):
        texte = self.texte(['Pfanner Eistee', 'Butter'], ('LIDL', 'Pfanner Eistee 2 l', '1,29', 'bestaetigt'),
                           ('PENNY', 'Kerrygold Original Irische Butter', '2,22', 'bestaetigt'))
        self.assertIn('Wunsch: Pfanner Eistee / Lidl 1,29', texte)
        self.assertIn('Wunsch: Butter / Kerrygold Penny 2,22', texte)

    def test_entry_without_short_name_is_recognised_as_ours(self):
        from custom_components.angebote_wunschliste import listeneintrag
        self.assertTrue(listeneintrag.ist_unser_zusatz('Penny 1,99 (App 1,88) · Rewe 1,99', ['Penny', 'Rewe']))
        self.assertFalse(listeneintrag.ist_unser_zusatz('bei Lidl 1,99 gesehen, lecker', ['Lidl']))


class Einkaufsliste(unittest.TestCase):
    """0.3.0: normale Einträge der Einkaufsliste werden mit Angeboten ergänzt („Butter“ -> „Butter / Kerrygold …“)."""

    def lauf(self, eintraege, raw, gedaechtnis=None, wunsch_gedaechtnis=None):
        alle, aktuell = logik.angebote_lesen(raw, HEUTE)
        offen = {str(i): {'uid': str(i), 'summary': s} for i, s in enumerate(eintraege)}
        return logik.einkauf_planen(offen, alle, aktuell, gedaechtnis or {}, wunsch_gedaechtnis or {},
                                    {'praefix': 'Wunsch: ', 'max_vorschlaege': 2}, HEUTE)

    def test_annotate_keep_notes_skip_wishes_and_undo(self):
        raw = tabelle(('PENNY', 'Kerrygold Original Irische Butter', '2,22', 'bestaetigt'),
                      ('LIDL', 'Speisekartoffeln festkochend 2,5 kg', '1,99', 'bestaetigt'),
                      ('ALDI_NORD', 'Gemüsemais 3er-Pack', '1,49', 'unsicher'))
        eintraege = ['Butter', 'Kartoffeln, kleines Netz', 'Mais, Dosen', 'Handschuhe einmal gr M', 'Milch 3,5%',
                     'Wunsch: Duplo / Penny 1,99']
        aktionen, neu, uebersicht, originale = self.lauf(eintraege, raw)
        texte = {a.alt: a.text for a in aktionen}
        self.assertEqual(texte['Butter'], 'Butter / Kerrygold Penny 2,22')
        self.assertEqual(texte['Kartoffeln, kleines Netz'], 'Kartoffeln, kleines Netz / festkochend Lidl 1,99')  # Notiz bleibt
        self.assertEqual(texte['Mais, Dosen'], 'Mais, Dosen / Gemüsemais Aldi 1,49 (unsicher)')
        self.assertEqual(set(texte), {'Butter', 'Kartoffeln, kleines Netz', 'Mais, Dosen'})  # ohne Angebot / Wunsch: unberührt
        self.assertEqual(len(uebersicht), 3)
        # nächster Lauf mit den neuen Texten: nichts zu tun
        geschrieben = [texte.get(e, e) for e in eintraege]
        aktionen2, neu2, _, originale2 = self.lauf(geschrieben, raw, neu)
        self.assertEqual(aktionen2, [])
        self.assertEqual(originale2['0'], 'Butter')
        # Angebot vorbei: wieder nur „Butter“
        leer = tabelle(('LIDL', 'Speisekartoffeln festkochend 2,5 kg', '1,99', 'bestaetigt'))
        aktionen3, _, _, _ = self.lauf(geschrieben, leer, neu2)
        self.assertIn(('Butter / Kerrygold Penny 2,22', 'Butter'), {(a.alt, a.text) for a in aktionen3})

    def test_edited_by_hand_counts_as_new_entry(self):
        raw = tabelle(('PENNY', 'Kerrygold Original Irische Butter', '2,22', 'bestaetigt'))
        _, neu, _, _ = self.lauf(['Butter'], raw)
        # „2x“ davor geschrieben, unser Zusatz blieb stehen: Zusatz wird erkannt, Eintrag ist „2x Butter“
        aktionen, _, _, originale = self.lauf(['2x Butter / Kerrygold Penny 2,22'], raw, neu)
        self.assertEqual(originale['0'], '2x Butter')
        self.assertEqual(aktionen, [])
        # ganz neu geschrieben, ohne Angebot: bleibt, wie es ist
        aktionen, _, _, originale = self.lauf(['Hafermilch'], raw, neu)
        self.assertEqual((aktionen, originale['0']), ([], 'Hafermilch'))


class Rezeptzutaten(unittest.TestCase):
    """0.4.0: Zutaten aus Cookidoo-Rezepten im Angebot in die Einkaufsliste holen (dort umbenennbar) und abhaken."""

    def setUp(self):
        self.raw = tabelle(('PENNY', 'Kerrygold Original Irische Butter', '2,22', 'bestaetigt'))
        self.alle, self.aktuell = logik.angebote_lesen(self.raw, HEUTE)

    def plan(self, zutaten, einkauf, gedaechtnis, originale=None):
        return logik.zutaten_planen(zutaten, {e['uid']: e for e in einkauf}, originale or {}, gedaechtnis, self.alle,
                                    self.aktuell, {'max_vorschlaege': 2}, HEUTE)

    def test_ingredient_on_offer_moves_up_and_stays_after_offer(self):
        zutaten = [{'uid': 'z1', 'summary': 'Butter', 'description': '250 g', 'status': 'needs_action'},
                   {'uid': 'z2', 'summary': 'Zucker', 'description': '100 g', 'status': 'needs_action'},
                   {'uid': 'z3', 'summary': 'Butter', 'description': '50 g', 'status': 'completed'}]   # schon vorhanden
        aktionen, neu, uebersicht = self.plan(zutaten, [], {})
        self.assertEqual([(a.art, a.text) for a in aktionen], [('zutat_hoch', 'Butter, 250 g / Kerrygold Penny 2,22')])
        # nächster Lauf: Zutat abgehakt, Kopie steht auf der Einkaufsliste -> nichts zu tun, uid der Kopie gemerkt
        zutaten[0]['status'] = 'completed'
        kopie = {'uid': 'k1', 'summary': 'Butter, 250 g / Kerrygold Penny 2,22', 'status': 'needs_action'}
        aktionen, neu2, _ = self.plan(zutaten, [kopie], neu, {'k1': 'Butter, 250 g'})
        self.assertEqual(aktionen, [])
        self.assertEqual(neu2['z1']['uid'], 'k1')
        # Angebot vorbei: die Kopie ist ein normaler Eintrag (einkauf_planen macht „Butter, 250 g“ daraus) und bleibt
        alle, aktuell = logik.angebote_lesen(tabelle(('LIDL', 'Zucker', '0,99', 'bestaetigt')), HEUTE)
        e_aktionen, _, _, _ = logik.einkauf_planen({'k1': kopie}, alle, aktuell, {}, {}, {'max_vorschlaege': 2}, HEUTE)
        self.assertEqual([(a.alt, a.text) for a in e_aktionen], [(kopie['summary'], 'Butter, 250 g')])
        # gekauft (Kopie abgehakt): nichts zurückholen
        kopie['status'] = 'completed'
        self.assertEqual(self.plan(zutaten, [kopie], neu2)[0], [])

    def test_unchecked_in_app_removes_copy_and_deleted_copy_brings_ingredient_back(self):
        zutat = {'uid': 'z1', 'summary': 'Butter', 'description': '250 g', 'status': 'needs_action'}
        gedaechtnis = {'z1': {'eintrag': 'Butter, 250 g', 'text': 'Butter, 250 g / Kerrygold Penny 2,22', 'uid': 'k1'}}
        kopie = {'uid': 'k1', 'summary': 'Butter, 250 g / Kerrygold Penny 2,22', 'status': 'needs_action'}
        aktionen, neu, _ = self.plan([zutat], [kopie], gedaechtnis, {'k1': 'Butter, 250 g'})   # in der App aufgehakt
        self.assertEqual([(a.art, a.uid) for a in aktionen], [('kopie_entfernen', 'k1')])
        self.assertTrue(neu['z1']['zurueck'])
        self.assertEqual(self.plan([zutat], [], neu)[0], [])                                 # nicht erneut hochholen
        zutat['status'] = 'completed'
        aktionen, neu, _ = self.plan([zutat], [], gedaechtnis)                                # Kopie gelöscht
        self.assertEqual([(a.art, a.uid) for a in aktionen], [('zutat_zurueck', 'z1')])
        self.assertTrue(neu['z1']['zurueck'])

    def test_edited_copy_is_not_removed(self):
        zutat = {'uid': 'z1', 'summary': 'Butter', 'description': '250 g', 'status': 'needs_action'}
        gedaechtnis = {'z1': {'eintrag': 'Butter, 250 g', 'text': 'Butter, 250 g / Kerrygold Penny 2,22', 'uid': 'k1'}}
        kopie = {'uid': 'k1', 'summary': '500 g Butter', 'status': 'needs_action'}
        aktionen, _, _ = self.plan([zutat], [kopie], gedaechtnis, {'k1': '500 g Butter'})
        self.assertEqual(aktionen, [])


class Gemeldet0212(unittest.TestCase):
    """Einkaufsliste vom 2.12.: „Kinderschokolade / K-classic … · Fin Lidl“, „Grill-oder Kaufland“, „Dtsch Kaufland“."""

    def test_brand_wish_ignores_rig_terms_and_finds_split_name(self):
        raw = tabelle_mit_begriffen(('LIDL', 'FIN CARRÉ', 'Kinder Schokolade 100 g', '0,65', 'Schokolade|Kinderschokolade'),
                                    ('KAUFLAND', 'K-CLASSIC Milchschokolade', '100 g', '1,69', 'Schokolade|Kinderschokolade'),
                                    ('REWE', 'Ferrero kinder Schokolade', '8 Riegel 100 g', '1,49', ''),
                                    ('PENNY', "M&M'S Peanut", '', '1,99', 'Schokolinsen|Schokolade'))
        texte = Suchbegriffe.plan(self, ['Kinderschokolade', 'Schokolinsen'], raw)
        self.assertIn('Wunsch: Kinderschokolade / Ferrero Rewe 1,49', texte)      # „kinder Schokolade“ getrennt geschrieben
        self.assertIn('Wunsch: Schokolinsen / M&M Penny 1,99', texte)            # Suchbegriffe wirken weiter, nur nicht für Marken

    def test_no_junk_short_names(self):
        raw = tabelle_mit_begriffen(('KAUFLAND', 'ROUGETTE Grill-oder Ofenkäse', 'je 180 g', '2,49', ''),
                                    ('KAUFLAND', 'Dtsch. Speisekartoffeln, festkochend', '2,5 kg', '2,79', ''))
        alle, aktuell = logik.angebote_lesen(raw, HEUTE)
        e, _, _, _ = logik.einkauf_planen({'k': {'uid': 'k', 'summary': 'Kartoffeln, kleines Netz'},
                                           'o': {'uid': 'o', 'summary': 'Ofenkäse'}}, alle, aktuell, {}, {},
                                          {'max_vorschlaege': 2}, HEUTE)
        texte = {a.text for a in e}
        self.assertIn('Kartoffeln, kleines Netz / Speisekartoffeln Kaufland 2,79', texte)
        self.assertFalse(any('Grill-oder' in t or 'Dtsch' in t for t in texte), texte)


class RigSteckdose(unittest.TestCase):
    def test_switch_on_for_demand_off_only_after_safe_shutdown_and_only_if_we_switched_on(self):
        from custom_components.angebote_wunschliste import rigsteuerung as R
        bedarf = {'bedarf': True, 'bis': 2000, 'grund': 'Wochenlauf 2026-KW50'}
        self.assertEqual(R.entscheiden(bedarf, False, False, 1000)[:2], ('an', True))
        self.assertEqual(R.entscheiden(bedarf, True, True, 1000)[:2], (None, True))              # läuft
        self.assertEqual(R.entscheiden({**bedarf, 'bis': 900}, False, False, 1000)[:2], (None, False))  # abgelaufen
        fertig = {'bedarf': False, 'heruntergefahren': True}
        self.assertEqual(R.entscheiden(fertig, True, True, 1000)[:2], ('aus', False))
        self.assertEqual(R.entscheiden(fertig, True, False, 1000)[:2], (None, False))            # von Hand an: bleibt an
        fehler = {'bedarf': False, 'heruntergefahren': False, 'text': 'Herunterfahren abgelehnt'}
        self.assertEqual(R.entscheiden(fehler, True, True, 1000)[:2], (None, True))              # kein sicheres Aus

    def test_power_cycle_when_plug_was_already_on_but_rig_stayed_off(self):
        # 13.12.: Steckdose seit der Vorwoche an, Rig aus – „Power On“ im BIOS greift nur, wenn Strom wiederkommt
        from custom_components.angebote_wunschliste import rigsteuerung as R
        pi = {'bedarf': True, 'bis': 9000, 'zyklus': 1000, 'zyklus_aus': 600, 'phase': 'stromzyklus'}
        a, v, text, z = R.entscheiden(pi, True, False, 1010)
        self.assertEqual((a, v), ('aus', False))
        self.assertIn('wieder an um', text)
        self.assertEqual(R.entscheiden(pi, False, False, 1500, z)[0], None)        # 10 Minuten aus, trotz Bedarf
        a, v, text, z = R.entscheiden(pi, False, False, 1611, z)
        self.assertEqual((a, v), ('an', True))                                      # wieder an, jetzt „von uns“
        self.assertEqual(R.entscheiden(pi, True, True, 1700, z)[:2], (None, True))  # nur einmal je Bitte
        fertig = {'bedarf': False, 'heruntergefahren': True, 'zyklus': 1000}
        self.assertEqual(R.entscheiden(fertig, True, True, 8000, z)[:2], ('aus', False))  # danach wie gewohnt aus
        self.assertEqual(R.entscheiden({**pi, 'zyklus': 2000}, True, True, 2010, z)[0], 'aus')  # neue Bitte
        self.assertEqual(R.entscheiden({**pi, 'bis': 900}, True, False, 1010)[0], None)  # Bedarf abgelaufen: nichts


class Produktwelten(unittest.TestCase):
    """Gemeldet am 3.12.: „Eier“ fand Schoko-Eier. Allgemeine Regel: Süßwaren, Tierfutter, Spirituosen und
    Körperpflege passen nur, wenn die Suche selbst dazugehört."""

    def passt(self, suche, artikel, begriffe=''):
        from custom_components.angebote_wunschliste import abgleich as A
        from custom_components.angebote_wunschliste.angebotsdatei import Angebot
        wb = A.Woerterbuch.laden()
        s = A.suche_bauen(A.bereinigen(suche), wb)
        a = Angebot(haendler='X', artikel=artikel, preis_cent=99, suchbegriffe=[b for b in begriffe.split('|') if b])
        return bool(A.treffer_finden(s, [a], wb, {}))

    def test_plain_food_does_not_find_sweets_pet_food_or_liqueur(self):
        for suche, artikel in [('Eier', 'Schoko-Eier'), ('Eier', 'Ostereier aus Vollmilchschokolade'),
                               ('Eier', 'Kinder Überraschung Eier'), ('Milch', 'Kakao-Milch'), ('Nüsse', 'Schoko-Nüsse'),
                               ('Lachs', 'Katzenfutter mit Lachs'), ('Ostereier', 'Schoko-Ostereier')]:
            self.assertFalse(self.passt(suche, artikel), (suche, artikel))
        self.assertFalse(self.passt('Eier', 'Milka Feine Eier', 'Eier|Schokolade|Ostern'))        # auch nicht über Suchbegriffe
        # echte Fälle aus der Datenbank (KW 48/49): einzig diese vier Treffer entfielen
        for suche, artikel in [('Kartoffeln', 'Niederegger Marzipankartoffeln je 150-g-Btl.'),
                               ('Milch', 'REWE Beste Wahl Kuchenglasur Edel-Kakao oder Vollmilch'),
                               ('Hähnchen', 'Dokas Hundesnack Kaustange mit Huhn oder Ente'),
                               ('Spülmaschinentabs', 'GLENALBA Blended Scotch Whisky Sherry Cask Finish')]:
            self.assertFalse(self.passt(suche, artikel), (suche, artikel))

    def test_matching_world_and_brands_still_match(self):
        for suche, artikel in [('Eier', 'Freiland-Eier, Größe M'), ('Eier', 'Bio-Eier'), ('Schokoeier', 'Schoko-Eier'),
                               ('Kekse', 'Schoko-Kekse'), ('Eis', 'Schokoladeneis'), ('Milka', 'Milka Schoko Eier'),
                               ('Milka', 'Milka Alpenmilch Schokolade'), ('Lachs', 'Räucherlachs'), ('Handschuhe', 'Gummihandschuhe'),
                               ('Ostereier', 'Ostereier, gefärbt'), ('Chips', 'Kartoffel-Chips mit Trüffel-Geschmack'),
                               ('Spülung', 'Pantene Pro-V Shampoo oder Spülung')]:
            self.assertTrue(self.passt(suche, artikel), (suche, artikel))


class Gemeldet0312(unittest.TestCase):
    """Einkaufsliste vom 3.12. und Durchsicht aller Begriffe an den echten Angeboten: Wörter, die nur zufällig
    mit einem Begriff enden, passen nicht."""

    def test_false_compound_heads(self):
        falsch = [('Eier', 'Michel alkohol-freier Glühwein'), ('Eier', 'Zuckerfreier Sirup'), ('Müsli', 'Chicken Crunchy'),
                  ('Toilettenpapier', 'Tempo feuchtes Toilettenpapier'), ('Lauch', 'Knoblauch'), ('Nudeln', 'Zahnpasta'),
                  ('Essig', 'Waschmittel flüssig'), ('Wein', 'Wildschwein-Gulasch'), ('Wein', 'Rosen, 10 Stück'),
                  ('Eis', 'Götterspeise'), ('Eis', 'Puffreis'), ('Deo', 'Fenster-Raffrollo'), ('Spülung', 'Mundspülung'),
                  ('Pudding', 'Géramont'), ('Kekse', 'Knabbergebäck')]
        for suche, artikel in falsch:
            self.assertFalse(Produktwelten.passt(self, suche, artikel), (suche, artikel))

    def test_real_items_still_match(self):
        richtig = [('Eier', 'Freilandeier'), ('Müsli', 'Crunchy Müsli Schoko'), ('Toilettenpapier', 'Hakle Toilettenpapier'),
                   ('feuchtes Toilettenpapier', 'Tempo feuchtes Toilettenpapier'), ('Lauch', 'Porree'), ('Nudeln', 'Bandnudeln'),
                   ('Essig', 'Balsamico Essig'), ('Wein', 'Rosé Wein'), ('Wein', 'Glühwein'), ('Eis', 'Stieleis'),
                   ('Deo', 'Axe Deospray'), ('Pudding', 'Grießpudding'), ('Kekse', 'Haferkekse')]
        for suche, artikel in richtig:
            self.assertTrue(Produktwelten.passt(self, suche, artikel), (suche, artikel))


class Gemeldet0312b(unittest.TestCase):
    """„Regina Küchentücher“ kam als Toilettenpapier: der Suchbegriff vom Rig nannte auch Toilettenpapier."""

    def test_rig_terms_do_not_turn_a_different_product_into_the_wish(self):
        for artikel, beschreibung, begriffe in [('Regina Küchentücher', '4 Rollen', 'Küchentücher|Küchenrolle|Toilettenpapier'),
                                                ('Regina', 'Küchentücher 4 Rollen', 'Küchenrolle|Toilettenpapier'),
                                                ('Edeka Küchenrolle', '', 'Toilettenpapier')]:
            self.assertFalse(self.passt('Toilettenpapier', artikel, beschreibung, begriffe), artikel)
        self.assertTrue(self.passt('Toilettenpapier', 'Regina Komfort', '8 Rollen à 150 Blatt', 'Toilettenpapier|Klopapier'))
        self.assertTrue(self.passt('Küchenrolle', 'Regina Küchentücher', '4 Rollen', 'Küchentücher|Küchenrolle|Toilettenpapier'))
        self.assertTrue(self.passt('Schokolade', "M&M'S Peanut", '', 'Schokolinsen|Schokodragees|Schokolade'))

    def passt(self, suche, artikel, beschreibung, begriffe):
        from custom_components.angebote_wunschliste import abgleich as A
        from custom_components.angebote_wunschliste.angebotsdatei import Angebot
        wb = A.Woerterbuch.laden()
        a = Angebot(haendler='EDEKA', artikel=artikel, beschreibung=beschreibung, preis_cent=299,
                    suchbegriffe=[b for b in begriffe.split('|') if b])
        return bool(A.treffer_finden(A.suche_bauen(A.bereinigen(suche), wb), [a], wb, {}))


class Bestpreis(unittest.TestCase):
    """„*“ vor Angeboten, die für genau diesen Wunsch/Eintrag so günstig sind wie in keiner Woche davor (Verlauf aus
    der Angebotsdatenbank des Pi). Gemeldet: Pfanner Eistee bei Aldi 0,99 €, vorher 1,29 €."""

    def verlauf(self):
        from custom_components.angebote_wunschliste import angebotsdatei
        roh = ('woche;haendler;artikel;variante;menge;preis_eur;app_preis_eur;streichpreis_eur;grundpreis_eur;'
               'grundpreis_einheit;gueltig_von;gueltig_bis;status;quelle;prospekt_seite;quelle_url\n'
               '2026-KW48;KAUFLAND;PFANNER Eistee;;;1,19;;;0,60;l;2026-11-23;2026-11-28;bestaetigt;prospekt_pdf;1;\n'
               '2026-KW49;LIDL;PFANNER Eistee;;;1,29;;;0,65;l;2026-11-30;2026-12-05;bestaetigt;prospekt_pdf;1;\n'
               '2026-KW49;PENNY;Kerrygold Original Irische Butter;;;1,99;;;7,96;kg;2026-11-30;2026-12-05;bestaetigt;prospekt_pdf;1;\n'
               '2026-KW50;ALDI_NORD;PFANNER Eistee;;;0,99;;;0,50;l;2026-12-07;2026-12-12;bestaetigt;prospekt_pdf;1;\n')
        return logik.Verlauf(angebotsdatei.aus_bytes(roh.encode('utf-8-sig'), 'angebote.csv'))

    def tabelle(self, *zeilen):
        kopf = KOPF + ';Suchbegriffe'
        return '\n'.join([kopf] + [f"{h};1;{a};;{m};{p};;;;{g};2026-12-07;2026-12-12;bestaetigt;;;;verlässlich;"
                                    for h, a, m, p, g in zeilen]).encode('utf-8-sig')

    def test_star_when_cheaper_than_all_earlier_weeks_of_this_wish(self):
        heute = datetime.date(2026, 12, 7)
        raw = self.tabelle(('ALDI_NORD', 'PFANNER Eistee', '2 l', '0,99', '0,50 €/l'),
                           ('PENNY', 'Kerrygold Original Irische Butter', '250 g', '2,22', '8,88 €/kg'))
        alle, aktuell = logik.angebote_lesen(raw, heute)
        a, _, _ = logik.planen([{'uid': '1', 'summary': 'Pfanner Eistee'}, {'uid': '2', 'summary': 'Kerrygold'}], {}, alle,
                               aktuell, {}, {'max_vorschlaege': 2}, heute, verlauf=self.verlauf())
        texte = {x.text for x in a}
        self.assertIn('W: Pfanner Eistee / *Aldi 0,99', texte)            # 0,50 €/l < 0,60 (KW 48) und 0,65 (KW 49)
        self.assertIn('W: Kerrygold / Penny 2,22', texte)                 # 8,88 €/kg > 7,96 in KW 49: kein Stern
        b, _, _ = logik.planen([{'uid': '1', 'summary': 'Pfanner Eistee'}], {}, alle, aktuell, {}, {'max_vorschlaege': 2},
                               heute)
        self.assertEqual(b[0].text, 'W: Pfanner Eistee / Aldi 0,99')     # ohne Verlauf kein Stern
        from custom_components.angebote_wunschliste import listeneintrag
        self.assertTrue(listeneintrag.ist_unser_zusatz('*Kerrygold Penny 1,66 · Weihbauer Rewe 1,99', ['Penny', 'Rewe']))
        self.assertTrue(listeneintrag.ist_unser_zusatz('*Aldi 0,99', ['Aldi']))

    def test_no_star_without_earlier_offers_or_comparable_unit(self):
        from custom_components.angebote_wunschliste.angebotsdatei import Angebot
        jetzt = Angebot(haendler='ALDI_NORD', artikel='Pfanner Eistee', preis_cent=99, grundpreis_cent=50, grundpreis_einheit='l',
                        gueltig_von=datetime.date(2026, 12, 7))
        self.assertFalse(logik.ist_bestpreis(jetzt, []))
        gleiche_woche = Angebot(haendler='LIDL', artikel='Pfanner Eistee', preis_cent=79, grundpreis_cent=40,
                                grundpreis_einheit='l', gueltig_von=datetime.date(2026, 12, 8))
        self.assertFalse(logik.ist_bestpreis(jetzt, [gleiche_woche]))     # nur frühere Wochen zählen
        ohne = Angebot(haendler='ALDI_NORD', artikel='Kinder Bueno', preis_cent=249, gueltig_von=datetime.date(2026, 12, 7))
        frueher = Angebot(haendler='LIDL', artikel='Kinder Bueno', preis_cent=279, gueltig_von=datetime.date(2026, 11, 30))
        self.assertTrue(logik.ist_bestpreis(ohne, [frueher]))             # beide ohne Grundpreis: Preis zählt


class Produktart(unittest.TestCase):
    """Gemeldet: „W: KINDER Bueno / Lidl 2,49 · Eis Kaufland 3,99“. Allgemein: Ein spezieller Wunsch (Marke, Produkt)
    passt nicht auf ein Angebot, das eine andere Produktart nennt."""

    def test_brand_wish_without_other_product_type(self):
        passt = Produktwelten.passt
        self.assertFalse(passt(self, 'KINDER Bueno', 'Kinder Bueno Eis'))
        self.assertTrue(passt(self, 'KINDER Bueno', 'KINDER Bueno'))
        self.assertTrue(passt(self, 'Kinder Country', 'Kinder Country, 9 Riegel oder Bueno, 6 Riegel'))
        self.assertTrue(passt(self, 'Kinder Bueno Eis', 'Kinder Bueno Eis'))                       # wer Eis schreibt, bekommt Eis
        self.assertFalse(passt(self, 'Kerrygold', 'Kerrygold Cheddar herzhaft irischer Hartkäse'))
        self.assertTrue(passt(self, 'Kerrygold', 'Kerrygold Butter oder Streichfett'))
        self.assertTrue(passt(self, 'Milka', 'MILKA Alpenmilch Schokolade'))
        self.assertFalse(passt(self, 'Gouda', 'Frische Schweine-Cordons-bleus mit Gouda und Kochschinken'))
        # allgemeine Begriffe umfassen ihre Arten weiter
        self.assertTrue(passt(self, 'Saft', 'K-CLASSIC Apfelsaft'))
        self.assertTrue(passt(self, 'Öl', 'Natives Olivenöl extra'))
        self.assertTrue(passt(self, 'Käse', 'Salakis Schafskäse'))


class Abteilungen(unittest.TestCase):
    """Einkaufsliste in der Reihenfolge des Markts: Nummer der Abteilung vorn (Cookidoo sortiert nach Alphabet)."""

    def test_numbers_order_and_manual_edit(self):
        heute = datetime.date(2026, 11, 30)
        raw = tabelle_mit_begriffen(('PENNY', 'Kerrygold Original Irische Butter', '250 g', '2,22', 'Butter'),
                                    ('PENNY', 'Ferrero Duplo oder Kinder Riegel', '', '1,99', 'Schokoriegel|Schokolade'))
        alle, aktuell = logik.angebote_lesen(raw, heute)
        r = logik.reihenfolge_lesen(logik.REIHENFOLGE_STANDARD)
        self.assertEqual(r[:3], ['obst_gemuese', 'backwaren', 'kuehlregal'])
        self.assertEqual(logik.reihenfolge_lesen('Tiefkühl; Getränke')[:2], ['tiefkuehl', 'getraenke'])
        eink = {str(i): {'uid': str(i), 'summary': s} for i, s in enumerate(['Butter', 'Mais, Dosen', '10 Eier', 'Handschuhe'])}
        a, neu, _, orig = logik.einkauf_planen(eink, alle, aktuell, {}, {}, {'max_vorschlaege': 1}, heute, reihenfolge=r)
        texte = {x.alt: x.text for x in a}
        self.assertEqual(texte, {'Butter': '03. Butter / Kerrygold Penny 2,22', 'Mais, Dosen': '05. Mais, Dosen',
                                 '10 Eier': '03. 10 Eier', 'Handschuhe': '12. Handschuhe'})    # „10 Eier“ bleibt Menge
        # von Hand geändert („2x“ davor), Nummer und Zusatz stehen noch da: wird erkannt, nicht doppelt nummeriert
        a2, _, _, orig2 = logik.einkauf_planen({'0': {'uid': '0', 'summary': '03. 2x Butter / Kerrygold Penny 2,22'}}, alle,
                                               aktuell, neu, {}, {'max_vorschlaege': 1}, heute, reihenfolge=r)
        self.assertEqual((orig2['0'], a2), ('2x Butter', []))
        w, _, _ = logik.planen([{'uid': 'w', 'summary': 'Duplo'}], {}, alle, aktuell, {}, {'max_vorschlaege': 1}, heute,
                               reihenfolge=r)
        self.assertEqual(w[0].text, '08. W: Duplo / Penny 1,99')                 # über Suchbegriffe: Schokolade -> Süßes
        from custom_components.angebote_wunschliste import wunschliste
        self.assertTrue(wunschliste.ist_wunsch_eintrag({'uid': 'x', 'summary': '08. W: Duplo / Penny 1,99'}, {}, 'W: '))


class AbteilungPerKiUndVonHand(unittest.TestCase):
    """Unbekannte Einträge („Badeschaum“) ordnet die KI-Aufgabe einmal zu; eine von Hand geänderte Nummer gilt künftig
    für diesen Eintrag – für jeden Eintrag gleich, ohne Liste je Artikel."""

    def setUp(self):
        self.heute = datetime.date(2026, 11, 30)
        raw = tabelle_mit_begriffen(('PENNY', 'Kerrygold Original Irische Butter', '250 g', '2,22', 'Butter'))
        self.alle, self.aktuell = logik.angebote_lesen(raw, self.heute)
        self.r = logik.reihenfolge_lesen(logik.REIHENFOLGE_STANDARD)

    def plan(self, eintraege, sortierung, gedaechtnis=None):
        e = {str(i): {'uid': str(i), 'summary': s} for i, s in enumerate(eintraege)}
        a, neu, _, _ = logik.einkauf_planen(e, self.alle, self.aktuell, gedaechtnis or {}, {}, {'max_vorschlaege': 1},
                                            self.heute, reihenfolge=sortierung)
        return {x.alt: x.text for x in a}, neu

    def test_unknown_items_go_to_the_ai_once_and_its_answer_is_used(self):
        so = logik.Sortierung(self.r)
        texte, _ = self.plan(['Butter', 'Badeschaum', 'Blumenerde, 2 Säcke', '12. Luftballons'], so)
        self.assertEqual(texte['Badeschaum'], '12. Badeschaum')
        # Butter kennt das Wörterbuch; Notiz nach dem Komma und alte Nummer gehören nicht zur Frage
        self.assertEqual(sorted(so.offen.values()), ['Badeschaum', 'Blumenerde', 'Luftballons'])
        woerter = sorted(so.offen.values())
        anfrage = logik.ki_anfrage(woerter, so.reihenfolge)
        self.assertEqual(set(anfrage['structure']), {'e0', 'e1', 'e2'})
        self.assertEqual(anfrage['structure']['e0']['selector']['select']['options'], self.r)
        self.assertIn('e0: Badeschaum', anfrage['instructions'])
        ki = logik.ki_antwort(woerter, {'e0': 'drogerie_haushalt', 'e1': 'Gartencenter', 'e2': 'sonstiges'})
        self.assertEqual(ki, {'Badeschaum': 'drogerie_haushalt', 'Luftballons': 'sonstiges'})  # Unbekanntes verworfen
        self.assertEqual(logik.ki_antwort(woerter, 'kein JSON'), {})
        so2 = logik.Sortierung(self.r, {'badeschaum': {'abteilung': 'drogerie_haushalt', 'quelle': 'ki'},
                                        'luftballons': {'abteilung': 'sonstiges', 'quelle': 'ki'}})
        texte, _ = self.plan(['Badeschaum', 'Blumenerde, 2 Säcke', 'Luftballons'], so2)
        self.assertEqual(texte['Badeschaum'], '11. Badeschaum')
        self.assertEqual(list(so2.offen.values()), ['Blumenerde'])   # „Sonstiges“ von der KI: nicht erneut fragen

    def test_number_changed_by_hand_is_learned_and_wins(self):
        so = logik.Sortierung(self.r, {'badeschaum': {'abteilung': 'drogerie_haushalt', 'quelle': 'ki'}})
        texte, neu = self.plan(['Badeschaum', 'Butter'], so)
        self.assertEqual(set(texte.values()), {'11. Badeschaum', '03. Butter / Kerrygold Penny 2,22'})
        # von Hand: Badeschaum 11 -> 05, Butter 03 -> 06 (Rest des Texts unverändert)
        e = {'0': {'uid': '0', 'summary': '05. Badeschaum'}, '1': {'uid': '1', 'summary': '06. Butter / Kerrygold Penny 2,22'}}
        so2 = logik.Sortierung(self.r, so.zuordnungen)
        a, neu2, _, _ = logik.einkauf_planen(e, self.alle, self.aktuell, neu, {}, {'max_vorschlaege': 1}, self.heute,
                                             reihenfolge=so2)
        self.assertEqual(a, [])                                           # bleibt so, wie geändert
        self.assertEqual(so2.gelernt, {'badeschaum': {'abteilung': 'vorrat', 'quelle': 'hand'},
                                       'butter': {'abteilung': 'backen_wuerzen', 'quelle': 'hand'}})
        self.assertEqual(neu2['0'], {'original': 'Badeschaum', 'geschrieben': '05. Badeschaum'})
        # nächste Woche neu aufgeschrieben: gelernte Nummer, auch vor dem Wörterbuch (Butter)
        texte, _ = self.plan(['Butter', 'Badeschaum'], logik.Sortierung(self.r, so2.zuordnungen))
        self.assertEqual(texte, {'Butter': '06. Butter / Kerrygold Penny 2,22', 'Badeschaum': '05. Badeschaum'})
        # Nummer außerhalb der Abteilungen: nichts gelernt, Eintrag bekommt wieder seine Nummer
        so3 = logik.Sortierung(self.r, so.zuordnungen)
        a, _, _, _ = logik.einkauf_planen({'0': {'uid': '0', 'summary': '13. Badeschaum'}}, self.alle, self.aktuell, neu, {},
                                          {'max_vorschlaege': 1}, self.heute, reihenfolge=so3)
        self.assertEqual((so3.gelernt, [x.text for x in a]), ({}, ['11. Badeschaum']))

    def test_wish_entry_number_changed_by_hand_stays_a_wish(self):
        w = [{'uid': 'w', 'summary': 'Butter'}, {'uid': 'v', 'summary': 'Vogelhaus'}]
        so = logik.Sortierung(self.r)
        a, g, _ = logik.planen(w, {}, self.alle, self.aktuell, {}, {'max_vorschlaege': 1}, self.heute, reihenfolge=so)
        self.assertEqual([x.text for x in a], ['03. W: Butter / Kerrygold Penny 2,22'])
        self.assertEqual(so.offen, {})                    # Wunsch ohne Angebot steht nicht auf der Liste: keine KI-Frage
        g['w']['uid'] = 'e1'
        eink = {'e1': {'uid': 'e1', 'summary': '07. W: Butter / Kerrygold Penny 2,22'}}
        so2 = logik.Sortierung(self.r)
        a, g2, _ = logik.planen(w, eink, self.alle, self.aktuell, g, {'max_vorschlaege': 1}, self.heute, reihenfolge=so2)
        self.assertEqual(a, [])
        self.assertEqual(so2.gelernt, {'butter': {'abteilung': 'fruehstueck', 'quelle': 'hand'}})
        self.assertEqual((g2['w']['uid'], g2['w']['geschrieben']), ('e1', '07. W: Butter / Kerrygold Penny 2,22'))


class Wunschabgleich(unittest.TestCase):
    def plan(self, wuensche, raw, einkauf=None, gedaechtnis=None):
        alle, aktuell = logik.angebote_lesen(raw, HEUTE)
        return logik.planen([{'uid': str(i), 'summary': w} for i, w in enumerate(wuensche)], einkauf or {}, alle, aktuell,
                            gedaechtnis or {}, {'praefix': 'Wunsch: ', 'max_vorschlaege': 2}, HEUTE)

    def test_specific_and_general_wishes_and_unsure_marker(self):
        raw = tabelle(('PENNY', "M&M'S Peanut", '1,99', 'bestaetigt'), ('REWE', 'Ferrero Küsschen', '2,49', 'bestaetigt'),
                      ('LIDL', 'FIN CARRÉ Tafelschokolade', '0,75', 'bestaetigt'),
                      ('PENNY', 'Original-Tamagotchi', '14,99', 'unsicher'))
        aktionen, neu, ueb = self.plan(["M&M's", 'Ferrero Rocher', 'Schokolade', 'Tamagotchi'], raw)
        texte = {a.text for a in aktionen if a.art == 'hinzufuegen'}
        self.assertIn("Wunsch: M&M's / Peanut Penny 1,99", texte)
        self.assertFalse(any(t.startswith('Wunsch: Ferrero') for t in texte))          # Küsschen sind keine Rocher
        self.assertTrue(any(t.startswith('Wunsch: Schokolade / ') for t in texte))
        self.assertIn('Wunsch: Tamagotchi / Penny 14,99 (unsicher)', texte)
        self.assertFalse(any(a.art == 'entfernen' for a in aktionen))

    def test_already_on_shopping_list_is_not_doubled(self):
        raw = tabelle(('PENNY', "M&M'S Peanut", '1,99', 'bestaetigt'))
        aktionen, _, ueb = self.plan(["M&M's"], raw, einkauf={'a': {'uid': 'a', 'summary': "M&M's Peanut"}})
        self.assertEqual([a for a in aktionen if a.art == 'hinzufuegen'], [])
        self.assertTrue(ueb[0]['doppelt'])


class Gemeldet2212(unittest.TestCase):
    """22.12.: „201. Rucola, 50 g › *Popp“ und Milch-Treffer, in denen „Milch“ nur vorkommt (Zutat, Marke, Geschmack)."""

    def treffer(self, wunsch, raw):
        from custom_components.angebote_wunschliste import abgleich
        wb = abgleich.Woerterbuch.laden()
        alle, _ = logik.angebote_lesen(raw, HEUTE)
        suche = abgleich.suche_bauen(wunsch, wb)
        return {t.angebot.artikel for t in abgleich.treffer_finden(suche, alle, wb, {}) if t.staerke >= 2}

    def test_rucola_is_not_every_salad_the_rig_tagged(self):
        raw = tabelle_mit_begriffen(('EDEKA', 'Popp Feinkostsalat', 'versch. Sorten, 150 g', '1,29', 'Salat|Feinkostsalat'),
                                    ('ALDI_NORD', 'Rucola', '125-g-Schale', '0,69', 'Salat|Rucola'),
                                    ('REWE', 'Frischkäsezubereitung mit Rucola, Knoblauch und Walnuss', 'je 100 g', '1,49',
                                     'Frischkäse'))
        self.assertEqual(self.treffer('Rucola, 50 g', raw), {'Rucola'})
        self.assertIn('Popp Feinkostsalat', self.treffer('Salat', raw))  # der Oberbegriff findet ihn weiter

    def test_milk_only_where_the_product_is_milk(self):
        keine_milch = ['Baldauf Wildblume deutscher Schnittkäse aus Heumilch', 'HEMME MILCH Fruchtjoghurt',
                       'SALZBURGMILCH Österr. Hartkäse', 'VISS Scheuermilch', 'Milka Weihnachtsmann mit Alpenmilch',
                       'Milka Tender Milch', 'Lindt Lindor Milch', 'Ritter Sport Alpenmilch',
                       'Dominosteine Vollmilch oder Zartbitter', 'MISTER CHOC Milch Freunde',
                       'REWE Beste Wahl Weihnachtsmänner Edelvollmilch', 'MÜLLER Müller-milch Versch. Sorten',
                       'ZOOROYAL Junior Pastete Reich an Kalb, mit Milch']
        milch = ['LANDLIEBE Haltbare Landmilch', 'Weihenstephan Milch versch. Sorten', 'MILBONA Haltbare Vollmilch',
                 'ARLA Haltbare Bio-Weidemilch', 'BÄRENMARKE Haltbare Milch 3,5% oder 1,5% Fett',
                 'Schwarzwaldmilch Protein H-Milch']
        raw = tabelle(*[('KAUFLAND', a, '1,99', 'bestaetigt') for a in keine_milch + milch])
        self.assertEqual(self.treffer('Milch', raw), set(milch))

    def test_ingredient_rule_keeps_whole_products(self):
        raw = tabelle(('LIDL', 'AXE 3 in 1 Duschgel', '2,99', 'bestaetigt'),
                      ('LIDL', 'Trollinger mit Lemberger QbA, Rotwein, halbtrocken', '3,99', 'bestaetigt'),
                      ('PENNY', 'COCA-COLA oder FANTA Erfrischungsgetränk', '0,99', 'bestaetigt'),
                      ('KAUFLAND', 'KERRYGOLD Orig. irischer Cheddar', '2,49', 'bestaetigt'),
                      ('PENNY', 'MILKA Weihnachtsmann Alpenmilch', '1,29', 'bestaetigt'),
                      ('LIDL', 'MILKA Kekse/Küchlein', '1,99', 'bestaetigt'),
                      ('EDEKA', 'Kräutertopf, aus Deutschland, versch. Sorten, z. B. Basilikum', '1,49', 'bestaetigt'),
                      ('PENNY', 'Frische Pizzabratwurst Vom Schwein, gewürzt, mit Käse', '3,49', 'bestaetigt'))
        self.assertEqual(self.treffer('Duschgel', raw), {'AXE 3 in 1 Duschgel'})
        self.assertIn('Trollinger mit Lemberger QbA, Rotwein, halbtrocken', self.treffer('Wein', raw))
        self.assertIn('COCA-COLA oder FANTA Erfrischungsgetränk', self.treffer('Cola', raw))
        self.assertEqual(self.treffer('Käse', raw), {'KERRYGOLD Orig. irischer Cheddar'})   # nicht die Bratwurst „mit Käse“
        self.assertIn('MILKA Weihnachtsmann Alpenmilch', self.treffer('Schokolade', raw))
        self.assertIn('MILKA Kekse/Küchlein', self.treffer('Kekse', raw))
        self.assertIn('Kräutertopf, aus Deutschland, versch. Sorten, z. B. Basilikum', self.treffer('Basilikum', raw))


class RechnenImEigenenProzess(unittest.TestCase):
    """23.12. (0.13.2): Home Assistant hing bei jedem Abgleich bis zu einer Minute. Abgleich und Rezeptvorschläge rechnen
    jetzt in einem eigenen Prozess (rechenkern.py); das Ergebnis muss dasselbe sein wie im Prozess gerechnet."""

    RAW = None

    @classmethod
    def setUpClass(cls):
        cls.RAW = tabelle(('ALDI_NORD', 'MILBONA Haltbare Vollmilch', '0,99', 'bestaetigt'),
                          ('REWE', 'Meggle Butter', '1,79', 'bestaetigt'),
                          ('EDEKA', 'Kerrygold Original Irische Butter', '2,22', 'bestaetigt'),
                          ('PENNY', 'Speisekartoffeln, 2,5 kg', '2,49', 'unsicher'))

    def auftrag(self, art):
        if art == 'rechnen':
            einkauf = [{'uid': 'a', 'summary': 'Butter', 'status': 'needs_action'},
                       {'uid': 'b', 'summary': 'Kartoffeln', 'status': 'needs_action'}]
            return {'raw': self.RAW, 'wuensche': [{'uid': 'w1', 'summary': 'Milch'}], 'einkauf': einkauf,
                    'gedaechtnis': {}, 'gedaechtnis_einkauf': {}, 'einst': {'praefix': 'W: '}, 'heute': HEUTE,
                    'einkauf_alle': einkauf, 'zuordnungen': {}, 'maerkte_aus': [], 'woche_vorher': None, 'ersatz': {}}
        rezepte = [{'id': 'r1', 'name': 'Kartoffelpüree', 'portionen': 4,
                    'zutaten': [{'name': 'Kartoffeln', 'menge': '1 kg'}, {'name': 'Butter', 'menge': '50 g'},
                                {'name': 'Milch', 'menge': '200 ml'}, {'name': 'Salz', 'menge': '1 Prise'}]}]
        return {'liste': rezepte, 'raw': self.RAW, 'heute': HEUTE, 'vorrat': None, 'preise': {}}

    def im_eigenen_prozess(self, art):
        import os
        import pickle
        import subprocess
        pfad = Path(__file__).resolve().parents[1] / 'custom_components' / 'angebote_wunschliste' / 'rechenkern.py'
        umgebung = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
        umgebung['PYTHONHASHSEED'] = '0'
        r = subprocess.run([sys.executable, '-P', '-s', str(pfad), 'custom_components.angebote_wunschliste'],
                           input=pickle.dumps({'art': art, 'args': self.auftrag(art), 'verlauf': None}),
                           capture_output=True, env=umgebung, cwd='/', timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        antwort = pickle.loads(r.stdout)
        self.assertTrue(antwort['ok'], antwort.get('spur'))
        return pickle.loads(antwort['ergebnis'])

    def test_abgleich_gleich(self):
        from custom_components.angebote_wunschliste import rechenkern
        hier = rechenkern.rechnen(**self.auftrag('rechnen'))
        dort = self.im_eigenen_prozess('rechnen')
        self.assertEqual(hier[:2], dort[:2])
        self.assertEqual([(a.art, a.text, a.alt, a.uid) for a in hier[2]], [(a.art, a.text, a.alt, a.uid) for a in dort[2]])
        self.assertEqual(hier[3:-1], dort[3:-1])
        self.assertTrue(any(a.art == 'hinzufuegen' and 'Milch' in a.text for a in dort[2]))

    def test_rezepte_gleich(self):
        from custom_components.angebote_wunschliste import rechenkern
        hier = rechenkern.rezepte_bewerten(**self.auftrag('rezepte'))
        self.assertEqual(hier, self.im_eigenen_prozess('rezepte'))
        self.assertEqual(hier[0]['name'], 'Kartoffelpüree')

    def test_tabelle_unlesbar_meldet_wertfehler(self):
        import os
        import pickle
        import subprocess
        pfad = Path(__file__).resolve().parents[1] / 'custom_components' / 'angebote_wunschliste' / 'rechenkern.py'
        args = dict(self.auftrag('rechnen'), raw=b'<html>keine Tabelle</html>')
        r = subprocess.run([sys.executable, '-P', '-s', str(pfad), 'custom_components.angebote_wunschliste'],
                           input=pickle.dumps({'art': 'rechnen', 'args': args, 'verlauf': None}), capture_output=True,
                           env={k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}, timeout=300)
        antwort = pickle.loads(r.stdout)
        self.assertFalse(antwort['ok'])
        self.assertTrue(antwort['wertfehler'])

    def test_textaufbereitung_zwischengespeichert_gleich(self):
        from custom_components.angebote_wunschliste import abgleich
        for t in ("M&M'S Peanut", 'Süßrahmbutter', 'Crème fraîche', '', None, 'Lay’s Chips'):
            self.assertEqual(abgleich.norm(t), abgleich._norm_roh(t))
            self.assertEqual(abgleich.flach(t), abgleich._NICHT_ALNUM.sub('', abgleich._norm_roh(t)))


class NurDasProdukt(unittest.TestCase):
    """0.14.1: Zutaten, Füllungen, Geschmacksrichtungen, Gerichte und fremde Produkte einer Marke sind kein Treffer."""

    def treffer(self, eintrag, artikel, beschreibung='', begriffe=()):
        from custom_components.angebote_wunschliste import abgleich, angebotsdatei
        a = angebotsdatei.Angebot(haendler='REWE', artikel=artikel, beschreibung=beschreibung, preis_cent=79,
                                  suchbegriffe=list(begriffe))
        wb = self.wb
        return any(t.staerke >= 2 for t in abgleich.treffer_finden(abgleich.suche_bauen(eintrag, wb), [a], wb))

    @classmethod
    def setUpClass(cls):
        from custom_components.angebote_wunschliste import abgleich
        cls.wb = abgleich.Woerterbuch.laden()

    def test_boerekstangen_sind_kein_rinderhackfleisch(self):
        text = 'Strudelteigrolle, gefüllt mit Rinderhackfleisch, je St.'
        for eintrag in ('Rinderhackfleisch', 'Rinderhack', 'Hackfleisch', 'Hack'):
            for begriffe in (['Rinderhackfleisch'], ['Teigrolle', 'Rinderhackfleisch', 'Hackfleisch'], ['Börek', 'Hackfleisch']):
                self.assertFalse(self.treffer(eintrag, 'Börekstangen', text, begriffe), (eintrag, begriffe))
        self.assertTrue(self.treffer('Börek', 'Börekstangen', text, ['Börek']))

    def test_fuellung_als_aufzaehlung(self):
        self.assertFalse(self.treffer('Hackfleisch', 'Teigrollen', 'gefüllt mit Spinat, Hackfleisch oder Käse; 400 g',
                                      ['Teigrollen', 'Hackfleisch']))

    def test_gerichte(self):
        self.assertFalse(self.treffer('Hackfleisch', 'Lasagne Bolognese', '400 g', ['Hackfleisch']))
        self.assertFalse(self.treffer('Salami', 'Pizza Salami', '320 g', ['Pizza', 'Salami']))
        self.assertTrue(self.treffer('Pizza', 'Pizza Salami', '320 g', ['Pizza']))
        self.assertTrue(self.treffer('Nudeln', 'Tortellini', '500 g', ['Tortellini', 'Nudeln']))

    def test_geschmacksrichtung(self):
        self.assertFalse(self.treffer('Knoblauch', 'HEINZ', 'Feinkostsauce Versch. Sorten, z. B. Curry-Mango oder Knoblauch; 220 ml',
                                      ['Soße', 'Knoblauch']))
        self.assertTrue(self.treffer('Milchreis', 'MÜLLER', 'Versch. Sorten, z. B. Milchreis Classic oder Zimt; 200 g',
                                     ['Milchreis']))

    def test_marke_mit_anderem_produkt(self):
        self.assertFalse(self.treffer('Toilettenpapier', 'KOKETT', 'Silvesterservietten 3-lagig; 20er-Packung', ['Servietten']))
        self.assertFalse(self.treffer('Bier', 'KROMBACHER’S', 'Fassbrause Alkoholfrei; 0,5-L-Dose', ['Fassbrause', 'Limonade']))
        self.assertTrue(self.treffer('Bier', 'Warsteiner', 'Pilsener; 0,5-L-Dose', ['Bier', 'Pils']))
        self.assertTrue(self.treffer('Bier', 'Warsteiner', 'Pilsener; 0,5-L-Dose'))
        self.assertTrue(self.treffer('Schnitzel', 'Putenschnitzel', 'Frisch; 500 g', ['Putenschnitzel', 'Pute']))

    def test_haengender_bindestrich(self):
        self.assertFalse(self.treffer('Wein', 'Wein-/Cocktailzubehör', 'je Stück'))
        self.assertTrue(self.treffer('Butter', 'Süßrahm- oder Sauerrahmbutter', '250 g'))

    def test_richtige_treffer_bleiben(self):
        for eintrag, artikel, text, begriffe in (
                ('Rinderhackfleisch', 'Rinderhackfleisch', 'Frisch; zum Braten; 500 g', ['Rinderhackfleisch', 'Hackfleisch']),
                ('Hackfleisch', 'Gemischtes Hackfleisch', 'vom Rind und Schwein', ['Hackfleisch']),
                ('Rinderhackfleisch', 'GUT BIO', 'Rinderhackfleisch Frisch; 400 g', ['Rinderhackfleisch']),
                ('Hähnchen', 'Hähnchen-Raclette-Platte', 'aus dem Hähnchenbrustfilet; 400 g', ['Hähnchen']),
                ('Butter', 'Kerrygold Original', 'Irische 250 g', ['Butter']),
                ('Käse', 'MILRAM', 'Reibekäse Pizzaliebe oder Auflaufliebe; 150 g', ['Reibekäse', 'Käse'])):
            self.assertTrue(self.treffer(eintrag, artikel, text, begriffe), (eintrag, artikel))


class EchteFaelle(NurDasProdukt):
    """Aus der Wochentabelle vom 28.12.: EDEKA, REWE und PENNY schreiben die ganze Beschreibung in den Artikelnamen."""

    def test_artikelname_mit_ganzer_beschreibung(self):
        falsch = (
            ('Rinderhackfleisch', 'Börekstangen Strudelteigrolle, gefüllt mit Rinderhackfleisch, je St.', '',
             ['Börek', 'Strudelteigrolle', 'Fleischteigrolle']),
            ('Rinderhackfleisch', 'Teigrolle, gefüllt mit Rinderhackfleisch, je St.', '', []),
            ('Rinderhackfleisch', 'MÜHLENHOF Frisches Hackfleisch, gemischt Vom Schwein und Rind, je 500-g-Packung', '',
             ['Hackfleisch', 'Fleisch']),
            ('Paprika', 'Chio Tortillas Paprika Wild, je 110-g-Btl.', '', ['Tortillas']),
            ('Eier', 'KIDS WORLD Dessert-Ei Versch. Sorten, je 70 g', '', ['Dessert-Ei']),
            ('Eier', 'Kartoffelsalat mit Ei 100 g', '', ['Kartoffelsalat']),
            ('Möhren', 'Pastinaken oder Petersilienwurzeln, Kl. I 500 g', '', ['Pastinaken', 'Petersilienwurzeln']),
            ('Zitronen', 'BÄCKERKRÖNUNG 4 kleine Kuchen Zitrone, je 4 x 35 g', '', ['Kuchen', 'Zitronenkuchen']),
            ('Batterien', 'Feuerwerks-Batterie »Ryu« je Pckg.', '', ['Feuerwerksbatterie', 'Feuerwerk']),
            ('Sahne', 'Coppenrath & Wiese Sahne Rolle versch. Sorten 400 g', '', ['Sahne', 'Sahnerolle', 'Milchprodukt']),
            ('Lachs', 'DELUXE Lammlachse', 'In Gewürzmarinade.', ['Lammlachse', 'Fisch', 'Lachs']),
            ('Waschmittel', 'Perwoll Renew 7 Weichspüler versch. Sorten', '', ['Weichspüler', 'Waschmittel', 'Wäsche']),
            ('Spaghetti', 'HILCONA Pfannen-Gnocchi', 'Versch. Sorten.', ['Gnocchi', 'Teigwaren', 'Pasta']),
            ('Bohnen', 'JACOBS Barista Editions Ganze Bohnen', '', ['Kaffeebohnen', 'Kaffee', 'Ganze Bohnen']))
        richtig = (
            ('Rinderhackfleisch', 'METZGERFRISCH Frisches Rin der-Hackfleisch', 'Je 500 g',
             ['Rinder-Hackfleisch', 'Hackfleisch', 'Rindfleisch']),
            ('Rinderhackfleisch', 'Rinderhackfleisch SB-verpackt, 500 g', '', ['Rinderhackfleisch', 'Hackfleisch']),
            ('Hackfleisch', 'METZGERFRISCH Frisches Hackfleisch Light', 'Gemischt. 1 kg', ['Hackfleisch Light', 'Hackfleisch']),
            ('Paprika', 'Grüne Paprika', 'Klasse I', ['Paprika', 'grüne Paprika']),
            ('Kaffee', 'JACOBS Barista Editions Ganze Bohnen', '', ['Kaffeebohnen', 'Kaffee', 'Ganze Bohnen']),
            ('Lachs', 'FISCHERSTOLZ Norwegische Lachsfilet-Portionen', 'Je 8x 125 g', ['Lachsfilet', 'Lachs', 'Fisch']),
            ('Käse', 'MILBONA 4-Käse-Mix XXL', '', ['Käse-Mix', 'Geriebener Käse', 'Käse']),
            ('Thunfisch', 'Followfood Thunfisch Filets in nativem Bio-Olivenöl', '', ['Thunfischfilets']),
            ('Hanuta', 'HANUTA', 'Je 220 g', ['Waffeln']),
            ('Alpenhain Back-Cammenbert', 'ALPENHAIN Back-Käse', 'Je 200 g', ['Backkäse', 'Käse']))
        for eintrag, artikel, text, begriffe in falsch:
            self.assertFalse(self.treffer(eintrag, artikel, text, begriffe), (eintrag, artikel))
        for eintrag, artikel, text, begriffe in richtig:
            self.assertTrue(self.treffer(eintrag, artikel, text, begriffe), (eintrag, artikel))

    def test_tippfehler_nur_in_langen_woertern(self):
        self.assertEqual(self.wb.berichtigt('backcammenbert'), 'backcamembert')
        for w in ('crunchies', 'fruehstueckssnack', 'hanuta', 'knoppers'):
            self.assertEqual(self.wb.berichtigt(w), w)

    def test_grundpreis_aus_der_packung(self):
        from custom_components.angebote_wunschliste.angebotsdatei import grundpreis_berechnen as g
        self.assertEqual(g('Rougette Ofenkäse versch. Sorten 320 g', 399), (1247, 'kg'))
        self.assertEqual(g('Happy Day Fruchtsaft versch. Sorten 1 L', 199), (199, 'l'))
        for text in ('Dr. Oetker Pudding 400 -500 g', 'je 2 x 200-g-Pckg.', '350 g oder 500 g', 'Kaffeezubereiter für ca. 500 ml'):
            self.assertEqual(g(text, 299), (None, None), text)

    def test_bestaetigtes_angebot_vor_unsicherem(self):
        raw = tabelle_mit_begriffen(('EDEKA', 'Nutella Brotaufstrich 750 g 1 kg = 6,65', '', '4,99', 'Brotaufstrich|Nutella'),
                                    ('EDEKA', 'Nutella Brotaufstrich 750 g – bitte prüfen', '', '3,33', 'Brotaufstrich'),
                                    ('LIDL', 'NUTELLA', 'Je 825 g', '5,79', 'Nutella|Schokocreme')).replace(
            b'3,33;;;;;2026-11-30;2026-12-05;bestaetigt', b'3,33;;;;;2026-11-30;2026-12-05;unsicher')
        alle, aktuell = logik.angebote_lesen(raw, HEUTE)
        _, wahl, _ = logik.markt_wahl('Nutella', aktuell, self.wb, HEUTE, {}, logik.haendler_index(alle), None, ['edeka', 'lidl'])
        self.assertEqual((wahl.markt, wahl.vorschlag.preis_cent), ('edeka', 499))
