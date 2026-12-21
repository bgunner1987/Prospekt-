"""Bildprüfung der Zuordnung Preis <-> Artikel durch die lokalen Bildmodelle auf dem Jetson (Qwen und Gemma).

Die Textebene liefert Preise und Texte exakt; unsicher ist nur, welcher Preis zu welcher Beschreibung gehört.
Genau das fragt die Bildprüfung ab, mit Auswahlantworten statt freiem Lesen:

  Frage 'preis' (p1, p2): Ausschnitt mit MAGENTA umrahmtem Preis. "Zu welcher Beschreibung gehört der Preis?"
                          Antworten: eigene Beschreibung + die nächstbesten anderen aus der Textebene + X (keine).
                          p2 stellt dieselbe Frage mit verschobener Reihenfolge (deckt Positionsvorlieben auf).
  Frage 'name'  (n1):     Ausschnitt mit MAGENTA umrahmter Beschreibung. "Welcher Preis gehört zu diesem Artikel?"
                          Antworten: eigener Preis + nahe andere Preise + X.

Beide Modelle beantworten jede Frage. Entscheidung:
  - Zeile nicht bestätigt, nur wegen der Lage offen -> 'bestaetigt' (Prüfung 'bildpruefung'), wenn alle Antworten
    beider Modelle auf alle drei Fragen gültig sind und der Textebene entsprechen.
  - Zeile bestätigt (Rechenprobe) -> bleibt; nur wenn beide Modelle in beiden Reihenfolgen eine andere Beschreibung
    wählen, wird sie 'unsicher' (Grund 'bildpruefung_widerspricht').
  - sonst bleibt der Status; die Antworten stehen in der Spalte 'Bildprüfung' (Uneinigkeit stuft nicht herab).
Die Modelle laufen ausschließlich lokal auf dem Jetson (keine Internetdienste).
"""
import hashlib
import json
import time
from pathlib import Path

VERSION = '0.9.5'
# Längste Bildkante. Der Jetson rechnet den Bildteil der Modelle auf der CPU (aus dem Ausgangsstand übernommen);
# gemessen 275 s für ein 896er-Bild. Die Rechenzeit wächst mit der Bildpunktzahl stärker als linear, 576 Bildpunkte
# halten 7,5-pt-Schrift noch lesbar.
EDGE = 576
FRAME = 4            # Rahmenstärke in Bildpunkten
MAGENTA = (255, 0, 255)
# Gründe, die nur die Lage betreffen; alle anderen (Grundpreis passt nicht, Rabatt passt nicht, …) kann ein Bild nicht klären
LAYOUT_REASONS = {'zuordnung_knapp'}
LETTERS = 'ABCDEFG'
# 0.9.30: Regeln der Rig-Prüfung. Je Modell zählt, ob es beide Preisfragen mit der eigenen Beschreibung beantwortet
# (p) und ob die Gegenfrage keinen anderen Preis nennt (n). Welche Regel sonntags gilt, entscheidet die Messung auf den
# Referenzseiten samt Gegenproben (angebote/rig.py, check_plan).
RULES = ('streng', 'gegenfrage_einer', 'zwei_von_drei')
RULE_NAMES = {'streng': 'jedes Modell alle Fragen', 'gegenfrage_einer': 'jedes Modell beide Preisfragen, Gegenfrage bei einem',
              'zwei_von_drei': 'zwei von drei Modellen alle Fragen', 'einzeln': 'ein Modell alle Fragen'}


def rig_rule(passes, rule='streng'):
    """passes: [(Preisfragen bestanden, Gegenfrage bestanden)] je Modell. True = Zeile bestätigt."""
    passes = list(passes)
    if not passes:
        return False
    if rule == 'gegenfrage_einer':
        return all(p for p, _ in passes) and any(n for _, n in passes)
    if rule == 'zwei_von_drei':
        return sum(1 for p, n in passes if p and n) >= 2
    return all(p and n for p, n in passes)


def _read(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def _atomic(path, data):
    path = Path(path)
    tmp = path.with_name('.' + path.name + '.neu')
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode())
    tmp.replace(path)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _union(boxes):
    boxes = list(boxes)
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def _gap(a, b):
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return (dx * dx + dy * dy) ** .5


def euro(cents):
    return f'{cents / 100:.2f}'.replace('.', ',') + ' €'


def region(mark, others, page_w, page_h, keep=()):
    """Ausschnitt: markierter Kasten + nahe Kandidaten, gepolstert, mindestens 170 pt, innerhalb der Seite.
    keep: Kästen, die immer hineingehören, egal wie weit weg (Rig ab 0.9.28: jede Antwortmöglichkeit der Frage)."""
    h = max(8.0, mark[3] - mark[1])
    near = [b for b in others if _gap(b, mark) <= max(h * 4, 90)] + list(keep)
    x0, y0, x1, y1 = _union([mark] + near)
    pad = 14 + .08 * max(x1 - x0, y1 - y0)
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    for lo, hi, limit in ((0, 2, page_w), (1, 3, page_h)):
        box = [x0, y0, x1, y1]
        if box[hi] - box[lo] < 170:
            mid = (box[lo] + box[hi]) / 2
            box[lo], box[hi] = mid - 85, mid + 85
        x0, y0, x1, y1 = box
    return [max(0.0, x0), max(0.0, y0), min(page_w, x1), min(page_h, y1)]


def crop(fitz, page, clip, mark, edge=None, frame=None, min_zoom=None, max_edge=None):
    """JPEG des Ausschnitts mit magentafarbenem Rahmen (schwarz umrandet) um 'mark'. Magenta kommt auf
    Preisschildern (rot, gelb, blau, grün) praktisch nicht vor; gezeichnet direkt in den Bildpunkten, ohne PIL.
    edge/frame: längste Kante und Rahmenstärke (Standard: Jetson-Werte EDGE, FRAME; das Rig rechnet mit 896).
    min_zoom/max_edge: große Ausschnitte nicht unter min_zoom verkleinern, dafür bis max_edge Bildpunkte (Rig)."""
    edge, frame = edge or EDGE, frame or FRAME
    w, h = clip[2] - clip[0], clip[3] - clip[1]
    zoom = min(4.0, edge / max(w, h))
    if min_zoom and zoom < min_zoom:
        zoom = min(min_zoom, max(edge, max_edge or edge) / max(w, h))
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=fitz.Rect(*clip), alpha=False)
    ox, oy = pix.x, pix.y  # Bildpunkte einer Ausschnittsgrafik beginnen bei (x, y), nicht bei (0, 0)
    out = 3 + frame + 2  # Rahmen ganz außerhalb des Textes: verdeckt keine Buchstaben
    m = [(mark[0] - clip[0]) * zoom - out, (mark[1] - clip[1]) * zoom - out, (mark[2] - clip[0]) * zoom + out, (mark[3] - clip[1]) * zoom + out]
    x0, y0 = max(0, int(m[0])), max(0, int(m[1]))
    x1, y1 = min(pix.width - 1, int(m[2])), min(pix.height - 1, int(m[3]))
    for t, color in ((frame + 2, (0, 0, 0)), (frame, MAGENTA)):
        for r in ((x0, y0, x1, y0 + t), (x0, y1 - t, x1, y1), (x0, y0, x0 + t, y1), (x1 - t, y0, x1, y1)):
            pix.set_rect(fitz.IRect(r[0] + ox, r[1] + oy, r[2] + ox, r[3] + oy), color)
    return pix.tobytes('jpeg', jpg_quality=88)


def _order(items, seed):
    """Deterministisch gemischt: die eigene Antwort steht nicht immer an erster Stelle."""
    return sorted(items, key=lambda x: _sha((seed + '|' + str(x['text'] if 'text' in x else x['cents'])).encode()))


def _options(items, label):
    return [{'key': LETTERS[i], 'text': label(x), 'eigen': x['eigen']} for i, x in enumerate(items)]


def promotable(row):
    return row['status'] != 'bestaetigt' and set(row['gruende']) <= LAYOUT_REASONS


def plan(state, fitz, table=None, gegenpruefung=None, edge=None, frame=None, out_dir=None, alle_optionen=False, min_zoom=None,
         max_edge=None):
    """Erzeugt die Aufgaben für den Jetson. Liefert (plan, dateien) oder (None, {}), wenn nichts zu prüfen ist.
    plan['tasks'] geht an den Jetson; die Zuordnung Aufgabe -> Tabellenzeile bleibt auf dem Pi.

    Geprüft werden die Zeilen, die nur wegen der Lage offen sind (sie können hochgestuft werden). Bestätigte Zeilen
    (Rechenprobe; 2 Fehler in 278 auf neuen Seiten) nur mit gegenpruefung=True bzw. AF_BILD_GEGENPRUEFUNG=1: das
    kostet auf dem Jetson rund doppelt so viel Zeit."""
    import os
    if gegenpruefung is None:
        gegenpruefung = os.environ.get('AF_BILD_GEGENPRUEFUNG') == '1'
    state = Path(state)
    table = table or _read(state / 'angebotstabelle.json', {})
    rows = table.get('angebote', [])
    docs, tasks, files, index = {}, [], {}, {}
    try:
        for i, r in enumerate(rows):
            if r.get('variante') or not r.get('text_box') or not r.get('pdf_path') or len(r.get('kandidaten') or []) < 1 \
                    or 'preis_und_name_in_einer_zeile' in r['pruefungen']:
                continue
            if not promotable(r) and not (gegenpruefung and r['status'] == 'bestaetigt'):
                continue  # Bild kann den Status nicht ändern (z. B. Grundpreis widerspricht) -> Jetson-Zeit sparen
            path = r['pdf_path']
            if path not in docs:
                try:
                    docs[path] = fitz.open(path)
                except Exception:
                    docs[path] = None
            doc = docs[path]
            if doc is None:
                continue
            page = doc[r['seite'] - 1]
            pw, ph = page.rect.width, page.rect.height
            tid = f'z{len(tasks):04d}'
            seed = f"{r['haendler']}|{r['seite']}|{r['preis_cent']}|{r['artikel']}"
            texts = _order(r['kandidaten'], seed)
            first = _options(texts, lambda x: x['text'])
            rotated = texts[1:] + texts[:1]
            second = _options(rotated, lambda x: x['text'])
            prices = _order(r.get('preis_kandidaten') or [{'cents': r['preis_cent'], 'box': r['preis_box'], 'eigen': True}], seed)
            by_price = _options(prices, lambda x: euro(x['cents']))
            app = app_keys(prices, r.get('app_preis_cent'))
            p_boxes, n_boxes = [c['box'] for c in r['kandidaten']], [c['box'] for c in prices]
            p_clip = region(r['preis_box'], p_boxes, pw, ph, keep=p_boxes if alle_optionen else ())
            n_clip = region(r['text_box'], n_boxes, pw, ph, keep=n_boxes if alle_optionen else ())
            p_img = crop(fitz, page, p_clip, r['preis_box'], edge=edge, frame=frame, min_zoom=min_zoom, max_edge=max_edge)
            n_img = crop(fitz, page, n_clip, r['text_box'], edge=edge, frame=frame, min_zoom=min_zoom, max_edge=max_edge)
            if out_dir:  # viele Zeilen (ganze Woche): Ausschnitte auf die Platte statt in den Arbeitsspeicher des Pi
                Path(out_dir).mkdir(parents=True, exist_ok=True)
                for name, raw in ((tid + '-p.jpg', p_img), (tid + '-n.jpg', n_img)):
                    (Path(out_dir) / name).write_bytes(raw)
                    files[name] = Path(out_dir) / name
            else:
                files[tid + '-p.jpg'], files[tid + '-n.jpg'] = p_img, n_img
            want = lambda opts: next(o['key'] for o in opts if o['eigen'])
            confirmed = r['status'] == 'bestaetigt'
            questions = [{'id': 'p1', 'art': 'preis', 'bild': tid + '-p.jpg', 'sha256': _sha(p_img), 'runde': 0,
                          'optionen': [{'key': o['key'], 'text': o['text']} for o in first], 'erwartet': want(first)}]
            if len(texts) > 1:
                # Offene Zeilen: p2 direkt nach p1 (dasselbe Bild, das Modell kann es aus dem Zwischenspeicher nehmen);
                # bestätigte Zeilen: p2 nur, wenn p1 widerspricht.
                questions.append({'id': 'p2', 'art': 'preis', 'bild': tid + '-p.jpg', 'sha256': _sha(p_img), 'runde': 1 if confirmed else 0,
                                  'optionen': [{'key': o['key'], 'text': o['text']} for o in second], 'erwartet': want(second)})
            questions.append({'id': 'n1', 'art': 'name', 'bild': tid + '-n.jpg', 'sha256': _sha(n_img), 'runde': 1,
                              'optionen': [{'key': o['key'], 'text': o['text']} for o in by_price], 'erwartet': want(by_price),
                              **({'auch': app} if app else {})})
            # Zweite Runde: bei offenen Zeilen nur, wenn die erste Antwort beider Modelle passt (sonst ist keine Freigabe
            # möglich); bei bestätigten Zeilen nur, wenn ein Modell widerspricht (sonst genügt die erste Frage).
            weiter = 'uneinig' if confirmed else ('einig' if promotable(r) else 'nie')
            tasks.append({'id': tid, 'fragen': questions, 'weiter': weiter})
            index[tid] = {'zeile': i, 'artikel': r['artikel'][:80], 'preis_cent': r['preis_cent'], 'status_vorher': r['status'],
                          'alternativen': len(texts) - 1}
    finally:
        for d in docs.values():
            if d is not None:
                d.close()
    if not tasks:
        return None, {}
    # Zuerst die Zeilen, die hochgestuft werden können; die Sicherheitsprüfung bestätigter Zeilen zuletzt
    # (wird der Lauf von einem Nachtfenster unterbrochen, ist das Wichtigste schon geprüft).
    tasks.sort(key=lambda t: {'einig': 0, 'nie': 1, 'uneinig': 2}[t['weiter']])
    job = {'art': 'zuordnung', 'version': VERSION, 'erstellt': time.time(), 'tasks': tasks}
    _atomic(state / 'bildpruefung-plan.json', json.dumps({'plan': job, 'index': index,
                                                          'tabelle_sha256': _sha((state / 'angebotstabelle.json').read_bytes())},
                                                         ensure_ascii=False))
    return job, files


def app_keys(prices, app_cent):
    """0.9.30: Antwortbuchstaben der Gegenfrage, die den eigenen App-Preis der Zeile nennen (PENNY 4,44, App 3,99:
    wer zur Beschreibung 3,99 nennt, liegt richtig; bisher zählte das als anderer Preis)."""
    return [LETTERS[i] for i, x in enumerate(prices) if app_cent and not x.get('eigen') and x['cents'] == app_cent]


def verdict(task, answers, models, regel='streng'):
    """Antworten einer Zeile zusammenfassen. answers: [{'modell','frage','antwort','status'}].
    regel: Rig-Regel (RULES) für 'rig_ok'."""
    expected = {q['id']: q['erwartet'] for q in task['fragen']}
    rounds = {q['id']: q['runde'] for q in task['fragen']}
    by = {(a['modell'], a['frage']): a for a in answers if a.get('frage') in expected}
    ok = lambda a: a is not None and a.get('status') == 'observed' and bool(a.get('antwort'))
    agree = sum(1 for a in by.values() if ok(a) and a['antwort'] == expected[a['frage']])
    disagree = sum(1 for a in by.values() if ok(a) and a['antwort'] != expected[a['frage']])
    invalid = sum(1 for a in by.values() if not ok(a))

    def all_agree(qids):
        return bool(models) and all(ok(by.get((m, q))) and by[(m, q)]['antwort'] == expected[q] for m in models for q in qids)
    price_q = [q for q in expected if q.startswith('p')]
    against = [by.get((m, q)) for m in models for q in price_q]
    # Rig-Regel (Messung 0.9.4, qwen3.5:27b auf 100 offenen Referenzzeilen: 89 von 92 richtigen bestätigt, 0 falsche):
    # beide Reihenfolgen der Preisfrage zeigen bei jedem Modell auf die eigene Beschreibung, die Gegenfrage nennt
    # keinen anderen Preis ("X – nicht erkennbar" ist erlaubt: auf Kaufland-Seiten steht die Beschreibung oft zwischen
    # zwei Preisen, der Ausschnitt um die Beschreibung entscheidet das nicht).
    name_q = [q for q in expected if q.startswith('n')]
    also = {q['id']: set(q.get('auch') or ()) for q in task['fragen']}

    def passes(m):
        return (bool(price_q) and all(ok(by.get((m, q))) and by[(m, q)]['antwort'] == expected[q] for q in price_q),
                all(ok(by.get((m, q))) and by[(m, q)]['antwort'] in {expected[q], 'X'} | also[q] for q in name_q))
    single = {m: passes(m) for m in models}
    rig_ok = bool(models) and bool(price_q) and rig_rule(single.values(), regel)
    rig_against = any(ok(a) and a['antwort'] not in (expected[a['frage']], 'X') for a in against if a is not None)
    # Alle Modelle wählen in allen Reihenfolgen dieselbe andere Beschreibung (gleicher Optionstext)
    texts = {q['id']: {o['key']: o['text'] for o in q.get('optionen', [])} for q in task['fragen']}
    other = [texts[a['frage']].get(a['antwort']) if ok(a) and a['antwort'] not in (expected[a['frage']], 'X') else None for a in against]
    rig_other = bool(models) and len(against) >= 2 and all(other) and len(set(other)) == 1
    return {'einig': agree, 'widerspricht': disagree, 'ungueltig': invalid, 'rig_ok': rig_ok, 'rig_dagegen': rig_against,
            'rig_anders': rig_other, 'rig_einzeln': single,
            'erste_runde_einig': all_agree([q for q in expected if rounds[q] == 0]),
            'alle_einig': all_agree(list(expected)),
            'einstimmig_dagegen': len(price_q) >= 2 and bool(models) and all(ok(a) and a['antwort'] != expected[a['frage']] for a in against)}


def label(v):
    total = v['einig'] + v['widerspricht'] + v['ungueltig']
    text = f"{v['einig']} von {total} Antworten bestätigen"
    if v['widerspricht']:
        text += f", {v['widerspricht']} widersprechen"
    if v['ungueltig']:
        text += f", {v['ungueltig']} ungültig"
    return text


def apply(state, report, regel='jetson'):
    """Wertet den Bericht aus (Jetson oder Rig) und aktualisiert Tabelle, CSV, HTML und Datenbank. Liefert die Zusammenfassung.

    regel='rig': große Modelle auf dem Rig (angebote/rig.py). Hochgestuft wird eine nur wegen der Lage offene Zeile, wenn
    jedes Modell die Rig-Regel erfüllt (verdict['rig_ok']); eine 'wahrscheinliche' Zeile wird ausgeblendet, sobald ein
    Modell in der Preisfrage eine andere Beschreibung wählt."""
    from .wochentabelle import write_outputs
    state = Path(state)
    saved = _read(state / 'bildpruefung-plan.json')
    table = _read(state / 'angebotstabelle.json')
    if not saved or not table or saved['plan'].get('art') != 'zuordnung':
        raise ValueError('Bildprüfplan oder Angebotstabelle fehlt')
    if _sha((state / 'angebotstabelle.json').read_bytes()) != saved['tabelle_sha256']:
        raise ValueError('Angebotstabelle hat sich seit dem Bildprüfplan geändert')
    models = sorted({a['modell'] for a in report.get('antworten', []) if a.get('modell')})
    if regel == 'rig' and report.get('modelle'):
        models = list(report['modelle'])  # 0.9.30: auch ein Modell, das keine Zeile fragen musste, zählt bei der Regel mit
    rule = report.get('pruefregel') or 'streng'
    tasks = {t['id']: t for t in saved['plan']['tasks']}
    by_task = {}
    for a in report.get('antworten', []):
        by_task.setdefault(a.get('aufgabe'), []).append(a)
    counts = {'geprueft': 0, 'hochgestuft': 0, 'herabgestuft': 0, 'bestaetigt_durch_bild': 0, 'widerspruch': 0}
    rows = table['angebote']
    for tid, info in saved['index'].items():
        task = tasks[tid]
        answers = by_task.get(tid, [])
        if not answers:
            continue
        row = rows[info['zeile']]
        v = verdict(task, answers, models, regel=rule)
        counts['geprueft'] += 1
        note = label(v)
        if regel == 'rig':
            if promotable(row) and v['rig_ok']:
                row['status'] = 'bestaetigt'
                row['pruefungen'] = [c for c in row['pruefungen'] if c != 'bildpruefung'] + ['bildpruefung']
                row['gruende'] = []
                counts['hochgestuft'] += 1
            elif v['rig_anders']:
                # Alle Modelle sehen übereinstimmend einen anderen Artikel: vermutlich falsch, ausgeblendet
                if row['status'] != 'unsicher':
                    counts['herabgestuft'] += 1
                row['status'] = 'unsicher'
                row['gruende'] = row['gruende'] + ['bildpruefung_anderer_artikel']
                counts['widerspruch'] += 1
            elif row['status'] == 'wahrscheinlich' and v['rig_dagegen']:
                row['status'] = 'unsicher'
                row['gruende'] = row['gruende'] + ['bildpruefung_widerspricht']
                counts['herabgestuft'] += 1
                counts['widerspruch'] += 1
            row['bildpruefung'] = label(v)
            continue
        if promotable(row) and v['alle_einig'] and len(models) >= 2:
            row['status'] = 'bestaetigt'
            row['pruefungen'] = [c for c in row['pruefungen'] if c != 'bildpruefung'] + ['bildpruefung']
            row['gruende'] = []
            counts['hochgestuft'] += 1
        elif row['status'] == 'bestaetigt' and v['erste_runde_einig'] and not v['widerspricht']:
            row['pruefungen'] = row['pruefungen'] + ['bildpruefung']
            counts['bestaetigt_durch_bild'] += 1
        elif row['status'] == 'bestaetigt' and v['einstimmig_dagegen'] and len(models) >= 2:
            row['status'] = 'unsicher'
            row['gruende'] = row['gruende'] + ['bildpruefung_widerspricht']
            counts['herabgestuft'] += 1
        elif v['widerspricht'] and v['widerspricht'] >= v['einig']:
            # Die Modelle liegen einzeln nur bei 70–80 % (Messung 0.9.2): Uneinigkeit traf 22 richtige Zeilen und einen
            # echten Fehler. Weil unsichere Zeilen ausgeblendet werden, kostet das Herabstufen einer "wahrscheinlichen"
            # Zeile nur Abdeckung, kein Vertrauen – im Zweifel lieber weglassen (REWE "0,50 € Bonus" war so ein Fall).
            if row['status'] == 'wahrscheinlich':
                row['status'] = 'unsicher'
                row['gruende'] = row['gruende'] + ['bildpruefung_widerspricht']
                counts['herabgestuft'] += 1
            counts['widerspruch'] += 1
        row['bildpruefung'] = note
    summary = table['zusammenfassung']
    for key in ('bestaetigt', 'wahrscheinlich', 'unsicher'):
        summary[key] = sum(r['status'] == key for r in rows)
    from .wochentabelle import tier
    summary['bitte_pruefen'] = sum(tier(r) == 'pruefen' for r in rows)
    summary['ausgeblendet'] = sum(tier(r) == 'nein' for r in rows)
    summary['bildpruefung'] = dict(counts, modelle=models, regel=regel, zeit=time.time(), **({'pruefregel': rule} if regel == 'rig' else {}))
    write_outputs(state, table)
    return summary
