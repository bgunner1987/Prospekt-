"""Prüfstand der Bildprüfung: dieselben Auswahlfragen wie auf dem Jetson an ein erreichbares Ollama stellen und
das Ergebnis an einer Referenz messen (wie viele Hochstufungen richtig, wie viele falsch).

Aufruf: python3 pruefstand/bild_messung.py <ordner-mit-pdfs> <referenz.json> [--ollama http://127.0.0.1:11434]
        [--modelle qwen3.5:4b-q4_K_M,gemma4:e2b-it-qat] [--ziel ordner]

Die Fragen, Bilder und die Entscheidung sind exakt die des Programms (angebote/bildpruefung.py, jetson/zuordnung.py);
nur der Transport ist ein direkter HTTP-Aufruf statt des Jetson-Dienstes.
"""
import argparse
import base64
import json
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'jetson'))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def ollama(url, model, system, user, image, fmt):
    body = {'model': model, 'stream': False, 'think': False, 'format': fmt, 'keep_alive': '10m',
            'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user, 'images': [base64.b64encode(image).decode()]}],
            'options': {'num_ctx': 4096, 'num_predict': 24, 'temperature': 0, 'top_p': .9}}
    req = urllib.request.Request(url.rstrip('/') + '/api/chat', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())


def main():
    import fitz
    from angebote import bildpruefung as B
    from angebote.wochentabelle import build
    import zuordnung as Z  # nur Prompts, Schema und Auswertung der Antwort
    import csv_messung
    ap = argparse.ArgumentParser()
    ap.add_argument('pdfs')
    ap.add_argument('referenz')
    ap.add_argument('--ollama', default='http://127.0.0.1:11434')
    ap.add_argument('--modelle', default='qwen3.5:4b-q4_K_M,gemma4:e2b-it-qat')
    ap.add_argument('--ziel')
    args = ap.parse_args()
    reference = json.loads(Path(args.referenz).read_text())
    state = Path(args.ziel or tempfile.mkdtemp(prefix='bildmessung-'))
    state.mkdir(parents=True, exist_ok=True)
    pages = [{'retailer': p['haendler'], 'pdf_path': str(Path(args.pdfs) / (p.get('datei') or reference['dateien'][p['haendler']])),
              'pdf_page_1based': p['seite']} for p in reference['seiten']]
    (state / 'selected-sources-plan.json').write_text(json.dumps({'plan_id': 'messung', 'pages': pages}))
    build(state, fitz)
    shutil.copy(state / 'angebotstabelle.csv', state / 'vorher.csv')
    job, files = B.plan(state, fitz)
    models = args.modelle.split(',')
    answers, started = [], time.time()
    for rnd in (0, 1):
        todo = [(t, q) for t in job['tasks'] for q in t['fragen'] if q['runde'] == rnd and (rnd == 0 or Z.second_round(t, answers, models))]
        for model in models:
            for t, q in todo:
                record = {'aufgabe': t['id'], 'frage': q['id'], 'modell': model}
                try:
                    reply = ollama(args.ollama, model, Z.SYSTEM[q['art']], Z.question(q), files[q['bild']], Z.schema(q))
                    record.update(status='observed', antwort=Z.parse(reply.get('message', {}).get('content', ''), q),
                                  sekunden=round(reply.get('total_duration', 0) / 1e9, 1))
                except Exception as exc:  # ungültige Antwort zählt als ungültig, nie als Zustimmung
                    record.update(status='invalid_reply', antwort=None, fehler=str(exc)[:200])
                answers.append(record)
                print(json.dumps(record, ensure_ascii=False), flush=True)
    (state / 'antworten.json').write_text(json.dumps(answers, ensure_ascii=False, indent=1))
    B.apply(state, {'antworten': answers})
    before, _ = csv_messung.evaluate(csv_messung.load(state / 'vorher.csv'), reference)
    after, details = csv_messung.evaluate(csv_messung.load(state / 'angebotstabelle.csv'), reference)
    keys = ('richtig_bestaetigt', 'stiller_fehler', 'bild_hochgestuft_richtig', 'bild_hochgestuft_falsch', 'bild_herabgestuft_richtig',
            'bild_herabgestuft_falsch', 'automatisch_bestaetigt_prozent', 'fehlerquote_bestaetigte_prozent')
    print(json.dumps({'vorher': {k: before.get(k) for k in keys}, 'nachher': {k: after.get(k) for k in keys},
                      'anfragen': len(answers), 'minuten': round((time.time() - started) / 60, 1), 'ordner': str(state)}, ensure_ascii=False, indent=1))
    for d in details:
        if d['art'] in ('bild_hochgestuft_falsch', 'stiller_fehler', 'falsch_bestaetigt'):
            print(json.dumps(d, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
