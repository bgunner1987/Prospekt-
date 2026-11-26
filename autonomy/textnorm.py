"""OCR-Text- und Glyphen-Normalisierung vor jeder Preis- oder Mengenregel.

Händlerunabhängig. Alle Rohlesungen bleiben erhalten: Normalisierte Texte stehen
in ``text``, das Original in ``ocr_text``. Zusammengesetzte Preise sind neue Zeilen
mit ``origin='assembled_superscript'`` und verweisen auf ihre Quellzeilen.
"""
import re

# "1-I-Packung", "1,5-|-Flasche", "(1 | = 1.19)", "1 I = 0,99": OCR verwechselt das
# kleine l regelmäßig mit I oder |. Nur im eindeutigen Mengen-/Grundpreiskontext ersetzen.
_PACK = re.compile(r'(?<=\d)(\s*-\s*)[I|](\s*-)')
_UNIT_EQ = re.compile(r'(\(\s*(?:1|100)\s*)[I|](\s*[=:])')
_UNIT_EQ_BARE = re.compile(r'(?<![\w.,])((?:1|100)\s+)[|](\s*[=:])')
_LITER = re.compile(r'(?<=\d)(\s?)[I|](?=\s*(?:[-–]?\s*(?:Flasche|Packung|Dose|Becher|Kanister|Pack)|\)|$|\s))')
_EUROS = re.compile(r'^\s*(\d{1,4}|[-–—])\s*[.,]?\s*$')
_CENTS = re.compile(r'^\s*[.,]?\s*(\d{2})\s*[*¹²³]?\s*$')


def normalize_text(text):
    value = _PACK.sub(r'\1l\2', text)
    value = _UNIT_EQ.sub(r'\1l\2', value)
    value = _UNIT_EQ_BARE.sub(r'\1l\2', value)
    value = _LITER.sub(r'\1l', value)
    return value


def normalize_lines(lines):
    """Normalisiert Texte in-place-frei; gibt neue Zeilenobjekte zurück."""
    out = []
    for line in lines:
        text = line.get('text')
        if isinstance(text, str):
            fixed = normalize_text(text)
            if fixed != text:
                line = dict(line, text=fixed, ocr_text=line.get('ocr_text', text))
        out.append(line)
    return out


_DASH_CENTS = re.compile(r'^\s*[-–—]\s*(\d{2})\s*[*¹²³]?\s*$')


def _h(b):
    return b[3] - b[1]


def assemble_superscripts(lines, body=None):
    """Setzt große Euro-Ziffern und hochgestellte Cent-Ziffern zu einem Betrag zusammen.

    Beispiel: "1." (groß) + "19" (klein, oben bündig, direkt rechts) -> "1.19".
    Die Quellzeilen werden mit ``superscript_part_of`` markiert, damit "19" nicht
    zusätzlich als eigenständiger Betrag von 0,19 € gezählt wird.
    """
    result = []
    for line in lines:
        # Große "-99" ist ein Preis "-.99", dessen Punkt die OCR verschluckt hat.
        m = isinstance(line.get('text'), str) and len(line.get('box', [])) == 4 and _DASH_CENTS.match(line['text'])
        if m and (not body or _h(line['box']) >= 1.4 * body):
            line = dict(line, text='-.' + m[1], ocr_text=line.get('ocr_text', line['text']), origin=line.get('origin', 'normalized_dash_cents'))
        result.append(line)
    lines = result
    result = list(lines)
    euros = [l for l in lines if isinstance(l.get('text'), str) and _EUROS.match(l['text']) and len(l.get('box', [])) == 4]
    cents = [l for l in lines if isinstance(l.get('text'), str) and _CENTS.match(l['text']) and len(l.get('box', [])) == 4]
    used = set()
    for a in sorted(euros, key=lambda l: -_h(l['box'])):
        ab = a['box']
        ha = _h(ab)
        if ha <= 0 or (body and ha < 1.4 * body):
            continue
        best = None
        for c in cents:
            if id(c) in used:
                continue
            cb = c['box']
            hc = _h(cb)
            if not .28 * ha <= hc <= .82 * ha:
                continue
            if not ab[2] - .25 * ha <= cb[0] <= ab[2] + .6 * ha:
                continue
            if abs(cb[1] - ab[1]) > .3 * ha or (cb[1] + cb[3]) / 2 >= (ab[1] + ab[3]) / 2:
                continue
            gap = abs(cb[0] - ab[2]) + abs(cb[1] - ab[1])
            if best is None or gap < best[0]:
                best = (gap, c)
        if best is None:
            continue
        c = best[1]
        used.add(id(c))
        e = _EUROS.match(a['text'])[1]
        e = '-' if e in '-–—' else e
        ct = _CENTS.match(c['text'])[1]
        box = [min(ab[0], c['box'][0]), min(ab[1], c['box'][1]), max(ab[2], c['box'][2]), max(ab[3], c['box'][3])]
        ident = (a.get('id') or 'a') + '+' + (c.get('id') or 'c')
        merged = {k: v for k, v in a.items() if k not in ('alternatives',)}
        merged.update(id=ident, text=f'{e}.{ct}', box=box, score=min(a.get('score', 1.0), c.get('score', 1.0)),
                      origin='assembled_superscript', source_line_ids=[a.get('id'), c.get('id')],
                      ocr_text=a['text'] + ' | ' + c['text'])
        a_mark = dict(a, superscript_part_of=ident)
        c_mark = dict(c, superscript_part_of=ident)
        result = [a_mark if x is a else c_mark if x is c else x for x in result]
        result.append(merged)
    return result


def row_neighbours(lines, max_gap=1.2):
    """Linke Nachbarwörter derselben Grundlinie je Zeile (für Rollenhinweise).

    Die OCR liefert "ohne" | "App 0.99" oder "nur" | "mit" | "App" oft getrennt.
    Rückgabe: {zeilen_id: [linke Nachbarzeilen von nah nach fern]}.
    """
    import bisect
    items = [l for l in lines if isinstance(l.get('text'), str) and len(l.get('box', [])) == 4 and _h(l['box']) > 0]
    items.sort(key=lambda l: (l['box'][1] + l['box'][3]) / 2)
    keys = [(l['box'][1] + l['box'][3]) / 2 for l in items]

    def left_of(current, cy, h, excluded):
        cb = current['box']
        ch = _h(cb)
        lo = bisect.bisect_left(keys, cy - .45 * h)
        hi = bisect.bisect_right(keys, cy + .45 * h)
        best = None
        for other in items[lo:hi]:
            if any(other is x for x in excluded):
                continue
            ob = other['box']
            if not .55 < _h(ob) / ch < 1.8:
                continue
            gap = cb[0] - ob[2]
            # OCR-Boxen benachbarter Wörter überlappen oft leicht; das Nachbarwort
            # muss aber links beginnen.
            if ob[0] < cb[0] - .3 * ch and -.6 * ch <= gap <= max_gap * ch and (best is None or abs(gap) < abs(best[0])):
                best = (gap, other)
        return best[1] if best else None

    out = {}
    for line in items:
        b = line['box']
        h = _h(b)
        cy = (b[1] + b[3]) / 2
        chain = []
        current = line
        while len(chain) < 4:
            nxt = left_of(current, cy, h, [line] + chain)
            if nxt is None:
                break
            chain.append(nxt)
            current = nxt
        if chain:
            out[line.get('id')] = chain
    return out
