"""Wertet einen Messlauf der Bildmodelle gegen die Referenz aus.

Aufruf: python3 pruefstand/messlauf_auswertung.py <messlauf-plan.json> <bericht.json> [referenz.json]

Je Frageart und Modell: Wie oft zeigt die Antwort auf die richtige Beschreibung (Treffer), auf eine falsche
(Fehlgriff) oder ist unentschieden? Und für Kombinationen ("beide Modelle lesen denselben Namen"): Wie viele richtige
Zeilen würden bestätigt, und wie viele falsche Zeilen würden fälschlich bestätigt?
"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pdf_messung import norm  # noqa: E402

STOP = {'je', 'oder', 'und', 'versch', 'sorten', 'mit', 'der', 'die', 'das', 'den', 'für', 'aus', 'von', 'vom', 'im', 'in', 'ca', 'stück',
        'packung', 'pckg', 'kg', 'ml', 'fl', 'st', 'ein', 'eine', 'auf', 'zum', 'zur', 'bzw', 'z', 'b'}


def tokens(text):
    return [t for t in re.findall(r'[a-zäöüß0-9]+', norm(text)) if len(t) >= 3 and t not in STOP]


def score(answer, candidate):
    a, c = tokens(answer), norm(candidate)
    ct = [t for t in tokens(candidate) if len(t) >= 4]
    if not a:
        return 0.0
    hit = sum(1 for t in a if t in c or any(x in t for x in ct))
    return hit / len(a)


def pick(answer, candidates, minimum=.34, margin=.15):
    s = sorted(((score(answer, c), i) for i, c in enumerate(candidates)), reverse=True)
    if not s or s[0][0] < minimum or (len(s) > 1 and s[0][0] - s[1][0] < margin):
        return None
    return s[0][1]


def truth(info, reference):
    """Ist die Zuordnung der Textebene richtig? Abgleich wie csv_messung (Name und Preis)."""
    text = norm(info['artikel'] + ' ' + info['beschreibung'])
    for page in reference['seiten']:
        if page['haendler'] != info['haendler'] or page['seite'] != info['seite']:
            continue
        for ref in page['angebote']:
            if ref.get('sammel'):
                continue
            words = norm(ref['name']).split()
            if all(w in text for w in words) and ref['preis'] in (info['preis_cent'], info.get('app_preis_cent')):
                return True
    return False


def main():
    plan = json.loads(Path(sys.argv[1]).read_text())
    report = json.loads(Path(sys.argv[2]).read_text())
    ref_path = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).with_name('pdf_referenz_pi_kw49_2.json')
    reference = json.loads(ref_path.read_text())
    tasks = {t['id']: t for t in plan['plan']['tasks']}
    index = plan['index']
    answers = defaultdict(dict)
    for a in report['antworten']:
        answers[a['aufgabe']][(a['modell'].split(':')[0], a['frage'])] = a
    correct = {tid: truth(info, reference) for tid, info in index.items()}
    stats = Counter()
    verdict = defaultdict(dict)
    for tid, info in index.items():
        own = info['eigener_kandidat']
        for (model, qid), a in answers[tid].items():
            if a.get('status') != 'observed':
                v = 'ungültig'
            elif qid == 'n1':
                q = next(q for q in tasks[tid]['fragen'] if q['id'] == 'n1')
                v = 'eigen' if a['antwort'] == q['erwartet'] else ('keine' if a['antwort'] == 'X' else 'andere:n' + a['antwort'])
            else:
                p = pick(a['antwort'], info['kandidaten'])
                v = 'eigen' if p == own else ('keine' if p is None else f'andere:{p}')
            verdict[tid][(model, qid)] = v
            stats[(qid, model, 'richtige Zeile' if correct[tid] else 'falsche Zeile', v.split(':')[0])] += 1
    print(f"{len(index)} Zeilen, davon {sum(correct.values())} laut Referenz richtig zugeordnet, {len(index) - sum(correct.values())} falsch")
    for key in sorted(stats):
        print('  ', key, stats[key])
    models = sorted({m for v in verdict.values() for m, _ in v})
    rules = {
        'lesen beide': [(m, 'l1') for m in models],
        'foto beide': [(m, 'f1') for m in models],
        'name896 beide': [(m, 'n1') for m in models],
        'lesen+foto beide': [(m, q) for m in models for q in ('l1', 'f1')],
        'lesen+name896 beide': [(m, q) for m in models for q in ('l1', 'n1')],
        'qwen lesen+name896': [(m, q) for m in models if m.startswith('qwen') for q in ('l1', 'n1')],
    }
    print('Regeln (bestätigt = alle genannten Antworten zeigen auf die eigene Beschreibung):')
    for name, need in rules.items():
        ok = sum(1 for tid in index if correct[tid] and all(verdict[tid].get(k) == 'eigen' for k in need))
        bad = sum(1 for tid in index if not correct[tid] and all(verdict[tid].get(k) == 'eigen' for k in need))
        total_ok = sum(correct.values())
        # Geschätzte Fehlbestätigung: Wäre einer richtigen Zeile die Alternative zugeordnet worden, auf die ALLE
        # Antworten übereinstimmend zeigen, hätte die Regel diese falsche Zuordnung bestätigt.
        per_q = lambda tid, q: {verdict[tid].get(k) for k in need if k[1] == q}
        est = sum(1 for tid in index if correct[tid] and all(len(per_q(tid, q)) == 1 and next(iter(per_q(tid, q))) is not None
                                                             and str(next(iter(per_q(tid, q)))).startswith('andere') for q in {k[1] for k in need}))
        print(f"  {name:22} bestätigt richtig {ok}/{total_ok} · fälschlich bestätigt {bad}/{len(index) - total_ok}"
              f" · geschätzt einheitlich falsch {est}/{total_ok}")
    print('Beispiele freier Antworten:')
    for tid in list(index)[:12]:
        print('  ', index[tid]['artikel'][:40], '|', {f'{m}:{q}': answers[tid].get((m, q), {}).get('antwort') for m in models for q in ('f1', 'l1')})


if __name__ == '__main__':
    main()
