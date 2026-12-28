"""PDF-Angebotsleser: Angebote direkt aus der Textebene eines Prospekt-PDFs.

Die Wochenprospekte von REWE, PENNY, EDEKA, Kaufland und Lidl enthalten jeden Preis, Produktnamen,
Mengen- und Grundpreisangabe als exakten Text mit Position, Schriftart und -größe. Statt Bilder zu
lesen, setzt dieser Leser die Angebote aus diesen Bausteinen zusammen:

1. Hauptpreise: Ziffernfolgen in großer Schrift (Preisschrift), auch wenn Euro und Cent getrennt
   gesetzt sind ("0." + "99", "0" + "." + "59", "4. 99*", "229.-").
2. Kleine Beträge im Fließtext mit ihrer Rolle: Grundpreis ("1 kg = 3.07"), Streichpreis/UVP,
   Pfand, App-Preis, Varianten ("• Pfanne, Ø ca. 24 cm, je Stück 12.99").
3. Beschreibungsblöcke: die Textrahmen des Layouts ohne Preis- und Werbezeilen.
4. Zuordnung Preis <-> Beschreibung als Gesamtzuordnung (jede Beschreibung höchstens ein Hauptpreis).
   Kosten: Abstand, Lage (pro Prospekt aus sicheren Paaren gelernt), Kachelgrenzen und die
   Rechenprobe Menge x Grundpreis = Preis.
5. Freigabe ("bestaetigt") nur mit unabhängiger Bestätigung, sonst "unsicher" mit Grund.

Kein Teil liest Pixel; alles ist auf dem Pi in Sekunden je Seite berechenbar.
"""
import math
import re
from collections import Counter
from decimal import Decimal

VERSION = 'pdfleser-1'

# ----------------------------------------------------------------------------- Grundbausteine

PRICE_FRAGMENT = re.compile(r'^[\d.,\s\-–—*¹²³⁴⁵]+$')
MONEY = re.compile(r'(?<![\d,])(?<!\d\.)(\d{1,4}|[-–])\s?[.,]\s?(\d{2}|[-–]{1,2})(?![\d])')  # auch "Pckg.7.99"
PERCENT = re.compile(r'^\s*[-–]?\s*\d{1,2}\s*%\s*$')
QTY = re.compile(r'(\d+(?:[.,]\d+)?)(?:\s*[-–]\s*(\d+(?:[.,]\d+)?))?\s*[- ]?\s*(kg|g|mg|l|ml|cl|L|Liter|Gramm)\b', re.I)
MULTI = re.compile(r'(\d+)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*[- ]?\s*(kg|g|l|ml|cl|L)\b', re.I)
KG_PRICE = re.compile(r'\b(kg|liter|l)[-‑ ]?preis\s*[:=]?\s*=?\s*$', re.I)  # Lidl: "kg-Preis = 16.49"
UNIT = re.compile(r'(\d+(?:[.,]\d+)?)?\s*(kg|g|l|L|ml|m|m²|St(?:ück|k)?\.?|WL|Stück|Paar|Rolle|Blatt)\s*=\s*$', re.I)
BADGE_WORDS = re.compile(r'^\s*(aktion|ab|je|bis zu|uvp|statt|nur|super|preis|knaller|tiefpreis|app-preis|neu|bonus|'
                         r'mit|ohne|aktivieren|coupon|gratis|\*|kg|l)\s*[:.!]?\s*$', re.I)
BADGE_PHRASE = re.compile(r'^\s*(weitere\b|varianten erhältlich|farbvariante\b|auch online\b|nur online\b|im aufsteller\b|'
                          r'in der filiale\b|an der kasse\b|gutes für alle|für drinnen\b|für draußen\b)', re.I)
BADGE_BLOCK = re.compile(r'^(?:\s*(?:im aufsteller|in der filiale|und|an der kasse|erhältlich|gutes für alle|weitere|farben?|varianten|'
                         r'ausführung(?:en)?|farbvariante|auch|nur|online)[\s.,!:]*)+$', re.I)
LEGAL = re.compile(r'haushaltsüblich|irrtum|druckfehler|vorrat reicht|abbildung(en)? ähnlich|teilnahme|datenschutz|'
                   r'gleichzeitig niedrigster|niedrigster (gesamt)?preis|registrierte|nutzungsbedingungen|'
                   r'ohne deko|zzgl\. versandkosten|versandkostenpauschale|kreditaufnahme|sollzins|finanzierung|'
                   r'filialangebote|produktsiegeln|aktionsware|letzter preis|zum drucktermin|einschränkungen|'
                   r'^\W*aktionsartikel stehen nur in begrenzter anzahl|©|alle rechte vorbehalten|'
                   # 0.9.31: Impressum (REWE KW52 S. 30: „REWE Markt GmbH, Domstr. 20 in 50668 Köln, Namen und Anschrift
                   # der Partnermärkte …“ bekam einen Preis)
                   r'namen und anschrift|partnermärkte|zertifiziert durch|\bde-öko-\d|öko-kontrollstelle|vertragspartner|preisverzeichnis|'
                   r'sitz der gesellschaft|'
                   r'\b(gmbh|ag|kg|se)\b[^.]{0,60}\b\d{5}\s+[a-zäöüß]', re.I)


def _cents(m):
    euros = 0 if m.group(1) in '-–' else int(m.group(1))
    cents = 0 if m.group(2)[0] in '-–' else int(m.group(2))
    return euros * 100 + cents


def money_values(text):
    return [(_cents(m), m.start(), m.end()) for m in MONEY.finditer(text)]


def _dec(text):
    return Decimal(text.replace(',', '.'))


def _qty(text, unit):
    """Menge; bei g/ml ist "2.000" bzw. "1.240" ein Tausenderpunkt (2000 g), keine Nachkommastelle."""
    if unit.lower() in ('g', 'ml', 'gramm') and re.fullmatch(r'\d{1,3}\.\d{3}', text):
        return Decimal(text.replace('.', ''))
    return _dec(text)


def area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def union(boxes):
    boxes = list(boxes)
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def gap(a, b):
    """Kleinster Abstand zweier Rechtecke (0 bei Überlappung)."""
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def within(box, tile, share=.7):
    """Rahmen liegt überwiegend in der Kachel (nicht nur sein Mittelpunkt)."""
    ix = max(0.0, min(box[2], tile[2]) - max(box[0], tile[0])) * max(0.0, min(box[3], tile[3]) - max(box[1], tile[1]))
    return ix >= area(box) * share


def inside(point, box, margin=0.0):
    return box[0] - margin <= point[0] <= box[2] + margin and box[1] - margin <= point[1] <= box[3] + margin


# ----------------------------------------------------------------------------- Seite lesen

def read_spans(page):
    """Alle waagerechten Textstücke der Seite; doppelt gesetzte (Schatten/Kontur) nur einmal."""
    spans, seen = [], set()
    raw = page.get_text('dict')
    for bi, block in enumerate(raw['blocks']):
        if block.get('type') != 0:
            continue
        for li, line in enumerate(block['lines']):
            dx, dy = line['dir']
            if dx < .95 or abs(dy) > .05:
                continue  # gedrehter Text (Siegel, Randvermerke)
            for si, s in enumerate(line['spans']):
                soft = s['text'].rstrip().endswith('\xad')  # weiches Trennzeichen am Zeilenende: "Weih-" / "nachtsglas"
                text = s['text'].replace(' ', '').replace('­', '')
                if not text.strip():
                    continue
                box = [round(v, 1) for v in s['bbox']]
                key = (text.strip(), round(box[0]), round(box[1]))
                if key in seen:
                    continue
                seen.add(key)
                spans.append({'text': text, 'box': box, 'size': s['size'], 'font': s['font'].split('+')[-1],
                              'bold': bool(s['flags'] & 16) or any(w in s['font'] for w in ('Bold', 'Black', 'Heavy', 'Bd')),
                              'color': s.get('color', 0), 'block': bi, 'line': li, 'span': si, 'soft': soft})
    return spans


def join_lines(lines):
    """Zeilentexte verbinden; nach weichem Trennzeichen ohne Leerzeichen ("Lamm-" + "medaillons" -> "Lammmedaillons")."""
    out, soft = '', False
    for l in lines:
        if out and not soft:
            out += ' '
        out += l['text']
        soft = l.get('soft', False)
    return out


def strike_segments(page):
    """Dünne Linien/Rechtecke, die einen Preis durchstreichen können: waagerecht (x0, x1, y) und – seit 0.9.31 –
    schräg (x0, x1, y_mitte, x_a, y_a, x_b, y_b). REWE streicht den alten Preis mit einer schrägen roten Linie durch
    (KW52 S. 30: „7.99“ über „Aktion 5.99“); bisher galt er als eigenes Angebot, und die Zuordnungen der Seite
    verschoben sich (Wandleuchte 8,99 statt 7,99, Karaffen-Preis beim Partyspiel, 7,99 beim Impressum)."""
    segs = []
    try:
        drawings = page.get_drawings()
    except Exception:
        return segs
    for d in drawings:
        for item in d.get('items', []):
            if item[0] == 'l':
                p, q = item[1], item[2]
                if abs(p.y - q.y) < 1.2 and abs(p.x - q.x) > 4:
                    segs.append((min(p.x, q.x), max(p.x, q.x), (p.y + q.y) / 2))
                elif d.get('type') == 's' and abs(p.x - q.x) > 8 and 1.2 <= abs(p.y - q.y) <= abs(p.x - q.x) \
                        and (d.get('width') or 1) <= 4:
                    segs.append((min(p.x, q.x), max(p.x, q.x), (p.y + q.y) / 2, p.x, p.y, q.x, q.y))
            elif item[0] == 're':
                r = item[1]
                if 0 < r.height < 2.2 and r.width > 4:
                    segs.append((r.x0, r.x1, (r.y0 + r.y1) / 2))
            elif item[0] == 'qu':
                r = item[1].rect
                if 0 < r.height < 2.2 and r.width > 4:
                    segs.append((r.x0, r.x1, (r.y0 + r.y1) / 2))
    return segs


def tiles(page):
    """Angebotskacheln und Bereiche: gefüllte oder umrandete Rechtecke mittlerer Größe (EDEKA, REWE, PENNY-Kästen)
    und große Hintergrundbilder, die eine ganze Spalte bilden (z. B. PENNY-Bäckerspalte)."""
    out = []
    W, H = page.rect.width, page.rect.height
    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []
    for d in drawings:
        if d.get('fill') is None and d.get('type') not in ('s', 'fs'):
            continue
        r = d['rect']
        share = (r.width * r.height) / (W * H)
        if .012 < share < .45 and r.width > W * .12 and r.height > H * .06:
            out.append([r.x0, r.y0, r.x1, r.y1])
    try:
        for info in page.get_image_info():
            x0, y0, x1, y1 = info['bbox']
            share = (x1 - x0) * (y1 - y0) / (W * H)
            if .25 <= share < .7:
                out.append([max(0, x0), max(0, y0), min(W, x1), min(H, y1), 'bild'])
    except Exception:
        pass
    return out


def label_boxes(page):
    """Kleine gefüllte Kästchen (Bildbeschriftungen wie "Hosen gewebt, Flanell", "Kälteisolierend bis max. -10 °C")."""
    W, H = page.rect.width, page.rect.height
    try:
        drawings = page.get_drawings()
    except Exception:
        return []
    return [[d['rect'].x0, d['rect'].y0, d['rect'].x1, d['rect'].y1] for d in drawings
            if d.get('fill') is not None and d['rect'].width * d['rect'].height < W * H * .02 and d['rect'].height < H * .06]


def is_struck(box, segs):
    h, w = box[3] - box[1], box[2] - box[0]
    for seg in segs:
        x0, x1, y = seg[:3]
        if len(seg) == 3:
            if box[1] + h * .3 <= y <= box[3] - h * .25 and min(x1, box[2]) - max(x0, box[0]) >= w * .6 and (x1 - x0) <= w * 1.6:
                return True
            continue
        # schräg: deckt den Betrag in der Breite, schneidet die Mitte des Betrags, nicht viel länger oder höher als er
        xa, ya, xb, yb = seg[3:]
        cx = (box[0] + box[2]) / 2
        if not (x0 <= cx <= x1) or min(x1, box[2]) - max(x0, box[0]) < w * .8 or x1 - x0 > w * 2.2 or abs(yb - ya) > h * 1.3:
            continue
        yc = ya + (cx - xa) * (yb - ya) / (xb - xa)
        if box[1] + h * .25 <= yc <= box[3] - h * .2:
            return True
    return False


def body_size(spans):
    sizes = Counter()
    for s in spans:
        letters = len(re.findall(r'[A-Za-zÄÖÜäöüß]', s['text']))
        if letters:
            sizes[round(s['size'], 1)] += letters
    if not sizes:
        return 8.0
    total, acc = sum(sizes.values()), 0
    for size in sorted(sizes):
        acc += sizes[size]
        if acc >= total / 2:
            return size
    return 8.0


# ----------------------------------------------------------------------------- Hauptpreise

def parse_price_group(group):
    """Betrag aus zusammengehörigen Preisstücken. Euro in größter Schrift, Cent kleiner (oft hochgestellt,
    bei EDEKA über dem Punkt). Die Reihenfolge wird deshalb über die Schriftgröße bestimmt, nicht über x."""
    clean = re.sub(r'[\s*¹²³⁴⁵]', '', ''.join(g['text'] for g in group)).replace('–', '-').replace('—', '-')
    m = (re.fullmatch(r'(\d{1,4})[.,](\d{2})', clean) or re.fullmatch(r'(\d{1,4})[.,](-{1,2})', clean) or
         re.fullmatch(r'(-)[.,](\d{2})', clean))
    if m and len(group) == 1:
        return _cents(m)
    digits = [g for g in group if re.search(r'\d', g['text'])]
    if not digits:
        return None
    top = max(g['size'] for g in digits)
    euro = [g for g in digits if g['size'] >= top * .85]
    cent = [g for g in digits if g['size'] < top * .85]
    e = re.sub(r'\D', '', ''.join(g['text'] for g in sorted(euro, key=lambda g: g['box'][0])))
    c = re.sub(r'\D', '', ''.join(g['text'] for g in sorted(cent, key=lambda g: g['box'][0])))
    if not cent:
        if m:
            return _cents(m)
        dash = re.fullmatch(r'(\d{1,4})[.,]?-{1,2}', clean)
        return int(dash.group(1)) * 100 if dash else None
    if not e or len(e) > 4 or len(c) != 2:
        return None
    return int(e) * 100 + int(c)


def big_prices(spans, body, segs):
    """Setzt Hauptpreise aus großen Ziffernstücken zusammen."""
    frags = [s for s in spans if s['size'] >= body * 1.75 and PRICE_FRAGMENT.match(s['text']) and re.search(r'\d', s['text'])
             or (s['size'] >= body * 1.75 and s['text'].strip() in ('.', ',', '-', '–', '.-', ',-'))]
    frags.sort(key=lambda s: (s['box'][0], s['box'][1]))
    parent = list(range(len(frags)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    complete = lambda f: re.fullmatch(r'\d{1,4}\s?[.,]\s?(\d{2}|-{1,2})', re.sub(r'[\s*¹²³⁴⁵]', '', f['text']).replace('–', '-')) is not None
    for i, a in enumerate(frags):
        for j in range(i + 1, len(frags)):
            b = frags[j]
            if complete(a) or complete(b):
                continue  # ein vollständiger Betrag ("4.79") ist nie Teil eines anderen Preises (EDEKA-Streichpreis im Preisfeld)
            ha, hb = a['box'][3] - a['box'][1], b['box'][3] - b['box'][1]
            hgap = b['box'][0] - a['box'][2]
            if hgap > max(ha, hb) * .45:
                continue
            if hgap < -min(ha, hb) * .6 and not (b['box'][0] >= a['box'][0]):
                continue
            # Cent hochgestellt: oben bündig oder innerhalb der Höhe des Euro-Teils
            overlap = min(a['box'][3], b['box'][3]) - max(a['box'][1], b['box'][1])
            if overlap < min(ha, hb) * .3:
                continue
            if abs(a['size'] - b['size']) > max(a['size'], b['size']) * .6:
                continue
            parent[find(j)] = find(i)
    groups = {}
    for i, f in enumerate(frags):
        groups.setdefault(find(i), []).append(f)
    prices = []
    for group in groups.values():
        group.sort(key=lambda s: s['box'][0])
        text = ''.join(g['text'] for g in group)
        cents = parse_price_group(group)
        if cents is None:
            continue
        box = union(g['box'] for g in group)
        prices.append({'cents': cents, 'text': text.strip(), 'box': box, 'size': max(g['size'] for g in group),
                       'font': group[0]['font'], 'struck': is_struck(box, segs), 'spans': group})
    # Ein deutlich kleiner gesetzter Betrag direkt am großen Preis ist dessen Streich- oder Vergleichspreis, kein
    # eigenes Angebot; er bleibt als Textzeile erhalten und wird dort als Streichpreis gelesen.
    keep = []
    for p in prices:
        h = p['box'][3] - p['box'][1]
        bigger = [q for q in prices if q is not p and p['size'] <= q['size'] * .55
                  and gap(p['box'], q['box']) <= (q['box'][3] - q['box'][1]) * 1.2]
        if not bigger:
            keep.append(p)
    prices = keep
    return prices


# ----------------------------------------------------------------------------- Zeilen, Beträge, Blöcke

def lines_of(spans, used):
    """Textzeilen (PyMuPDF-Zeilen) ohne die in Hauptpreisen verbrauchten Stücke."""
    lines = {}
    for s in spans:
        if id(s) in used:
            continue
        lines.setdefault((s['block'], s['line']), []).append(s)
    out = []
    for key, parts in lines.items():
        parts.sort(key=lambda s: s['box'][0])
        text = re.sub(r'\s+', ' ', ''.join(p['text'] for p in parts)).strip()
        if not text:
            continue
        out.append({'text': text, 'box': union(p['box'] for p in parts), 'size': max(p['size'] for p in parts),
                    'bold': any(p['bold'] for p in parts), 'block': key[0], 'key': key, 'spans': parts,
                    'soft': bool(parts[-1].get('soft'))})
    # Vorgängerzeile im selben Textrahmen: "(1 kg =" / "3.07)" gehört zusammen
    by_block = {}
    for line in out:
        by_block.setdefault(line['block'], []).append(line)
    for ls in by_block.values():
        ls.sort(key=lambda l: (l['box'][1], l['box'][0]))
        for i, line in enumerate(ls[1:], 1):
            line['prev_text'] = ls[i - 1]['text']
            line['prev2_text'] = ' '.join(l['text'] for l in ls[max(0, i - 2):i])  # "ohne" / "PENNY" / "App 6.49"
    return out


def amount_roles(line, segs):
    """Kleine Beträge einer Zeile mit Rolle."""
    text = line['text']
    out = []
    for cents, a, b in money_values(text):
        before, after = text[:a], text[b:]
        if re.match(r'\s*[-–]?\s*(%|kg\b|g\b|ml\b|cl\b|l\b|cm\b|mm\b|m\b|m²|w\b|watt|x\b|×|liter|stück|st\.|er\b)', after, re.I) or re.search(r'\d\s*$', before):
            continue  # Menge, Maß oder Teil einer längeren Zahl
        if re.match(r'\s*[-–]\s*\d+(?:[.,]\d+)?\s*(kg|g|ml|cl|l|liter)\b', after, re.I):
            continue  # Mengenspanne "für 0,75 - 1 L" (EDEKA Maggi 0.9.6: als Variantenpreis 0.75 gelesen)
        if re.search(r'(\d{1,2}\.\d{1,2}\.?\s*[-–]\s*)$', before) or re.match(r'\s*\.\d{2,4}', after):
            continue  # Datum
        date_like = cents // 100 <= 31 and 1 <= cents % 100 <= 12
        if re.match(r'\.(\s|$|[-–−])', after) and (re.search(r'(tag|mo|di|mi|do|fr|sa|so|ab|bis|vom|zum|am)\W*$', before, re.I) or date_like):
            continue  # Datum "Ab Mo. 23.11."
        if date_like and re.search(r'\b(mo|di|mi|do|fr|sa|so|ab|bis|vom|zum)\.?\s*$', before, re.I) and not re.match(r'\s*(€|eur)', after, re.I):
            continue  # Datum ohne Schlusspunkt ("Ab So. 15.11")
        role = 'betrag'
        prev = line.get('prev_text', '')
        if UNIT.search(before) or KG_PRICE.search(before) or re.search(r'=\s*[\d.,]+\s*[-–]\s*$', before) or re.search(r'=\s*(?:[-–]?[\d.,]+\s*/\s*)+$', before) or \
                (not before.strip() and re.search(r'=\s*$', prev)) or (re.match(r'\s*\)', after) and '=' in prev + before):
            role = 'grundpreis'
        elif re.search(r'pfand', text, re.I) or re.search(r'zzgl\.?\s*$', before, re.I) or \
                (re.search(r'zzgl\.?\s*$', prev, re.I) and not before.strip()):
            role = 'pfand'
        elif re.search(r'(uvp|statt|zuvor|bisher|vorher|ursprünglich|regulär)\W*$', before.strip()[-14:], re.I) or \
                re.search(r'\buvp\b', before[-12:], re.I):
            role = 'streichpreis'
        elif re.search(r'liefer|versand|zuschlag|gebühr|montage', before[-40:], re.I):
            role = 'kosten'
        elif re.search(r'entspricht|einzelpreis|stückpreis|im mehrkauf|ab \d+ stück', before[-40:], re.I) or \
                (not re.search(r'[A-Za-zÄÖÜäöüß]{4,}', re.sub(r'\bje\b|stück', '', before, flags=re.I)) and
                 re.search(r'entspricht|einzelpreis|stückpreis', prev, re.I)):
            role = 'hinweis'  # "3 KAUFEN – entspricht 0.33 je Stück", "Einzelpreis je Stück 0.49"
        elif re.search(r'niedrigster\s+(gesamt)?preis|letzten\s+30\s+tage', prev + ' ' + text, re.I):
            role = 'hinweis'  # Fußnote mit Vergleichspreisen der letzten 30 Tage ("... 3,0 - 5,4 kg: 31.23 €")
        elif re.search(r'rabatt|ersparnis|sparen|spare|gutschein', text, re.I):
            role = 'rabatt'
        elif re.search(r'normalpreis\s*:?\s*$', before, re.I) or (not before.strip() and re.search(r'normalpreis\s*:?\s*$', prev, re.I)):
            role = 'preis_ohne_app'  # Lidl Plus: "Normalpreis: 2.65"
        elif re.search(r'\bohne\b[^\d]{0,25}\bapp\b', before, re.I) or \
                (re.search(r'\bohne\b[^\d]{0,25}$', line.get('prev2_text', prev), re.I) and re.match(r'\s*\S*\s*app\b', before, re.I)):
            role = 'preis_ohne_app'
        elif re.search(r'\bapp\b', before, re.I):
            role = 'app_preis'
        elif re.search(r'[A-Za-zÄÖÜäöüß]{3,}', before) or re.search(r'\bje\s*(stück|set|paar|packung)?\s*$', before, re.I) or \
                re.search(r'\bje\s+\d+(?:[.,]\d+)?\s*(g|kg|ml|l|cl)\s*,?\s*$', before, re.I):  # "je 230 g 5.49"
            role = 'artikelpreis'  # z. B. "• Pfanne, Ø ca. 24 cm, je Stück 12.99"
        else:
            role = 'betrag'  # alleinstehend: meist Streichpreis neben dem Hauptpreis
        uvp = None
        if role == 'artikelpreis':
            m = re.search(r'uvp\s*(\d{1,4}[.,]\d{2})', after, re.I)
            if m:
                uvp = int(round(float(m.group(1).replace(',', '.')) * 100))
        out.append({'cents': cents, 'role': role, 'line': line, 'text': text, 'span': [a, b],
                    'struck': is_struck(line['box'], segs) if role == 'betrag' else False, 'uvp': uvp})
    return out


def text_kind(line, body, page_h):
    text = line['text']
    letters = len(re.findall(r'[A-Za-zÄÖÜäöüß]', text))
    if letters == 0:
        return 'zahl'
    if PERCENT.match(text) or BADGE_WORDS.match(text):
        return 'abzeichen'
    if LEGAL.search(text):
        return 'rechtlich'
    if line['size'] < body * .85 and len(text) > 70 and line['box'][1] > page_h * .82:
        return 'rechtlich'
    if letters <= 1 and len(text) <= 2:
        return 'zeichen'
    if re.search(r'bewertungen|^\s*stand \d{1,2}\.\d{1,2}\.|\d(\.\d)?\s*/\s*5\b', text, re.I):
        return 'bewertung'
    if '_' in text and ' ' not in text.strip():
        return 'code'
    if re.fullmatch(r'\s*(mo|di|mi|do|fr|sa|so|ab|bis)\b.{0,30}\d{1,2}\.\d{1,2}\..{0,25}', text, re.I) and len(text) < 45:
        return 'datum'
    return 'text'


def build_blocks(lines, body, page_h, page_w=None):
    """Beschreibungsblöcke: Textzeilen gleicher Layout-Rahmen, an großen Lücken getrennt."""
    by_block = {}
    for line in lines:
        if text_kind(line, body, page_h) != 'text':
            continue
        if re.fullmatch(r'[\d\s.,\-–*%€]+', line['text']):
            continue
        by_block.setdefault(line['block'], []).append(line)
    for line in lines:
        # Umbrochener Grundpreis "(1 kg =" / "666.00)": die Zahlenzeile gehört zum Text darüber (sonst keine Rechenprobe)
        if re.fullmatch(r'\s*[\d.,]+\s*\)?\s*', line['text']) and re.search(r'=\s*$', line.get('prev_text', '')) and line['block'] in by_block:
            by_block[line['block']].append(line)
    for line in lines:
        # Kakaoanteil o. Ä. als eigene Zeile ("85 %/90 %"): kein Rabatt (ohne Minus), gehört zum Namen
        if re.fullmatch(r'\s*\d{1,3}(?:[.,]\d)?\s*%(?:\s*/\s*\d{1,3}(?:[.,]\d)?\s*%)*\s*', line['text']) and line['block'] in by_block:
            by_block[line['block']].append(line)
    # Ein PyMuPDF-Block kann zwei Spalten enthalten (ALDI: "Gänsekeule" rechts, "Wildlachsfilet" links verzahnt).
    columns = {}
    for bid, ls in by_block.items():
        groups = []
        for line in sorted(ls, key=lambda l: l['box'][0]):
            for g in groups:
                gx = (min(l['box'][0] for l in g), max(l['box'][2] for l in g))
                if line['box'][0] <= gx[1] + body * .5 and line['box'][2] >= gx[0] - body * .5:
                    g.append(line)
                    break
            else:
                groups.append([line])
        for k, g in enumerate(groups):
            columns[(bid, k)] = g
    blocks = []
    for bid, ls in columns.items():
        ls.sort(key=lambda l: (l['box'][1], l['box'][0]))
        current = [ls[0]]
        for line in ls[1:]:
            prev = current[-1]
            h = min(line['box'][3] - line['box'][1], prev['box'][3] - prev['box'][1])
            if line['box'][1] - prev['box'][3] > h * 1.6:
                blocks.append(current)
                current = [line]
            else:
                current.append(line)
        blocks.append(current)
    # Getrennt gesetzte Rahmen desselben Produkts (Marke über Name, Name über Details) zusammenführen.
    blocks.sort(key=lambda b: (min(l['box'][1] for l in b), min(l['box'][0] for l in b)))
    merged = True
    while merged:
        merged = False
        for i in range(len(blocks)):
            for j in range(len(blocks)):
                if i == j:
                    continue
                a, b = union(l['box'] for l in blocks[i]), union(l['box'] for l in blocks[j])
                h = min(blocks[i][-1]['box'][3] - blocks[i][-1]['box'][1], blocks[j][0]['box'][3] - blocks[j][0]['box'][1])
                alternative = re.match(r'\s*(oder|bzw\.?|und|sowie)\b', blocks[j][0]['text'], re.I) is not None
                vertical = 0 <= b[1] - a[3] <= h * (2.2 if alternative else .9)
                aligned = abs(a[0] - b[0]) <= (8 if alternative else 2.5) or abs(a[2] - b[2]) <= 2.5
                if vertical and aligned:
                    blocks[i] = blocks[i] + blocks[j]
                    del blocks[j]
                    merged = True
                    break
            if merged:
                break
    # Seitliche Fortsetzungsspalte ohne eigenen Namen ("ohne PENNY App 2.49 / je 150 g ...") an den Rahmen links daneben
    for j in range(len(blocks) - 1, -1, -1):
        bj = blocks[j]
        if any(l['bold'] for l in bj) or not re.match(r'\s*(ohne|mit|oder|je|\()', bj[0]['text'], re.I):
            continue
        b = union(l['box'] for l in bj)
        for i in range(len(blocks)):
            if i == j:
                continue
            a = union(l['box'] for l in blocks[i])
            overlap = min(a[3], b[3]) - max(a[1], b[1])
            if 0 <= b[0] - a[2] <= body * 3.5 and overlap >= (b[3] - b[1]) * .5 and any(l['bold'] for l in blocks[i]):
                blocks[i] = blocks[i] + bj
                del blocks[j]
                break
    out = []
    for i, ls in enumerate(blocks):
        ls.sort(key=lambda l: (round(l['box'][1]), l['box'][0]))
        text = join_lines(ls)
        if len(re.findall(r'[A-Za-zÄÖÜäöüß]', text)) < 4:
            continue
        sizes = [l['size'] for l in ls]
        top = max(sizes)
        if top > body * 2.6 and not QTY.search(text) and len(ls) <= 2:
            continue  # Überschrift / Werbeaussage
        box = union(l['box'] for l in ls)
        if page_w and box[2] - box[0] > page_w * .55 and len(ls) <= 2 and not QTY.search(text):
            continue  # Banner über die Seitenbreite
        out.append({'id': f'b{i}', 'lines': ls, 'text': text, 'box': union(l['box'] for l in ls)})
    return out


# ----------------------------------------------------------------------------- Mengen und Rechenprobe

def quantities(text):
    """Mengen in Grundeinheit (kg, l): Liste von (min, max)."""
    text = _slash_lists(text)
    out = []
    for m in MULTI.finditer(text):
        n, v, u = int(m.group(1)), _qty(m.group(2), m.group(3)), m.group(3).lower()
        f = Decimal('.001') if u in ('g', 'ml') else Decimal('.01') if u == 'cl' else Decimal(1)
        out.append((n * v * f, n * v * f))
    for m in QTY.finditer(text):
        if MULTI.search(text[max(0, m.start() - 8):m.end()]):
            continue
        u = m.group(3).lower()
        f = Decimal('.001') if u in ('g', 'ml', 'gramm') else Decimal('.01') if u == 'cl' else Decimal('.000001') if u == 'mg' else Decimal(1)
        lo = _qty(m.group(1), u) * f
        hi = _qty(m.group(2), u) * f if m.group(2) else lo
        if re.match(r'\s*=', text[m.end():]):
            continue  # "1 kg =" ist die Bezugsgröße, keine Menge ("Abtropfgewicht = 150 g" ist dagegen eine Menge)
        out.append((lo, hi))
    return out


def _slash_lists(text):
    """'60/100 g' -> '60 g 100 g'; '= 41.50/24.90' -> '= 41.50 = 24.90' (jede Alternative einzeln prüfbar)."""
    text = re.sub(r'(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)\s*(kg|g|ml|l|L)\b', r'\1 \3 \2 \3', text)
    text = re.sub(r'(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)\s*(kg|g|ml|l|L)\b', r'\1 \4 \2 \4 \3 \4', text)
    def units(m):
        values = re.split(r'\s*/\s*', m.group(2))
        return ' '.join(m.group(1) + ' = ' + v for v in values)
    return re.sub(r'((?:\d+(?:[.,]\d+)?\s*)?(?:kg|l|L|Liter))\s*=\s*((?:[-–]?\d*[.,]\d{2}\s*/\s*)+[-–]?\d*[.,]\d{2})', units, text)


def unit_prices(text):
    text = _slash_lists(text)
    text = re.sub(r'\b(kg|liter|l)[-‑ ]?preis\s*[:=]?\s*=?\s*(?=\d)', r'1 \1 = ', text, flags=re.I)  # "kg-Preis = 16.49"
    out = []
    for m in re.finditer(r'(\d+(?:[.,]\d+)?)?\s*(kg|l|L|g|ml|m|Liter|Stück|St\.?|WL)\s*=\s*(\d{1,4}[.,]\d{2})(?:\s*[-–]\s*(\d{1,4}[.,]\d{2}))?', text):
        base = _dec(m.group(1)) if m.group(1) else Decimal(1)
        u = m.group(2).lower()
        u = 'l' if u == 'liter' else u
        if u in ('g', 'ml'):
            base = base * Decimal('.001')
        if u not in ('kg', 'l', 'g', 'ml'):
            continue
        a = _dec(m.group(3)) / base
        b = _dec(m.group(4)) / base if m.group(4) else a
        out.append((a, b))
    return out


def unit_name(text):
    m = re.search(r'(?:\d+(?:[.,]\d+)?)?\s*(kg|l|L|g|ml|Liter)\s*=', text)
    return {'g': 'kg', 'ml': 'l', 'L': 'l', 'Liter': 'l'}.get(m.group(1), m.group(1)) if m else None


def arithmetic(cents, text):
    """True: Menge x Grundpreis ergibt den Preis; False: widerspricht; None: nicht prüfbar."""
    qs, us = quantities(text), unit_prices(text)
    if not qs or not us:
        return None
    price = Decimal(cents) / 100
    for qlo, qhi in qs:
        for ulo, uhi in us:
            for q in {qlo, qhi}:
                for u in {ulo, uhi}:
                    if q <= 0:
                        continue
                    if abs(q * u - price) <= max(Decimal('.015'), price * Decimal('.012')) + q * Decimal('.006'):
                        return True
            # Spanne: kleinster Preis zur größten Menge usw.
            if qlo != qhi or ulo != uhi:
                for q, u in ((qlo, max(ulo, uhi)), (qhi, min(ulo, uhi))):
                    if q > 0 and abs(q * u - price) <= max(Decimal('.015'), price * Decimal('.012')) + q * Decimal('.006'):
                        return True
    return False


# ----------------------------------------------------------------------------- Preisgruppen

APP_LABEL = re.compile(r'\bapp\b|app-preis|\bxtra\b|lidl plus|kaufland card|mit karte|nur mit', re.I)


def price_groups(prices, amounts, lines, body):
    """Hauptpreis + Abzeichen in der Nähe (Prozent, Streichpreis, 'ab', App-Kennzeichen)."""
    groups = []
    for p in prices:
        h = p['box'][3] - p['box'][1]
        near = [l for l in lines if gap(l['box'], p['box']) <= h * .9]
        g = {'price': p, 'box': list(p['box']), 'labels': ' '.join(l['text'] for l in near), 'old': None,
             'percent': None, 'kind': 'preis', 'app': False}
        if any(re.fullmatch(r'\s*ab\s*\*?', l['text'], re.I) or re.match(r'\s*ab\s*$', l['text'], re.I) for l in near):
            g['kind'] = 'ab'
        if p['cents'] <= 300 and len(p['spans']) == 1 and ',' in p['text'] and re.search(r'€\s*bonus', g['labels'], re.I):
            g['bonus'] = True  # REWE "0,50 € Bonus" (Guthaben in der App), kein Preis; Preise daneben ("0.99") bleiben
        pct = [(gap(l['box'], p['box']), int(m.group(1))) for l in near for m in [re.search(r'[-–]\s*(\d{1,2})\s*%', l['text'])] if m]
        if pct:
            g['percent'] = min(pct)[1]
        groups.append(g)
    # App-Kennzeichen ("APP-PREIS", "mit PENNY App", "XTRA") gehört zum nächstgelegenen Hauptpreis
    for l in lines:
        if len(l['text']) > 40 or not APP_LABEL.search(l['text']) or re.search(r'\bohne\b', l['text'], re.I) or money_values(l['text']):
            continue
        near = [(gap(l['box'], g['price']['box']) / max(1, g['price']['box'][3] - g['price']['box'][1]), i) for i, g in enumerate(groups)]
        near = [x for x in near if x[0] <= .6]
        # Die Plakette steht vor dem App-Preis (darüber oder links davon): "Mit Lidl Plus" über 9.99, nicht unter 12.99
        after = [x for x in near if center(groups[x[1]]['price']['box'])[1] >= center(l['box'])[1] or
                 groups[x[1]]['price']['box'][0] >= l['box'][2] - 2]
        # Liegt ein Preis direkt unter der Plakette (EDEKA-Kasten "APP-PREIS" über 1.99), hat er Vorrang vor einem
        # gleich nahen Preis daneben (Lindt 2.19 links vom Kasten).
        below = [x for x in after if overlap_x(l['box'], groups[x[1]]['price']['box']) >= .5]
        if after or near:
            groups[min(below or after or near)[1]]['app'] = True
    # Zweistufiger Preis (Kaufland XTRA): kleiner Normalpreis + durchgestrichener Preis neben großem Kartenpreis
    for g in groups:
        p = g['price']
        h = p['box'][3] - p['box'][1]
        own = lambda a: min(groups, key=lambda q: gap(a['line']['box'], q['price']['box'])) is g
        near = [a for a in amounts if a['role'] == 'betrag' and gap(a['line']['box'], p['box']) <= h * 2.2 and a['cents'] > p['cents']
                and own(a)]  # nur Beträge, die keinem anderen Hauptpreis näher sind (Lidl: "39.95" gehört zur Zahnbürste)
        struck = [a for a in near if a['struck']]
        plain = [a for a in near if not a['struck'] and gap(a['line']['box'], p['box']) <= h * 1.6]
        if struck and plain and any(n['cents'] < o['cents'] for n in plain for o in struck):
            n = min((n for n in plain if any(n['cents'] < o['cents'] for o in struck)), key=lambda a: gap(a['line']['box'], p['box']))
            n['used'] = True
            g['normal_small'] = n['cents']
            g['app'] = True
    # Streichpreise: alleinstehende Beträge oder UVP neben einem Hauptpreis (durchgestrichene bevorzugt)
    for a in sorted(amounts, key=lambda a: not a['struck']):
        if a['role'] not in ('betrag', 'streichpreis') or a.get('used'):
            continue
        best, best_d = None, None
        for g in groups:
            h = g['price']['box'][3] - g['price']['box'][1]
            d = gap(a['line']['box'], g['price']['box'])
            floor = max(g['price']['cents'], g.get('normal_small') or 0)
            if d <= h * (2.2 if a['struck'] else 1.6) and a['cents'] > floor and (best_d is None or d < best_d):
                best, best_d = g, d
        if best is not None and (best['old'] is None or (a['struck'] and not best.get('old_struck')) or
                                 (a['struck'] == best.get('old_struck') and best_d < best.get('old_d', 1e9))):
            best['old_struck'] = a['struck']
            best['old'] = a['cents']
            best['old_d'] = best_d
            best['old_basis'] = 'durchgestrichen' if a['struck'] else ('uvp' if re.search(r'uvp', a['text'], re.I) else 'neben_preis')
            best['box'] = union([best['box'], a['line']['box']])
            a['used'] = True
    # Zwei große Preise dicht beieinander: der höhere, durchgestrichene ist der Streichpreis
    for g in groups:
        p = g['price']
        if not p['struck']:
            continue
        h = p['box'][3] - p['box'][1]
        partners = [q for q in groups if q is not g and not q['price']['struck'] and q['price']['cents'] < p['cents']
                    and gap(q['price']['box'], p['box']) <= h * 1.5]
        if partners:
            q = min(partners, key=lambda q: gap(q['price']['box'], p['box']))
            q['old'] = p['cents']
            q['old_basis'] = 'durchgestrichen'
            q['box'] = union([q['box'], p['box']])
            g['kind'] = 'streichpreis'
    groups = [g for g in groups if g['kind'] != 'streichpreis']
    # App-Preis neben einem Normalpreis desselben Angebots: wird angehängt statt eigener Zuordnung
    for g in groups:
        if not g['app']:
            continue
        h = g['price']['box'][3] - g['price']['box'][1]
        normal = [q for q in groups if not q['app'] and q['price']['cents'] > g['price']['cents'] and adjacent(q['price']['box'], g['price']['box'], h)]
        if normal and not g.get('normal_small'):
            g['app_of'] = min(normal, key=lambda q: gap(q['box'], g['box']))
    return groups


# ----------------------------------------------------------------------------- Überschriften und Spalten

def adjacent(a, b, h):
    """Zwei Preise desselben Angebots: übereinander (gleiche Spalte) oder direkt nebeneinander."""
    big = max(h, a[3] - a[1], b[3] - b[1])
    stacked = overlap_x(a, b) >= .3 and gap(a, b) <= big * 1.3
    beside = (min(a[3], b[3]) - max(a[1], b[1])) >= min(a[3] - a[1], b[3] - b[1]) * .3 and gap(a, b) <= big * .8
    return stacked or beside


def overlap_x(a, b):
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) / max(1.0, min(a[2] - a[0], b[2] - b[0]))


def mark_headings(blocks):
    """Gruppenüberschrift (z. B. "NORDMANNTANNE" über Größe M/L/XL mit eigenen Preisen). Die Gruppe reicht
    in derselben Spalte nach unten, solange die nächsten Rahmen kleiner gesetzt sind und dicht folgen."""
    for b in blocks:
        if len(b['lines']) != 1 or re.search(r'\d', b['text']) or len(b['text'].split()) > 3:
            continue
        size = b['lines'][0]['size']
        members, bottom = [], b['box'][3]
        for c in sorted(blocks, key=lambda c: c['box'][1]):
            if c is b or c['box'][1] < bottom - 1 or overlap_x(b['box'], c['box']) <= .3:
                continue
            if c['box'][1] - bottom > size * 6 or max(l['size'] for l in c['lines']) * 1.15 > size:
                break
            members.append(c)
            bottom = c['box'][3]
        if len(members) >= 2:
            b['heading'] = True
            for c in members:
                c.setdefault('gruppe', b['text'])


def same_column(a, b, body):
    return abs(a[0] - b[0]) <= max(10, body * 1.3) or abs(a[2] - b[2]) <= 4 or overlap_x(a, b) >= .6


def has_name(blocks, body):
    return any(l['bold'] and len(re.findall(r'[A-Za-zÄÖÜäöüß]', l['text'])) >= 3 or l['size'] >= body * 1.2
               for b in blocks for l in b['lines'])


def absorb(page, chains):
    """Fehlt dem zugeordneten Textrahmen der Produktname (Lidl: "Je 0,7 l; 1 l = 14.27" direkt am Preis),
    werden die darüberliegenden freien Rahmen derselben Spalte hinzugenommen, bis ein Name enthalten ist."""
    body = page['body']
    owned = {id(b) for chain in chains.values() for b in chain}
    prices = [g['price']['box'] for g in page['groups']]
    for gi, chain in chains.items():
        steps = 0
        while not has_name(chain, body) and steps < 6:
            steps += 1
            box = union(c['box'] for c in chain)
            above = [b for b in page['blocks'] if id(b) not in owned and not b.get('heading') and b['box'][3] <= box[1] + 2
                     and same_column(box, b['box'], body) and box[1] - b['box'][3] <= body * 6
                     and not item_rows(b['lines'], page['amounts'])
                     and not any(pb[1] < box[1] and pb[3] > b['box'][3] and overlap_x(pb, b['box']) > 0 for pb in prices)]
            if not above:
                break
            nxt = max(above, key=lambda b: b['box'][3])
            chain.append(nxt)
            owned.add(id(nxt))
    return chains


# ----------------------------------------------------------------------------- Zuordnung

def hungarian(cost):
    """Minimale Gesamtzuordnung (rechteckige Kostenmatrix wird aufgefüllt)."""
    n, m = len(cost), len(cost[0]) if cost else 0
    size = max(n, m)
    big = 1e6
    a = [[cost[i][j] if i < n and j < m else big for j in range(size)] for i in range(size)]
    u, v, p, way = [0.0] * (size + 1), [0.0] * (size + 1), [0] * (size + 1), [0] * (size + 1)
    for i in range(1, size + 1):
        p[0] = i
        j0 = 0
        minv = [math.inf] * (size + 1)
        used = [False] * (size + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], math.inf, 0
            for j in range(1, size + 1):
                if not used[j]:
                    cur = a[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(size + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    result = {}
    for j in range(1, size + 1):
        if p[j] and p[j] - 1 < n and j - 1 < m and a[p[j] - 1][j - 1] < big:
            result[p[j] - 1] = j - 1
    return result


def sector(group, block):
    """Lage der Beschreibung relativ zum Preis: (waagerecht, senkrecht) in -1/0/1."""
    p, b = group['price']['box'], block['box']
    bx, by = center(b)
    cx = -1 if bx < p[0] else (1 if bx > p[2] else 0)
    cy = -1 if by < p[1] else (1 if by > p[3] else 0)
    return cx, cy


def pair_cost(group, block, tiles_on_page, prior):
    if block.get('headline'):
        return None  # Werbeüberschrift ("Traditionelle Backkunst."), keine Artikelbeschreibung
    p = group['price']
    h = p['box'][3] - p['box'][1]
    d = gap(group['box'], block['box']) / max(h, 1)
    items = block.get('item_prices') or []
    cheapest = len(items) >= 2 and p['cents'] == min(items)
    if d > (20 if cheapest else 9):
        return None
    cost = d - (3 if cheapest else 0)
    for t in tiles_on_page:
        # Preis eindeutig in der Kachel (überwiegend darin oder bündig am Rand angehängt) oder eindeutig draußen;
        # liegt er halb darüber (ALDI: Preisschild ragt in den Nachbarkasten), entscheidet die Kachel nicht.
        frac = max(0.0, min(p['box'][2], t[2]) - max(p['box'][0], t[0])) * max(0.0, min(p['box'][3], t[3]) - max(p['box'][1], t[1])) / max(1.0, area(p['box']))
        g_t = gap(p['box'], t)
        if frac >= .6 or (frac <= .05 and g_t <= h * .1):
            in_tile = True
        elif g_t > h * .25:
            in_tile = False
        else:
            continue
        if in_tile != within(block['box'], t):
            cost += 2.5
            break
    if not block.get('named', True):
        cost += 1.5  # ohne fett/groß gesetzten Produktnamen: Bildbeschriftung ("Gusseisentopf ca. Ø 26,5 …")
    if len(re.findall(r'[A-Za-zÄÖÜäöüß]', block['text'])) < 15 and not QTY.search(block['text']):
        cost += 1.5  # kurze Bildbeschriftung ("18er-Packung", "Weitere Farbe")
    if block.get('label'):
        cost += 3.0  # Bildbeschriftung im Kästchen ("Hosen gewebt, Flanell", "Im Alu-Rahmen-Koffer 59-teilig")
    if not block.get('style_ok', True):
        cost += 1.5  # anderer Absatzstil als die Produktbeschreibungen der Seite (Bildaufschrift, Hinweis)
    if len(block['lines']) <= 2 and not re.search(r'\bje\b|=', block['text'], re.I):
        cost += 1.0  # ein-/zweizeilige Aufschrift ohne Mengenangabe ("2-kg-Beutel", "mit Licht und Sound")
        if not QTY.search(block['text']) and len(re.findall(r'[A-Za-zÄÖÜäöüß]', block['text'])) < 40:
            cost += 1.0  # Hinweisschild im Bild ("Geschnitten ideal als Schnitzel"), keine Artikelbeschreibung
    if prior:
        # Weiche Lage-Vorliebe: nur deutlich seltene Lagen kosten etwas (Layouts wechseln innerhalb eines Prospekts)
        share = prior.get(sector(group, block), 0)
        cost += 0 if share >= .1 else 1.0
    if group['kind'] != 'ab' and block.get('item_prices') and p['cents'] not in block['item_prices']:
        cost += 2
    check = arithmetic(p['cents'], block['text'])
    if check is True:
        cost -= 4
    elif check is False:
        normal = group.get('normal_small')
        if not (normal and arithmetic(normal, block['text'])):
            cost += 2
    return cost


def learn_prior(pages):
    """Lage-Verteilung aus Paaren, die die Rechenprobe bestehen (einziger passender Block)."""
    counts = Counter()
    for page in pages:
        for g in page['groups']:
            ok = [b for b in page['blocks'] if not b.get('heading') and arithmetic(g['price']['cents'], b['text']) is True]
            if len(ok) == 1:
                counts[sector(g, ok[0])] += 1
    total = sum(counts.values())
    if total < 4:
        return None
    return {k: v / total for k, v in counts.items()}


# ----------------------------------------------------------------------------- Angebote bilden

def split_name(lines):
    """Produktname = Zeilen in der größten/fetten Schrift am Anfang; Rest = Beschreibung."""
    ls = sorted(lines, key=lambda l: (round(l['box'][1]), l['box'][0]))
    badge = re.compile(r'^\s*[\d.,\s/-]+\s*(g|kg|ml|l|cl|stück|st\.|er|er-set|er-packung|x\s*\d+.*)?\s*$', re.I)
    if len(ls) > 1 and badge.match(ls[0]['text']):
        ls = ls[1:] + ls[:1]  # Mengenplakette über dem Namen (ALDI "240 g") ans Ende der Beschreibung
    lead = 0
    while lead < len(ls) - 1 and (BADGE_PHRASE.match(ls[lead]['text']) or (lead and BADGE_BLOCK.match(ls[lead]['text']))):
        lead += 1
    if lead:
        ls = ls[lead:] + ls[:lead]  # "Weitere / Varianten erhältlich", "Farbvariante" über dem Namen sind Plaketten
    top = max(l['size'] for l in ls)
    name, rest = [], []
    for l in ls:
        if not rest and (l['size'] >= top * .92 or (l['bold'] and l['size'] >= top * .8)) and not re.match(r'^\s*[•·-]', l['text']):
            name.append(l)
        else:
            rest.append(l)
    if not name:
        name, rest = ls[:1], ls[1:]
    clean = lambda t: re.sub(r'\s+', ' ', re.sub(r'[*¹²³⁴⁵]+', '', t)).replace('- ', '-').strip(' ,')
    joined = clean(join_lines(name))
    joined = re.sub(r'(\w)- (\w)', r'\1\2', joined)
    return joined, clean(join_lines(rest))


def item_rows(lines, amounts):
    """Artikel mit eigenem Preis im Text ("• Pfanne, Ø ca. 24 cm, je Stück 12.99")."""
    rows = []
    ids = {id(l) for l in lines}
    for a in amounts:
        if a['role'] == 'artikelpreis' and id(a['line']) in ids:
            label = re.sub(r'^\s*[•·-]\s*', '', a['text'][:a['span'][0]]).strip(' ,')
            label = re.sub(r',?\s*je\s*(stück|set|packung|paar|\S+)?\s*$', '', label, flags=re.I).strip(' ,')
            if len(re.findall(r'[A-Za-zÄÖÜäöüß0-9]', label)) < 3 and a['line'].get('prev_text'):
                label = re.sub(r'^\s*[•·-]\s*', '', a['line']['prev_text']).strip(' ,')
            uvp = a.get('uvp')
            m = None if uvp else re.search(r'\buvp\s*(\d{1,4}[.,]\d{2})\s*$', a['line'].get('prev_text') or a['line'].get('above_text', ''), re.I)
            if m and not re.search(r'[A-Za-zÄÖÜäöüß]{3,}', a['text'][:a['span'][0]].replace('je', '')):
                uvp = int(round(float(m.group(1).replace(',', '.')) * 100))  # "-50% UVP 19.99" / "je 9.99*"
            rows.append({'variante': label, 'cents': a['cents'], 'uvp': uvp, 'zeile': a['text']})
    return rows


def split_blocks(blocks, amounts):
    """Ein Textrahmen mit zwei Artikeln ("Abziehlippen ... je 2er-Packung 4.99" + "Akku-Fenstersauger ...")
    wird an fett gesetzten Namenszeilen geteilt, wenn er eigene Artikelpreise enthält."""
    out = []
    for b in blocks:
        rows = item_rows(b['lines'], amounts)
        ls = sorted(b['lines'], key=lambda l: (round(l['box'][1]), l['box'][0]))
        top = max(l['size'] for l in ls)
        priced = {id(a['line']) for a in amounts if a['role'] == 'artikelpreis'}
        starts = [i for i, l in enumerate(ls) if i > 0 and l['bold'] and l['size'] >= top * .9 and not ls[i - 1]['bold']
                  and not re.match(r'^\s*[•·-]', l['text']) and id(l) not in priced
                  and len(re.findall(r'[A-Za-zÄÖÜäöüß]', l['text'])) >= 4]
        if not rows or not starts:
            out.append(b)
            continue
        cuts = [0] + starts + [len(ls)]
        for k in range(len(cuts) - 1):
            part = ls[cuts[k]:cuts[k + 1]]
            out.append({'id': f"{b['id']}-{k}", 'lines': part, 'text': join_lines(part), 'box': union(l['box'] for l in part)})
    return out


def attach_item_price_lines(blocks, lines, amounts):
    """Kaufland: "-50% UVP 19.99" / "je 9.99*" steht als eigener Mini-Rahmen direkt unter der Artikelbeschreibung
    (ohne Namen). Solche Zeilen gehören zum Rahmen direkt darüber in derselben Spalte."""
    def nameless(b):
        rest = re.sub(r'uvp|\bje\b|^je|\d+[.,]\d{2}|[-–]?\s*\d+\s*%', ' ', b['text'], flags=re.I)
        return len(re.findall(r'[A-Za-zÄÖÜäöüß]', rest)) < 4
    owner = {id(l): b for b in blocks for l in b['lines']}
    for a in amounts:
        line = a['line']
        mini = owner.get(id(line))
        if a['role'] != 'artikelpreis' or (mini is not None and not nameless(mini)) or \
                not re.match(r'\s*je(?![a-zäöüß])', line['text'], re.I) or LEGAL.search(line['text']):
            continue
        h = line['box'][3] - line['box'][1]
        top = mini['box'][1] if mini is not None else line['box'][1]
        above = [b for b in blocks if b is not mini and not b.get('heading') and not nameless(b) and overlap_x(b['box'], line['box']) >= .5
                 and -h * .3 <= top - b['box'][3] <= h * 4
                 and not any(x['role'] == 'artikelpreis' and owner.get(id(x['line'])) is b for x in amounts)]
        if not above:
            continue
        b = min(above, key=lambda b: top - b['box'][3])
        extra = list(mini['lines']) if mini is not None else []
        extra += [l for l in lines if id(l) not in owner and l not in extra and overlap_x(l['box'], line['box']) >= .3
                  and b['box'][3] - h * .3 <= l['box'][1] <= line['box'][1]]
        if mini is not None:
            blocks.remove(mini)
        b['lines'] = sorted(b['lines'] + extra, key=lambda l: (round(l['box'][1]), l['box'][0]))
        b['text'] = join_lines(b['lines'])
        b['box'] = union(l['box'] for l in b['lines'])
        owner.update({id(l): b for l in extra})


def read_page(page, retailer='', page_no=None, notes=None):
    spans = read_spans(page)
    body = body_size(spans)
    segs = strike_segments(page)
    prices = big_prices(spans, body, segs)
    used = {id(s) for p in prices for s in p['spans']}
    lines = lines_of(spans, used)
    for l in lines:
        if 'prev_text' not in l and re.match(r'\s*je(?![a-zäöüß])', l['text'], re.I):
            h = l['box'][3] - l['box'][1]
            up = [o for o in lines if o is not l and overlap_x(o['box'], l['box']) >= .3 and -h * .3 <= l['box'][1] - o['box'][3] <= h * 1.5]
            if up:
                l['above_text'] = min(up, key=lambda o: l['box'][1] - o['box'][3])['text']  # eigener Mini-Rahmen "je 9.99*"
    amounts = [a for l in lines for a in amount_roles(l, segs)]
    blocks = split_blocks(build_blocks(lines, body, page.rect.height, page.rect.width), amounts)
    attach_item_price_lines(blocks, lines, amounts)
    labels = label_boxes(page)
    for b in blocks:
        boxed = lambda bx: any(r[0] - 1.5 <= bx[0] and r[1] - 1.5 <= bx[1] and r[2] + 1.5 >= bx[2] and r[3] + 1.5 >= bx[3]
                               and (r[2] - r[0]) * (r[3] - r[1]) <= max(1.0, area(bx)) * 3 for r in labels)
        if len(b['lines']) <= 3 and (boxed(b['box']) or all(boxed(l['box']) for l in b['lines'])):
            b['label'] = True  # Text in eng anliegendem gefülltem Kästchen: Bildbeschriftung, keine Artikelbeschreibung
    mark_headings(blocks)
    groups = price_groups(prices, amounts, lines, body)
    for b in blocks:
        b['item_prices'] = [r['cents'] for r in item_rows(b['lines'], amounts)]
    style = lambda b: (b['lines'][0]['spans'][0]['font'], round(b['lines'][0]['spans'][0]['size']))
    styles = Counter(style(b) for b in blocks if re.search(r'\bje\b|=|\d\s*(g|kg|ml|l)\b', b['text'], re.I))
    total = sum(styles.values())
    for b in blocks:
        b['style_ok'] = total < 4 or styles.get(style(b), 0) / total >= .15
    # Grundschrift der Beschreibungstexte (ohne Kleingedrucktes, das die Seiten-Grundschrift drückt)
    # je Rahmen gleich gewichtet, damit ein großer Kleingedruckt-Block die Schätzung nicht bestimmt
    per_block = sorted(sorted(l['size'] for l in b['lines'])[len(b['lines']) // 2] for b in blocks)
    text_body = max(body, per_block[len(per_block) // 2]) if per_block else body
    named = sum(1 for b in blocks if has_name([b], text_body))
    for b in blocks:
        # Nur sinnvoll, wenn die Seite überhaupt fett gesetzte Namen hat
        b['named'] = has_name([b], text_body) or named < 3
    for b in blocks:
        if not re.search(r'[a-zäöüß]', b['text']) and len(b['text'].split()) >= 3 and not re.search(r'\bJE\b|=', b['text']) \
                and not QTY.search(b['text']):
            b['headline'] = True
    seen = Counter(re.sub(r'\W+', ' ', b['text'].casefold()).strip() for b in blocks)
    for b in blocks:
        if len(b['lines']) <= 3 and seen[re.sub(r'\W+', ' ', b['text'].casefold()).strip()] >= 2 and \
                not re.search(r'\bje\b|stück|packung|\bpaar\b|\bset\b|versch\.|=', b['text'], re.I):
            b['headline'] = True  # mehrfach gleich gesetzte Plakette ("Aus Schleswig-Holstein", "Kühlregal", "Nur online"),
            # nicht aber gleichlautende Beschreibungen ("Multimedia-Zubehör / Versch. Modelle; Stück" bei ALDI)
    for b in blocks:
        if BADGE_BLOCK.match(b['text']):
            b['headline'] = True  # "Im Aufsteller in der Filiale … erhältlich", "Gutes für alle.", "Weitere Farbe online"
    for b in blocks:
        if len(b['lines']) <= 3 and re.search(r'\b\d+\s*(x\s*)?kaufen\b|\bentspricht\b|\bnur mit (der )?app\b|\bcoupon\b|\baktivieren\b', b['text'], re.I):
            b['headline'] = True  # Preisplakette ("3 KAUFEN – ENTSPRICHT 0.33 JE STÜCK"), keine Artikelbeschreibung
    name_sizes = sorted(b['lines'][0]['size'] for b in blocks if re.search(r'\bje\b|=|\d\s*(g|kg|ml|l)\b', b['text'], re.I))
    if len(name_sizes) >= 3:
        typical = name_sizes[len(name_sizes) // 2]
        for b in blocks:
            if max(l['size'] for l in b['lines']) >= typical * 1.9 and not QTY.search(b['text']) and not re.search(r'\bje\b', b['text'], re.I):
                b['headline'] = True
    boxes = tiles(page)
    # Kachel nur, wenn sie eine benannte Beschreibung enthält (nicht den Hintergrund einer Bildbeschriftung)
    boxes = [t[:4] for t in boxes if sum(within(b['box'], t) for b in blocks) >= (2 if len(t) > 4 else 1)
             and any(within(b['box'], t) and b.get('named', True) and not b.get('headline') for b in blocks)]
    footnote_apps(prices, groups, lines, spans, notes or set())
    return {'retailer': retailer, 'page': page_no, 'body': body, 'prices': prices, 'lines': lines, 'amounts': amounts,
            'blocks': blocks, 'groups': groups, 'tiles': boxes, 'height': page.rect.height, 'width': page.rect.width}


def app_footnotes(doc):
    """Fußnotenzeichen, deren Text die Händler-App nennt ("1 Nur für registrierte PENNY App Nutzer"), aus dem ganzen Prospekt."""
    notes = set()
    for page in doc:
        for line in page.get_text().splitlines():
            m = re.match(r'\s*([1-9])(?:,\d)*\s+\D', line)
            # Fußnote zur App ("1 Nur für registrierte PENNY App Nutzer", "Ersparnis gegenüber dem Preis ohne … App"),
            # nicht jede Zeile, die irgendwo "App" enthält ("2 x sehr gut … 3. App Bonus")
            if m and re.search(r'\bapp\b', line[:90], re.I) and re.search(r'registriert|nutzer|preis ohne|nur mit', line[:120], re.I):
                notes.add(m.group(1))
    return notes


def footnote_apps(prices, groups, lines, spans, notes):
    """Hochgestellte Fußnote am Preis ("69.99¹"), deren Fußnotentext die App nennt -> App-Preis (PENNY)."""
    if not notes:
        return
    per_line = Counter((s['block'], s['line']) for s in spans if s['text'].strip())
    for g in groups:
        p = g['price']
        h = p['box'][3] - p['box'][1]
        for s in spans:
            if per_line[(s['block'], s['line'])] != 1:
                continue  # hochgestellte Ziffer innerhalb einer Textzeile ("m² = 0.28") ist keine Fußnote
            t = s['text'].strip().translate(str.maketrans('¹²³', '123'))
            if t in notes and s['size'] <= p['size'] * .45 and -h * .15 <= s['box'][0] - p['box'][2] <= h * .4 and \
                    p['box'][1] - h * .2 <= s['box'][1] <= p['box'][1] + h * .5:
                g['app'] = True
                normal = [q for q in groups if q is not g and not q['app'] and q['price']['cents'] > p['cents'] and adjacent(q['price']['box'], p['box'], h)]
                if normal and not g.get('normal_small'):
                    g['app_of'] = min(normal, key=lambda q: gap(q['box'], g['box']))


def captions(page):
    """Variantenbeschriftung unmittelbar über einem Preis ("Gusseisenbräter" über 29.99), ohne eigenen Namen.
    Liefert {id(gruppe): block}. Der gemeinsame Beschreibungstext (z. B. "SILVERCREST Gusseisen-Kochgeschirr")
    darf dann von mehreren solchen Preisen geteilt werden."""
    out = {}
    for g in page['groups']:
        if 'app_of' in g or g['app']:
            continue
        p = g['price']['box']
        h = p[3] - p[1]
        cands = [b for b in page['blocks'] if not b.get('named', True) and not b.get('headline') and len(b['lines']) <= 2
                 and not APP_LABEL.search(b['text']) and not re.search(r'\bje\b|=', b['text'], re.I)
                 and 0 <= g['box'][1] - b['box'][3] <= h * .6
                 and overlap_x(b['box'], g['box']) >= .3]
        if len(cands) == 1:
            b = cands[0]
            nearest = min(page['groups'], key=lambda q: gap(q['box'], b['box']))
            if nearest is g:
                out[id(g)] = b
    return out


def mark_repeated_item_prices(page):
    """Großes Preisschild, das den Artikelpreis des nächstgelegenen Textes wiederholt (PENNY: "Strumpf mit Elch
    je Stück 7.99" + Schild "Aktion 7.99"): kein eigenes Angebot, der Artikel steht schon mit seinem Preis da."""
    texts = [b for b in page['blocks'] if not b.get('headline') and len(re.findall(r'[A-Za-zÄÖÜäöüß]', b['text'])) >= 15]
    for g in page['groups']:
        if not texts:
            break
        h = g['price']['box'][3] - g['price']['box'][1]
        b = min(texts, key=lambda b: gap(b['box'], g['box']))
        if b.get('item_prices') == [g['price']['cents']] and gap(b['box'], g['box']) <= h * 8:
            g['repeats_item'] = b


REJECT = 9.0


def assign(page, prior):
    groups = [g for g in page['groups'] if 'app_of' not in g and 'repeats_item' not in g and not g.get('bonus')]
    blocks = [b for b in page['blocks'] if not b.get('heading')]
    raw = {}
    if not groups or not blocks:
        return groups, blocks, {}, raw
    costs = []
    for gi, g in enumerate(groups):
        row = []
        for bi, b in enumerate(blocks):
            c = pair_cost(g, b, page['tiles'], prior)
            raw[(gi, bi)] = c
            row.append(c if c is not None else 1e5)
        # Ablehnungsspalte je Preis: Lieber ohne Beschreibung als einen passenden Preis von seinem Text verdrängen
        # (PENNY: "ab 3.99" als Grafik ohne eigenen Text schob "Knusperlen 2.99" auf die Ritter-Tanne).
        row += [REJECT if k == gi else 1e5 for k in range(len(groups))]
        costs.append(row)
    pairs = hungarian(costs)
    return groups, blocks, {gi: bi for gi, bi in pairs.items() if bi < len(blocks) and raw.get((gi, bi)) is not None}, raw


def row_partners(groups, blocks, chains):
    """Preise ohne Beschreibung, für die in derselben Zeile genau ein freier Artikeltext steht und kein anderer Preis
    dazwischen (PENNY Silikonartikel 3.99: Name links unten, Preis rechts unten, ein breites Bild dazwischen).
    Liefert {Preisgruppe: Textrahmen}; die Zuordnung bleibt 'unsicher' (Grund zuordnung_knapp), bis die Bildprüfung
    sie bestätigt."""
    used = {id(b) for chain in chains.values() for b in chain}

    def overlap_y(a, b):
        inter = min(a[3], b[3]) - max(a[1], b[1])
        return inter / max(1e-6, min(a[3] - a[1], b[3] - b[1]))
    out = {}
    for gi, g in enumerate(groups):
        if gi in chains or g.get('app'):
            continue
        pb = g['price']['box']
        free = []
        for bi, b in enumerate(blocks):
            if id(b) in used or not b.get('named', True) or b.get('headline') or b.get('item_prices') \
                    or len(re.findall(r'[A-Za-zÄÖÜäöüß]', b['text'])) < 6 or overlap_y(b['box'], pb) < .5:
                continue
            x0, x1 = (b['box'][2], pb[0]) if b['box'][2] <= pb[0] else (pb[2], b['box'][0])
            if x1 <= x0:
                continue  # liegt nicht neben dem Preis (überlappt waagerecht): das hätte die normale Zuordnung gefunden
            between = [o for oi, o in enumerate(groups) if oi != gi and overlap_y(o['price']['box'], pb) >= .3
                       and o['price']['box'][0] < x1 and o['price']['box'][2] > x0]
            if not between:
                free.append(bi)
        if len(free) == 1 and all(free[0] != bi for bi in out.values()):
            out[gi] = free[0]
    return out


def freigabe(checks, reasons):
    """Drei Stufen. 'bestaetigt' nur, wenn die Rechenprobe (Menge x Grundpreis = Preis) Preis und Produkttext
    unabhängig verbindet: Auf den ersten echten Pi-Tabellen waren 76 von 76 so bestätigten Zeilen richtig, aber 9
    von 68 nur über die Lage bestätigten falsch. 'wahrscheinlich': eindeutige Lage ohne Widerspruch (geht an die
    Bildprüfung). 'unsicher': knapp oder widersprüchlich."""
    if reasons:
        return 'unsicher'
    if 'rechenprobe' in checks:
        return 'bestaetigt'
    return 'wahrscheinlich' if checks else 'unsicher'


def _euro_ok(old, price, percent):
    expected = round(100 * (1 - price / old))
    return abs(expected - percent) <= 1


def candidates(page, groups, blocks, raw, gi, bi, name, details, k=2):
    """Antwortmöglichkeiten für die Bildprüfung: die eigene Beschreibung und die k nächstbesten anderen
    (nach Zuordnungskosten, sonst nach Abstand), sowie der eigene Preis und die k nächsten anderen Preise.
    Ohne echte Alternative wäre die Frage an das Bildmodell eine reine Ja-Frage."""
    def short(b):
        nm, ds = split_name(b['lines'])
        return re.sub(r'\s+', ' ', (nm + ' ' + ds)).strip()[:90]
    usable = [j for j, b in enumerate(blocks) if j != bi and b.get('named', True) and not b.get('headline')
              and len(re.findall(r'[A-Za-zÄÖÜäöüß]', b['text'])) >= 6]
    by_cost = sorted((j for j in usable if raw.get((gi, j)) is not None), key=lambda j: raw[(gi, j)])
    by_gap = sorted((j for j in usable if j not in by_cost), key=lambda j: gap(blocks[j]['box'], groups[gi]['price']['box']))
    own_text = re.sub(r'\s+', ' ', (name + ' ' + details)).strip()[:90]
    texts = [{'text': own_text, 'box': blocks[bi]['box'], 'eigen': True}]
    for j in by_cost + by_gap:
        t = short(blocks[j])
        if len(texts) > k:
            break
        if t and all(t.casefold() != x['text'].casefold() for x in texts):
            texts.append({'text': t, 'box': blocks[j]['box'], 'eigen': False})
    others = [i for i in range(len(groups)) if i != gi]
    by_cost = sorted((i for i in others if raw.get((i, bi)) is not None), key=lambda i: raw[(i, bi)])
    by_gap = sorted((i for i in others if i not in by_cost), key=lambda i: gap(groups[i]['price']['box'], blocks[bi]['box']))
    prices = [{'cents': groups[gi]['price']['cents'], 'box': groups[gi]['price']['box'], 'eigen': True}]
    for i in by_cost + by_gap:
        if len(prices) > k:
            break
        c = groups[i]['price']['cents']
        if all(c != x['cents'] for x in prices):
            prices.append({'cents': c, 'box': groups[i]['price']['box'], 'eigen': False})
    return texts, prices


def shared_price(page, groups, block, chains):
    """Ein Preis für zwei Artikel (ALDI: Orangen 1-kg-Netz (kg = 1.99) und Clementinen 750-g-Netz (kg = 2.65), beide 1.99):
    Ein Text ohne eigenen Preis bekommt den nahen Preis nur, wenn die Rechenprobe Menge x Grundpreis ihn bestätigt
    und es genau einen solchen Preis gibt."""
    if not unit_prices(block['text']) or not quantities(block['text']):
        return None
    if re.search(r'\boder\s*$', block['text'], re.I) or re.match(r'\s*oder\b', block['text'], re.I):
        return None  # Teil einer "A oder B"-Beschreibung desselben Angebots, kein zweiter Artikel
    # Der Preis muss auch zu seinem eigenen Artikel rechnerisch passen (Clementinen 750 g x 2.65 = 1.99); sonst ist ein
    # rechnerischer Zufallstreffer möglich (REWE: Milchschnitte 5 x 28 g x 14.21 = 1.99 = Preis des Mandeldrinks daneben).
    hits = [g for gi, g in enumerate(groups) if not g.get('app') and chains.get(gi)
            and gap(block['box'], g['box']) <= (g['price']['box'][3] - g['price']['box'][1]) * 5
            and arithmetic(g['price']['cents'], block['text']) is True
            and arithmetic(g['price']['cents'], join_lines([l for b in chains[gi] for l in b['lines']])) is True]
    return hits[0] if len(hits) == 1 else None


def offers_from(page, prior):
    mark_repeated_item_prices(page)
    groups, blocks, pairs, raw = assign(page, prior)
    chains = {gi: [blocks[bi]] for gi, bi in pairs.items()}
    chains = absorb(page, chains)
    chained_lines = {id(l) for chain in chains.values() for b in chain for l in b['lines']}
    labelled = captions(page)
    parent_of = {}
    for gi, g in enumerate(groups):
        cap = labelled.get(id(g))
        if cap is None:
            continue
        h = g['price']['box'][3] - g['price']['box'][1]
        parents = [b for b in blocks if b.get('named', True) and not b.get('headline') and b is not cap
                   and gap(b['box'], g['box']) <= h * 6 and not b.get('item_prices')]
        if parents:
            parent_of[gi] = (min(parents, key=lambda b: gap(b['box'], g['box'])), cap)
    # Nur wenn sich mindestens zwei beschriftete Preise denselben Beschreibungstext teilen, sind die Beschriftungen
    # Varianten (Lidl "Gusseisenbräter" / "Gusseisentopf, Servierpfanne"); eine einzelne Bildbeschriftung
    # ("Espressolöffel, 6 Stück" über dem Spezialbesteck-Preis) benennt nur ein Beispiel.
    # Zweiter Preis direkt unter einem zugeordneten Preis, mit eigener Größenbeschriftung darüber
    # (ALDI Nordmanntanne: "Ca. 150–175 cm hoch 16.99" / "Ca. 175–200 cm hoch 23.99") ist eine Variante desselben Artikels.
    is_cap = lambda b: len(b['lines']) <= 2 and len(re.findall(r'[A-Za-zÄÖÜäöüß]', b['text'])) < 30 and not b.get('item_prices') \
        and not QTY.search(b['text']) and not re.search(r'\bje\b|=', b['text'], re.I)
    for gi, g in enumerate(groups):
        if gi in chains and not (len(chains[gi]) == 1 and is_cap(chains[gi][0])):
            continue
        pb = g['price']['box']
        h = pb[3] - pb[1]
        above = [q for q in chains if q != gi and not (len(chains[q]) == 1 and is_cap(chains[q][0]))
                 and overlap_x(groups[q]['price']['box'], pb) >= .3 and -h * .2 <= pb[1] - groups[q]['price']['box'][3] <= h * 2.5]
        caps = [b for b in blocks if is_cap(b) and overlap_x(b['box'], pb) >= .3 and -h * .4 <= pb[1] - b['box'][3] <= h * .8]
        shape = lambda t: re.sub(r'[\d.,\s–—-]+', '#', t.casefold()).strip('#')
        if len(above) == 1 and len(caps) == 1 and re.search(r'\d', caps[0]['text']) and \
                any(shape(l['text']) == shape(caps[0]['text']) for b in chains[above[0]] for l in b['lines']):
            # nur wenn der Text darüber eine gleich gebaute Größenangabe hat ("Ca. 150–175 cm hoch" / "Ca. 175–200 cm hoch")
            chains[gi] = list(chains[above[0]])
            groups[gi]['caption'] = caps[0]['text']
            pairs.pop(gi, None)
    shared = Counter(id(parent) for parent, _ in parent_of.values())
    for gi, (parent, cap) in parent_of.items():
        if shared[id(parent)] >= 2:
            chains[gi] = [parent]
            groups[gi]['caption'] = cap['text']
    far = row_partners(groups, blocks, chains)
    for gi, bi in far.items():
        chains[gi] = [blocks[bi]]
    offers = []
    for gi, g in enumerate(groups):
        p = g['price']
        chain = chains.get(gi)
        checks, reasons = [], []
        lines = sorted([l for b in chain for l in b['lines']], key=lambda l: (round(l['box'][1]), l['box'][0])) if chain else []
        text = join_lines(lines)
        price, app_price = p['cents'], None
        if g['app']:
            app_price = p['cents']
            normal = g.get('normal_small') or next((a['cents'] for a in page['amounts'] if a['role'] == 'preis_ohne_app'
                                                   and chain and any(a['line'] is l for l in lines)), None)
            if normal is None and g.get('old') and g.get('old_basis') == 'neben_preis' and g['old'] > p['cents']:
                # Lidl: "4.99*" über "Mit Lidl Plus -20% 3.99" – der nicht durchgestrichene Betrag ist der Normalpreis
                normal = g['old']
                g = dict(g, old=None, old_basis=None)
            price = normal
        for other in page['groups']:
            if other.get('app_of') is g:
                app_price = other['price']['cents']
        if chain and not g['app']:
            h_p = p['box'][3] - p['box'][1]
            nearest = lambda a: min(page['groups'], key=lambda q: gap(a['line']['box'], q['price']['box'])) is g
            without = [a['cents'] for a in page['amounts'] if a['role'] == 'preis_ohne_app' and
                       (any(a['line'] is l for l in lines) or (gap(a['line']['box'], p['box']) <= h_p * 2.5 and nearest(a)))]
            if without and without[0] > p['cents']:
                app_price, price = p['cents'], without[0]
            elif g.get('old') and g.get('old_basis') == 'neben_preis' and (re.search(r'\bxtra\b|\bapp\b|kartenpreis', text, re.I) or (
                    re.search(r'\bnur\b', g['labels'], re.I) and any(re.fullmatch(r'\s*(aktion|knüller)\s*\*?\s*', l['text'], re.I)
                                                                     and gap(l['box'], p['box']) <= h_p * 2.5 for l in page['lines']))):
                # XTRA-Logo als Grafik: "AKTION 129.00" über "[XTRA] NUR 99.99" -> kleiner Betrag = Normalpreis
                # Kaufland: "KNÜLLER 1.69" über "XTRA NUR 1.49" – der kleine Betrag ist der Normalpreis, kein Streichpreis
                app_price, price = p['cents'], g['old']
                g = dict(g, old=None, old_basis=None)
            elif re.search(r'\bxtra\b|\bapp\b|kartenpreis', text, re.I):
                h = p['box'][3] - p['box'][1]
                small = [a for a in page['amounts'] if a['role'] == 'betrag' and not a['struck'] and not a.get('used')
                         and a['cents'] > p['cents'] and gap(a['line']['box'], p['box']) <= h * 1.6]
                if small:
                    a = min(small, key=lambda a: gap(a['line']['box'], p['box']))
                    a['used'] = True
                    app_price, price = p['cents'], a['cents']
        if chain:
            for a in page['amounts']:
                if a['role'] == 'app_preis' and any(a['line'] is l for l in lines) and a['cents'] < (price or 10**9):
                    app_price = app_price or a['cents']
        old_price, old_kind = g.get('old'), g.get('old_basis')
        if app_price and old_price and price and old_price <= price:
            old_price, old_kind = None, None  # durchgestrichen ist hier der Preis ohne App, kein Streichpreis
        if not chain:
            reasons.append('keine_beschreibung')
        elif gi in far:
            # Text weit entfernt in derselben Zeile: nur ein Vorschlag, den erst die Bildprüfung bestätigen kann
            reasons.append('zuordnung_knapp')
            if (arithmetic(price, text) if price else None) is True:
                checks.append('rechenprobe')
        elif gi not in pairs:
            reasons.append('variante_ueber_beschriftung')  # zweite Größe unter dem zugeordneten Preis (eigene Beschriftung)
        else:
            bi = pairs[gi]
            mine = raw[(gi, bi)]
            alt_b = [raw[(gi, j)] for j in range(len(blocks)) if j != bi and raw.get((gi, j)) is not None]
            alt_g = [raw[(i, bi)] for i in range(len(groups)) if i != gi and raw.get((i, bi)) is not None]
            margin = min([c - mine for c in alt_b + alt_g] or [9])
            calc = arithmetic(price, text) if price else None
            if calc is not True and app_price:
                calc = arithmetic(app_price, text) or calc
            if calc is True:
                checks.append('rechenprobe')
            elif calc is False:
                reasons.append('rechenprobe_widerspricht')
            if margin >= 1.5:
                checks.append('eindeutige_lage')
            elif calc is not True:
                reasons.append('zuordnung_knapp')
            reference = old_price or (price if app_price else None)
            if g.get('percent') and reference and price:
                if _euro_ok(reference, price, g['percent']) or (app_price and _euro_ok(reference, app_price, g['percent'])):
                    checks.append('rabatt_passt')
                else:
                    reasons.append('rabatt_passt_nicht')
            if old_price and price and old_price <= price:
                reasons.append('streichpreis_nicht_hoeher')
        name, details = split_name(lines) if lines else ('', '')
        group_name = next((b.get('gruppe') for b in chain or [] if b.get('gruppe')), None)
        if group_name:
            name = group_name.title() + ' – ' + name
        if g.get('caption') and g['caption'] not in name:
            name = name + ' – ' + re.sub(r'\s+', ' ', g['caption']).strip()
            if 'rechenprobe' not in checks and 'variante_ueber_beschriftung' not in reasons:
                reasons.append('variante_ueber_beschriftung')
        variants = item_rows(lines, page['amounts'])
        units = unit_prices(text)
        own_bi = pairs.get(gi, far.get(gi))
        cands, price_cands = (candidates(page, groups, blocks, raw, gi, own_bi, name, details) if chain and own_bi is not None else ([], []))
        offer = {'haendler': page['retailer'], 'seite': page['page'], 'name': name, 'beschreibung': details,
                 'preis_cent': price, 'app_preis_cent': app_price, 'preis_art': g['kind'],
                 'streichpreis_cent': old_price, 'streichpreis_art': old_kind, 'rabatt_prozent': g.get('percent'),
                 'grundpreis': [[float(a), float(b)] for a, b in units], 'grundpreis_einheit': unit_name(text) if units else None,
                 'mengen': [[float(a), float(b)] for a, b in quantities(text)],
                 'preis_box': p['box'], 'text_box': union(b['box'] for b in chain) if chain else None,
                 'pruefungen': checks, 'gruende': reasons, 'varianten': variants, 'quelle': 'pdf_text',
                 'kandidaten': cands, 'preis_kandidaten': price_cands}
        if variants and g['kind'] == 'ab' and g.get('old') and g.get('old_basis') != 'durchgestrichen':
            offer['streichpreis_cent'] = None
            offer['streichpreis_art'] = None
        if variants:
            low = min(v['cents'] for v in variants)
            if p['cents'] == low:
                offer['pruefungen'].append('ab_preis_gleich_guenstigster_variante')
            elif p['cents'] not in [v['cents'] for v in variants]:
                offer['gruende'].append('ab_preis_passt_nicht_zu_varianten')
        if not app_price and chain:
            # Sicherung: Ein "ohne … App"-Preis direkt beim Hauptpreis, der nicht in der Beschreibung gelandet ist,
            # bedeutet, dass der große Preis vermutlich der App-Preis ist (PENNY Gourmetschinken 1.49 / ohne App 1.89).
            h = p['box'][3] - p['box'][1]
            stray = [a for a in page['amounts'] if a['role'] == 'preis_ohne_app' and id(a['line']) not in chained_lines
                     and gap(a['line']['box'], p['box']) <= h * 4]
            if stray:
                offer['gruende'].append('app_hinweis_nicht_zugeordnet')
        if price is None and app_price:
            h_p = p['box'][3] - p['box'][1]
            discounts = [a for a in page['amounts'] if a['role'] == 'rabatt' and re.match(r'\s*(€|eur)?\W{0,2}\s*rabatt', a['text'][a['span'][1]:], re.I)
                         and gap(a['line']['box'], p['box']) <= h_p * 2
                         and min(page['groups'], key=lambda q: gap(a['line']['box'], q['price']['box'])) is g]
            if len(discounts) == 1:
                price = app_price + discounts[0]['cents']  # EDEKA "APP-PREIS 0,40 € Rabatt 0.99" -> Normalpreis 1.39
                offer['preis_cent'] = price
                offer['pruefungen'].append('normalpreis_aus_app_rabatt')
        if price is None:
            offer['gruende'].append('normalpreis_fehlt')  # nur App-/Kartenpreis lesbar ("Mit Lidl Plus 4 für 2.-")
        offer['status'] = freigabe(offer['pruefungen'], offer['gruende'])
        offers.append(offer)
    # Textrahmen mit eigenen Artikelpreisen ohne großen Preis (Kaufland: "Schultertasche ca. 4,7 l je 7.99")
    owned = {id(b) for chain in chains.values() for b in chain}
    lonely = []
    for b in page['blocks']:
        if id(b) in owned or b.get('heading'):
            continue
        if re.search(r'niedrigster\s+(gesamt)?preis|letzten\s+30\s+tage', b['text'], re.I):
            continue  # Fußnote mit Vergleichspreisen ("... Junge Pute, 3,0 - 5,4 kg: 31.23 €"), kein Angebot
        rows = item_rows(b['lines'], page['amounts'])
        if not rows:
            shared = shared_price(page, groups, b, chains) if not b.get('headline') and b.get('named', True) else None
            if shared is None:
                lonely.append(b)
                continue
            g = shared
            name, details = split_name(b['lines'])
            units = unit_prices(b['text'])
            offers.append({'haendler': page['retailer'], 'seite': page['page'], 'name': name, 'beschreibung': details,
                           'preis_cent': g['price']['cents'], 'app_preis_cent': None, 'preis_art': g['kind'],
                           'streichpreis_cent': None, 'streichpreis_art': None, 'rabatt_prozent': None,
                           'grundpreis': [[float(a), float(c)] for a, c in units], 'grundpreis_einheit': unit_name(b['text']),
                           'mengen': [[float(a), float(c)] for a, c in quantities(b['text'])], 'preis_box': g['price']['box'],
                           'text_box': b['box'], 'pruefungen': ['rechenprobe', 'gemeinsamer_preis'], 'gruende': [], 'varianten': [],
                           'quelle': 'pdf_text', 'status': 'bestaetigt', 'kandidaten': [], 'preis_kandidaten': []})
            continue
        priced = {id(a['line']) for a in page['amounts'] if a['role'] == 'artikelpreis'}
        plain = [l for l in b['lines'] if id(l) not in priced]
        name, details = split_name(plain) if plain else ('', '')
        for r in rows:
            label = r['variante'] if len(rows) > 1 or not name else name
            offers.append({'haendler': page['retailer'], 'seite': page['page'], 'name': (b.get('gruppe', '').title() + ' – ' if b.get('gruppe') else '') + label,
                           'beschreibung': details if len(rows) == 1 else '', 'preis_cent': r['cents'], 'app_preis_cent': None,
                           'preis_art': 'preis', 'streichpreis_cent': r['uvp'], 'streichpreis_art': 'uvp' if r['uvp'] else None,
                           'rabatt_prozent': None, 'grundpreis': [[float(a), float(c)] for a, c in unit_prices(b['text'])],
                           'grundpreis_einheit': unit_name(b['text']),
                           'mengen': [[float(a), float(c)] for a, c in quantities(r['zeile'])], 'preis_box': b['box'], 'text_box': b['box'],
                           'pruefungen': ['preis_und_name_in_einer_zeile'], 'gruende': [], 'varianten': [], 'quelle': 'pdf_text',
                           'status': 'wahrscheinlich'})
    return offers, lonely


def read_document(doc, page_numbers, retailer='', preisfelder=False):
    """Liest ausgewählte Seiten eines Prospekts; die Lage-Verteilung wird über alle Seiten gelernt.
    preisfelder (0.9.32, Seitenblick): je Seite zusätzlich alle großen Preise mit Lage, auch durchgestrichene."""
    notes = app_footnotes(doc)
    pages = [read_page(doc[n - 1], retailer, n, notes) for n in page_numbers]
    prior = learn_prior(pages)
    result = []
    for page in pages:
        offers, lonely = offers_from(page, prior)
        result.append({'seite': page['page'], 'angebote': offers,
                       'beschreibungen_ohne_preis': [{'text': b['text'][:160], 'box': b['box'],
                                                      'mit_menge': bool(quantities(b['text']) or unit_prices(b['text']))} for b in lonely],
                       'grundschrift': page['body']})
        if preisfelder:
            result[-1]['preisfelder'] = [{'cents': p['cents'], 'box': [round(v, 1) for v in p['box']], 'gestrichen': bool(p['struck'])}
                                         for p in page['prices']]
    return {'version': VERSION, 'haendler': retailer, 'lage_verteilung': {str(k): round(v, 3) for k, v in (prior or {}).items()},
            'seiten': result}
