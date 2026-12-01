"""Rezeptvorschläge: Rezepte aus Cookidoo-Listen nach den Angeboten der Woche bewerten (ohne Home Assistant testbar).

Je Rezept: welche Zutaten gerade im Angebot sind (gleiche Regeln wie Wunsch- und Einkaufsliste, auch die Suchbegriffe
vom Rig: „Butter“ findet Kerrygold), was diese Angebote zusammen kosten (Packungspreise, App-Preis wenn günstiger),
wie viel man gegenüber dem Streichpreis spart und welche Zutaten nicht im Angebot sind.

Was ein Rezept insgesamt kostet, lässt sich nicht ehrlich ausrechnen: Die Tabelle kennt nur Angebotspreise, keine
Normalpreise der übrigen Zutaten. Deshalb steht dort „Zutaten im Angebot: 5 von 9, zusammen 9,40 €“ und die Liste der
Zutaten ohne Angebot. Wasser, Salz, Pfeffer und Eiswürfel zählen als Vorrat und nicht mit.
"""
from __future__ import annotations

import re

from . import abgleich, logik

VORRAT = {'wasser', 'leitungswasser', 'mineralwasser', 'salz', 'meersalz', 'pfeffer', 'eiswuerfel', 'eis'}
ANZAHL = 10  # so viele Rezepte stehen im Sensor


def _euro(cent):
    return abgleich.euro(cent) if cent is not None else None


def zutat_name(name):
    """„Butter, in Stücken“ -> „Butter“; „Parmesan, in Stücken (3 cm)“ -> „Parmesan“."""
    return re.sub(r'\s*\(.*?\)', '', re.split(r',(?!\d)', name or '')[0]).strip()


def ist_vorrat(name):
    woerter = abgleich.norm(zutat_name(name)).split()
    return bool(woerter) and abgleich.flach(woerter[0]) in VORRAT


def bewerten(rezepte, aktuell, heute, wb=None, anzahl=ANZAHL):
    """rezepte: [{'id', 'name', 'link', 'portionen', 'zeit', 'zutaten': [{'name', 'menge'}]}]
    Liefert die Rezepte mit Angebotszutaten, bestes zuerst: meiste Zutaten im Angebot, dann größter Anteil, dann
    größte Ersparnis."""
    wb = wb or abgleich.Woerterbuch.laden()
    index = logik.haendler_index(aktuell)
    je_schluessel = {a.schluessel: a for a in aktuell}
    cache, ergebnis, merk = {}, [], {}
    for r in rezepte:
        angebote, ohne, summe, ersparnis, n = [], [], 0, 0, 0
        for z in r.get('zutaten', []):
            name = zutat_name(z.get('name'))
            if not name or ist_vorrat(name):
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
            summe += preis
            if a is not None and a.streichpreis_cent and a.streichpreis_cent > preis:
                ersparnis += a.streichpreis_cent - preis
            angebote.append({'zutat': name, 'menge': z.get('menge') or '', 'text': v.text(heute), 'artikel': v.artikel,
                             'unsicher': v.status == 'unsicher'})
        if not angebote:
            continue
        ergebnis.append({'id': r['id'], 'name': r['name'], 'link': r.get('link'), 'zeit': r.get('zeit'),
                         'portionen': r.get('portionen'), 'zutaten': n, 'im_angebot': len(angebote),
                         'anteil': round(len(angebote) / n, 2) if n else 0, 'summe': _euro(summe),
                         'ersparnis': _euro(ersparnis) if ersparnis else None, 'angebote': angebote, 'ohne_angebot': ohne,
                         '_rang': (-len(angebote), -(len(angebote) / n if n else 0), -ersparnis, r['name'])})
    ergebnis.sort(key=lambda x: x['_rang'])
    for x in ergebnis:
        del x['_rang']
    return ergebnis[:anzahl] if anzahl else ergebnis
