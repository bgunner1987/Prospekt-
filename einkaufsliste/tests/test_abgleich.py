import datetime
import tempfile
import unittest
from pathlib import Path

from hilfen import BEISPIEL

import abgleich as ab
import angebotsdatei as ad
import listeneintrag as le

HEUTE = datetime.date(2026, 12, 1)


class CsvSchnittstelle(unittest.TestCase):
    def schreiben(self, text, name='t.csv'):
        d = tempfile.mkdtemp()
        p = Path(d) / name
        p.write_text(text, encoding='utf-8-sig')
        return p

    def test_wochentabelle_der_erkennung(self):
        alle = ad.lesen(BEISPIEL)
        kerry = next(a for a in alle if a.artikel.startswith('KERRYGOLD'))
        self.assertEqual((kerry.haendler, kerry.preis_cent, kerry.streichpreis_cent), ('PENNY', 199, 279))
        self.assertEqual((kerry.grundpreis_cent, kerry.grundpreis_einheit), (796, 'kg'))
        self.assertEqual((kerry.gueltig_von, kerry.gueltig_bis, kerry.status), (datetime.date(2026, 11, 30), datetime.date(2026, 12, 5), 'bestaetigt'))
        meggle = next(a for a in alle if a.artikel.startswith('Meggle'))
        self.assertEqual(meggle.app_preis_cent, 189)

    def test_datenbank_export_mit_formelschutz_und_woche(self):
        p = self.schreiben('woche;haendler;artikel;variante;menge;preis_eur;app_preis_eur;streichpreis_eur;grundpreis_eur;'
                           'grundpreis_einheit;gueltig_von;gueltig_bis;status;quelle;prospekt_seite;quelle_url\n'
                           "2026-KW49;REWE;'-20% Butter;;250 g;1,79;;;7,16;kg;;;bestaetigt;prospekt_pdf;3;\n"
                           '2026-KW49;REWE;(Preis ohne erkannte Beschreibung);s3-x;;0,99;;;;;;;offen;prospekt;3;\n')
        alle = ad.lesen(p)
        self.assertEqual(len(alle), 1)
        a = alle[0]
        self.assertEqual((a.artikel, a.preis_cent, a.grundpreis_cent, a.menge), ('-20% Butter', 179, 716, '250 g'))
        self.assertEqual(a.gueltig_bis, datetime.date(2026, 12, 5))  # Samstag der KW49

    def test_andere_trenner_und_fehlende_pflichtspalte(self):
        p = self.schreiben('Markt,Produkt,Preis\nLidl,Butter,"1,99"\n')
        self.assertEqual([(a.haendler, a.artikel, a.preis_cent) for a in ad.lesen(p)], [('Lidl', 'Butter', 199)])
        with self.assertRaises(ad.DateiFehler):
            ad.lesen(self.schreiben('Händler;Artikel\nREWE;Butter\n'))

    def test_preise_und_grundpreise(self):
        for text, cent in [('1,99', 199), ('1.99 €', 199), ('-.99', 99), ('12,-', 1200), ('1.299,00', 129900), ('', None), ('x', None)]:
            self.assertEqual(ad.euro_cent(text), cent, text)
        self.assertEqual(ad.grundpreis('7,96 – 9,20 €/kg'), (796, 'kg'))
        self.assertEqual(ad.grundpreis('1,98 €/l'), (198, 'l'))
        self.assertEqual(ad.grundpreis(''), (None, None))

    def test_doppelte_zeilen_aus_zwei_dateien_zaehlen_einmal(self):
        p2 = self.schreiben('haendler;artikel;preis_eur;gueltig_bis;status\nPENNY;KERRYGOLD Original Irische Butter;1,99;2026-12-05;offen\n'
                            'PENNY;Neu nur in der Datenbank;0,49;2026-12-05;offen\n', 'angebote.csv')
        alle, bericht = ad.alle_lesen([BEISPIEL, p2, '/gibt/es/nicht.csv'])
        self.assertEqual([b['status'] for b in bericht], ['ok', 'ok', 'fehlt'])
        self.assertEqual(bericht[1]['neu'], 1)
        kerry = [a for a in alle if 'KERRYGOLD Original' in a.artikel]
        self.assertEqual([a.status for a in kerry], ['bestaetigt'])  # die zuerst genannte Datei gewinnt

    def test_nur_gueltige_angebote(self):
        alle = ad.lesen(BEISPIEL)
        akt = ad.aktuelle(alle, HEUTE)
        namen = {a.artikel for a in akt}
        self.assertNotIn('Alte Woche Butter', namen)              # abgelaufen
        self.assertNotIn('Aktionspreis Spülmittel', namen)        # unsicher
        self.assertNotIn('Kerrygold', namen)                      # beginnt erst in 6 Tagen
        self.assertIn('Kerrygold', {a.artikel for a in ad.aktuelle(alle, datetime.date(2026, 12, 5))})


class Abgleich(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wb = ab.Woerterbuch.laden()
        cls.angebote = ad.aktuelle(ad.lesen(BEISPIEL), HEUTE)

    def finde(self, eintrag):
        s = ab.suche_bauen(eintrag, self.wb)
        return s, ab.treffer_finden(s, self.angebote, self.wb)

    def artikel(self, eintrag):
        return {t.angebot.artikel for t in self.finde(eintrag)[1]}

    def text(self, eintrag):
        s, tr = self.finde(eintrag)
        return ab.zusatztext(ab.auswaehlen(s, tr), HEUTE)

    def test_butter_nicht_erdnussbutter_buttermilch_kekse_kraeuterbutter(self):
        treffer = self.artikel('Butter')
        self.assertEqual(treffer, {'KERRYGOLD Original Irische Butter', 'Meggle Feine Butter', 'Deutsche Markenbutter'})
        self.assertEqual(self.text('Butter'), 'Markenbutter Aldi 1,59 · Kerrygold Penny 1,99 · Meggle Lidl 2,19 (App 1,89)')

    def test_wunschbeispiel_kerrygold(self):
        self.assertEqual(self.text('Kerrygold Butter'), 'Kerrygold Penny 1,99')

    def test_hack_mehrere_sorten_nach_grundpreis(self):
        self.assertEqual(self.artikel('Hack'), {'Rinderhackfleisch', 'Hackfleisch gemischt', 'Schweinehack'})
        self.assertEqual(self.text('Hack'), 'Hackfleisch gemischt Penny 2,99 · Schweinehack Rewe 3,49 · Rinderhackfleisch Lidl 4,99')

    def test_rinderhack_nur_rind(self):
        s, tr = self.finde('Rinderhack')
        self.assertEqual(s.art, 'kompositum')
        self.assertEqual({t.angebot.artikel for t in tr}, {'Rinderhackfleisch'})

    def test_synonyme_toilettenpapier(self):
        erwartet = {'Hakle Toilettenpapier', 'Kokett Klopapier'}
        self.assertEqual(self.artikel('Klopapier'), erwartet)
        self.assertEqual(self.artikel('Toilettenpapier'), erwartet)
        self.assertEqual(self.artikel('WC-Papier'), erwartet)
        self.assertEqual(self.text('Klopapier'), 'Hakle Kaufland 3,99 (App 3,49) · Kokett Aldi 4,49')

    def test_oberbegriff_findet_unterarten_aber_nicht_umgekehrt(self):
        self.assertEqual(self.artikel('Nudeln'), {'Barilla Spaghetti', 'Gut & Günstig Penne Rigate'})
        self.assertEqual(self.artikel('Spaghetti'), {'Barilla Spaghetti'})

    def test_typische_fallen(self):
        self.assertEqual(self.artikel('Reis'), {'Basmati Reis'})                     # nicht Himbeereis, nicht "Aktionspreis"
        self.assertEqual(self.artikel('Eis'), {'Mövenpick Eis', 'Himbeereis'})       # nicht Reis
        self.assertEqual(self.artikel('Tomaten'), {'Cocktailrispentomaten'})         # nicht Tomatenmark
        self.assertEqual(self.artikel('Eier'), {'Freilandeier'})                     # nicht Schokoladeneier
        self.assertEqual(self.artikel('Öl'), {'Sonnenblumenöl'})                     # nicht Motoröl
        self.assertEqual(self.artikel('Milch'), {'H-Milch', 'Weidemilch'})           # nicht Hafer-/Buttermilch
        self.assertEqual(self.artikel('Toast'), set())                               # Weizen-Toastbrötchen sind Brötchen
        self.assertEqual(self.artikel('Bier'), {'Krombacher Pils'})

    def test_ausdruecklich_gewuenschte_sonderfaelle(self):
        self.assertEqual(self.artikel('Erdnussbutter'), {'Erdnussbutter Crunchy'})
        self.assertEqual(self.artikel('Buttermilch'), {'Weihenstephan Buttermilch'})
        self.assertEqual(self.artikel('Butter Kekse'), {'Leibniz Butterkekse'})
        self.assertEqual(self.artikel('Hähnchenbrust'), {'Hähnchenbrustfilet'})

    def test_zusatzwoerter_muessen_passen(self):
        self.assertEqual(self.artikel('Milch fettarm'), {'H-Milch'})  # "fettarm" steht in der Beschreibung
        self.assertEqual(self.artikel('Toilettenpapier 3-lagig'), {'Hakle Toilettenpapier'})
        self.assertEqual(self.artikel('Meggle Butter'), {'Meggle Feine Butter'})

    def test_eintraege_bereinigen(self):
        for roh, rein in [('2x Butter', 'Butter'), ('500 g Hack', 'Hack'), ('Milch 3 Liter', 'Milch'), ('Butter (die gute)', 'Butter'),
                          ('3 Dosen Mais', 'Mais'), ('Eier x10', 'Eier'), ('Toilettenpapier 3-lagig', 'Toilettenpapier 3-lagig'), ('7up', '7up')]:
            self.assertEqual(ab.bereinigen(roh), rein, roh)
        self.assertEqual(ab.suche_bauen('Eier 10er', self.wb).schluessel, 'eier')
        self.assertEqual(ab.suche_bauen('Milch ohne Laktose', self.wb).extras, [])

    def test_wortteile(self):
        self.assertEqual(ab.wort_treffer('butter', 'suessrahmbutter'), 2)
        self.assertEqual(ab.wort_treffer('butter', 'buttermilch'), 0)
        self.assertEqual(ab.wort_treffer('tomate', 'rispentomaten'), 2)
        self.assertEqual(ab.wort_treffer('zwiebel', 'zwiebeln'), 3)
        self.assertEqual(ab.wort_treffer('butter', 'butt'), 0)
        self.assertEqual(ab.wort_treffer('reis', 'preis'), 0)
        self.assertEqual(ab.wort_treffer('haehnchenbrust', 'haehnchenbrustfilet'), 2)

    def test_unbekannte_woerter_als_wort_und_kompositum(self):
        s = ab.suche_bauen('Stollen', self.wb)
        self.assertTrue(s.unbekannt)
        a = ad.Angebot(haendler='REWE', artikel='Dresdner Butterstollen', preis_cent=999)
        self.assertIsNotNone(ab.angebot_pruefen(s, a, self.wb, {}))
        self.assertIsNone(ab.angebot_pruefen(s, ad.Angebot(haendler='REWE', artikel='Stollenkonfekt', preis_cent=299), self.wb, {}))
        s2 = ab.suche_bauen('Stollen', self.wb, {'oberbegriff': 'Christstollen', 'suchwoerter': ['Stollen', 'Christstollen', 'Quarkstollen']})
        self.assertIn('quarkstollen', s2.terme)
        self.assertIn('christstollen', s2.ki_begriffe)

    def test_jetson_urteil_und_kurzname_ueberstimmen(self):
        class Wissen:
            def einordnung(self, a):
                return None

            def urteil(self, suche, a):
                if 'Meggle' in a.artikel:
                    return {'passt': False}
                if 'KERRYGOLD' in a.artikel:
                    return {'passt': True, 'kurz': 'Kerrygold Irisch'}
                return None
        s = ab.suche_bauen('Butter', self.wb)
        tr = ab.treffer_finden(s, self.angebote, self.wb, wissen=Wissen())
        self.assertEqual(ab.zusatztext(ab.auswaehlen(s, tr), HEUTE), 'Kerrygold Irisch Penny 1,99 · Markenbutter Aldi 1,59')

    def test_einordnung_des_jetson_findet_angebote_ohne_stichwort(self):
        a = ad.Angebot(haendler='Kaufland', artikel='Softie Comfort', beschreibung='3-lagig, 8 x 150 Blatt', preis_cent=399)

        class Wissen:
            def einordnung(self, x):
                return ['Toilettenpapier']

            def urteil(self, *_):
                return None
        s = ab.suche_bauen('Klopapier', self.wb)
        self.assertEqual(len(ab.treffer_finden(s, [a], self.wb)), 0)
        self.assertEqual(len(ab.treffer_finden(s, [a], self.wb, wissen=Wissen())), 1)

    def test_vorschau_kommender_angebote(self):
        s = ab.suche_bauen('Kerrygold', self.wb)
        samstag, sonntag = datetime.date(2026, 12, 5), datetime.date(2026, 12, 6)
        v = ab.auswaehlen(s, ab.treffer_finden(s, ad.aktuelle(ad.lesen(BEISPIEL), samstag), self.wb))
        self.assertEqual([x.text(samstag) for x in v], ['Kerrygold Penny 1,99'])  # je Kurzname nur das günstigste
        v = ab.auswaehlen(s, ab.treffer_finden(s, ad.aktuelle(ad.lesen(BEISPIEL), sonntag), self.wb))
        self.assertEqual([x.text(sonntag) for x in v], ['Kerrygold Penny 2,29 ab Mo'])

    def test_laengenbegrenzung(self):
        s, tr = self.finde('Butter')
        v = ab.auswaehlen(s, tr)
        self.assertEqual(ab.zusatztext(v, HEUTE, max_zeichen=10), 'Markenbutter Aldi 1,59')  # mindestens einer
        self.assertEqual(ab.zusatztext(v, HEUTE, max_zeichen=45).count('·'), 1)

    def test_eigene_begriffe_ergaenzen(self):
        wb = ab.Woerterbuch([{'begriffe': [{'name': 'Butter', 'woerter': ['Butter'], 'nicht': ['*kekse']}]},
                             {'begriffe': [{'name': 'Butter', 'woerter': ['Ghee']}]}])
        self.assertEqual(wb.nachschlagen('ghee')[0].name, 'Butter')

    def test_haendlernamen(self):
        self.assertEqual(ab.haendler_name('ALDI_NORD'), 'Aldi')
        self.assertEqual(ab.haendler_name('PENNY'), 'Penny')
        self.assertEqual(ab.haendler_name('Kaufland'), 'Kaufland')
        self.assertEqual(ab.haendler_name('NAH_UND_GUT'), 'Nah Und Gut')
        self.assertEqual(ab.haendler_name('PENNY', {'PENNY': 'Penny Bleckede'}), 'Penny Bleckede')


class Eintraege(unittest.TestCase):
    NAMEN = {'Penny', 'Lidl', 'Aldi', 'Rewe'}

    def test_ursprung_aus_gedaechtnis_muster_oder_neu(self):
        g = {'u1': {'original': 'Butter', 'geschrieben': 'Butter / Kerrygold Penny 1,99'}}
        self.assertEqual(le.ursprung('Butter / Kerrygold Penny 1,99', 'u1', g, ' / ', self.NAMEN), 'Butter')
        self.assertEqual(le.ursprung('Butter / Kerrygold Penny 2,29', 'u2', {}, ' / ', self.NAMEN), 'Butter')
        self.assertEqual(le.ursprung('Salz / Pfeffer', 'u3', {}, ' / ', self.NAMEN), 'Salz / Pfeffer')
        self.assertEqual(le.ursprung('Salz / Pfeffer / Bad Reichenhaller Rewe 0,79', 'u4', {}, ' / ', self.NAMEN), 'Salz / Pfeffer')
        self.assertEqual(le.ursprung('Butter / Kerrygold Penny 1,99 / Meggle Lidl 2,19', 'u6', {}, ' / ', self.NAMEN), 'Butter')
        self.assertEqual(le.ursprung('Butter / die gute', 'u1', g, ' / ', self.NAMEN), 'Butter / die gute')  # vom Benutzer geändert
        self.assertEqual(le.ursprung('Brot / bei Lidl 1,99 gesehen, lecker', 'u5', {}, ' / ', self.NAMEN), 'Brot / bei Lidl 1,99 gesehen, lecker')
        for zusatz in ('Kerrygold Penny 1,99', 'Meggle Lidl 2,19 (App 1,89) · Kerrygold Penny 2,29 ab Mo', 'Gut & Günstig Penne Rewe 0,79 ab 07.12.'):
            self.assertTrue(le.ist_unser_zusatz(zusatz, self.NAMEN), zusatz)
        for frei in ('Lidl 1,99', 'bei Lidl 1,99 gesehen', 'Kerrygold Penny 1,99 · und Brötchen', 'nur 2,99'):
            self.assertFalse(le.ist_unser_zusatz(frei, self.NAMEN), frei)

    def test_beschreibung_behaelt_eigenen_text(self):
        neu = le.neue_beschreibung('für den Kuchen', ['Kerrygold – Penny 1,99 €'], 'Stand: 01.12.')
        self.assertTrue(neu.startswith('für den Kuchen\n\nAngebote (automatisch):'))
        self.assertEqual(le.beschreibung_trennen(neu)[0], 'für den Kuchen')
        self.assertEqual(le.neue_beschreibung(neu, [], None), 'für den Kuchen')
        self.assertIsNone(le.neue_beschreibung(None, [], None))

    def test_zu_lang_bleibt_unveraendert(self):
        self.assertEqual(le.neuer_text('Butter', 'x' * 300, ' / '), 'Butter')
        self.assertEqual(le.neuer_text('Butter', '', ' / '), 'Butter')


if __name__ == '__main__':
    unittest.main()
