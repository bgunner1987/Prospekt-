"""Rezeptvorschläge: Rezepte aus Cookidoo-Listen nach den Angeboten der Woche bewerten (ohne Home Assistant testbar).

Je Rezept: welche Zutaten gerade im Angebot sind (gleiche Regeln wie Wunsch- und Einkaufsliste, auch die Suchbegriffe
vom Rig: „Butter“ findet Kerrygold), was diese Angebote an der Kasse kosten (ganze Packungen, App-Preis wenn günstiger)
und anteilig nur für die Rezeptmenge (über den Grundpreis),
wie viel man gegenüber dem Streichpreis spart und welche Zutaten nicht im Angebot sind.

Was ein Rezept insgesamt kostet, lässt sich nicht ehrlich ausrechnen: Die Tabelle kennt nur Angebotspreise, keine
Normalpreise der übrigen Zutaten. Deshalb steht dort „Zutaten im Angebot: 5 von 9, zusammen 9,40 €“ und die Liste der
Zutaten ohne Angebot. Was als Vorrat nicht mitzählt, steht in den Optionen (Standard: Wasser, Salz, Pfeffer, Eiswürfel).
"""
from __future__ import annotations

import math
import re

from . import abgleich, logik

VORRAT_STANDARD = 'Wasser, Salz, Pfeffer, Eiswürfel'
ANZAHL = 10  # so viele Rezepte stehen im Sensor
BRUCH = {'½': .5, '¼': .25, '¾': .75, '⅓': 1 / 3, '⅔': 2 / 3, '⅛': .125}
EINHEIT = {'g': ('kg', .001), 'gramm': ('kg', .001), 'kg': ('kg', 1), 'ml': ('l', .001), 'cl': ('l', .01),
           'dl': ('l', .1), 'l': ('l', 1), 'liter': ('l', 1)}


def _euro(cent):
    return abgleich.euro(cent) if cent is not None else None


def zutat_name(name):
    """„Butter, in Stücken“ -> „Butter“; „Parmesan, in Stücken (3 cm)“ -> „Parmesan“."""
    return re.sub(r'\s*\(.*?\)', '', re.split(r',(?!\d)', name or '')[0]).strip()


def vorrat_lesen(text):
    """Freitext „Wasser, Salz, Pfeffer, Öl“ -> {'wasser', 'salz', 'pfeffer', 'oel'}."""
    return {abgleich.flach(t) for t in re.split(r'[,;\n]+', text or '') if abgleich.flach(t)}


def ist_vorrat(name, vorrat=None):
    """Zutat zählt als Vorrat: gleiches Wort („Pfeffer, frisch gemahlen“), erstes Wort („Salz und Pfeffer“) oder als
    Grundwort ab drei Buchstaben („Olivenöl“ für „Öl“, „Meersalz“ für „Salz“; „Salzbrezeln“ nicht)."""
    vorrat = vorrat_lesen(VORRAT_STANDARD) if vorrat is None else vorrat
    name = zutat_name(name)
    ganz, woerter = abgleich.flach(name), [abgleich.flach(w) for w in name.split() if abgleich.flach(w)]
    if not woerter:
        return False
    return ganz in vorrat or woerter[0] in vorrat or any(len(v) >= 3 and woerter[-1].endswith(v) for v in vorrat)


def menge_lesen(text):
    """„600 g“ -> (0.6, 'kg'); „1 - 2 l“ -> (2, 'l'); „½ TL“, „2“, „1 Prise“ -> None (nicht in kg/l)."""
    t = (text or '').strip().lower()
    for zeichen, wert in BRUCH.items():
        t = re.sub(r'(\d)\s*' + zeichen, lambda m, w=wert: str(int(m.group(1)) + w), t).replace(zeichen, str(wert))
    zahlen = [float(z.replace(',', '.')) for z in re.findall(r'\d+(?:[.,]\d+)?', t)]
    einheit = re.findall(r'[a-zäöü]+', t)
    if not zahlen or not einheit or einheit[-1] not in EINHEIT:
        return None
    basis, faktor = EINHEIT[einheit[-1]]
    return max(zahlen) * faktor, basis


def kosten(menge, angebot, preis):
    """(Packungen, an der Kasse in Cent, anteilig in Cent oder None). Anteilig über den Grundpreis, wenn die
    Rezeptmenge in g/kg/ml/l steht und das Angebot einen Grundpreis je kg oder l hat (g und ml gelten dabei gleich)."""
    m = menge_lesen(menge)
    gp, einheit = getattr(angebot, 'grundpreis_cent', None), getattr(angebot, 'grundpreis_einheit', None)
    if not m or not gp or einheit not in ('kg', 'l'):
        return 1, preis, None
    bedarf = m[0]
    packung = angebot.preis_cent / gp
    packungen = max(1, math.ceil(bedarf / packung - .05)) if packung > 0 else 1
    # App-/Kartenpreis günstiger: der Grundpreis gilt anteilig zu diesem Preis
    return packungen, packungen * preis, round(gp * bedarf * preis / angebot.preis_cent)


def bewerten(rezepte, aktuell, heute, wb=None, anzahl=ANZAHL, vorrat=None):
    """rezepte: [{'id', 'name', 'link', 'portionen', 'zeit', 'zutaten': [{'name', 'menge'}]}]
    Liefert die Rezepte mit Angebotszutaten, bestes zuerst: meiste Zutaten im Angebot, dann größter Anteil, dann
    größte Ersparnis. Je Rezept: 'summe' (an der Kasse: ganze Packungen) und 'anteilig' (nur die Rezeptmenge, über
    den Grundpreis; wo das nicht geht, zählt die Packung – dann 'anteilig_geschaetzt')."""
    wb = wb or abgleich.Woerterbuch.laden()
    vorrat = vorrat_lesen(VORRAT_STANDARD) if vorrat is None else vorrat
    index = logik.haendler_index(aktuell)
    je_schluessel = {a.schluessel: a for a in aktuell}
    cache, ergebnis, merk = {}, [], {}
    for r in rezepte:
        angebote, ohne, summe, anteilig, ersparnis, n, geschaetzt = [], [], 0, 0, 0, 0, False
        for z in r.get('zutaten', []):
            name = zutat_name(z.get('name'))
            if not name or ist_vorrat(name, vorrat):
                continue
            n += 1
            if name not in merk:
                merk[name] = logik.wunsch_treffer(name, aktuell, wb, heute, cache, index)[1]
            vorschlaege = merk[name]
            if not vorschlaege:
                ohne.append(name)
                continue
            v = vorschlaege[0]
            a = je_schluessel.get(v.angebot_schluessel)
            preis = min(v.preis_cent, v.app_preis_cent or v.preis_cent)
            packungen, kasse, anteil = kosten(z.get('menge'), a, preis) if a is not None else (1, preis, None)
            summe += kasse
            anteilig += anteil if anteil is not None else kasse
            geschaetzt |= anteil is None
            if a is not None and a.streichpreis_cent and a.streichpreis_cent > preis:
                ersparnis += (a.streichpreis_cent - preis) * packungen
            angebote.append({'zutat': name, 'menge': z.get('menge') or '',
                             'text': (f'{packungen} × ' if packungen > 1 else '') + v.text(heute), 'artikel': v.artikel,
                             'anteilig': _euro(anteil), 'unsicher': v.status == 'unsicher'})
        if not angebote:
            continue
        ergebnis.append({'id': r['id'], 'name': r['name'], 'link': r.get('link'), 'zeit': r.get('zeit'),
                         'portionen': r.get('portionen'), 'zutaten': n, 'im_angebot': len(angebote),
                         'anteil': round(len(angebote) / n, 2) if n else 0, 'summe': _euro(summe),
                         'anteilig': _euro(anteilig), 'anteilig_geschaetzt': geschaetzt,
                         'ersparnis': _euro(ersparnis) if ersparnis else None, 'angebote': angebote, 'ohne_angebot': ohne,
                         '_rang': (-len(angebote), -(len(angebote) / n if n else 0), -ersparnis, r['name'])})
    ergebnis.sort(key=lambda x: x['_rang'])
    for x in ergebnis:
        del x['_rang']
    return ergebnis[:anzahl] if anzahl else ergebnis
