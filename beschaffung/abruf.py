"""Händlerunabhängiger Prospektabruf: Startseiten -> Prospekt-PDF oder Seitenbilder.

Jede Quelle wird über `beschaffung/quellen.json` beschrieben (Startadressen, erlaubte
Hosts, Erkennungswörter). Die Abruflogik selbst ist generisch:

1. Startseite laden (HTML oder JSON).
2. Kandidaten sammeln: direkte PDF-Links, in Skripten/JSON eingebettete PDF-Adressen,
   Viewer-/Prospektseiten (Wörter wie prospekt, handzettel, flyer, leaflet, katalog)
   und Listen von Seitenbildern in JSON-Antworten.
3. Begrenzte Breitensuche (Tiefe, Anfragen, Bytes) nur über erlaubte HTTPS-Hosts.
4. Ein PDF zählt, wenn es lesbar, unverschlüsselt und mehrseitig ist. Seitenbildfolgen
   werden zu einem PDF gebündelt; die Originalbilder werden unverändert mitgespeichert.

Es werden keine Zugangsdaten verwendet und keine Bezahlschranken umgangen.
"""
import html
import ipaddress
import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

USER_AGENT = 'Mozilla/5.0 (X11; Linux aarch64) Angebotsfinder/0.6 (privater Haushalt; Prospektarchiv)'
MAX_PDF_BYTES = 160 * 1024 ** 2
MAX_PAGE_BYTES = 6 * 1024 ** 2
KEYWORDS = re.compile(r'prospekt|handzettel|flyer|leaflet|bl(?:ae|ä)tter|katalog|angebote|magazin|wochen', re.I)
PDF_URL = re.compile(r'https?:(?:\\?/){2}[^\s"\'<>]+?\.pdf(?:\?[^\s"\'<>]*)?', re.I)
IMAGE_URL = re.compile(r'\.(?:jpe?g|png|webp)(?:\?|$)', re.I)


class FetchError(RuntimeError):
    pass


def check_https(url, allowed_hosts=None):
    value = urlsplit(url)
    if value.scheme != 'https' or not value.hostname or value.username or value.password:
        raise FetchError('Nur öffentliche HTTPS-Adressen: ' + url[:120])
    host = value.hostname.casefold()
    if host in ('localhost',) or host.endswith(('.local', '.localhost', '.internal', '.lan', '.fritz.box')):
        raise FetchError('Lokale Adresse ist keine Prospektquelle')
    try:
        if not ipaddress.ip_address(host).is_global:
            raise FetchError('Private Netzwerkadresse ist keine Prospektquelle')
    except ValueError:
        pass
    if allowed_hosts is not None and not any(host == h or host.endswith('.' + h) for h in allowed_hosts):
        raise FetchError('Host nicht für diesen Händler freigegeben: ' + host)
    return url


class Fetcher:
    """HTTP mit festen Grenzen; zählt Anfragen und protokolliert jedes Ergebnis."""

    def __init__(self, allowed_hosts, max_requests=30, timeout=30, opener=None, sleep=1.0, verify=check_https):
        self.allowed = allowed_hosts
        self.max_requests = max_requests
        self.timeout = timeout
        self.requests = 0
        self.log = []
        self.sleep = sleep
        self.verify = verify
        allowed = self.allowed
        verify_fn = verify

        class Redirect(HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                verify_fn(newurl, allowed)
                return super().redirect_request(req, fp, code, msg, headers, newurl)

        self.opener = opener or build_opener(Redirect())

    def get(self, url, limit=MAX_PAGE_BYTES):
        self.verify(url, self.allowed)
        if self.requests >= self.max_requests:
            raise FetchError('Anfragebudget erschöpft')
        self.requests += 1
        if self.requests > 1 and self.sleep:
            time.sleep(self.sleep)
        started = time.monotonic()
        entry = {'url': url, 'status': None, 'bytes': 0, 'type': None}
        try:
            request = Request(url, headers={'User-Agent': USER_AGENT, 'Accept': '*/*', 'Accept-Language': 'de-DE,de;q=0.9'})
            with self.opener.open(request, timeout=self.timeout) as response:
                final = response.geturl()
                self.verify(final, self.allowed)
                entry.update(status=getattr(response, 'status', 200), final=final,
                             type=response.headers.get('Content-Type', ''))
                declared = int(response.headers.get('Content-Length') or 0)
                if declared > limit:
                    raise FetchError('Antwort zu groß')
                chunks, size = [], 0
                while True:
                    block = response.read(256 * 1024)
                    if not block:
                        break
                    size += len(block)
                    if size > limit or time.monotonic() - started > 120:
                        raise FetchError('Größen- oder Zeitlimit überschritten')
                    chunks.append(block)
                entry['bytes'] = size
                return b''.join(chunks), final, entry['type'] or ''
        except FetchError as exc:
            entry['error'] = str(exc)
            raise
        except Exception as exc:  # Netzfehler, HTTP-Fehler, Zeitüberschreitung
            entry['error'] = type(exc).__name__ + ': ' + str(exc)[:200]
            if getattr(exc, 'code', None):
                # HTTP-Status und Server für die Diagnose (z. B. 403 durch eine Zugriffssperre).
                entry['status'] = exc.code
                headers = getattr(exc, 'headers', None) or {}
                entry['server'] = (headers.get('Server') or '')[:60]
            raise FetchError(entry['error']) from exc
        finally:
            entry['seconds'] = round(time.monotonic() - started, 2)
            self.log.append(entry)


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self._anchor = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in ('img', 'source', 'picture') and self._anchor is not None:
            # Teaserbild im Link ("prospekt_KW_48.png", alt="Zum Prospekt") beschreibt den Link.
            value, context = self.links[self._anchor]
            extra = ' '.join(str(values.get(k) or '') for k in ('src', 'srcset', 'alt', 'title'))
            self.links[self._anchor] = (value, (context + ' ' + extra)[:600])
            return
        for key, value in values.items():
            if not value:
                continue
            if key in ('href', 'src', 'data', 'content') or key.startswith('data-'):
                self.links.append((value, ' '.join(str(v) for v in values.values() if v)[:300]))
        if tag == 'a':
            self._anchor = len(self.links) - 1 if values.get('href') else None

    def handle_data(self, data):
        if self._anchor is not None and data.strip():
            value, context = self.links[self._anchor]
            self.links[self._anchor] = (value, (context + ' ' + data.strip())[:400])

    def handle_endtag(self, tag):
        if tag == 'a':
            self._anchor = None


STRONG = re.compile(r'prospekt|handzettel|flyer|leaflet|bl(?:ae|ä)tter|katalog|beilage', re.I)
WEAK = re.compile(r'angebot|magazin|wochen|aktuell', re.I)
AVOID = re.compile(r'login|konto|account|karriere|jobs?\b|newsletter|rezept|impressum|datenschutz|kontakt|cookie|app-?store|play\.google', re.I)
# Lebensmittel-Wochenprospekte bevorzugen, Sonderprospekte ohne Haushaltsbezug ausschließen.
PREFER = re.compile(r'aktionsprospekt|wochenangebot|filialangebot|angebote-ab|aktuell|kw[-_ ]?\d{1,2}|cw\d{1,2}|handzettel|wochenprospekt', re.I)
EXCLUDE = re.compile(r'reisen|urlaub|talk|tarif|connect|mobilfunk|multimedia|spielwaren|plus-vorteile|fotoservice|'
                     r'blumenversand|weinversand|moebel|möbel|kueche|küche', re.I)
ASSET = re.compile(r'\.(?:js|mjs|css|png|jpe?g|gif|svg|webp|avif|woff2?|ttf|otf|ico|mp4|webm|map)(?:$|[?#])', re.I)


def looks_like_url(value):
    """Nur echte Adressen, keine Bildbeschreibungen, Element-IDs oder Schalterwerte."""
    if not value or len(value) > 2000 or re.search(r'[\s\x00-\x1f<>"{}|\\^`]', value):
        return False
    if re.match(r'(?:https?:)?//|/|\./|\.\./', value):
        return True
    return '/' in value or bool(re.search(r'\.(?:pdf|html?|jsp|php|aspx?|json)(?:$|[?#])', value, re.I))


def link_score(url, context='', exclude=None):
    """Relevanz eines Links für die Prospektsuche (0 = nicht folgen)."""
    if AVOID.search(url) or ASSET.search(url) or EXCLUDE.search(url) or (exclude and exclude.search(url)):
        return 0
    score = 3 * bool(STRONG.search(url)) + 2 * bool(STRONG.search(context)) + bool(WEAK.search(url)) + .5 * bool(WEAK.search(context))
    if score and (PREFER.search(url) or PREFER.search(context)):
        score += 2
    return score


def flyer_relevant(*urls, exclude=None):
    """False für Sonderprospekte (Reisen, Tarife, Spielwaren, ...)."""
    return not any(u and (EXCLUDE.search(u) or (exclude and exclude.search(u))) for u in urls)


def _clean(value):
    return html.unescape(value).replace('\\/', '/').replace('\\u002F', '/').strip()


def extract(raw, base, content_type='', exclude=None):
    """Liefert (pdf_urls, follow_urls, image_sequences) aus HTML oder JSON."""
    text = raw.decode('utf-8', errors='replace')
    pdfs, follow, sequences = [], [], []

    def add(target, value):
        if value not in target:
            target.append(value)

    for m in PDF_URL.finditer(text):
        add(pdfs, _clean(m[0]))
    data = None
    if 'json' in content_type or text.lstrip()[:1] in '{[':
        try:
            data = json.loads(text)
        except ValueError:
            data = None
    if data is not None:
        _walk_json(data, base, pdfs, follow, sequences)
    else:
        parser = _Links()
        try:
            parser.feed(text)
        except Exception:
            pass
        scored = {}
        for value, context in parser.links:
            value = _clean(value)
            if value.startswith(('javascript:', 'mailto:', 'tel:', '#', 'data:')) or not looks_like_url(value):
                continue
            url = urljoin(base, value).split('#')[0]
            if re.search(r'\.pdf(?:$|[?#])', url, re.I):
                add(pdfs, url)
                continue
            score = link_score(url, context, exclude)
            if score > 0:
                scored[url] = max(score, scored.get(url, 0))
        for url in sorted(scored, key=lambda u: (-scored[u], len(u))):
            add(follow, url)
        # Eingebettete JSON-Zustände (z. B. __NEXT_DATA__) mit Viewer-Adressen.
        for m in re.finditer(r'<script[^>]*type=["\']application/(?:ld\+)?json["\'][^>]*>(.*?)</script>', text, re.S | re.I):
            try:
                _walk_json(json.loads(m[1]), base, pdfs, follow, sequences)
            except ValueError:
                continue
    return pdfs, follow, sequences


def image_key_rank(key):
    k = key.casefold()
    if any(w in k for w in ('zoom', 'large', 'hires', 'highres', 'original', 'full', 'big')):
        return 0
    if any(w in k for w in ('thumb', 'small', 'preview', 'tiny', 'icon')):
        return 2
    return 1


def _walk_json(node, base, pdfs, follow, sequences, key=''):
    if isinstance(node, dict):
        for k, v in node.items():
            _walk_json(v, base, pdfs, follow, sequences, str(k))
    elif isinstance(node, list):
        urls = [_clean(v) for v in node if isinstance(v, str) and IMAGE_URL.search(v)]
        if len(urls) >= 2:
            sequences.append([urljoin(base, u) for u in urls])
        objects = [v for v in node if isinstance(v, dict)]
        if len(objects) >= 2:
            # Seitenlisten wie [{"image": "...", "thumb": "...", "number": 1}, ...]:
            # je Bildfeld eine Folge, hochauflösende Felder zuerst, Vorschaubilder zuletzt.
            keys = sorted({k for o in objects for k, v in o.items() if isinstance(v, str) and IMAGE_URL.search(v)}, key=image_key_rank)
            for k in keys:
                images = [urljoin(base, _clean(o[k])) for o in objects if isinstance(o.get(k), str) and IMAGE_URL.search(o[k])]
                if len(images) >= 2 and len(images) >= .8 * len(objects):
                    sequences.append(images)
        for v in node:
            _walk_json(v, base, pdfs, follow, sequences, key)
    elif isinstance(node, str):
        value = _clean(node)
        if re.match(r'https?://|/', value) and looks_like_url(value):
            url = urljoin(base, value)
            if re.search(r'\.pdf(?:$|[?#])', url, re.I) or 'pdf' in key.lower() and url.startswith('http'):
                if url not in pdfs:
                    pdfs.append(url)
            elif KEYWORDS.search(url) and not IMAGE_URL.search(url) and url not in follow:
                follow.append(url)


def discover(source, fetcher, max_depth=2):
    """Breitensuche ab den Startadressen einer Quelle.

    Liefert {'pdfs': [(url, bytes, seite)], 'sequences': [{'page', 'images'}], 'visited', 'errors',
    'kandidaten', 'fremde_hosts'}. PDFs werden hier geladen, weil nur ihr Inhalt über die Verwendbarkeit
    entscheidet. `source['api']`: Datenschnittstellen-Vorlagen [{"muster": regex, "url": "…{0}…"}], die
    für jede passende besuchte oder gefundene Adresse zusätzlich abgefragt werden.
    """
    exclude = re.compile(source['ausschluss'], re.I) if source.get('ausschluss') else None
    queue = [(u, 0) for u in source.get('start', [])]
    seen, pdf_seen = set(), set()
    found = {'pdfs': [], 'sequences': [], 'visited': [], 'errors': [], 'kandidaten': {}, 'fremde_hosts': {}, 'api': []}

    def api_targets(url):
        out = []
        for tpl in source.get('api', []):
            m = re.search(tpl['muster'], url)
            if m:
                out.append(tpl['url'].format(*m.groups()))
        return out

    while queue and fetcher.requests < fetcher.max_requests:
        url, depth = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            raw, final, kind = fetcher.get(url)
        except FetchError as exc:
            found['errors'].append({'url': url, 'error': str(exc)})
            continue
        found['visited'].append(final)
        if raw[:5] == b'%PDF-':
            found['pdfs'].append((final, raw, final))
            continue
        pdfs, follow, sequences = extract(raw, final, kind, exclude)
        if b'hasDownloadPdf":true' in raw and b'ipaper' in raw.lower():
            # iPaper-Prospektviewer mit freigegebenem "PDF herunterladen" (z. B. ALDI Nord).
            pdfs.insert(0, urljoin(final if final.endswith('/') else final + '/', 'GetPDF.ashx'))
        found['sequences'] += [{'page': final, 'images': q} for q in sequences]
        if not ASSET.search(final):
            found['kandidaten'][final] = {'pdfs': pdfs[:10], 'links': follow[:15], 'bildfolgen': [len(q) for q in sequences][:5]}
        for pdf in pdfs:
            if pdf in pdf_seen or fetcher.requests >= fetcher.max_requests or not flyer_relevant(pdf, exclude=exclude):
                continue
            pdf_seen.add(pdf)
            try:
                fetcher.verify(pdf, fetcher.allowed)
            except FetchError:
                found['fremde_hosts'].setdefault(urlsplit(pdf).hostname or '?', pdf[:160])
                continue
            try:
                data, pdf_final, _ = fetcher.get(pdf, MAX_PDF_BYTES)
                if data[:5] == b'%PDF-':
                    found['pdfs'].append((pdf_final, data, final))
            except FetchError as exc:
                found['errors'].append({'url': pdf, 'error': str(exc)})
        # Datenschnittstellen zuerst (z. B. Prospekt-JSON mit PDF- und Seitenbildadressen).
        for target in api_targets(final) + [t for link in follow for t in api_targets(link)]:
            if target not in seen and all(target != q for q, _ in queue):
                found['api'].append(target)
                queue.insert(0, (target, depth + 1))
        if depth < max_depth:
            taken = 0
            for nxt in follow:
                if taken >= source.get('max_links', 12):
                    break
                try:
                    fetcher.verify(nxt, fetcher.allowed)
                except FetchError:
                    host = urlsplit(nxt).hostname or '?'
                    found['fremde_hosts'].setdefault(host, nxt[:160])
                    continue
                taken += 1
                if nxt not in seen:
                    queue.append((nxt, depth + 1))
    return found


def images_to_pdf(images, fitz=None):
    """Seitenbilder als PDF bündeln.

    Mit PyMuPDF werden die Original-JPEGs unverändert eingebettet (verlustfrei, ohne sie zu entpacken;
    wichtig für 50+ Seiten à 2200 px auf dem Pi). Ohne PyMuPDF: Pillow (rechnet neu).
    Feste Metadaten: gleiche Bilder ergeben byte-identische PDFs.
    """
    import io
    if fitz is not None:
        from PIL import Image
        with fitz.open() as doc:
            for raw in images:
                with Image.open(io.BytesIO(raw)) as im:
                    width, height = im.size
                page = doc.new_page(width=width * 72 / 150, height=height * 72 / 150)
                page.insert_image(page.rect, stream=raw)
            doc.set_metadata({'producer': 'Angebotsfinder', 'creator': 'Angebotsfinder'})
            return doc.tobytes(garbage=3, deflate=True, no_new_id=True)
    from PIL import Image
    pages = [Image.open(io.BytesIO(raw)).convert('RGB') for raw in images]
    out = io.BytesIO()
    fixed = time.gmtime(946684800)  # 2000-01-01T00:00:00Z
    pages[0].save(out, 'PDF', save_all=True, append_images=pages[1:], resolution=150.0,
                  creationDate=fixed, modDate=fixed, producer='Angebotsfinder')
    return out.getvalue()
