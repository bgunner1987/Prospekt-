"""Prospektportale mit öffentlichen Ortsseiten: Zeitungsbeilagen des eigenen Orts.

weekli (Hauptquelle): Die öffentliche Ortsseite (z. B. https://www.weekli.de/bleckede) verlinkt alle
örtlichen Prospekte. Jede Prospektseite enthält die Prospektdaten (Händler, Markt mit PLZ, Seitenzahl,
Gültigkeit) und den Link des Download-Knopfs (Original-PDF). Verwendet wird nur, was die Seite
einem Besucher selbst anbietet; es werden keine Schnittstellen direkt angesprochen.

kaufDA (Soll-Liste): Die öffentliche Ortsseite (z. B. https://www.kaufda.de/Bleckede) nennt dieselben
Beilagen mit Händler, Seitenzahl und Gültigkeit. Sie dient als unabhängiger Abgleich, ob alle
erwarteten Prospekte geladen wurden.
"""
import datetime
import json
import re
from urllib.parse import urljoin

from .abruf import FetchError

BROCHURE = re.compile(r'var\s+brochureObj\s*=\s*(\{.*?\});\s*\n', re.S)


def _date(value):
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def weekli_links(raw, base):
    text = raw.decode('utf-8', errors='replace')
    return sorted({urljoin(base, m) for m in re.findall(r'href="(/prospekt/[^"?#]+)', text)})


def weekli_brochure(raw, url):
    """Prospektdaten aus einer weekli-Prospektseite (oder None)."""
    m = BROCHURE.search(raw.decode('utf-8', errors='replace'))
    if not m:
        return None
    try:
        b = json.loads(m.group(1))
    except ValueError:
        return None
    store = b.get('storeDetails') or {}
    zoom = b.get('pageZoomImageURL')
    pages = int(b.get('numPages') or 0)
    return {'quelle': 'weekli', 'code': b.get('distributionCode') or url.rsplit('/', 1)[-1], 'url': url,
            'haendler': b.get('distributorName') or '', 'titel': b.get('title') or '', 'seiten': pages,
            'gueltig_von': str(b.get('validFrom') or '')[:10] or None, 'gueltig_bis': str(b.get('validTo') or '')[:10] or None,
            'plz': store.get('zip'), 'ort': store.get('city'), 'markt': store.get('shortAddress'),
            'download': b.get('downloadURL'),
            'bilder': [zoom.replace('{page}', f'{i:04d}') for i in range(1, pages + 1)] if zoom and pages else []}


def weekli_city(fetcher, url, known=None, log=None):
    """Alle Prospekte einer weekli-Ortsseite. `known` (code -> Daten) vermeidet erneutes Laden."""
    known = known if known is not None else {}
    raw, final, _ = fetcher.get(url)
    found = []
    for link in weekli_links(raw, final):
        code = link.rsplit('/', 1)[-1]
        if code in known:
            found.append(known[code])
            continue
        try:
            page, page_final, _ = fetcher.get(link)
        except FetchError as exc:
            if log:
                log(f'weekli: {link} nicht ladbar ({exc})')
            continue
        brochure = weekli_brochure(page, page_final)
        if brochure:
            known[code] = brochure
            found.append(brochure)
    return found


def bonial_city(fetcher, url):
    """Soll-Liste der örtlichen Prospekte aus einer kaufDA-/meinprospekt-Ortsseite."""
    raw, _, _ = fetcher.get(url)
    m = re.search(rb'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
    if not m:
        return []
    data = json.loads(m.group(1))
    out = {}

    def walk(node):
        if isinstance(node, dict):
            if node.get('type') == 'BROCHURE' and node.get('id'):
                publisher = node.get('publisher') or {}
                out[node['id']] = {'quelle': 'kaufda', 'haendler': publisher.get('name') or '', 'titel': node.get('title') or '',
                                   'seiten': node.get('pageCount'), 'gueltig_von': _iso(node.get('validFrom')),
                                   'gueltig_bis': _iso(node.get('validUntil'))}
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(data)
    return list(out.values())


def _iso(value):
    """Bonial liefert UTC-Zeitpunkte; maßgeblich ist das Datum in deutscher Ortszeit."""
    if not value:
        return None
    from zoneinfo import ZoneInfo
    try:
        moment = datetime.datetime.fromisoformat(str(value).replace('+0000', '+00:00'))
    except ValueError:
        return str(value)[:10]
    if moment.tzinfo is None:
        return moment.date().isoformat()
    return moment.astimezone(ZoneInfo('Europe/Berlin')).date().isoformat()


def names_match(names, value):
    value = (value or '').casefold()
    return any(re.search(r'(?<![a-z])' + re.escape(n.casefold()) + r'(?![a-z])', value) for n in names)


def select_for_retailer(brochures, names, postcodes, today=None, exclude=None):
    """Prospekte eines Händlers für den eigenen Ort, aktuell oder kommend, ohne Sonderprospekte."""
    from .abruf import flyer_relevant
    today = today or datetime.date.today()
    out = []
    for b in brochures:
        if not names_match(names, b['haendler']):
            continue
        if postcodes and b.get('plz') and b['plz'] not in postcodes:
            continue
        end = _date(b.get('gueltig_bis'))
        if end and end < today:
            continue
        if not flyer_relevant(b.get('titel'), b.get('url'), exclude=exclude):
            continue
        out.append(b)
    return out


def expected_check(expected, archived, names):
    """Vergleicht die Soll-Liste (kaufDA) mit den tatsächlich geladenen Prospekten eines Händlers."""
    soll = sorted((b['seiten'] or 0) for b in expected if names_match(names, b['haendler']))
    ist = sorted((b.get('seiten') or 0) for b in archived)
    missing = list(soll)
    for n in ist:
        if n in missing:
            missing.remove(n)
    return {'soll_seiten': soll, 'ist_seiten': ist, 'fehlend': missing}
