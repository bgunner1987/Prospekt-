"""Fresh nine-page OCR seeds; no prior prices or associations are imported."""
import copy
import importlib
import math
import shutil
import sys
from pathlib import Path

from autonomy.common import VERSION, atomic, digest, read

PROTOCOL = 'fresh-nine-page-original-pixels-ppocr-v1'


def _protocol_identity(code_root):
    names = ('ocr/ocr_engine.py', 'ocr/price_pipeline.py', 'ocr/panels.py', 'ocr/runtime.json')
    return digest({'protocol': PROTOCOL,
                   'sources': {n: digest((Path(code_root) / n).read_bytes()) for n in names},
                   'producer': digest(Path(__file__).read_bytes()), 'python': sys.implementation.cache_tag})


def _load_tools(code_root, state):
    from autonomy.refine import make_runtime
    engine = make_runtime(Path(code_root), Path(state))
    return engine, importlib.import_module('ocr_engine').read_page, importlib.import_module('price_pipeline').analyze


def _lines(raw, page_id, engine):
    result = []
    if not isinstance(raw, list):
        raise ValueError('Die neue OCR lieferte keine Liste von Textbelegen.')
    for index, original in enumerate(raw, 1):
        item = copy.deepcopy(original)
        text, box = item.get('text'), item.get('box', [])
        score = item.get('score', 1.0 if engine == 'pdf_text' else None)
        if (not isinstance(text, str) or len(text) > 4096 or len(box) != 4 or
                not all(type(v) in (int, float) and math.isfinite(v) for v in box) or
                box[0] >= box[2] or box[1] >= box[3] or type(score) not in (int, float) or
                not math.isfinite(score) or not 0 <= score <= 1):
            raise ValueError('Ungültiger neuer Textbeleg: ' + page_id + '/' + str(index))
        if not text.strip():
            continue
        if 'id' in item:
            item['source_line_id'] = item['id']
        item.update(id=f'{page_id}-{engine}-{index:05d}', engine=engine, score=float(score),
                    evidence_family='document_text' if engine == 'pdf_text' else 'ppocr',
                    counts_as_independent_ocr=engine != 'pdf_text')
        result.append(item)
    return result


def _observation_page(index, source, parsed, image_sha):
    ident = 's' + str(index)
    descriptions = []
    for original in parsed.get('description_blocks', []):
        item = copy.deepcopy(original)
        old_id = item['id']
        item.update(id=ident+'-'+old_id, original_id=old_id, page_id=ident,
                    source_sha256=image_sha, type='description', verified=False)
        descriptions.append(item)
    prices = []
    for original in parsed.get('price_anchors', []):
        item = copy.deepcopy(original)
        old_id = item['id']
        item.update(id=ident+'-'+old_id, original_id=old_id, page_id=ident,
                    source_sha256=image_sha, origin='large_anchor', verified=False)
        prices.append(item)
    pattern = copy.deepcopy(parsed.get('page_pattern', {}))
    return {'id': ident, 'image': image_sha, 'width': parsed['width'], 'height': parsed['height'],
            'retailer': source.get('retailer', ''), 'printed_page': source.get('page', source.get('printed_page')),
            'metadata': {k: copy.deepcopy(v) for k, v in source.items() if k != 'native_pdf_lines'},
            'pdf': source.get('pdf_file', f'seite-{index}.pdf'), 'prices': prices,
            'descriptions': descriptions, 'objects': [], 'views': [], 'candidates': [], 'legacy': [], 'issues': [],
            'page_pattern': pattern, 'panels': copy.deepcopy(pattern.get('panel_candidates', [])),
            'evidence_scope': 'fresh_original_ocr_only_no_previous_assignments'}


def prepare_observations(code_root, state, pages, progress):
    """Create STATE/work/seed from nine newly selected original images.

    Inputs may arrive in work/inputs or work/inputs9. The latter are copied
    byte-identically to the canonical work/inputs directory. Source metadata
    uses file, sha256, width, height, retailer, page and optional native_pdf_lines.
    PDF lines must already have original-image-pixel boxes and remain separate
    document evidence, never an independent OCR vote.
    """
    code_root, state = Path(code_root), Path(state)
    if not isinstance(pages, list) or not pages:
        raise ValueError('Für diesen Lauf sind neue Originalseiten erforderlich.')
    total = len(pages)
    work, inputs = state/'work', state/'work/inputs'
    protocol_sha = _protocol_identity(code_root)
    checked, seen = [], set()
    for index, source in enumerate(pages, 1):
        name = f'seite-{index}.jpg'
        if not isinstance(source, dict) or source.get('file', name) != name:
            raise ValueError('Neue Seiten müssen in Reihenfolge seite-N.jpg heißen.')
        image_path = inputs/name
        if not image_path.exists() and (work/'inputs9'/name).is_file():
            inputs.mkdir(parents=True, exist_ok=True)
            fallback = work/'inputs9'/name
            if fallback.is_symlink() or digest(fallback.read_bytes()) != source.get('sha256'):
                raise ValueError('Abweichende Quellprüfsumme im neuen Eingangsordner.')
            shutil.copy2(fallback, image_path)
            pdf_name = source.get('pdf_file', f'seite-{index}.pdf')
            if Path(pdf_name).name != pdf_name:
                raise ValueError('Ungültiger PDF-Dateiname.')
            pdf = work/'inputs9'/pdf_name
            if pdf.is_file() and not (inputs/pdf_name).exists():
                shutil.copy2(pdf, inputs/pdf_name)
        if image_path.is_symlink():
            raise ValueError('Verknüpftes Originalbild wird nicht gelesen.')
        image_sha = digest(image_path.read_bytes())
        if source.get('sha256') != image_sha:
            raise ValueError('Neue Originalseite stimmt nicht mit der Quellprüfsumme überein.')
        if image_sha in seen:
            raise ValueError('Die neun Seiten enthalten ein identisches Originalbild doppelt.')
        seen.add(image_sha)
        checked.append((image_path, image_sha, copy.deepcopy(source)))
    identity = digest([{'image': sha, 'metadata': meta} for _, sha, meta in checked])
    previous = read(work/'fresh-input-identity.json', {})
    if previous and previous.get('identity') != identity:
        raise ValueError('Andere neue Originalseiten im vorhandenen Versuch; der Lauf wird nicht überschrieben.')
    atomic(work/'fresh-input-identity.json', {'identity': identity, 'protocol_sha256': protocol_sha, 'pages': total})
    atomic(inputs/'input.json', [source for _, _, source in checked])
    baseline_pages, observation_pages, modes = [], [], []
    tools = None
    for index, (image_path, image_sha, source) in enumerate(checked, 1):
        page_id = 's' + str(index)
        cache = state/'fresh-checkpoints'/digest([image_sha, protocol_sha])
        cached = read(cache/'page.json', {})
        if cached:
            if cached.get('source_sha256') != image_sha or cached.get('protocol_sha256') != protocol_sha:
                raise ValueError('Frischer OCR-Speicherpunkt passt nicht zum Original.')
            parsed, raw_lines = copy.deepcopy(cached['parsed']), copy.deepcopy(cached['raw_lines'])
            mode = 'checkpoint_reused'
        else:
            progress(f'Neue OCR · Seite {index}/{total} wird vorbereitet', state='running', stage='baseline', done=index-1, total=total)
            if tools is None:
                tools = _load_tools(code_root, state)
            engine, reader, analyzer = tools
            from PIL import Image
            with Image.open(image_path) as original:
                image = original.convert('RGB')
                if source.get('width', image.width) != image.width or source.get('height', image.height) != image.height:
                    raise ValueError('Neue Bildgröße weicht vom Quellenbericht ab.')
                def view_progress(done, total):
                    progress(f'Neue OCR · Seite {index}/{len(checked)} · Ansicht {done}/{total}', state='running', stage='baseline',
                             done=index-1, total=len(checked), page_id=page_id, view_done=done, view_total=total)
                raw_lines = _lines(reader(engine, image, cache/'views', image_sha, view_progress), page_id, 'ppocr')
                parsed = analyzer(image, raw_lines)
            for line in parsed.get('lines', []):
                line.update(engine='ppocr', evidence_family='ppocr', counts_as_independent_ocr=True)
                for alternative in line.get('alternatives', []):
                    alternative.update(engine='ppocr', evidence_family='ppocr', counts_as_independent_ocr=True)
            atomic(cache/'page.json', {'source_sha256': image_sha, 'protocol_sha256': protocol_sha,
                                      'parsed': parsed, 'raw_lines': raw_lines})
            mode = 'fresh_ocr'
        parsed.update(retailer=source.get('retailer', ''), page=source.get('page', source.get('printed_page')),
                      sha256=image_sha, original=image_path.name,
                      ocr_observations_source={'mode': 'fresh_ocr_from_this_run', 'source_sha256': image_sha,
                                               'protocol_sha256': protocol_sha, 'engine_family': 'ppocr'})
        for name in ('valid_from', 'valid_to', 'source_url', 'brochure_id', 'region_id', 'pdf_file', 'pdf_sha256'):
            if name in source:
                parsed[name] = copy.deepcopy(source[name])
        native = _lines(source.get('native_pdf_lines', []), page_id, 'pdf_text')
        baseline_pages.append(parsed)
        observation_pages.append(_observation_page(index, source, parsed, image_sha))
        atomic(work/'seed/ocr-merged'/f'seite-{index}.json',
               {'source_sha256': image_sha, 'protocol_sha256': protocol_sha, 'mode': 'fresh_ppocr_views',
                'lines': raw_lines, 'ocr_engine_families': ['ppocr']})
        atomic(work/'seed/native-text'/f'seite-{index}.json',
               {'source_sha256': image_sha, 'lines': native, 'evidence_family': 'document_text',
                'native_text_counts_as_independent_ocr': False})
        modes.append({'page_id': page_id, 'source_sha256': image_sha, 'mode': mode,
                      'raw_ocr_lines': len(raw_lines), 'native_pdf_lines': len(native)})
        progress(f'Neue OCR · Seite {index}/{total} gespeichert', state='running', stage='baseline', done=index, total=total, page_id=page_id)
    atomic(work/'seed/baseline.json', {'version': '0.4.5', 'producer_version': VERSION, 'method': PROTOCOL,
                                     'engine_protocol_sha256': protocol_sha, 'pages': baseline_pages,
                                     'ocr_reused_old_pages': False, 'production_ready': False, 'database_import': False})
    atomic(work/'seed/observations.json', {'version': VERSION, 'pages': observation_pages, 'new_model_calls': False,
                                         'model_evidence': 'no_model_answers_at_baseline', 'observations': [],
                                         'requests_by_model': {}, 'assets': [], 'source': 'fresh_nine_page_originals',
                                         'old_assignments_imported': False})
    atomic(work/'fresh-run.json', {'version': VERSION, 'input_identity': identity,
                                 'protocol_sha256': protocol_sha, 'pages': modes})
    return work
