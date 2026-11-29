"""Messlauf der Bildmodelle auf von Hand geprüften Prospektseiten (Referenz in pruefstand/).

Ziel: ein Bildverfahren finden, das Zuordnungen zu mindestens 99 % richtig bestätigt, bevor es in den Wochenlauf geht.
Je Angebot der Referenzseiten werden drei Fragen an beide Modelle gestellt:
  foto   Ausschnitt um Preis und nächstes Produktfoto, ALLER Text weiß abgedeckt: "Was zeigt das Foto?" (frei)
  lesen  Ausschnitt mit magenta umrahmtem Preis: "Welcher Produktname gehört dazu?" (frei gelesen, keine Auswahl)
  name   wie die Gegenfrage der Bildprüfung, aber in voller Auflösung (896 statt 576 Bildpunkte)
Die Antworten werden offline mit pruefstand/messlauf_auswertung.py gegen die Referenz gemessen. Am Wochenergebnis
ändert der Messlauf nichts.
"""
import hashlib
import json
import time
from pathlib import Path

from . import bildpruefung as B

PAGES = Path(__file__).resolve().parents[1] / 'pruefstand' / 'messlauf.json'


def _sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def find_pdf(state, sha):
    for p in sorted(Path(state).glob('archiv/**/' + sha[:16] + '.pdf')):
        if not p.is_symlink() and _sha_file(p) == sha:
            return p
    return None


def photo_crop(fitz, page, price_box):
    """Preis und nächstgelegenes Produktfoto, mit weiß abgedecktem Text (reine Bildaussage)."""
    h = price_box[3] - price_box[1]
    try:
        images = [i['bbox'] for i in page.get_image_info() if (i['bbox'][2] - i['bbox'][0]) * (i['bbox'][3] - i['bbox'][1]) > 400]
    except Exception:
        images = []
    pw, ph = page.rect.width, page.rect.height
    images = [b for b in images if (b[2] - b[0]) < pw * .8 or (b[3] - b[1]) < ph * .6]  # keine Seitenhintergründe
    # Fenster um den Preis (Produkte stehen meist darüber oder daneben); ein nahes, nicht zu großes Produktfoto
    # wird ganz aufgenommen, ein großes Hintergrundbild nicht (sonst zeigt der Ausschnitt mehrere Produkte).
    window = [price_box[0] - h * 3, price_box[1] - h * 3.5, price_box[2] + h * 2, price_box[3] + h * 1]
    win_area = (window[2] - window[0]) * (window[3] - window[1])
    near = sorted((b for b in images if B._gap(b, price_box) <= h and (b[2] - b[0]) * (b[3] - b[1]) <= win_area * 1.5),
                  key=lambda b: B._gap(b, price_box))
    region = B._union([window] + ([list(near[0])] if near else []))
    clip = [max(0, region[0]), max(0, region[1]), min(pw, region[2]), min(ph, region[3])]
    w, hh = clip[2] - clip[0], clip[3] - clip[1]
    zoom = min(4.0, 576 / max(w, hh))
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=fitz.Rect(*clip), alpha=False)
    ox, oy = pix.x, pix.y
    for block in page.get_text('dict')['blocks']:
        for line in block.get('lines', []):
            for span in line['spans']:
                if not span['text'].strip():
                    continue
                x0, y0, x1, y1 = span['bbox']
                if x1 < clip[0] or x0 > clip[2] or y1 < clip[1] or y0 > clip[3]:
                    continue
                r = [int((x0 - clip[0]) * zoom) - 2, int((y0 - clip[1]) * zoom) - 2, int((x1 - clip[0]) * zoom) + 2, int((y1 - clip[1]) * zoom) + 2]
                r = [max(0, r[0]), max(0, r[1]), min(pix.width, r[2]), min(pix.height, r[3])]
                if r[0] < r[2] and r[1] < r[3]:
                    pix.set_rect(fitz.IRect(r[0] + ox, r[1] + oy, r[2] + ox, r[3] + oy), (255, 255, 255))
    return pix.tobytes('jpeg', jpg_quality=88)


def plan(state, fitz, pages=None):
    """Aufgaben für den Jetson aus den Referenzseiten, die im Archiv des Pi liegen. Liefert (plan, dateien)."""
    from .pdfleser import read_document
    state = Path(state)
    pages = pages if pages is not None else json.loads(PAGES.read_text())['seiten']
    tasks, files, index, missing = [], {}, {}, []
    for ref in pages:
        path = find_pdf(state, ref['sha256'])
        if path is None:
            missing.append(ref)
            continue
        with fitz.open(path) as doc:
            result = read_document(doc, [ref['seite']], ref['haendler'])
            page = doc[ref['seite'] - 1]
            pw, ph = page.rect.width, page.rect.height
            for offer in result['seiten'][0]['angebote']:
                if not offer.get('text_box') or not offer.get('kandidaten') or 'preis_und_name_in_einer_zeile' in offer['pruefungen']:
                    continue
                tid = f'm{len(tasks):04d}'
                f_img = photo_crop(fitz, page, offer['preis_box'])
                l_img = B.crop(fitz, page, B.region(offer['preis_box'], [c['box'] for c in offer['kandidaten']], pw, ph), offer['preis_box'])
                prices = B._order(offer.get('preis_kandidaten') or [{'cents': offer['preis_cent'], 'box': offer['preis_box'], 'eigen': True}],
                                  tid)
                by_price = B._options(prices, lambda x: B.euro(x['cents']))
                old_edge = B.EDGE
                B.EDGE = 896
                try:
                    n_img = B.crop(fitz, page, B.region(offer['text_box'], [c['box'] for c in prices], pw, ph), offer['text_box'])
                finally:
                    B.EDGE = old_edge
                for name, raw in ((tid + '-f.jpg', f_img), (tid + '-l.jpg', l_img), (tid + '-n.jpg', n_img)):
                    files[name] = raw
                sha = lambda raw: hashlib.sha256(raw).hexdigest()
                tasks.append({'id': tid, 'weiter': 'nie', 'fragen': [
                    {'id': 'f1', 'art': 'foto', 'bild': tid + '-f.jpg', 'sha256': sha(f_img), 'runde': 0, 'optionen': [], 'erwartet': None},
                    {'id': 'l1', 'art': 'lesen', 'bild': tid + '-l.jpg', 'sha256': sha(l_img), 'runde': 0, 'optionen': [], 'erwartet': None},
                    {'id': 'n1', 'art': 'name', 'bild': tid + '-n.jpg', 'sha256': sha(n_img), 'runde': 0,
                     'optionen': [{'key': o['key'], 'text': o['text']} for o in by_price],
                     'erwartet': next(o['key'] for o in by_price if o['eigen'])}][:3 if offer['status'] != 'bestaetigt' else 2]})
                if offer['status'] == 'bestaetigt':
                    files.pop(tid + '-n.jpg')  # hohe Auflösung nur für die offenen Zeilen (spart rund 4 Stunden Qwen)
                index[tid] = {'haendler': ref['haendler'], 'seite': ref['seite'], 'sha256': ref['sha256'], 'preis_cent': offer['preis_cent'],
                              'app_preis_cent': offer.get('app_preis_cent'), 'artikel': offer['name'], 'beschreibung': offer['beschreibung'],
                              'status': offer['status'], 'kandidaten': [c['text'] for c in offer['kandidaten']],
                              'eigener_kandidat': next(i for i, c in enumerate(offer['kandidaten']) if c['eigen'])}
    if not tasks:
        return None, {}
    job = {'art': 'zuordnung', 'messlauf': True, 'version': B.VERSION, 'erstellt': time.time(), 'tasks': tasks}
    (state / 'messlauf-plan.json').write_text(json.dumps({'plan': job, 'index': index, 'fehlende_seiten': missing}, ensure_ascii=False))
    return job, files
