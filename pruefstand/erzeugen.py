"""Synthetischer Prüfstand: Prospektseiten mit exakt bekannter Referenz.

Die Seiten bilden gezielt die bekannten Fehlerklassen nach (mehrere Gestecke mit
verschiedenen Preisen, gemeinsamer Preis für mehrere Sorten, dicht benachbarte
Angebote, App-/UVP-Preise, Varianten, Zahlen auf Verpackungen, Pfand, Fußtexte).

WICHTIG: Ein synthetischer Prüfstand ersetzt keine Messung auf echten,
unbekannten Händlerprospekten. Er dient als reproduzierbarer Regressionstest
der echten OCR- und Zuordnungskette mit fehlerfreier Referenz.

Aufruf: python3 pruefstand/erzeugen.py <zielordner>
Ergebnis: seite-N.jpg und referenz.json (Pixelkoordinaten der Originalseite).
"""
import json
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 2400, 3600
FONTS = Path('/usr/share/fonts/truetype')
REGULAR = [FONTS / 'dejavu/DejaVuSans.ttf', FONTS / 'liberation/LiberationSans-Regular.ttf']
BOLD = [FONTS / 'dejavu/DejaVuSans-Bold.ttf', FONTS / 'freefont/FreeSansBold.ttf',
        FONTS / 'liberation/LiberationSans-Bold.ttf']


def font(paths, size, rng):
    for p in rng.sample(paths, len(paths)):
        if p.is_file():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def euro(cents, comma=False):
    text = f'{cents // 100}.{cents % 100:02d}'
    return text.replace('.', ',') if comma else text


def unit_price(cents, amount, unit):
    """Grundpreis in Cent je kg/l, kaufmännisch gerundet."""
    return int(round(cents / amount))


class Page:
    def __init__(self, ident, retailer, seed):
        self.rng = random.Random(seed)
        self.ident = ident
        self.retailer = retailer
        self.image = Image.new('RGB', (W, H), (255, 255, 255))
        self.draw = ImageDraw.Draw(self.image)
        self.offers = []
        self.distractors = []
        self.footer = []
        self.scale = 1.0

    # ---- primitive drawing with recorded boxes ----
    def text(self, xy, value, size, bold=False, fill=(20, 20, 20), anchor='la'):
        f = font(BOLD if bold else REGULAR, size, self.rng)
        self.draw.text(xy, value, font=f, fill=fill, anchor=anchor)
        b = self.draw.textbbox(xy, value, font=f, anchor=anchor)
        return [b[0], b[1], b[2], b[3]]

    def package(self, box, label, color, extra=None):
        x0, y0, x1, y1 = box
        self.draw.rounded_rectangle(box, radius=28, fill=color, outline=(60, 60, 60), width=4)
        lab = self.text(((x0 + x1) // 2, y0 + (y1 - y0) * .35), label, 44, bold=True, fill=(255, 255, 255), anchor='mm')
        if extra:
            b = self.text(((x0 + x1) // 2, y0 + (y1 - y0) * .68), extra, 70, bold=True, fill=(255, 250, 200), anchor='mm')
            self.distractors.append({'box': b, 'text': extra, 'kind': 'packaging_number'})
        return {'box': list(box), 'label': label, 'label_box': lab}

    def plant(self, box, label):
        x0, y0, x1, y1 = box
        cx = (x0 + x1) // 2
        self.draw.polygon([(x0 + 30, y1 - 10), (x1 - 30, y1 - 10), (x1 - 70, y1 - 150), (x0 + 70, y1 - 150)], fill=(150, 90, 40))
        self.draw.ellipse((x0, y0, x1, y1 - 120), fill=(30, 120, 50), outline=(20, 70, 30), width=5)
        for i in range(4):
            r = 22
            px = x0 + 50 + i * (x1 - x0 - 100) // 3
            self.draw.ellipse((px - r, y0 + 60 - r, px + r, y0 + 60 + r), fill=(200, 30, 30))
        return {'box': list(box), 'label': label, 'label_box': None}

    def badge(self, x, y, cents, style, size=190, background=None):
        """Großes Preisschild; liefert umschließende Box aller Ziffern."""
        boxes = []
        fill = (200, 10, 20)
        if background:
            pad = 26
            fsize = size
            est_w = int(fsize * (.6 * len(str(cents // 100)) + 1.1))
            self.draw.rectangle((x - pad, y - pad, x + est_w + pad, y + fsize + pad), fill=background)
            fill = (10, 10, 10) if background != (200, 10, 20) else (255, 255, 255)
        euros, rest = cents // 100, cents % 100
        if style == 'superscript':
            b1 = self.text((x, y), (str(euros) if euros else '-') + '.', size, bold=True, fill=fill)
            b2 = self.text((b1[2] + 4, b1[1] - 2), f'{rest:02d}', int(size * .55), bold=True, fill=fill)
            boxes += [b1, b2]
        elif style == 'dash' and rest == 0:
            boxes.append(self.text((x, y), f'{euros}.-', size, bold=True, fill=fill))
        else:
            boxes.append(self.text((x, y), euro(cents, comma=style == 'comma'), size, bold=True, fill=fill))
        return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]

    # ---- offer layouts ----
    def offer(self, region, spec, border=True):
        x0, y0, x1, y1 = region
        rng = self.rng
        k = spec.get('scale', self.scale)
        if border:
            self.draw.rectangle(region, outline=(170, 170, 170), width=5)
        prices, objects = [], []
        pad = int(36 * k)
        image_h = int((y1 - y0) * .42)
        # Product photographs / packages.
        items = spec.get('images', [])
        if items:
            n = len(items)
            iw = (x1 - x0 - 2 * pad - (n - 1) * 24) // n
            for i, item in enumerate(items):
                bx = x0 + pad + i * (iw + 24)
                box = (bx, y0 + pad, bx + iw, y0 + pad + image_h)
                if item.get('plant'):
                    objects.append(self.plant(box, item['label']))
                else:
                    objects.append(self.package(box, item['label'], item.get('color', (40, 90, 160)), item.get('extra')))
        ty = y0 + pad + image_h + 30
        title_box = self.text((x0 + pad, ty), spec['title'], int(56 * k), bold=True)
        text_boxes = [title_box]
        ty = title_box[3] + 16
        for line in spec.get('lines', []):
            b = self.text((x0 + pad, ty), line, int(40 * k))
            text_boxes.append(b)
            if 'kg =' in line or 'l =' in line or 'kg=' in line:
                m = line.split('=')[-1].strip().rstrip(')')
                cents = int(round(float(m.replace(',', '.')) * 100))
                prices.append({'value_cents': cents, 'role': 'unit_price', 'box': b})
            ty = b[3] + 12
        # Variants with inline prices: each variant gets its own row.
        for v in spec.get('variants', []):
            row = f"{v['label']} je {euro(v['sale'])}"
            if v.get('old'):
                row += f" statt {euro(v['old'])}"
            b = self.text((x0 + pad, ty), row, int(42 * k))
            text_boxes.append(b)
            prices.append({'value_cents': v['sale'], 'role': 'sale_price', 'box': b, 'inline': True, 'variant': v['label']})
            if v.get('old'):
                prices.append({'value_cents': v['old'], 'role': 'old_price', 'box': b, 'inline': True, 'variant': v['label']})
            ty = b[3] + 12
        # Price stack.
        sale = spec.get('sale')
        place = spec.get('place', 'right')
        size = int(spec.get('size', 190) * k)
        if place == 'right':
            bx, by = x1 - pad - int(size * 2.4), y0 + pad + image_h + 40
        elif place == 'over_image':
            bx, by = x1 - pad - int(size * 2.4), y0 + pad + image_h - int(size * .9)
        else:  # below text
            bx, by = x0 + pad + 20, ty + 30
        stack = size + int((190 if spec.get('app') or spec.get('deposit') else 40) * k)
        if by + stack > y1 - 10:
            # Inhalt darf nicht über den Angebotskasten hinauslaufen.
            bx, by = x1 - pad - int(size * 2.4), max(y0 + pad + 80, y1 - 10 - stack)
        if spec.get('app'):
            ly = by - int(70 * k) - (34 if spec.get('bg') else 0)
            self.draw.rounded_rectangle((bx - 10, ly - int(12 * k), bx + int(300 * k), ly + int(56 * k)), radius=12, fill=(255, 255, 255), outline=(0, 90, 170), width=3)
            lab = self.text((bx, ly), 'nur mit App', int(44 * k), bold=True, fill=(0, 90, 170))
            ab = self.badge(bx, by, spec['app'], spec.get('style', 'decimal'), size, background=spec.get('bg'))
            prices.append({'value_cents': spec['app'], 'role': 'app_price', 'box': ab, 'label_box': lab})
            ob = self.text((bx, ab[3] + int(24 * k)), f"ohne App {euro(sale)}", int(46 * k), bold=True)
            prices.append({'value_cents': sale, 'role': 'sale_price', 'box': ob, 'inline': True})
        elif sale:
            if spec.get('old'):
                kind = spec.get('old_kind', 'uvp')
                text = f"UVP {euro(spec['old'])}" if kind == 'uvp' else f"statt {euro(spec['old'])}" if kind == 'statt' else euro(spec['old'])
                ob = self.text((bx, by - int(72 * k)), text, int(46 * k))
                if kind == 'strike':
                    self.draw.line((ob[0] - 4, (ob[1] + ob[3]) // 2, ob[2] + 4, (ob[1] + ob[3]) // 2), fill=(30, 30, 30), width=5)
                prices.append({'value_cents': spec['old'], 'role': 'old_price', 'box': ob})
            if spec.get('je'):
                self.text((bx, by - int((130 if spec.get('old') else 60) * k)), 'je', int(46 * k), bold=True)
            if spec.get('ab'):
                self.text((bx - 90, by + size // 3), 'ab', 64, bold=True, fill=(200, 10, 20))
            sb = self.badge(bx, by, sale, spec.get('style', 'decimal'), size, background=spec.get('bg'))
            prices.append({'value_cents': sale, 'role': 'sale_price', 'box': sb, 'starting_price': bool(spec.get('ab'))})
            if spec.get('deposit'):
                db = self.text((bx, sb[3] + 18), f"zzgl. {euro(spec['deposit'])} Pfand", int(36 * k))
                prices.append({'value_cents': spec['deposit'], 'role': 'deposit', 'box': db})
        offer_id = f"{self.ident}-o{len(self.offers) + 1}"
        self.offers.append({'id': offer_id, 'region': list(region), 'title': spec['title'],
                            'keywords': spec.get('keywords') or [w for w in spec['title'].replace(',', ' ').split() if len(w) > 3][:3],
                            'kind': spec.get('kind', 'single'), 'prices': prices, 'objects': objects,
                            'variants': [{'label': v['label'], 'sale_cents': v['sale'], 'old_cents': v.get('old')} for v in spec.get('variants', [])],
                            'text_boxes': text_boxes})

    def header_footer(self):
        self.draw.rectangle((0, 0, W, 170), fill=(200, 10, 20))
        self.text((60, 50), 'ANGEBOTE DER WOCHE', 80, bold=True, fill=(255, 255, 255))
        lines = ['Gültig vom 24.11. bis 29.11.2026. Abgabe nur in haushaltsüblichen Mengen.',
                 'Niedrigster Gesamtpreis der letzten 30 Tage: siehe Preisschild. Druckfehler vorbehalten.']
        y = H - 150
        for line in lines:
            self.footer.append({'box': self.text((60, y), line, 34, fill=(90, 90, 90)), 'text': line})
            y += 52

    def save(self, folder, index):
        path = Path(folder) / f'seite-{index}.jpg'
        self.image.save(path, 'JPEG', quality=93)
        return path


FOOD = [
    ('Speisekartoffeln', 'festkochend, 2,5-kg-Beutel', 2.5, 'kg', 499, ['kartoffeln']),
    ('Rote Bete', 'gekocht, 500-g-Packung', .5, 'kg', 99, ['rote', 'bete']),
    ('Bio Vollmilch', '3,8 % Fett, 1-l-Packung', 1, 'l', 119, ['vollmilch']),
    ('Gouda jung', 'am Stück, 400-g-Packung', .4, 'kg', 279, ['gouda']),
    ('Hähnchenbrustfilet', 'frisch, 600-g-Packung', .6, 'kg', 599, ['hähnchenbrustfilet']),
    ('Butter', 'mild gesäuert, 250-g-Packung', .25, 'kg', 189, ['butter']),
    ('Bananen', 'Herkunft: Ecuador, 1-kg-Beutel', 1, 'kg', 149, ['bananen']),
    ('Mineralwasser', 'still oder classic, 1,5-l-Flasche', 1.5, 'l', 49, ['mineralwasser']),
    ('Kaffee Crema', 'ganze Bohne, 1-kg-Packung', 1, 'kg', 1299, ['kaffee', 'crema']),
    ('Spaghetti', 'Hartweizengrieß, 500-g-Packung', .5, 'kg', 79, ['spaghetti']),
    ('Tomaten', 'Klasse I, 500-g-Schale', .5, 'kg', 129, ['tomaten']),
    ('Lachsfilet', 'tiefgefroren, 250-g-Packung', .25, 'kg', 349, ['lachsfilet']),
    ('Orangensaft', '100 % Saft, 1-l-Packung', 1, 'l', 169, ['orangensaft']),
    ('Weizenmehl', 'Type 405, 1-kg-Packung', 1, 'kg', 59, ['weizenmehl']),
    ('Schokolade', 'Vollmilch, 100-g-Tafel', .1, 'kg', 99, ['schokolade']),
    ('Joghurt mild', '3,5 % Fett, 500-g-Becher', .5, 'kg', 89, ['joghurt']),
]
COLORS = [(40, 90, 160), (160, 40, 60), (40, 130, 70), (190, 120, 20), (110, 50, 140), (30, 120, 130)]


def food_spec(rng, item, **extra):
    title, line, amount, unit, cents, kw = item
    up = unit_price(cents, amount, unit)
    spec = {'title': title, 'lines': [line, f'(1 {unit} = {euro(up)})'], 'sale': cents, 'keywords': kw,
            'images': [{'label': title.split()[0][:10].upper(), 'color': rng.choice(COLORS)}]}
    spec.update(extra)
    return spec


def build_pages(seed=1000, columns=2, rows=4):
    pages = []
    retailers = ['PENNY', 'PENNY', 'PENNY', 'REWE', 'REWE', 'REWE', 'EDEKA', 'EDEKA', 'EDEKA']
    for index in range(1, 10):
        p = Page(f's{index}', retailers[index - 1], seed=seed + index)
        rng = p.rng
        p.header_footer()
        top, bottom = 220, H - 200
        cw, ch = (W - 120) // columns, (bottom - top) // rows
        cells = [(60 + c * (cw + 0), top + r * ch, 60 + (c + 1) * cw, top + (r + 1) * ch) for r in range(rows) for c in range(columns)]
        k = min(1.0, cw / 1140, ch / 795)
        p.scale = k
        explicit = {2: [8], 3: [0, 1], 4: [7], 5: [14, 5]}.get(index, [])
        foods = [f for f in rng.sample(FOOD, len(FOOD)) if FOOD.index(f) not in explicit]
        styles = ['decimal', 'superscript', 'comma', 'decimal']
        border = index % 3 != 0  # every third page without visible panel frames
        used = 0
        if index == 1:
            # Adventsgestecke: several decorative items, different prices, no quantities.
            specs = [
                {'title': 'Adventsgesteck', 'lines': ['mit 4 Kerzen und Zapfen', 'ca. 30 cm Ø'], 'sale': 999, 'kind': 'nonfood',
                 'images': [{'plant': True, 'label': 'Gesteck'}], 'keywords': ['adventsgesteck'], 'place': 'over_image'},
                {'title': 'Tannenkranz', 'lines': ['naturbelassen', 'ca. 40 cm Ø'], 'sale': 699, 'kind': 'nonfood',
                 'images': [{'plant': True, 'label': 'Kranz'}], 'keywords': ['tannenkranz'], 'place': 'over_image', 'style': 'superscript'},
                {'title': 'Weihnachtsstern', 'lines': ['im 12-cm-Topf', 'versch. Farben'], 'sale': 299, 'kind': 'nonfood',
                 'images': [{'plant': True, 'label': 'Stern'}], 'keywords': ['weihnachtsstern'], 'je': True},
                {'title': 'Amaryllis', 'lines': ['im Keramiktopf', 'ca. 45 cm hoch'], 'sale': 499, 'kind': 'nonfood',
                 'images': [{'plant': True, 'label': 'Amaryllis'}], 'keywords': ['amaryllis'], 'place': 'over_image', 'style': 'comma'},
                {'title': 'Mistelzweig', 'lines': ['mit Schleife'], 'sale': 199, 'kind': 'nonfood',
                 'images': [{'plant': True, 'label': 'Mistel'}], 'keywords': ['mistelzweig'], 'je': True, 'style': 'superscript'},
                {'title': 'Kerzen-Set', 'lines': ['4 Stumpenkerzen, rot', 'Brenndauer ca. 30 h'], 'sale': 349, 'kind': 'nonfood',
                 'images': [{'label': 'KERZEN', 'color': (180, 20, 30), 'extra': '4x'}], 'keywords': ['kerzen'], 'old': 499, 'old_kind': 'uvp'},
            ]
            for i, spec in enumerate(specs):
                p.offer(cells[i], spec, border)
            used = 6
        elif index == 2:
            # Shared group price over several packages, plus App price.
            p.offer(cells[0], {'title': 'Joghurt, versch. Sorten', 'lines': ['je 150-g-Becher', '(1 kg = 3.27)'], 'sale': 49, 'kind': 'shared',
                               'keywords': ['joghurt'], 'style': 'superscript',
                               'images': [{'label': 'ERDBEERE', 'color': (200, 60, 90)}, {'label': 'VANILLE', 'color': (210, 170, 60)},
                                          {'label': 'KIRSCHE', 'color': (120, 20, 40)}]}, border)
            p.offer(cells[1], food_spec(rng, FOOD[8], app=999, kind='app'), border)
            used = 2
        elif index == 3:
            # Dense neighbours without frame: Kartoffeln / Rote Bete in one row.
            x0, y0, x1, y1 = cells[0][0], cells[0][1], cells[1][2], cells[1][3]
            mid = (x0 + x1) // 2
            p.offer((x0, y0, mid, y1), food_spec(rng, FOOD[0], old=599, old_kind='strike', place='right'), False)
            p.offer((mid, y0, x1, y1), food_spec(rng, FOOD[1], place='below'), False)
            used = 2
        elif index == 4:
            p.offer(cells[0], {'title': 'Edelstahl-Pfanne', 'lines': ['antihaftbeschichtet, induktionsgeeignet'], 'kind': 'variants',
                               'keywords': ['pfanne'], 'sale': 999, 'ab': True, 'place': 'over_image', 'size': 150,
                               'images': [{'label': 'PFANNE', 'color': (70, 70, 70)}],
                               'variants': [{'label': 'Ø 20 cm', 'sale': 999, 'old': 1499}, {'label': 'Ø 24 cm', 'sale': 1299, 'old': 1799},
                                            {'label': 'Ø 28 cm', 'sale': 1499}]}, border)
            p.offer(cells[1], food_spec(rng, FOOD[7], deposit=25, kind='deposit', images=[{'label': 'WASSER', 'color': (30, 120, 180), 'extra': '1,5 L'}]), border)
            used = 2
        elif index == 5:
            # Packaging prints with large numbers near real prices.
            p.offer(cells[0], food_spec(rng, FOOD[14], images=[{'label': 'SCHOKO', 'color': (90, 50, 30), 'extra': '100 g'}], place='over_image'), border)
            p.offer(cells[1], food_spec(rng, FOOD[5], images=[{'label': 'BUTTER', 'color': (200, 170, 40), 'extra': '250'}], old=229, old_kind='statt'), border)
            used = 2
        for cell in cells[used:]:
            item = foods.pop()
            if not foods:
                foods = [f for f in rng.sample(FOOD, len(FOOD)) if FOOD.index(f) not in explicit]
            extra = {'style': rng.choice(styles), 'place': rng.choice(['right', 'right', 'below', 'over_image'])}
            roll = rng.random()
            if roll < .25:
                extra.update(old=int(item[4] * 1.3) // 10 * 10 + 9, old_kind=rng.choice(['uvp', 'statt', 'strike']))
            elif roll < .35:
                extra.update(app=max(19, item[4] - 30 - item[4] // 5), kind='app')
            if rng.random() < .3:
                extra['bg'] = (255, 225, 0)
            extra['scale'] = k
            p.offer(cell, food_spec(rng, item, **extra), border)
        pages.append(p)
    return pages


def main(target, heldout=False):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    reference = {'version': 1, 'synthetic': True, 'set': 'zurueckgehalten' if heldout else 'entwicklung',
                 'note': 'Synthetische Referenz; ersetzt keine Messung auf echten Prospektseiten.', 'pages': []}
    pages = build_pages(seed=5000, columns=3, rows=5) if heldout else build_pages()
    for i, page in enumerate(pages, 1):
        page.save(target, i)
        reference['pages'].append({'id': page.ident, 'file': f'seite-{i}.jpg', 'retailer': page.retailer,
                                   'width': W, 'height': H, 'offers': page.offers,
                                   'distractors': page.distractors, 'footer': page.footer})
    (target / 'referenz.json').write_text(json.dumps(reference, ensure_ascii=False, indent=1))
    return reference


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    ref = main(args[0] if args else 'pruefstand/seiten', heldout='--zurueckgehalten' in sys.argv)
    n = sum(len(p['offers']) for p in ref['pages'])
    print(f"{len(ref['pages'])} Seiten, {n} Angebote")
