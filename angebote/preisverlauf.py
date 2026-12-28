"""Preisverlauf aus der Angebotsdatenbank: je Begriff (Butter, Milch, Kaffee …) das günstigste Angebot jeder Woche,
verglichen über den Grundpreis (€/kg, €/l), sonst über den Preis.

Welche Angebote zu einem Begriff gehören, entscheidet dasselbe Wörterbuch wie in der Home-Assistant-Integration
(angebote/einkauf/abgleich.py, begriffe.json): „Butter“ findet Kerrygold Irische Butter und Süßrahmbutter, aber keine
Erdnussbutter, Buttermilch oder Butterkekse; nur Treffer im Artikelnamen zählen.

Gezählt wird je Kalenderwoche (Gültigkeitsbeginn des Angebots), nicht je Tag: Prospektpreise gelten eine Woche. Wochen
ohne Angebot zu einem Begriff stehen als „kein Angebot“ im Verlauf; mehrfach erfasste gleiche Angebote einer Woche
(mehrere Läufe, zwei Prospekte) zählen einmal.

Ausgabe: zustand/preisverlauf.html (Suchfeld; je Begriff Wochenverlauf, bestes Angebot bisher, diese Woche) mit allen
Angeboten der Datenbank für die freie Suche nach Marken („Kerrygold“). Wird bei jedem Schreiben der Wochentabelle neu
erzeugt; die Datenbank wächst mit jedem Lauf (vollständige Wochen: AF_ALLE_SEITEN=1).
"""
from __future__ import annotations

import datetime
import html
import json
import re
import time
from collections import Counter
from pathlib import Path

from .einkauf import abgleich
from .einkauf.angebotsdatei import Angebot


def _datum(text):
    try:
        return datetime.date.fromisoformat(str(text)[:10])
    except (TypeError, ValueError):
        return None


def _euro(cents):
    return '' if cents is None else f'{cents / 100:.2f}'.replace('.', ',')


def angebote_aus_db(state):
    import datenbank
    from .rig import _read, _tag_key
    with datenbank.connect(state) as db:
        rows = db.execute("SELECT * FROM angebote WHERE preis_cent IS NOT NULL AND artikel IS NOT NULL AND artikel != ''").fetchall()
    begriffe = _read(Path(state) / 'rig' / 'suchbegriffe.json', {}) or {}  # vom Rig: „Kerrygold Original“ -> Butter
    out = []
    for r in rows:
        a = Angebot(haendler=r['haendler'] or '', artikel=r['artikel'], preis_cent=r['preis_cent'], variante=r['variante'] or '',
                    beschreibung=r['beschreibung'] or '', app_preis_cent=r['app_preis_cent'], grundpreis_cent=r['grundpreis_cent'],
                    streichpreis_cent=r['streichpreis_cent'],
                    grundpreis_einheit=r['grundpreis_einheit'], gueltig_von=_datum(r['gueltig_von']), gueltig_bis=_datum(r['gueltig_bis']),
                    status=r['status'] or 'offen',
                    suchbegriffe=begriffe.get(_tag_key({'artikel': r['artikel'], 'beschreibung': r['beschreibung'] or ''}), []))
        a.woche = r['woche'] or ''
        out.append(a)
    return out


def wochen_text(woche):
    """'2026-KW49' -> 'KW 49 · 30.11.–05.12.2026' (Montag bis Samstag)."""
    try:
        jahr, kw = woche.split('-KW')
        montag = datetime.date.fromisocalendar(int(jahr), int(kw), 1)
    except (ValueError, AttributeError):
        return str(woche or '')
    samstag = montag + datetime.timedelta(days=5)
    return f"KW {int(kw)} · {montag:%d.%m.}–{samstag:%d.%m.%Y}"


MAX_WOCHEN = 52


def verlauf(angebote, wb=None, heute=None):
    """{begriff: {'einheit', 'wochen': [{woche, preis, grundpreis, haendler, artikel, status} oder {woche, leer}],
    'bestes', 'aktuell'}}. Je Kalenderwoche das günstigste Angebot; Wochen ohne Angebot (seit der ersten Woche mit
    Angebot zu diesem Begriff) mit leer=True."""
    wb = wb or abgleich.Woerterbuch.laden()
    heute = heute or datetime.date.today()
    alle_wochen = sorted({getattr(a, 'woche', '') for a in angebote if getattr(a, 'woche', '')}, reverse=True)[:MAX_WOCHEN]
    cache, out = {}, {}
    for b in wb.begriffe:
        suche = abgleich.suche_bauen(b.name, wb)
        treffer = [t.angebot for t in abgleich.treffer_finden(suche, angebote, wb, cache) if t.staerke >= 2]
        treffer = [a for a in treffer if getattr(a, 'woche', '')]
        if not treffer:
            continue
        einheiten = Counter(a.grundpreis_einheit for a in treffer if a.grundpreis_cent and a.grundpreis_einheit)
        einheit = einheiten.most_common(1)[0][0] if einheiten else None

        def wert(a):
            if einheit and a.grundpreis_einheit == einheit and a.grundpreis_cent:
                return (0, a.grundpreis_cent, a.preis_cent)
            return (1, a.preis_cent, a.preis_cent)
        je_woche = {}
        for a in treffer:
            if a.woche not in je_woche or wert(a) < wert(je_woche[a.woche]):
                je_woche[a.woche] = a

        def eintrag(a):
            return {'woche': a.woche, 'preis': a.preis_cent, 'app': a.app_preis_cent,
                    'grundpreis': a.grundpreis_cent if a.grundpreis_einheit == einheit else None, 'haendler': a.haendler,
                    'artikel': a.artikel + (f' ({a.variante})' if a.variante else ''), 'status': a.status,
                    'bis': a.gueltig_bis.isoformat() if a.gueltig_bis else None}
        erste = min(je_woche)
        wochen = [eintrag(je_woche[w]) if w in je_woche else {'woche': w, 'leer': True} for w in alle_wochen if w >= erste]
        laufend = [a for a in treffer if (a.gueltig_von or heute) <= heute <= (a.gueltig_bis or heute)]
        out[b.name] = {'einheit': einheit, 'woerter': sorted({str(w) for w in b.woerter})[:8], 'wochen': wochen,
                       'bestes': eintrag(min(treffer, key=wert)),
                       'aktuell': eintrag(min(laufend, key=wert)) if laufend else None}
    return out


def _median(werte):
    werte = sorted(werte)
    n = len(werte)
    return None if not n else (werte[n // 2] if n % 2 else round((werte[n // 2 - 1] + werte[n // 2]) / 2))


def _ist_das_produkt(a, wort):
    """Das Angebot ist der Begriff selbst, nicht etwas damit: Treffer ist das letzte Wort des Artikelnamens (vor dem
    ersten Komma) und der Name verbindet nichts („Hähnchen-Gyros mit Zwiebeln“, „Kakao oder Vollmilch“, „Milchreis“
    für Reis zählen nicht)."""
    name = re.split(r',(?!\d)', a.artikel or '')[0]
    woerter = [abgleich.flach(w) for w in re.findall(r"[\wÄÖÜäöüß]+(?:[-'][\wÄÖÜäöüß]+)*", name)]
    woerter = [w for w in woerter if w and not re.fullmatch(r'\d+\w{0,3}', w) and w not in ('je', 'ca', 'versch', 'sorten')]
    if not woerter or {'mit', 'oder', 'und'} & set(woerter):
        return False
    return woerter[-1] == wort or woerter[-1].endswith(wort)


def preisliste(angebote, wb=None):
    """Richtpreise je Begriff aus allen Wochen der Datenbank (für die Gesamtkosten von Rezepten in Home Assistant):
    {begriff: {'einheit', 'normal', 'angebot', 'guenstigst', 'anzahl', 'zuletzt'}} in Cent je kg bzw. l.
    normal: Median der Normalpreise (Grundpreis × Streichpreis ÷ Angebotspreis, wo der Prospekt einen Streichpreis
    nennt); angebot: Median der Angebots-Grundpreise (untere Grenze, wenn kein Normalpreis bekannt ist);
    bestpreis_vorher/wochen_vorher: günstigster Grundpreis vor der neuesten Woche und in wie vielen Wochen davor es den
    Begriff gab (Home Assistant: „*“ vor Bestpreisen)."""
    wb = wb or abgleich.Woerterbuch.laden()
    cache, out = {}, {}
    neueste = max((getattr(a, 'woche', '') for a in angebote), default='')  # Woche der aktuellen Prospekte
    for b in wb.begriffe:
        suche = abgleich.suche_bauen(b.name, wb)
        # nur das Produkt selbst (gleiches Wort im Artikelnamen: „Vollmilch“, „Markenbutter“), keine Zusammensetzungen
        # wie Milchschnitte, Eierlikör oder Röstzwiebeln – die verzerren den Richtpreis
        treffer = [t.angebot for t in abgleich.treffer_finden(suche, angebote, wb, cache)
                   if t.staerke >= 2 and t.guete >= 3 and _ist_das_produkt(t.angebot, t.wort)]
        treffer = [a for a in treffer if a.grundpreis_cent and a.grundpreis_einheit in ('kg', 'l')]
        if len(treffer) < 2:  # ein einzelnes Angebot ist kein Richtpreis
            continue
        einheit = Counter(a.grundpreis_einheit for a in treffer).most_common(1)[0][0]
        treffer = [a for a in treffer if a.grundpreis_einheit == einheit]
        mitte = _median([a.grundpreis_cent for a in treffer])
        treffer = [a for a in treffer if mitte / 3 <= a.grundpreis_cent <= mitte * 3]  # Ausreißer (Lesefehler) weg
        if len(treffer) < 2:
            continue
        # Normalpreis nur bei glaubhaftem Rabatt (höchstens die Hälfte); „statt 49,00“ für Tomaten ist ein Lesefehler
        normal = [round(a.grundpreis_cent * a.streichpreis_cent / a.preis_cent) for a in treffer
                  if a.streichpreis_cent and a.preis_cent and a.preis_cent < a.streichpreis_cent <= 2 * a.preis_cent]
        vorher = [a for a in treffer if getattr(a, 'woche', '') and a.woche < neueste]
        out[b.name] = {'einheit': einheit, 'normal': _median(normal) if len(normal) >= 2 else None,
                       'angebot': _median([a.grundpreis_cent for a in treffer]),
                       'bestpreis_vorher': min((a.grundpreis_cent for a in vorher), default=None),
                       'wochen_vorher': len({a.woche for a in vorher}),
                       'guenstigst': min(a.grundpreis_cent for a in treffer), 'anzahl': len(treffer),
                       'zuletzt': max(getattr(a, 'woche', '') for a in treffer)}
    return out


def preisliste_csv(liste):
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=';')
    w.writerow(['Begriff', 'Einheit', 'Normalpreis €/Einheit', 'Angebotspreis typisch €/Einheit', 'Angebot günstigst €/Einheit',
                'Angebote', 'zuletzt', 'Bestpreis vorher €/Einheit', 'Wochen vorher'])
    for name in sorted(liste):
        e = liste[name]
        w.writerow([name, e['einheit'], _euro(e['normal']), _euro(e['angebot']), _euro(e['guenstigst']), e['anzahl'], e['zuletzt'],
                    _euro(e.get('bestpreis_vorher')), e.get('wochen_vorher', 0)])
    return '\ufeff' + buf.getvalue()


def schreiben(state, heute=None):
    """Erzeugt zustand/preisverlauf.html. Liefert die Anzahl der Begriffe mit Verlauf."""
    state = Path(state)
    angebote = angebote_aus_db(state)
    daten = verlauf(angebote, heute=heute)
    einmal = {}
    for a in angebote:  # gleiches Angebot derselben Woche (mehrere Läufe, zwei Prospekte) nur einmal
        x = {'w': getattr(a, 'woche', ''), 'h': a.haendler, 'a': a.artikel + (f' ({a.variante})' if a.variante else ''),
             'p': a.preis_cent, 'g': a.grundpreis_cent, 'e': a.grundpreis_einheit or ''}
        einmal.setdefault((x['w'], x['h'], abgleich.flach(x['a']), x['p']), x)
    alle = sorted(einmal.values(), key=lambda x: (x['w'], x['h'], x['a']), reverse=True)
    wochen = sorted({x['w'] for x in alle if x['w']})
    namen = {w: wochen_text(w) for w in wochen}
    seite = SEITE.replace('@DATEN@', json.dumps(daten, ensure_ascii=False).replace('</', '<\\/')) \
        .replace('@WOCHEN@', json.dumps(namen, ensure_ascii=False)) \
        .replace('@ALLE@', json.dumps(alle, ensure_ascii=False).replace('</', '<\\/')) \
        .replace('@STAND@', html.escape(f"{len(alle)} Angebote aus {len(wochen)} Kalenderwochen "
                                        f"({', '.join('KW ' + w.split('KW')[-1].lstrip('0') for w in wochen[-8:])}) · Stand "
                                        f"{time.strftime('%d.%m.%Y %H:%M')}"))
    tmp = state / '.preisverlauf.html.neu'
    tmp.write_text(seite, encoding='utf-8')
    tmp.replace(state / 'preisverlauf.html')
    tmp = state / '.preisliste.csv.neu'  # Richtpreise für die Gesamtkosten von Rezepten (Home Assistant)
    tmp.write_text(preisliste_csv(preisliste(angebote)), encoding='utf-8')
    tmp.replace(state / 'preisliste.csv')
    return len(daten)


SEITE = """<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Preisverlauf</title><style>body{font:15px/1.45 system-ui;margin:16px;max-width:1100px}table{border-collapse:collapse;width:100%;margin:6px 0 18px}
th,td{border-bottom:1px solid #ddd;padding:4px 6px;text-align:left;vertical-align:top}th{background:#f4f4f4}td.n{text-align:right;white-space:nowrap}
small{color:#555}input{font:inherit;padding:8px;width:100%;max-width:420px}.b{background:#eef7ee}.k{color:#b45309}h2{margin:18px 0 4px;font-size:18px}</style>
<h1>Preisverlauf</h1><p><small>@STAND@</small></p>
<p>Begriff oder Marke eingeben, z. B. <i>Butter</i>, <i>Kaffee</i>, <i>Kerrygold</i>. Je Kalenderwoche das günstigste Angebot,
verglichen über den Grundpreis (€/kg, €/l), wo er angegeben ist. <a href="angebotstabelle.html">Zur Angebotstabelle</a></p>
<p><input id=q placeholder="Butter" autofocus></p><div id=out></div>
<script>
const D=@DATEN@, A=@ALLE@, W=@WOCHEN@, $=id=>document.getElementById(id);
const kw=w=>W[w]||w;
const eu=c=>c==null?'':(c/100).toFixed(2).replace('.',',');
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const norm=s=>String(s).toLowerCase().normalize('NFKD').replace(/[\\u0300-\\u036f]/g,'');
function zeile(e,ein){if(e.leer)return `<td>${esc(kw(e.woche))}</td><td colspan=4><small>kein Angebot</small></td>`;
 return `<td>${esc(kw(e.woche))}</td><td>${esc(e.haendler)}</td><td>${esc(e.artikel)}${e.status==='pruefen'?' <span class=k>· bitte prüfen</span>':''}</td>`+
 `<td class=n>${eu(e.preis)} €${e.app&&e.app<e.preis?' <small>(App '+eu(e.app)+')</small>':''}</td><td class=n>${e.grundpreis?eu(e.grundpreis)+' €/'+esc(ein):''}</td>`}
function begriff(n,v){
 const b=v.bestes,a=v.aktuell,ein=v.einheit||'';
 let s=`<h2>${esc(n)}</h2><p>Bestes Angebot bisher: <b>${eu(b.preis)} €</b>${b.grundpreis?' ('+eu(b.grundpreis)+' €/'+esc(ein)+')':''} – ${esc(b.artikel)}, ${esc(b.haendler)}, ${esc(kw(b.woche))}`;
 if(a)s+=`<br>Diese Woche: <b>${eu(a.preis)} €</b>${a.grundpreis?' ('+eu(a.grundpreis)+' €/'+esc(ein)+')':''} – ${esc(a.artikel)}, ${esc(a.haendler)}`;
 s+='</p><table><tr><th>Kalenderwoche</th><th>Händler</th><th>günstigstes Angebot der Woche</th><th>Preis</th><th>Grundpreis</th></tr>';
 for(const e of v.wochen)s+=`<tr${e===v.wochen[0]&&!e.leer?' class=b':''}>${zeile(e,ein)}</tr>`;
 return s+'</table>'}
function zeigen(){
 const q=norm($('q').value.trim());if(!q){$('out').innerHTML='<p><small>'+Object.keys(D).length+' Begriffe mit Verlauf: '+Object.keys(D).map(esc).join(', ')+'</small></p>';return}
 let s='';const treffer=Object.entries(D).filter(([n,v])=>norm(n).startsWith(q)||v.woerter.some(w=>norm(w).startsWith(q)));
 for(const [n,v] of treffer.slice(0,6))s+=begriff(n,v);
 const frei=A.filter(x=>norm(x.a).includes(q)).sort((x,y)=>(x.g&&y.g&&x.e===y.e?x.g-y.g:0)||(y.w>x.w?1:y.w<x.w?-1:x.p-y.p)).slice(0,80);
 if(frei.length){s+=`<h2>Artikel mit „${esc($('q').value.trim())}“ im Namen</h2><table><tr><th>Kalenderwoche</th><th>Händler</th><th>Artikel</th><th>Preis</th><th>Grundpreis</th></tr>`;
  for(const x of frei)s+=`<tr><td>${esc(kw(x.w))}</td><td>${esc(x.h)}</td><td>${esc(x.a)}</td><td class=n>${eu(x.p)} €</td><td class=n>${x.g?eu(x.g)+' €/'+esc(x.e):''}</td></tr>`;
  s+='</table>'}
 $('out').innerHTML=s||'<p>Nichts gefunden.</p>'}
$('q').oninput=zeigen;zeigen();
</script></html>"""
