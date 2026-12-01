"""Preisverlauf aus der Angebotsdatenbank: je Begriff (Butter, Milch, Kaffee …) das günstigste Angebot jeder Woche,
verglichen über den Grundpreis (€/kg, €/l), sonst über den Preis.

Welche Angebote zu einem Begriff gehören, entscheidet dasselbe Wörterbuch wie in der Home-Assistant-Integration
(angebote/einkauf/abgleich.py, begriffe.json): „Butter“ findet Kerrygold Irische Butter und Süßrahmbutter, aber keine
Erdnussbutter, Buttermilch oder Butterkekse; nur Treffer im Artikelnamen zählen.

Ausgabe: zustand/preisverlauf.html (Suchfeld; je Begriff Wochenverlauf, bestes Angebot bisher, diese Woche) mit allen
Angeboten der Datenbank für die freie Suche nach Marken („Kerrygold“). Wird bei jedem Schreiben der Wochentabelle neu
erzeugt; die Datenbank wächst mit jedem Lauf (vollständige Wochen: AF_ALLE_SEITEN=1).
"""
from __future__ import annotations

import datetime
import html
import json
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
    with datenbank.connect(state) as db:
        rows = db.execute("SELECT * FROM angebote WHERE preis_cent IS NOT NULL AND artikel IS NOT NULL AND artikel != ''").fetchall()
    out = []
    for r in rows:
        a = Angebot(haendler=r['haendler'] or '', artikel=r['artikel'], preis_cent=r['preis_cent'], variante=r['variante'] or '',
                    beschreibung=r['beschreibung'] or '', app_preis_cent=r['app_preis_cent'], grundpreis_cent=r['grundpreis_cent'],
                    grundpreis_einheit=r['grundpreis_einheit'], gueltig_von=_datum(r['gueltig_von']), gueltig_bis=_datum(r['gueltig_bis']),
                    status=r['status'] or 'offen')
        a.woche = r['woche'] or ''
        out.append(a)
    return out


def verlauf(angebote, wb=None, heute=None):
    """{begriff: {'einheit', 'wochen': [{woche, preis, grundpreis, haendler, artikel, status}], 'bestes', 'aktuell'}}"""
    wb = wb or abgleich.Woerterbuch.laden()
    heute = heute or datetime.date.today()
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
        wochen = [eintrag(je_woche[w]) for w in sorted(je_woche, reverse=True)]
        laufend = [a for a in treffer if (a.gueltig_von or heute) <= heute <= (a.gueltig_bis or heute)]
        out[b.name] = {'einheit': einheit, 'woerter': sorted({str(w) for w in b.woerter})[:8], 'wochen': wochen,
                       'bestes': eintrag(min(treffer, key=wert)),
                       'aktuell': eintrag(min(laufend, key=wert)) if laufend else None}
    return out


def schreiben(state, heute=None):
    """Erzeugt zustand/preisverlauf.html. Liefert die Anzahl der Begriffe mit Verlauf."""
    state = Path(state)
    angebote = angebote_aus_db(state)
    daten = verlauf(angebote, heute=heute)
    alle = sorted(({'w': getattr(a, 'woche', ''), 'h': a.haendler, 'a': a.artikel + (f' ({a.variante})' if a.variante else ''),
                    'p': a.preis_cent, 'g': a.grundpreis_cent, 'e': a.grundpreis_einheit or ''} for a in angebote),
                  key=lambda x: (x['w'], x['h'], x['a']), reverse=True)
    wochen = sorted({x['w'] for x in alle if x['w']})
    seite = SEITE.replace('@DATEN@', json.dumps(daten, ensure_ascii=False).replace('</', '<\\/')) \
        .replace('@ALLE@', json.dumps(alle, ensure_ascii=False).replace('</', '<\\/')) \
        .replace('@STAND@', html.escape(f"{len(alle)} Angebote aus {len(wochen)} Wochen ({', '.join(wochen[-6:])}) · Stand "
                                        f"{time.strftime('%d.%m.%Y %H:%M')}"))
    tmp = state / '.preisverlauf.html.neu'
    tmp.write_text(seite, encoding='utf-8')
    tmp.replace(state / 'preisverlauf.html')
    return len(daten)


SEITE = """<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Preisverlauf</title><style>body{font:15px/1.45 system-ui;margin:16px;max-width:1100px}table{border-collapse:collapse;width:100%;margin:6px 0 18px}
th,td{border-bottom:1px solid #ddd;padding:4px 6px;text-align:left;vertical-align:top}th{background:#f4f4f4}td.n{text-align:right;white-space:nowrap}
small{color:#555}input{font:inherit;padding:8px;width:100%;max-width:420px}.b{background:#eef7ee}.k{color:#b45309}h2{margin:18px 0 4px;font-size:18px}</style>
<h1>Preisverlauf</h1><p><small>@STAND@</small></p>
<p>Begriff oder Marke eingeben, z. B. <i>Butter</i>, <i>Kaffee</i>, <i>Kerrygold</i>. Verglichen wird über den Grundpreis (€/kg, €/l),
wo er angegeben ist. <a href="angebotstabelle.html">Zur Angebotstabelle</a></p>
<p><input id=q placeholder="Butter" autofocus></p><div id=out></div>
<script>
const D=@DATEN@, A=@ALLE@, $=id=>document.getElementById(id);
const eu=c=>c==null?'':(c/100).toFixed(2).replace('.',',');
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const norm=s=>String(s).toLowerCase().normalize('NFKD').replace(/[\\u0300-\\u036f]/g,'');
function zeile(e,ein){return `<td>${esc(e.woche)}</td><td>${esc(e.haendler)}</td><td>${esc(e.artikel)}${e.status==='pruefen'?' <span class=k>· bitte prüfen</span>':''}</td>`+
 `<td class=n>${eu(e.preis)} €${e.app&&e.app<e.preis?' <small>(App '+eu(e.app)+')</small>':''}</td><td class=n>${e.grundpreis?eu(e.grundpreis)+' €/'+esc(ein):''}</td>`}
function begriff(n,v){
 const b=v.bestes,a=v.aktuell,ein=v.einheit||'';
 let s=`<h2>${esc(n)}</h2><p>Bestes Angebot bisher: <b>${eu(b.preis)} €</b>${b.grundpreis?' ('+eu(b.grundpreis)+' €/'+esc(ein)+')':''} – ${esc(b.artikel)}, ${esc(b.haendler)}, ${esc(b.woche)}`;
 if(a)s+=`<br>Diese Woche: <b>${eu(a.preis)} €</b>${a.grundpreis?' ('+eu(a.grundpreis)+' €/'+esc(ein)+')':''} – ${esc(a.artikel)}, ${esc(a.haendler)}`;
 s+='</p><table><tr><th>Woche</th><th>Händler</th><th>günstigstes Angebot</th><th>Preis</th><th>Grundpreis</th></tr>';
 for(const e of v.wochen)s+=`<tr${e===v.wochen[0]?' class=b':''}>${zeile(e,ein)}</tr>`;
 return s+'</table>'}
function zeigen(){
 const q=norm($('q').value.trim());if(!q){$('out').innerHTML='<p><small>'+Object.keys(D).length+' Begriffe mit Verlauf: '+Object.keys(D).map(esc).join(', ')+'</small></p>';return}
 let s='';const treffer=Object.entries(D).filter(([n,v])=>norm(n).startsWith(q)||v.woerter.some(w=>norm(w).startsWith(q)));
 for(const [n,v] of treffer.slice(0,6))s+=begriff(n,v);
 const frei=A.filter(x=>norm(x.a).includes(q)).sort((x,y)=>(x.g&&y.g&&x.e===y.e?x.g-y.g:0)||(y.w>x.w?1:y.w<x.w?-1:x.p-y.p)).slice(0,80);
 if(frei.length){s+=`<h2>Artikel mit „${esc($('q').value.trim())}“ im Namen</h2><table><tr><th>Woche</th><th>Händler</th><th>Artikel</th><th>Preis</th><th>Grundpreis</th></tr>`;
  for(const x of frei)s+=`<tr><td>${esc(x.w)}</td><td>${esc(x.h)}</td><td>${esc(x.a)}</td><td class=n>${eu(x.p)} €</td><td class=n>${x.g?eu(x.g)+' €/'+esc(x.e):''}</td></tr>`;
  s+='</table>'}
 $('out').innerHTML=s||'<p>Nichts gefunden.</p>'}
$('q').oninput=zeigen;zeigen();
</script></html>"""
