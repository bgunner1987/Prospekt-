"""Seitenblick (0.9.32, nur Messung): die ganze Prospektseite geht ans Rig.

Die Bildprüfung fragt bisher je Zeile an kleinen Ausschnitten: „Welche Beschreibung gehört zu diesem Preis?“ Damit kann
das Rig eine falsche Zuordnung ablehnen, aber nicht die richtige finden. Wenn sich auf einer Seite alles um eine Stelle
verschiebt, sieht ein Ausschnitt das nicht. Beispiel: REWE KW52 S. 30, schräg durchgestrichene alte Preise.

Der Seitenblick zeigt dem Modell die ganze Seite. Jeder große Preis aus der Textebene hat einen magentafarbenen Rahmen
mit Nummer („#7“), jede Beschreibung einen blauen Rahmen mit Buchstaben. Die Frage lautet: Zu welcher Beschreibung gehört
jeder nummerierte Preis? Mögliche Antworten sind ein Buchstabe, S (durchgestrichen/alter Preis) oder X (keine passt).
Preise und Texte stammen weiter exakt aus der PDF; das Modell ordnet nur zu.

Gemessen wird an den von Hand geprüften Referenzseiten (pruefstand/rig_referenz.json), wie bei der Bildprüfung:
  * Wie oft bestätigt der Seitenblick die Zuordnung des Lesers? Wie oft bestätigt er eine falsche?
  * Wie oft schlägt er eine andere Beschreibung vor, und ist der Vorschlag dann richtig (Korrektur) oder falsch?
  * Wie viele Zeilen, die die Sonntagsregel nicht bestätigt, bestätigt der Seitenblick zusätzlich?
Ergebnis: STATE/rig/seitenblick/auswertung.txt (Kurzfassung oben) und auswertung.json. Die Wochentabelle bleibt
unberührt, bis eine Messung zeigt, dass der Seitenblick sicher genug ist.
"""
import json
import re
import time

from . import bildpruefung as B
from . import rig as R

VERSION = '0.9.32'
EDGE = 1600                # längste Bildkante der ganzen Seite
NUM_CTX = 8192             # Bild (bis etwa 2500 Bildpunkt-Gruppen) + Liste + Antwort; fest, sonst lädt Ollama neu
MAX_PRICES = 60
MODELS = ('qwen3-vl:32b-instruct', 'gemma4:31b')   # nach der Messung vom 21.12. die beiden besten Bildmodelle
TOO_SLOW = 600             # Sekunden je Seite (Median der ersten zehn)
MAGENTA, BLUE, WHITE = (1, 0, 1), (0, .3, 1), (1, 1, 1)
LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWYZ'   # ohne X (heißt „keine passt“); S bleibt Buchstabe, Streichpreis ist „S“ allein
CODE_SKIP = {'S', 'X'}


def base(state):
    d = R.rig_dir(state) / 'seitenblick'
    d.mkdir(parents=True, exist_ok=True)
    return d


def codes(n):
    """Buchstaben für n Beschreibungen: A, B, …, dann AA, AB, … (nie „S“ oder „X“ allein)."""
    single = [c for c in LETTERS if c not in CODE_SKIP]
    out = list(single[:n])
    i = 0
    while len(out) < n:
        out.append(single[i // len(single)] + single[i % len(single)])
        i += 1
    return out


def _iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _center_in(a, b):
    cx, cy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    return b[0] <= cx <= b[2] and b[1] <= cy <= b[3]


def _reading_order(items, page_h):
    band = max(1.0, page_h / 40)
    items.sort(key=lambda x: (round(x['box'][1] / band), x['box'][0]))


def _clean(text, n=90):
    text = re.sub(r'\s+', ' ', text or '').strip()
    return text if len(text) <= n else text[:n - 1].rstrip() + '…'


def items(page_result, page_h=842):
    """Preise, Beschreibungen und Zeilen des Lesers einer Seite (aus read_document(..., preisfelder=True))."""
    prices, texts, rows = [], [], []

    def price_of(box, cents, struck=False):
        for p in prices:
            if p['cents'] == cents and (_iou(p['box'], box) > .4 or _center_in(box, p['box']) or _center_in(p['box'], box)):
                return p
        p = {'cents': cents, 'box': [round(v, 1) for v in box], 'gestrichen': struck}
        prices.append(p)
        return p

    def text_of(box, text):
        for t in texts:
            if _iou(t['box'], box) > .6:
                return t
        t = {'text': _clean(text, 160), 'box': [round(v, 1) for v in box]}
        texts.append(t)
        return t
    for f in page_result.get('preisfelder', []):
        price_of(f['box'], f['cents'], f.get('gestrichen', False))
    for o in page_result['angebote']:
        if not o.get('preis_box') or not o.get('text_box'):
            continue
        p = price_of(o['preis_box'], o['preis_cent'])
        p['gestrichen'] = False
        t = text_of(o['text_box'], (o['name'] + ' ' + (o.get('beschreibung') or '')).strip())
        rows.append({'p': p, 't': t, 'o': o})
    for o in page_result['angebote']:
        for c in o.get('kandidaten') or []:
            text_of(c['box'], c['text'])
        for c in o.get('preis_kandidaten') or []:
            price_of(c['box'], c['cents'])
    for b in page_result.get('beschreibungen_ohne_preis', []):
        text_of(b['box'], b['text'])
    _reading_order(prices, page_h)
    _reading_order(texts, page_h)
    for i, p in enumerate(prices):
        p['nr'] = str(i + 1)
    for t, c in zip(texts, codes(len(texts))):
        t['code'] = c
    return prices, texts, rows


def _tag(fitz, page, label, box, color, fs):
    w = fitz.get_text_length(label, fontname='hebo', fontsize=fs) + fs * .5
    h = fs * 1.25
    y1 = box[1] - 1 if box[1] - h - 1 >= 0 else min(page.rect.height, box[3] + h + 1)
    rect = fitz.Rect(box[0], y1 - h, box[0] + w, y1)
    page.draw_rect(rect, color=None, fill=color, overlay=True)
    page.insert_text((rect.x0 + fs * .25, rect.y1 - fs * .28), label, fontsize=fs, fontname='hebo', color=WHITE, overlay=True)


def render(fitz, page, prices, texts, edge=EDGE):
    """JPEG der ganzen Seite mit Rahmen und Marken. page wird bemalt: eine eigene, nicht gespeicherte Ausgabe des PDFs."""
    pw, ph = page.rect.width, page.rect.height
    u = max(pw, ph) / 842
    fs = 7.5 * u
    for t in texts:
        b = t['box']
        page.draw_rect(fitz.Rect(b[0] - 1.2 * u, b[1] - 1.2 * u, b[2] + 1.2 * u, b[3] + 1.2 * u), color=BLUE, width=.9 * u, overlay=True)
    for p in prices:
        b = p['box']
        page.draw_rect(fitz.Rect(b[0] - 1.8 * u, b[1] - 1.8 * u, b[2] + 1.8 * u, b[3] + 1.8 * u), color=MAGENTA, width=1.8 * u, overlay=True)
    for t in texts:
        _tag(fitz, page, t['code'], t['box'], BLUE, fs)
    for p in prices:
        _tag(fitz, page, '#' + p['nr'], p['box'], MAGENTA, fs)
    zoom = edge / max(pw, ph)
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    return pix.tobytes('jpeg', jpg_quality=85)


def _ident():
    return R._sha((R.ROOT / 'angebote' / 'seitenblick.py').read_bytes())


def plan(state, fitz, pages=None, say=print):
    """Aufgaben (eine je Referenzseite) und Seitenbilder: STATE/rig/seitenblick/plan.json, …/bilder/."""
    from .messlauf import find_pdf
    from .pdfleser import read_document
    d = base(state)
    pages = pages if pages is not None else R._read(R.REFERENCE)['seiten']
    ident = R._sha(json.dumps([VERSION, EDGE, NUM_CTX, pages, R._code_ident(), _ident()], sort_keys=True).encode())
    saved = R._read(d / 'plan.json')
    if saved and saved.get('kennung') == ident and all((d / 'bilder' / f).is_file() for f in saved.get('dateien', [])):
        return saved
    images = d / 'bilder'
    images.mkdir(exist_ok=True)
    for old in images.glob('s*.jpg'):
        old.unlink()
    tasks, index, missing, skipped, names = [], {}, [], [], []
    by_pdf = {}
    for ref in pages:
        by_pdf.setdefault(ref['sha256'], []).append(ref)
    for n, (sha, refs) in enumerate(by_pdf.items()):
        path = find_pdf(state, sha)
        if path is None:
            missing.extend(refs)
            continue
        say(f'Seitenbilder vorbereiten: Prospekt {n + 1} von {len(by_pdf)}')
        with fitz.open(path) as doc, fitz.open(path) as canvas:
            for ref in refs:
                if not 1 <= ref['seite'] <= len(doc):
                    missing.append(ref)
                    continue
                page = doc[ref['seite'] - 1]
                result = read_document(doc, [ref['seite']], ref['haendler'], preisfelder=True)['seiten'][0]
                prices, texts, rows = items(result, page.rect.height)
                if not prices or not texts or len(prices) > MAX_PRICES:
                    skipped.append({**ref, 'preise': len(prices), 'texte': len(texts)})
                    continue
                tid = f's{len(tasks):03d}'
                try:
                    img = render(fitz, canvas[ref['seite'] - 1], prices, texts)
                except Exception as exc:  # noqa: BLE001 – eine Seite, die sich nicht bemalen lässt, hält die Messung nicht an
                    skipped.append({**ref, 'fehler': str(exc)[:200]})
                    continue
                (images / (tid + '.jpg')).write_bytes(img)
                names.append(tid + '.jpg')
                q = {'id': 'g1', 'art': 'seite', 'bild': tid + '.jpg', 'sha256': R._sha(img), 'runde': 0,
                     'preise': [{'nr': p['nr'], 'text': B.euro(p['cents'])} for p in prices],
                     'optionen': [{'key': t['code'], 'text': _clean(t['text'])} for t in texts], 'erwartet': None,
                     'max_tokens': 12 * len(prices) + 60, 'kontext': NUM_CTX, 'zeitgrenze': 1800}
                tasks.append({'id': tid, 'weiter': 'nie', 'fragen': [q]})
                index[tid] = {
                    'referenz': ref.get('referenz'), 'haendler': ref['haendler'], 'seite': ref['seite'], 'sha256': sha,
                    'preise': [{'nr': p['nr'], 'cents': p['cents'], 'gestrichen': p['gestrichen']} for p in prices],
                    'texte': {t['code']: t['text'] for t in texts},
                    'zeilen': [{'code': r['t']['code'], 'nr': r['p']['nr'], 'preis_cent': r['o']['preis_cent'],
                                'app_preis_cent': r['o'].get('app_preis_cent'), 'artikel': r['o']['name'],
                                'beschreibung': r['o'].get('beschreibung') or '', 'status': r['o']['status'],
                                'gruende': r['o'].get('gruende', [])} for r in rows]}
    job = {'version': VERSION, 'kennung': ident, 'edge': EDGE, 'erstellt': time.time(), 'tasks': tasks, 'index': index,
           'fehlende_seiten': missing, 'uebersprungen': skipped, 'dateien': names}
    R._write(d / 'plan.json', job)
    return job


# ---------------------------------------------------------------- Auswertung

def _judge(offers):
    """Richtigkeit eines Paars (Beschreibungstext, Betrag) laut Referenz der Seite: richtig, falsch (Beschreibung ist ein
    Referenzartikel mit anderem Preis), fremd (kein Referenzartikel: Werbespruch, Impressum, …), sammel (Sammelzeile,
    zählt nicht)."""
    real = [o for o in offers if not o.get('sammel')]
    coll = [o for o in offers if o.get('sammel')]

    def judge(text, cents):
        t = R.norm(text)
        hit = [o for o in real if all(w in t for w in R.norm(o['name']).split())]
        if any(cents in (o['preis'], o.get('app')) for o in hit):
            return 'richtig'
        if any(o['preis'] == cents and all(w in t for w in R.norm(o['name']).split()) for o in coll):
            return 'sammel'
        return 'falsch' if hit else 'fremd'
    return judge


def _row_truth(row, offers):
    info = {'artikel': row['artikel'], 'beschreibung': row['beschreibung'], 'preis_cent': row['preis_cent'],
            'app_preis_cent': row.get('app_preis_cent'), 'kandidaten': [], 'eigener_kandidat': 0}
    if R.is_collective(info, offers):
        return None
    return R.truth(info, offers)[0]


def _pct(k, n):
    return f'{100 * k / n:.1f} %' if n else '–'


def _row_key(info):
    return (info['haendler'].upper(), info['seite'], info['preis_cent'], R.norm(info['artikel']))


def _sunday(state):
    """Richtige offene Zeilen der letzten Bildprüfungs-Messung nach der Sonntagsregel: {Schlüssel: 'bestaetigt'|'nicht'},
    dazu Modelle, Regel und Zählung (richtig, bestätigt, falsch bestätigt). Leer, wenn es keine Messung gibt."""
    d = R.rig_dir(state)
    report = R._read(d / 'auswertung.json', {}) or {}
    job = R._read(d / 'plan.json', {}) or {}
    u = report.get('nicht_bestaetigt') or {}
    sunday = dict(report.get('sonntag') or {})
    if not u or not job.get('index'):
        return {}, {}
    missed = set(u.get('nicht_bestaetigt') or [])
    refs = R._reference_offers(job['index'])
    out = {}
    for tid, info in job['index'].items():
        if info.get('status') == 'bestaetigt':
            continue
        offers = refs.get((info.get('referenz'), info['haendler'], info['seite']), [])
        if R.is_collective(info, offers) or not R.truth(info, offers)[0]:
            continue
        out[_row_key(info)] = 'nicht' if tid in missed else 'bestaetigt'
    sunday.update(richtig=u.get('richtig'), nicht=len(missed), falsch=u.get('falsch'), falsch_bestaetigt=u.get('falsch_bestaetigt') or 0)
    return out, sunday


def evaluate(state):
    d = base(state)
    job = R._read(d / 'plan.json')
    if not job or not job.get('tasks'):
        return None
    states = R._read(d / 'modelle.json', {}) or {}
    models = [m for m, i in states.items() if i.get('plan') == job['kennung']]
    answers = {}
    for m in models:
        got = R.plan_answers(d, m, job, digest=states[m].get('digest'))
        answers[m] = {tid: a['antwort'] for (tid, _q), a in got.items() if a.get('status') == 'observed'}
    refs = R._reference_offers(job['index'])
    sunday_rows, sunday = _sunday(state)
    pages = list(job['index'].items())

    # Zeilen des Lesers mit Wahrheit
    rows = []
    for tid, info in pages:
        offers = refs.get((info.get('referenz'), info['haendler'], info['seite']), [])
        judge = _judge(offers)
        for r in info['zeilen']:
            ok = _row_truth(r, offers)
            if ok is None:
                continue
            key = (info['haendler'].upper(), info['seite'], r['preis_cent'], R.norm(r['artikel']))
            rows.append({'tid': tid, 'row': r, 'ok': ok, 'open': r['status'] != 'bestaetigt', 'judge': judge, 'info': info,
                         'sonntag': sunday_rows.get(key)})
    reach = sum(1 for x in rows if x['open'] and not x['ok']
                and any(x['judge'](t, x['row']['preis_cent']) == 'richtig' for t in x['info']['texte'].values()))
    lines = [f"Seitenblick-Messung · {len(job['tasks'])} Referenzseiten als ganze Seite "
             f"({len(job['fehlende_seiten'])} fehlen im Archiv, {len(job.get('uebersprungen', []))} übersprungen) · "
             f"{sum(len(i['preise']) for _, i in pages)} nummerierte Preise · "
             f"{sum(1 for r in rows if r['open'])} offene Zeilen des Lesers "
             f"({sum(1 for r in rows if r['open'] and r['ok'])} richtig, {sum(1 for r in rows if r['open'] and not r['ok'])} falsch), "
             f"{sum(1 for r in rows if not r['open'])} durch Rechenprobe bestätigte",
             'Antworten: je nummerierter Preis ein Buchstabe (Beschreibung), S (durchgestrichen/alter Preis) oder X (keine passt).',
             f"Korrigierbar: bei {reach} der {sum(1 for x in rows if x['open'] and not x['ok'])} falschen offenen Zeilen steht die "
             'passende Beschreibung auf der Seite.', '']
    report = {'version': VERSION, 'zeit': time.time(), 'modelle': {}, 'paare': {}}

    def row_stats(say):
        """say(row) -> Antwort für die Zeile (Buchstabe, S, X, ? = zwei Modelle uneinig) oder None (nicht beantwortet)."""
        out = {k: 0 for k in ('r', 'r_ja', 'r_anders_ok', 'r_anders_falsch', 'r_s', 'r_x', 'r_uneinig', 'f', 'f_ja', 'f_korr',
                              'f_anders', 'f_nein', 'f_uneinig', 'c', 'c_ja', 'c_anders_falsch', 'sun_nicht', 'sun_nicht_ja')}
        for x in rows:
            a = say(x)
            if a is None:
                continue
            r = x['row']
            same = a == r['code']
            other = a not in ('S', 'X', '?') and not same
            other_ok = other and x['judge'](x['info']['texte'].get(a, ''), r['preis_cent']) == 'richtig'
            if not x['open']:
                if x['ok']:
                    out['c'] += 1
                    out['c_ja'] += same
                    out['c_anders_falsch'] += other and not other_ok
                continue
            if x['ok']:
                out['r'] += 1
                out['r_ja'] += same
                out['r_anders_ok'] += other_ok
                out['r_anders_falsch'] += other and not other_ok
                out['r_s'] += a == 'S'
                out['r_x'] += a == 'X'
                out['r_uneinig'] += a == '?'
                if x['sonntag'] == 'nicht':
                    out['sun_nicht'] += 1
                    out['sun_nicht_ja'] += same
            else:
                out['f'] += 1
                out['f_ja'] += same
                out['f_korr'] += other_ok
                out['f_anders'] += other and not other_ok
                out['f_nein'] += a in ('S', 'X')
                out['f_uneinig'] += a == '?'
        return out

    def describe(name, s, extra=()):
        two = s['r_uneinig'] + s['f_uneinig'] > 0
        out = [name,
               f"  Offene richtige Zeilen: bestätigt {s['r_ja']} von {s['r']} ({_pct(s['r_ja'], s['r'])}) · andere Beschreibung "
               f"{s['r_anders_ok'] + s['r_anders_falsch']} (davon falsch {s['r_anders_falsch']}) · S {s['r_s']} · X {s['r_x']}"
               + (f" · uneinig {s['r_uneinig']}" if two else ''),
               f"  Offene falsche Zeilen: bestätigt {s['f_ja']} von {s['f']} · richtig korrigiert {s['f_korr']} · "
               f"falsch korrigiert {s['f_anders']} · abgelehnt (S/X) {s['f_nein']}" + (f" · uneinig {s['f_uneinig']}" if two else ''),
               f"  Durch Rechenprobe bestätigte Zeilen (Kontrolle): bestätigt {s['c_ja']} von {s['c']} · andere, falsche "
               f"Beschreibung {s['c_anders_falsch']}"]
        if sunday.get('richtig'):
            ok = sunday['richtig'] - sunday['nicht']
            out.append(f"  Mit der Sonntagsregel zusammen (bestätigt, wenn Regel oder Seitenblick bestätigt): {ok + s['sun_nicht_ja']} "
                       f"von {sunday['richtig']} richtigen offenen Zeilen (Regel allein {ok}; von den {s['sun_nicht']} nicht "
                       f"bestätigten gefunden) · falsche bestätigt höchstens {sunday['falsch_bestaetigt'] + s['f_ja']}")
        return out + list(extra)

    def page_answer(m, tid):
        return answers[m].get(tid)

    for m in models:
        info = states[m]
        stat = row_stats(lambda x, m=m: (page_answer(m, x['tid']) or {}).get(x['row']['nr']))
        # Preise insgesamt: jedes Paar (Beschreibung, Betrag), das der Seitenblick bilden würde
        pairs = {'richtig': 0, 'falsch': 0, 'fremd': 0, 'sammel': 0}
        free = {'richtig': 0, 'falsch': 0, 'fremd': 0, 'sammel': 0}
        struck_s = struck_n = used_s = 0
        done_pages = 0
        for tid, pinfo in pages:
            a = page_answer(m, tid)
            if not a:
                continue
            done_pages += 1
            offers = refs.get((pinfo.get('referenz'), pinfo['haendler'], pinfo['seite']), [])
            judge = _judge(offers)
            used = {r['nr'] for r in pinfo['zeilen']}
            for p in pinfo['preise']:
                v = a.get(p['nr'])
                if p['gestrichen']:
                    struck_n += 1
                    struck_s += v == 'S'
                if v in (None, 'S', 'X'):
                    used_s += v == 'S' and p['nr'] in used
                    continue
                verdict = judge(pinfo['texte'].get(v, ''), p['cents'])
                pairs[verdict] += 1
                if p['nr'] not in used:
                    free[verdict] += 1
        bad = pairs['falsch'] + pairs['fremd']
        n = bad + pairs['richtig']
        times = info.get('sekunden_je_antwort')
        head = (f"{m}  [{info.get('zustand')}{' – ' + str(info.get('grund'))[:160] if info.get('grund') else ''}]"
                f"  {done_pages} von {len(pages)} Seiten · {times if times is not None else '?'} s je Seite"
                f" (erste mit Laden {info.get('erste_antwort_sekunden', '?')} s) · im Grafikspeicher: "
                f"{round(100 * info['im_grafikspeicher']) if info.get('im_grafikspeicher') is not None else '?'} %")
        extra = [f"  Alle Paare, die der Seitenblick bildet: {pairs['richtig']} richtig, {pairs['falsch']} falsch, {pairs['fremd']} mit "
                 f"Werbespruch/Impressum o. ä. · Fehlerquote {_pct(bad, n)} (95-%-Obergrenze {100 * R.upper_bound(bad, n):.1f} %)",
                 f"  Davon Preise ohne eigene Leserzeile (meist App-/Kartenpreis neben dem Preis): {free['richtig']} richtig, "
                 f"{free['falsch'] + free['fremd']} falsch",
                 f"  Vom Leser als durchgestrichen erkannte Preise: {struck_s} von {struck_n} mit S beantwortet · "
                 f"Preise von Leserzeilen mit S: {used_s}"]
        lines += describe(head, stat, extra) + ['']
        report['modelle'][m] = {'zeilen': stat, 'paare': pairs, 'frei': free, 'seiten': done_pages,
                                'fehlerquote_obergrenze': round(R.upper_bound(bad, n), 4)}

    # Zwei Modelle: bestätigt nur, wenn beide dieselbe Beschreibung nennen; Korrektur nur, wenn beide dieselbe andere nennen
    finished = [m for m in models if report['modelle'][m]['seiten'] >= .9 * len(pages)]
    for i, m1 in enumerate(finished):
        for m2 in finished[i + 1:]:
            def both(x, m1=m1, m2=m2):
                a1 = (page_answer(m1, x['tid']) or {}).get(x['row']['nr'])
                a2 = (page_answer(m2, x['tid']) or {}).get(x['row']['nr'])
                if a1 is None or a2 is None:
                    return None
                return a1 if a1 == a2 else '?'
            stat = row_stats(both)
            name = f'Beide: {m1} + {m2} (zählt nur, wo beide dasselbe antworten)'
            lines += describe(name, stat) + ['']
            report['paare'][f'{m1} + {m2}'] = stat
    if sunday.get('richtig'):
        lines += [f"Sonntagsregel zum Vergleich ({' + '.join(sunday.get('modelle', []))}, "
                  f"{B.RULE_NAMES.get(sunday.get('regel'), sunday.get('regel'))}): {sunday['richtig'] - sunday['nicht']} von "
                  f"{sunday['richtig']} richtigen offenen Zeilen bestätigt (Ausschnitte, nur ja/nein je Zeile).", '']

    # Abweichungen je Seite (für die Durchsicht)
    detail = ['Abweichungen vom Leser je Seite (✓ = laut Referenz richtig, ✗ = falsch, – = kein Referenzartikel)', '']
    marks = {'richtig': '✓', 'falsch': '✗', 'fremd': '–', 'sammel': '~'}
    for tid, pinfo in pages:
        offers = refs.get((pinfo.get('referenz'), pinfo['haendler'], pinfo['seite']), [])
        judge = _judge(offers)
        by_nr = {r['nr']: r for r in pinfo['zeilen']}
        block = []
        for p in pinfo['preise']:
            r = by_nr.get(p['nr'])
            said = {m: (page_answer(m, tid) or {}).get(p['nr']) for m in models}
            reader = r['code'] if r else ('S' if p['gestrichen'] else 'X')
            if all(v in (None, reader) for v in said.values()):
                continue

            def show(v):
                if v is None:
                    return '?'
                if v in ('S', 'X'):
                    return v
                return f"{v} {marks[judge(pinfo['texte'].get(v, ''), p['cents'])]} „{_clean(pinfo['texte'].get(v, ''), 38)}“"
            block.append(f"  #{p['nr']} {B.euro(p['cents'])} · Leser: {show(reader)}"
                         + ''.join(f" · {m.split(':')[0]}: {show(v)}" for m, v in said.items()))
        if block:
            detail += [f"{tid} · {pinfo['haendler']} S. {pinfo['seite']}"] + block + ['']
    B._atomic(d / 'auswertung.txt', '\n'.join(lines + detail) + '\n')
    best = max(report['modelle'].items(), key=lambda kv: kv[1]['zeilen']['r_ja'], default=None)
    if best:
        s = best[1]['zeilen']
        report['kurz'] = (f"Seitenblick, bestes Modell {best[0]}: {s['r_ja']} von {s['r']} richtigen offenen Zeilen bestätigt, "
                          f"{s['f_ja']} von {s['f']} falschen bestätigt, {s['f_korr']} richtig korrigiert.")
    R._write(d / 'auswertung.json', report)
    return report


def run(state, url, fitz, env):
    """Messlauf (aus rig.main bei AF_RIG_SEITENBLICK=1): Seitenbilder bauen, jede Seite an jedes Modell, auswerten."""
    d = base(state)
    say = lambda text: R.status(state, 'messen', text)  # noqa: E731
    job = plan(state, fitz, say=lambda text: R.status(state, 'vorbereiten', text))
    if not job['tasks']:
        R.status(state, 'fehler', 'Keine der Referenzseiten liegt im Prospektarchiv des Pi.')
        return False
    R.status(state, 'vorbereitet', f"Seitenblick: {len(job['tasks'])} Referenzseiten als ganze Seite "
                                   f"({len(job['fehlende_seiten'])} fehlen im Archiv)")
    models = [m.strip() for m in (env.get('AF_RIG_MODELLE') or ','.join(MODELS)).split(',') if m.strip()]
    explicit = set(models) if env.get('AF_RIG_MODELLE') else set()
    for model in models:
        try:
            info = R.measure_model(state, url, model, job, say, evaluate_every=10, retry=model in explicit, base=d,
                                   on_evaluate=lambda: evaluate(state), too_slow=TOO_SLOW, unit='Seiten')
            if info.get('zustand') == 'abgebrochen':
                say(f"{model}: abgebrochen – {info.get('grund')}")
        except R.PullError as exc:
            states = R._read(d / 'modelle.json', {}) or {}
            states[model] = {'zustand': 'nicht_geladen', 'grund': str(exc)[:400], 'plan': job['kennung']}
            R._write(d / 'modelle.json', states)
            say(f'{model}: nicht geladen – {str(exc)[:160]}')
        except R.RigGone as exc:
            evaluate(state)
            R.status(state, 'pausiert', f'Rig seit zwei Stunden nicht erreichbar ({str(exc)[:100]}). Startblock erneut ausführen '
                                        'setzt den Seitenblick fort; gespeicherte Antworten bleiben erhalten.')
            return False
        finally:
            R.unload(url, model)
        evaluate(state)
    result = evaluate(state) or {}
    R.status(state, 'fertig', 'Seitenblick-Messung fertig. ' + result.get('kurz', '') +
             ' Bitte rig/seitenblick/auswertung.txt schicken.')
    return True
