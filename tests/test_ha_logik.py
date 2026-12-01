"""Abgleichlogik der Home-Assistant-Integration (ohne Home Assistant; die Integration selbst: tests_ha/)."""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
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
        self.assertIn('Wunsch: Tamagotchi / Original-Tamagotchi Penny 14,99 (unsicher)', texte)
        self.assertFalse(any(a.art == 'entfernen' for a in aktionen))

    def test_already_on_shopping_list_is_not_doubled(self):
        raw = tabelle(('PENNY', "M&M'S Peanut", '1,99', 'bestaetigt'))
        aktionen, _, ueb = self.plan(["M&M's"], raw, einkauf={'a': {'uid': 'a', 'summary': "M&M's Peanut"}})
        self.assertEqual([a for a in aktionen if a.art == 'hinzufuegen'], [])
        self.assertTrue(ueb[0]['doppelt'])
