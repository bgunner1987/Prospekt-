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
