"""Führt die echte CPU-Erkennungskette eines Codestands auf Prüfstandseiten aus.

Aufruf (eigener Prozess je Codestand, damit Module nicht vermischt werden):
  python3 pruefstand/lauf.py --code <programmordner> --seiten <ordner> --zustand <ordner> [--nachpruefung]

--nachpruefung führt zusätzlich die begrenzten lokalen OCR-Nachprüfungsstufen aus.
Die Bildmodelle (Jetson) laufen hier nicht; das Ergebnis misst OCR, Layout und Zuordnung.
Roh-OCR wird unter <zustand>/../ocr-cache je Bildprüfsumme geteilt, damit Codestände
auf identischen OCR-Lesungen verglichen werden.
"""
import argparse
import hashlib
import importlib
import json
import sys
import time
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--code', required=True)
    ap.add_argument('--seiten', required=True)
    ap.add_argument('--zustand', required=True)
    ap.add_argument('--nachpruefung', action='store_true')
    args = ap.parse_args()
    code, pages_dir, state = Path(args.code).resolve(), Path(args.seiten).resolve(), Path(args.zustand).resolve()
    sys.path[:0] = [str(code), str(code / 'ocr')]
    import os
    os.environ['AF059_STATE'] = str(state)  # Altstand 0.5.9 im Vergleichslauf
    os.environ['AF060_STATE'] = str(state)
    fresh = importlib.import_module('fresh')
    pipeline = importlib.import_module('autonomy.pipeline')
    ocr_engine = importlib.import_module('ocr_engine')
    price_pipeline = importlib.import_module('price_pipeline')
    reference = json.loads((pages_dir / 'referenz.json').read_text())
    work = state / 'work'
    (work / 'inputs').mkdir(parents=True, exist_ok=True)
    pages = []
    for i, ref in enumerate(reference['pages'], 1):
        raw = (pages_dir / ref['file']).read_bytes()
        (work / 'inputs' / f'seite-{i}.jpg').write_bytes(raw)
        pages.append({'file': f'seite-{i}.jpg', 'sha256': hashlib.sha256(raw).hexdigest(), 'width': ref['width'],
                      'height': ref['height'], 'retailer': ref['retailer'], 'page': i})
    shared = state.parent / 'ocr-cache'
    engine_holder = {}

    def engine_factory(*_):
        if 'engine' not in engine_holder:
            engine_holder['engine'] = ocr_engine.make_engine(code / 'ocr')
        return engine_holder['engine']

    def reader(engine, image, cache, sha, progress):
        return ocr_engine.read_page(engine, image, shared / sha, sha, progress)

    fresh._load_tools = lambda *_: (engine_factory(), reader, price_pipeline.analyze)
    started = time.monotonic()
    log = lambda text, **kw: print(text, flush=True) if 'gespeichert' in text else None
    fresh.prepare_observations(code, state, pages, log)
    pipeline.initialize(work, state)
    report = pipeline.analyse(work, state)
    if args.nachpruefung:
        refine = importlib.import_module('autonomy.refine')
        refine.local_loop(work, state, engine_factory=engine_factory)
        report = json.loads((state / 'analysis.json').read_text())
    print(json.dumps({'seconds': round(time.monotonic() - started, 1), 'pending': report['totals']['pending']}))


if __name__ == '__main__':
    main()
