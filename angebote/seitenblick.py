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
import os
import re
import time
from pathlib import Path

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
        if cents is None or not box:
            return None  # nur App-/Kartenpreis gelesen: keine Nummer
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
        if not o.get('preis_box') or not o.get('text_box') or o.get('preis_cent') is None:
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


def _page_question(name, img, prices, texts):
    """Die Frage zu einem Seitenbild – in der Messung und sonntags dieselbe (gleiche Antwort-Schlüssel)."""
    return {'id': 'g1', 'art': 'seite', 'bild': name, 'sha256': R._sha(img), 'runde': 0,
            'preise': [{'nr': p['nr'], 'text': B.euro(p['cents'])} for p in prices],
            'optionen': [{'key': t['code'], 'text': _clean(t['text'])} for t in texts], 'erwartet': None,
            'max_tokens': 12 * len(prices) + 60, 'kontext': NUM_CTX, 'zeitgrenze': 1800}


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
                tasks.append({'id': tid, 'weiter': 'nie', 'fragen': [_page_question(tid + '.jpg', img, prices, texts)]})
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
    """Offene Zeilen der letzten Bildprüfungs-Messung (Ausschnitte) mit dem Urteil der Sonntagsregel:
    {Schlüssel: {'richtig', 'ok', 'anders'}}, dazu Modelle, Regel und Zählung. Leer, wenn es keine Messung gibt.
    ok: die Sonntagsregel bestätigt die Zeile. anders: alle Sonntagsmodelle wählen in beiden Preisfragen dieselbe andere
    Beschreibung (die Wochenprüfung blendet die Zeile dann aus). Auswertungen vor 0.9.33 kennen nur die richtigen Zeilen."""
    d = R.rig_dir(state)
    report = R._read(d / 'auswertung.json', {}) or {}
    job = R._read(d / 'plan.json', {}) or {}
    u = report.get('nicht_bestaetigt') or {}
    sunday = dict(report.get('sonntag') or {})
    if not u or not job.get('index'):
        return {}, {}
    missed = set(u.get('nicht_bestaetigt') or [])
    verdicts = sunday.pop('zeilen', None)
    refs = R._reference_offers(job['index'])
    out = {}
    for tid, info in job['index'].items():
        if info.get('status') == 'bestaetigt':
            continue
        offers = refs.get((info.get('referenz'), info['haendler'], info['seite']), [])
        if R.is_collective(info, offers):
            continue
        right = bool(R.truth(info, offers)[0])
        if verdicts is not None:
            if tid not in verdicts:
                continue
            ok, other = verdicts[tid]
        elif right:
            ok, other = tid not in missed, False
        else:
            continue
        out[_row_key(info)] = {'richtig': right, 'ok': bool(ok), 'anders': bool(other)}
    sunday.update(richtig=u.get('richtig'), nicht=len(missed), falsch=u.get('falsch'), falsch_bestaetigt=u.get('falsch_bestaetigt') or 0,
                  je_zeile=verdicts is not None)
    return out, sunday


def _promotable(row):
    """Wie bildpruefung.promotable: offen nur wegen der Lage (sonst ändert auch ein Bild den Status nicht)."""
    return row['status'] != 'bestaetigt' and set(row.get('gruende') or []) <= B.LAYOUT_REASONS


def _week_rows(rows):
    """Zeilen, die die Wochenprüfung dem Seitenblick gibt: offen nur wegen der Lage, und die Bildprüfung sieht nicht
    einhellig einen anderen Artikel. Zeilen, deren Beschreibung selbst einen anderen Preis nennt („ab“-Preis passt nicht
    zu den Varianten), gehören nicht dazu: auf den Referenzseiten waren das die beiden Zeilen, die der Seitenblick
    fälschlich bestätigt hat (PENNY „ab 1.99“ neben „Weihnachtsbaum-Deko … 2.99“)."""
    return [x for x in rows if x['open'] and _promotable(x['row']) and not (x['sonntag'] or {}).get('anders')]


def _counter_cases(rows_w):
    """Gegenproben: je richtige Zeile A die nächste Zeile B derselben Seite (Reihenfolge der Preisnummern), deren Preis
    nicht zu A gehört – eine künstlich falsche Zeile „Beschreibung von A, Preis von B“: (Seite, Buchstabe A, Nummer B)."""
    cases = []
    for x in rows_w:
        if not x['ok']:
            continue
        a, info = x['row'], x['info']
        text = info['texte'].get(a['code'], '')
        others = [r for r in info['zeilen'] if r['nr'] != a['nr'] and x['judge'](text, r['preis_cent']) in ('falsch', 'fremd')]
        if others:
            b = min(others, key=lambda r: (abs(int(r['nr']) - int(a['nr'])), int(r['nr'])))
            cases.append((x['tid'], a['code'], b['nr']))
    return cases


def _week_choice(rows, finished, page_answer, states, sunday):
    """0.9.33: Darf der Seitenblick sonntags Zeilen bestätigen, die die Bildprüfung offen lässt? Je Paar fertig gemessener
    Modelle verschiedener Familien: bestätigt ist eine Zeile, wenn die Sonntagsregel sie bestätigt oder beide Modelle im
    Seitenblick die eigene Beschreibung nennen. Eingeschaltet wird das beste Paar (meiste zusätzlich bestätigte richtige
    Zeilen), wenn es auf den Referenzseiten keine falsche Zeile zusätzlich bestätigt und von den Gegenproben höchstens
    MAX_COUNTER (95-%-Obergrenze). Liefert (Textzeilen, Vorgabe für die Woche)."""
    rows_w = _week_rows(rows)
    cases = _counter_cases(rows_w)
    pairs = [(m1, m2) for i, m1 in enumerate(finished) for m2 in finished[i + 1:] if R.family(m1) != R.family(m2)]
    speed = lambda m: states.get(m, {}).get('sekunden_je_antwort') or 1e9  # noqa: E731
    options = []
    for pair in pairs:
        ms = sorted(pair, key=speed)  # das schnellere Modell zuerst: das zweite sieht nur Seiten, auf denen das erste bestätigt

        def said(tid, nr, ms=ms):
            return [(page_answer(m, tid) or {}).get(nr) for m in ms]
        done = [x for x in rows_w if all(page_answer(m, x['tid']) for m in ms)]
        sb = lambda x: all(a == x['row']['code'] for a in said(x['tid'], x['row']['nr']))  # noqa: E731
        mc = lambda x: bool((x['sonntag'] or {}).get('ok'))  # noqa: E731
        groups = {}
        for name, take in (('mit', lambda x: x['sonntag'] is not None), ('ohne', lambda x: x['sonntag'] is None)):
            g = [x for x in done if take(x)]
            groups[name] = {'richtig': sum(1 for x in g if x['ok']), 'falsch': sum(1 for x in g if not x['ok']),
                            'regel_richtig': sum(1 for x in g if x['ok'] and mc(x)), 'regel_falsch': sum(1 for x in g if not x['ok'] and mc(x)),
                            'richtig_bestaetigt': sum(1 for x in g if x['ok'] and (mc(x) or sb(x))),
                            'falsch_bestaetigt': sum(1 for x in g if not x['ok'] and (mc(x) or sb(x)))}
        fakes = [c for c in cases if all(page_answer(m, c[0]) for m in ms)]
        fake_ok = sum(1 for tid, code, nr in fakes if all(a == code for a in said(tid, nr)))
        upper = R.upper_bound(fake_ok, len(fakes))
        added = sum(g['richtig_bestaetigt'] - g['regel_richtig'] for g in groups.values())
        added_wrong = sum(g['falsch_bestaetigt'] - g['regel_falsch'] for g in groups.values())
        if not sunday.get('je_zeile'):
            why = 'keine Bildprüfungs-Messung mit Urteil je Zeile zum Vergleich'
        elif added_wrong:
            why = f'bestätigt {added_wrong} falsche Zeile(n) zusätzlich'
        elif len(fakes) < R.MIN_COUNTER:
            why = f'nur {len(fakes)} Gegenproben (mindestens {R.MIN_COUNTER})'
        elif upper > R.MAX_COUNTER:
            why = f'Gegenproben: 95-%-Obergrenze {100 * upper:.1f} % über {100 * R.MAX_COUNTER:.0f} %'
        elif added <= 0:
            why = 'bestätigt keine Zeile zusätzlich'
        else:
            why = ''
        options.append({'modelle': ms, 'gruppen': groups, 'gegenproben': len(fakes), 'gegenproben_bestaetigt': fake_ok,
                        'gegenproben_obergrenze_95': round(upper, 4), 'zusaetzlich_richtig': added, 'zusaetzlich_falsch': added_wrong,
                        'geeignet': not why, 'grund': why})
    good = [o for o in options if o['geeignet']]
    best = max(good, key=lambda o: (o['zusaetzlich_richtig'], -o['gegenproben_bestaetigt'])) if good else None
    lines = ['Seitenblick in der Sonntagsprüfung (Wochentabelle): Zeilen, die die Bildprüfung offen lässt, bestätigt der Seitenblick, '
             'wenn beide Modelle die eigene Beschreibung nennen – nur Zeilen, die allein wegen der Lage offen sind, und nicht, wenn '
             'die Bildprüfung einhellig einen anderen Artikel sieht. Eingeschaltet wird er nur, wenn er auf den Referenzseiten keine '
             f'falsche Zeile zusätzlich bestätigt und höchstens {100 * R.MAX_COUNTER:.0f} % der Gegenproben (95-%-Obergrenze).']
    if not options:
        lines.append('  Noch keine zwei fertig gemessenen Modelle verschiedener Familien.')
    for o in options:
        g, h = o['gruppen']['mit'], o['gruppen']['ohne']
        lines += [f"{'→' if o is best else ' '} {' + '.join(o['modelle'])} · " + ('eingeschaltet' if o is best else
                                                                                   ('geeignet' if o['geeignet'] else 'nicht geeignet: ' + o['grund'])),
                  f"  Zeilen mit Bildprüfung: richtige bestätigt {g['richtig_bestaetigt']} von {g['richtig']} (Sonntagsregel allein "
                  f"{g['regel_richtig']}) · falsche bestätigt {g['falsch_bestaetigt']} von {g['falsch']} (allein {g['regel_falsch']})",
                  f"  Zeilen ohne Bildprüfung (keine zweite Beschreibung in der Nähe u. ä.): richtige bestätigt {h['richtig_bestaetigt']} "
                  f"von {h['richtig']} · falsche bestätigt {h['falsch_bestaetigt']} von {h['falsch']}",
                  f"  Gegenproben (Beschreibung einer Zeile mit dem Preis der nächsten Zeile): {o['gegenproben_bestaetigt']} von "
                  f"{o['gegenproben']} bestätigt (95-%-Obergrenze {100 * o['gegenproben_obergrenze_95']:.1f} %)"]
    if best:
        week = {'aktiv': True, 'modelle': best['modelle'], 'zusaetzlich_richtig': best['zusaetzlich_richtig'],
                'grund': f"nach Messung: {best['zusaetzlich_richtig']} richtige Zeilen mehr bestätigt, keine falsche zusätzlich"}
    else:
        week = {'aktiv': False, 'modelle': [], 'grund': (options[0]['grund'] if len(options) == 1 else
                                                         'kein Modellpaar geeignet' if options else 'noch keine zwei fertig gemessenen Modelle')}
    return lines, dict(week, optionen=options)


def _wrong_rows(rows, models, page_answer):
    """Die falschen offenen Zeilen des Lesers einzeln: was der Seitenblick und die Sonntagsregel dazu sagen."""
    out = []
    week = {id(x) for x in _week_rows(rows)}
    for x in rows:
        if not x['open'] or x['ok']:
            continue
        r, info = x['row'], x['info']
        sun = x['sonntag']
        mc = '–' if sun is None else ('bestätigt' if sun['ok'] else 'anderer Artikel' if sun['anders'] else 'nicht bestätigt')

        def show(v):
            if v in (None, 'S', 'X'):
                return v or '?'
            return f"{v} {'✓' if x['judge'](info['texte'].get(v, ''), r['preis_cent']) == 'richtig' else '✗'}"
        out.append(f"  {x['tid']} · {info['haendler']} S. {info['seite']} · #{r['nr']} {B.euro(r['preis_cent'])} → {r['code']} "
                   f"„{_clean(r['artikel'], 40)}“" + (f" ({', '.join(r['gruende'])})" if r.get('gruende') else '')
                   + ('' if id(x) in week else ' · nicht für den Seitenblick') + f" · Sonntagsregel: {mc}"
                   + ''.join(f" · {m.split(':')[0]}: {show((page_answer(m, x['tid']) or {}).get(r['nr']))}" for m in models))
    return (['Falsche offene Zeilen des Lesers (laut Referenz; ✓ = Seitenblick nennt die richtige Beschreibung):'] + out) if out else []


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
                if x['sonntag'] and not x['sonntag']['ok']:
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
    week_lines, report['woche'] = _week_choice(rows, finished, page_answer, states, sunday)
    lines += week_lines + ['']
    wrong = _wrong_rows(rows, models, page_answer)
    if wrong:
        lines += wrong + ['']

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
    w = report['woche']
    report['kurz'] = (report.get('kurz', '') + (f" Sonntags mit {' + '.join(w['modelle'])}: {w['zusaetzlich_richtig']} richtige Zeilen mehr "
                                                 'bestätigt, keine falsche zusätzlich.' if w['aktiv'] else
                                                 f" Sonntags aus: {w['grund']}.")).strip()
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


# ---------------------------------------------------------------- Sonntagsprüfung der Wochentabelle (0.9.33)

WEEK_MARKS = {'bildpruefung_widerspricht'}   # nur ein Modell der Bildprüfung sah eine andere Beschreibung: zählt nicht


def weekly_setting(state, env=None):
    """(Modelle, Begründung) für den Seitenblick in der Sonntagsprüfung; ohne Modelle bleibt er aus.
    AF_RIG_SEITENBLICK_WOCHE=0 schaltet ihn ab, =1 ein (Modelle: AF_RIG_SEITENBLICK_MODELLE oder MODELS); sonst entscheidet
    die Seitenblick-Messung (rig/seitenblick/auswertung.json, 'woche')."""
    env = os.environ if env is None else env
    flag = (env.get('AF_RIG_SEITENBLICK_WOCHE') or '').strip()
    if flag == '0':
        return [], 'abgeschaltet (AF_RIG_SEITENBLICK_WOCHE=0)'
    if flag == '1':
        models = [m.strip() for m in (env.get('AF_RIG_SEITENBLICK_MODELLE') or ','.join(MODELS)).split(',') if m.strip()]
        return models, 'eingeschaltet (AF_RIG_SEITENBLICK_WOCHE=1)'
    week = (R._read(R.rig_dir(state) / 'seitenblick' / 'auswertung.json', {}) or {}).get('woche') or {}
    if week.get('aktiv') and week.get('modelle'):
        return list(week['modelle']), week.get('grund') or 'nach Messung'
    return [], week.get('grund') or 'noch keine Seitenblick-Messung'


def candidate(row):
    """Zeile der Wochentabelle, die der Seitenblick bestätigen darf: nach der Bildprüfung noch offen, nur wegen der Lage
    (wie bildpruefung.promotable; ein einzelnes Modell der Bildprüfung, das widersprach, zählt nicht), kein einhelliger
    anderer Artikel in der Bildprüfung, keine Variante, Preis und Beschreibung mit Lage auf der Seite."""
    reasons = set(row.get('gruende') or [])
    return bool(row.get('status') != 'bestaetigt' and not row.get('variante') and row.get('preis_box') and row.get('text_box')
                and row.get('pdf_path') and 'bildpruefung_anderer_artikel' not in reasons and reasons - WEEK_MARKS <= B.LAYOUT_REASONS)


def _close(a, b, tol=1.0):
    return bool(a) and bool(b) and len(a) == len(b) == 4 and all(abs(x - y) <= tol for x, y in zip(a, b))


def _match(row, page_rows):
    """Dieselbe Zeile in der Leseausgabe der Seite (gleicher Preis, gleiche Lage von Preis und Beschreibung)."""
    return next((r for r in page_rows if r['o']['preis_cent'] == row['preis_cent'] and _close(r['o']['preis_box'], row['preis_box'])
                 and _close(r['o']['text_box'], row['text_box'])), None)


def _cache(path):
    out = {}
    if path.is_file():
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                a = json.loads(line)
                if a.get('status') != 'observed' and R.transient(a.get('fehler')):
                    continue  # Ausfall des Rigs: neu fragen
                out[a['key']] = a
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return out


def weekly(state, fitz, env=None, say=print):
    """Seitenblick in der Sonntagsprüfung (nach rig.weekly_check). Die Seiten, auf denen nach der Bildprüfung noch Zeilen
    offen sind (candidate), gehen als ganze Seite ans Rig, wie in der Messung. Bestätigt wird eine Zeile, wenn alle
    Modelle zu ihrem Preis die eigene Beschreibung nennen; das zweite Modell sieht nur Seiten, auf denen das erste etwas
    bestätigt hat. Antworten bleiben gespeichert (rig/woche/seitenblick-<Modell>.jsonl), ein neuer Lauf setzt fort.
    Liefert die neue Zusammenfassung der Tabelle, oder None, wenn der Seitenblick aus ist oder nichts zu prüfen hat."""
    from .pdfleser import read_document
    from .wochentabelle import tier, write_outputs
    env = os.environ if env is None else env
    models, why = weekly_setting(state, env)
    if not models:
        say('Seitenblick sonntags aus: ' + why)
        return None
    state = Path(state)
    table = R._read(state / 'angebotstabelle.json')
    rows = (table or {}).get('angebote') or []
    pages = {}
    for i, r in enumerate(rows):
        if candidate(r):
            pages.setdefault((r['pdf_path'], r['seite'], r['haendler']), []).append(i)
    if not pages:
        return None
    url = R.known_rig(state, env)
    if not url:
        raise R.RigGone('Rig nicht erreichbar (Ollama auf Port 11434)')
    R.use_png(fitz)
    d = R.rig_dir(state) / 'woche'
    images = d / 'seiten'
    images.mkdir(parents=True, exist_ok=True)
    for old in images.glob('w*.jpg'):
        old.unlink()
    jobs = []
    for n, ((path, no, store), idx) in enumerate(sorted(pages.items(), key=lambda kv: (str(kv[0][0]), kv[0][1]))):
        say(f'Seitenblick: Seitenbilder vorbereiten ({n + 1}/{len(pages)})')
        try:
            with fitz.open(path) as doc, fitz.open(path) as canvas:
                result = read_document(doc, [no], store, preisfelder=True)['seiten'][0]
                prices, texts, page_rows = items(result, doc[no - 1].rect.height)
                if not prices or not texts or len(prices) > MAX_PRICES:
                    continue
                found = {}
                for i in idx:
                    hit = _match(rows[i], page_rows)
                    if hit:
                        found[i] = (hit['t']['code'], hit['p']['nr'])
                if not found:
                    continue
                img = render(fitz, canvas[no - 1], prices, texts)
            name = f'w{len(jobs):03d}.jpg'
            q = _page_question(name, img, prices, texts)
        except Exception as exc:  # noqa: BLE001 – eine Seite, die sich nicht lesen oder bemalen lässt, hält nichts auf
            say(f'Seitenblick: {store} S. {no} übersprungen ({type(exc).__name__}: {str(exc)[:80]})')
            continue
        (images / name).write_bytes(img)
        jobs.append({'q': q, 'bild': images / name, 'zeilen': found})
    if not jobs:
        return None
    F = R._fragen()
    system = F.SYSTEM['seite']
    said = [{} for _ in jobs]
    todo = list(range(len(jobs)))
    started = time.time()
    R.claim_priority(state)
    try:
        for mi, model in enumerate(models):
            if not todo:
                break
            meta = R.ensure_model(state, url, model, say)
            digest = meta.get('digest', '')
            path = d / ('seitenblick-' + re.sub(r'[^A-Za-z0-9._-]', '_', model) + '.jsonl')
            cache, times = _cache(path), []
            try:
                with path.open('a', encoding='utf-8') as out:
                    for n, k in enumerate(todo):
                        R.claim_priority(state)
                        q = jobs[k]['q']
                        user = F.question(q)
                        key = R._sha(json.dumps([R.KEY_VERSION, 'seitenblick', digest, q['sha256'], system, user], sort_keys=True).encode())
                        record = cache.get(key)
                        if record is None:
                            t0 = time.monotonic()
                            image = jobs[k]['bild'].read_bytes()
                            record = R._week_answer(F, q, model, url, say, lambda: R.ask(
                                url, model, system, user, image, F.schema(q), q['max_tokens'], 3600 if not times else q['zeitgrenze'],
                                say, num_ctx=NUM_CTX))
                            record.update(key=key, sekunden=round(time.monotonic() - t0, 1))
                            out.write(json.dumps(record, ensure_ascii=False) + '\n')
                            out.flush()
                            times.append(record['sekunden'])
                        said[k][model] = record.get('antwort') if record.get('status') == 'observed' else None
                        pace = sorted(times)[len(times) // 2] if times else 0
                        say(f'Seitenblick auf dem Rig · {model} ({mi + 1}/{len(models)}) · {n + 1}/{len(todo)} Seiten'
                            + (f' · {pace:.0f} s je Seite' if pace else ''))
            finally:
                R.unload(url, model)
            todo = [k for k in todo if any((said[k].get(model) or {}).get(nr) == code for code, nr in jobs[k]['zeilen'].values())]
    finally:
        R.release_priority(state)
    short = ' und '.join(m.split(':')[0] for m in models)
    confirmed = 0
    for k, job in enumerate(jobs):
        for i, (code, nr) in job['zeilen'].items():
            if all((said[k].get(m) or {}).get(nr) == code for m in models):
                r = rows[i]
                r['status'] = 'bestaetigt'
                r['gruende'] = []
                r['pruefungen'] = [c for c in r['pruefungen'] if c != 'seitenblick'] + ['seitenblick']
                r['bildpruefung'] = ((r['bildpruefung'] + ' · ') if r.get('bildpruefung') else '') + f'Seitenblick: {short} bestätigen'
                confirmed += 1
    summary = table['zusammenfassung']
    for key in ('bestaetigt', 'wahrscheinlich', 'unsicher'):
        summary[key] = sum(r['status'] == key for r in rows)
    summary['bitte_pruefen'] = sum(tier(r) == 'pruefen' for r in rows)
    summary['ausgeblendet'] = sum(tier(r) == 'nein' for r in rows)
    b = dict(summary.get('bildpruefung') or {})
    # Nach einem Abbruch prüft der nächste Lauf nur noch die Zeilen, die die Bildprüfung offen gelassen hat: gezählt wird
    # deshalb an der Tabelle, nicht am letzten Durchgang
    b['hochgestuft'] = sum(1 for r in rows if r['status'] == 'bestaetigt' and 'bildpruefung' in (r.get('pruefungen') or []))
    b['seitenblick'] = {'hochgestuft': confirmed, 'gesamt': sum(1 for r in rows if 'seitenblick' in (r.get('pruefungen') or [])),
                        'seiten': len(jobs), 'zeilen': sum(len(j['zeilen']) for j in jobs), 'offen_vorher': sum(len(v) for v in pages.values()),
                        'modelle': models, 'auswahl': why, 'sekunden': round(time.time() - started)}
    summary['bildpruefung'] = b
    write_outputs(state, table)
    return summary
