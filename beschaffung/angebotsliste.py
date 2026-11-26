"""Wochenangebote direkt aus den Angebotsseiten der Händler-Webseiten (zweite, unabhängige Quelle).

Händler veröffentlichen ihre Prospektangebote meist zusätzlich als Produktliste mit Preisen.
Diese Daten sind exakt (kein Lesen von Pixeln nötig). Ausgewertet werden, ohne händlerspezifische
Seitenstruktur:

1. schema.org-Produktdaten (JSON-LD: Product, Offer, ItemList)          -> strukturiert
2. eingebettete Seitendaten (__NEXT_DATA__, application/json, Datenattribute mit JSON) -> strukturiert
3. Microdata (itemprop="name"/"price")                                    -> strukturiert
4. Produktkacheln (Elemente mit "price"/"title"-Klassen)                   -> Heuristik, Status offen

Strukturierte Angebote gelten als belegt; Kachel-Heuristik bleibt "offen" bis zum Abgleich mit dem Prospekt.
"""
import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

NAME_KEYS = ('name', 'title', 'productName', 'productname', 'displayName', 'headline', 'fullTitle', 'keyfacts')
PRICE_KEYS = ('price', 'currentPrice', 'salesPrice', 'salePrice', 'priceValue', 'offerPrice', 'finalPrice', 'actualPrice', 'promotionPrice')
OLD_KEYS = ('oldPrice', 'strikePrice', 'previousPrice', 'regularPrice', 'originalPrice', 'listPrice', 'uvp', 'crossedPrice', 'wasPrice')
QTY_KEYS = ('grammage', 'packageSize', 'packaging', 'quantity', 'contentText', 'amountText', 'unitSize', 'size', 'weight')
BASE_KEYS = ('basePrice', 'unitPrice', 'pricePerUnit', 'baseprice', 'grundpreis', 'comparisonPrice')
PRICE_TEXT = re.compile(r'(?<![\d.,])(\d{1,4}|[-–])\s?[.,]\s?(\d{2}|[-–])(?![\d])|(?<![\d.,])(\d{1,4})\s?€')
UNIT_TEXT = re.compile(r'(?:1|100)\s*(kg|g|l|ml|stück|st\.?)\s*=\s*(\d{1,4}|[-–])\s?[.,]\s?(\d{2}|[-–])', re.I)


def cents(value, key=''):
    """Preis in Cent aus Zahl oder Text; None wenn kein eindeutiger Preis."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if 'cent' in key.lower():
            return int(round(value)) if 0 < value < 10 ** 7 else None
        return int(round(value * 100)) if 0 < value < 100000 else None
    if isinstance(value, dict):
        for k in ('value', 'amount', 'price', 'current', 'gross', 'priceValue'):
            if k in value:
                return cents(value[k], k)
        return None
    if isinstance(value, str):
        m = PRICE_TEXT.search(value.replace('\xa0', ' '))
        if not m:
            try:
                return cents(float(value), key)
            except ValueError:
                return None
        if m[3]:
            return int(m[3]) * 100
        euros = 0 if m[1] in '-–' else int(m[1])
        return euros * 100 + (0 if m[2] in '-–' else int(m[2]))
    return None


def unit_price(text):
    if not isinstance(text, str):
        return None, None
    m = UNIT_TEXT.search(text)
    if not m:
        return None, None
    unit = m[1].lower()
    value = (0 if m[2] in '-–' else int(m[2])) * 100 + (0 if m[3] in '-–' else int(m[3]))
    if unit in ('g', 'ml') and '100' in m[0][:4]:
        value *= 10
        unit = 'kg' if unit == 'g' else 'l'
    return value, unit


def _text(value):
    if isinstance(value, str):
        return re.sub(r'<[^>]+>', ' ', value).strip()
    if isinstance(value, list):
        return ' '.join(_text(v) for v in value if isinstance(v, (str, dict)))[:300]
    if isinstance(value, dict):
        return _text(value.get('text') or value.get('value') or value.get('name') or '')
    return ''


def _offer_from_dict(obj, url, method):
    name = next((_text(obj[k]) for k in NAME_KEYS if k in obj and _text(obj[k])), '')
    if not name or len(name) < 3 or len(name) > 200:
        return None
    price = None
    for k in PRICE_KEYS:
        if k in obj:
            price = cents(obj[k], k)
            if price:
                break
    offers = obj.get('offers')
    if price is None and isinstance(offers, (dict, list)):
        first = offers[0] if isinstance(offers, list) and offers else offers
        if isinstance(first, dict):
            price = cents(first.get('price') if 'price' in first else first.get('lowPrice'), 'price')
            obj = dict(obj, **{k: v for k, v in first.items() if k not in obj})
    if not price:
        return None
    old = next((cents(obj[k], k) for k in OLD_KEYS if k in obj and cents(obj[k], k)), None)
    qty = next((_text(obj[k]) for k in QTY_KEYS if k in obj and _text(obj[k])), None)
    base_cents, base_unit = None, None
    for k in BASE_KEYS:
        if k in obj:
            base_cents, base_unit = unit_price(_text(obj[k]) if not isinstance(obj[k], str) else obj[k])
            if base_cents:
                break
    if not base_cents and qty:
        base_cents, base_unit = unit_price(qty)
    image = obj.get('image') or obj.get('imageUrl') or obj.get('img')
    if isinstance(image, list):
        image = image[0] if image else None
    if isinstance(image, dict):
        image = image.get('url') or image.get('src')
    brand = obj.get('brand')
    if isinstance(brand, dict):
        brand = brand.get('name')
    return {'artikel': (f'{brand} {name}' if isinstance(brand, str) and brand and brand.lower() not in name.lower() else name)[:200],
            'preis_cent': price, 'streichpreis_cent': old if old and old > price else None, 'menge': qty,
            'grundpreis_cent': base_cents, 'grundpreis_einheit': base_unit,
            'gueltig_von': obj.get('validFrom') or obj.get('startDate') or obj.get('validityStart'),
            'gueltig_bis': obj.get('priceValidUntil') or obj.get('validThrough') or obj.get('endDate') or obj.get('validityEnd'),
            'bild_url': urljoin(url, image) if isinstance(image, str) else None,
            'url': urljoin(url, obj['url']) if isinstance(obj.get('url'), str) else url,
            'strukturiert': method != 'kachel', 'beleg': {'methode': method, 'seite': url}}


def _walk(node, url, method, out, depth=0):
    if depth > 40:
        return
    if isinstance(node, dict):
        offer = _offer_from_dict(node, url, method)
        if offer:
            out.append(offer)
        for value in node.values():
            if isinstance(value, (dict, list)):
                _walk(value, url, method, out, depth + 1)
    elif isinstance(node, list):
        for value in node:
            _walk(value, url, method, out, depth + 1)


class _Html(HTMLParser):
    """Microdata und Produktkacheln: sammelt Text je Element mit Klassen/itemprop."""

    TILE = re.compile(r'product|tile|card|offer|angebot|article-?item|teaser', re.I)
    PRICE = re.compile(r'price|preis', re.I)
    TITLE = re.compile(r'title|name|headline|description', re.I)
    VOID = {'br', 'img', 'input', 'meta', 'link', 'hr', 'source', 'wbr', 'area', 'base', 'col', 'embed', 'param', 'track'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.tiles = []
        self.micro = []
        self.json_attrs = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        for k, v in values.items():
            if k.startswith('data-') and v and v.lstrip()[:1] in '{[' and len(v) < 200000:
                self.json_attrs.append(v)
        if tag in self.VOID:
            if values.get('itemprop') and values.get('content') and self.stack:
                self._scope()['micro'][values['itemprop']] = values['content']
            return
        cls = (values.get('class') or '') + ' ' + (values.get('data-testid') or '')
        tile = bool(self.TILE.search(cls)) and not self.PRICE.search(cls) and not self.TITLE.search(cls)
        node = {'tag': tag, 'cls': cls, 'text': [], 'tile': tile, 'price': [], 'title': [],
                'itemscope': 'itemscope' in values, 'micro': {}, 'itemprop': values.get('itemprop')}
        if values.get('itemprop') and values.get('content'):
            self._scope_or(node)['micro'][values['itemprop']] = values['content']
        self.stack.append(node)

    def _scope(self):
        for node in reversed(self.stack):
            if node['itemscope']:
                return node
        return {'micro': {}}

    def _scope_or(self, node):
        return node if node['itemscope'] else self._scope()

    def handle_data(self, data):
        data = data.strip()
        if not data or not self.stack:
            return
        node = self.stack[-1]
        node['text'].append(data)
        if node['itemprop']:
            scope = self._scope_or(node) if node['itemscope'] else self._scope()
            scope['micro'].setdefault(node['itemprop'], data)
        for n in reversed(self.stack):
            if self.PRICE.search(n['cls']):
                self._tile()['price'].append(data)
                break
            if self.TITLE.search(n['cls']):
                self._tile()['title'].append(data)
                break

    def _tile(self):
        for node in reversed(self.stack):
            if node['tile']:
                return node
        return {'price': [], 'title': []}

    def handle_endtag(self, tag):
        if not self.stack:
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]['tag'] == tag:
                closed = self.stack[i:]
                del self.stack[i:]
                for node in reversed(closed):
                    if node['itemscope'] and node['micro']:
                        parent = next((n for n in reversed(self.stack) if n['itemscope']), None)
                        if node['itemprop'] and parent is not None:
                            # Verschachtelt (Produkt -> offers -> price): in den Elternbereich übernehmen.
                            parent['micro'][node['itemprop']] = node['micro']
                        else:
                            self.micro.append(node['micro'])
                    if node['tile'] and node['price'] and node['title']:
                        self.tiles.append({'title': ' '.join(node['title'])[:200], 'price': ' '.join(node['price'])[:120]})
                return


def extract_offers(raw, url):
    """Alle erkennbaren Angebote einer HTML-/JSON-Seite, dedupliziert (Artikel, Preis)."""
    text = raw.decode('utf-8', errors='replace')
    out = []
    if text.lstrip()[:1] in '{[':
        try:
            _walk(json.loads(text), url, 'json', out)
        except ValueError:
            pass
    for m in re.finditer(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', text, re.S | re.I):
        try:
            _walk(json.loads(m[1]), url, 'json-ld', out)
        except ValueError:
            continue
    for m in re.finditer(r'<script[^>]*(?:id=["\']__NEXT_DATA__["\']|type=["\']application/json["\'])[^>]*>(.*?)</script>', text, re.S | re.I):
        try:
            _walk(json.loads(m[1]), url, 'seitendaten', out)
        except ValueError:
            continue
    parser = _Html()
    try:
        parser.feed(text)
    except Exception:
        pass
    for blob in parser.json_attrs:
        try:
            _walk(json.loads(blob), url, 'datenattribut', out)
        except ValueError:
            continue
    for micro in parser.micro:
        offer = _offer_from_dict(micro, url, 'microdata')
        if offer:
            out.append(offer)
    structured = bool(out)
    if not structured:
        for tile in parser.tiles:
            price = cents(tile['price'])
            if price and len(tile['title']) >= 3:
                base, unit = unit_price(tile['price'] + ' ' + tile['title'])
                out.append({'artikel': tile['title'], 'preis_cent': price, 'grundpreis_cent': base, 'grundpreis_einheit': unit,
                            'url': url, 'strukturiert': False, 'beleg': {'methode': 'kachel', 'seite': url, 'preistext': tile['price']}})
    unique = {}
    for o in out:
        key = (re.sub(r'\s+', ' ', o['artikel'].casefold()), o['preis_cent'])
        if key not in unique or (o['strukturiert'] and not unique[key]['strukturiert']):
            unique[key] = o
    return list(unique.values())


def offer_links(raw, base, host, limit=40):
    """Weitere Angebotsseiten desselben Hosts (Kategorien wie 'Obst & Gemüse', 'Kühlregal', ...)."""
    from .abruf import looks_like_url, AVOID, ASSET, EXCLUDE
    text = raw.decode('utf-8', errors='replace')
    links = []
    for m in re.finditer(r'href=["\']([^"\'#]+)["\']', text, re.I):
        value = m[1].strip()
        if not looks_like_url(value):
            continue
        url = urljoin(base, value).split('#')[0]
        parts = urlsplit(url)
        if parts.hostname != host or AVOID.search(url) or ASSET.search(url) or EXCLUDE.search(url):
            continue
        if re.search(r'angebot|aktion|wochen|filial|prospekt|deals', parts.path, re.I) and url not in links:
            links.append(url)
    return links[:limit]


def collect(source, fetcher, max_pages=60):
    """Durchsucht die Angebotsseiten eines Händlers; liefert (angebote, bericht)."""
    from .abruf import FetchError
    starts = source.get('angebotsseiten', [])
    queue = [(u, 0) for u in starts]
    seen, offers, report = set(), {}, {'seiten': [], 'fehler': []}
    while queue and len(seen) < max_pages and fetcher.requests < fetcher.max_requests:
        url, depth = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            raw, final, kind = fetcher.get(url)
        except FetchError as exc:
            report['fehler'].append({'url': url, 'fehler': str(exc)[:150]})
            continue
        found = extract_offers(raw, final)
        report['seiten'].append({'url': final, 'angebote': len(found), 'methoden': sorted({o['beleg']['methode'] for o in found})})
        for o in found:
            key = (o['artikel'].casefold(), o['preis_cent'])
            if key not in offers or (o['strukturiert'] and not offers[key]['strukturiert']):
                offers[key] = o
        if depth < source.get('angebots_tiefe', 2):
            for link in offer_links(raw, final, urlsplit(final).hostname):
                if link not in seen:
                    queue.append((link, depth + 1))
    report['angebote'] = len(offers)
    report['beispiele'] = [f"{o['artikel'][:60]} {o['preis_cent'] / 100:.2f} € ({o['beleg']['methode']})" for o in list(offers.values())[:8]]
    return list(offers.values()), report
