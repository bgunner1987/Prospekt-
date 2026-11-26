"""Wöchentliche, selbstständige Prospektbeschaffung mit Archiv und Seiten-Fingerabdrücken.

Ablauf je Aufruf (per Timer täglich Mo–Sa, damit spät veröffentlichte Prospekte wie
REWE ebenfalls erfasst werden):

1. Für jeden aktiven Händler aus quellen.json die Startseiten abrufen (abruf.discover).
2. Jedes gefundene PDF prüfen (lesbar, unverschlüsselt, Mindestseiten, Händlerwort im
   Text sofern Text vorhanden) und nach SHA-256 im Archiv ablegen. Bekannte Prüfsummen
   werden nicht erneut verarbeitet.
3. Jede Seite erhält einen Fingerabdruck (normierter PDF-Text + 64-Bit-Bild-Hash).
   Seiten, die einer bereits verarbeiteten Seite desselben Händlers entsprechen,
   werden als "unverändert" markiert und nicht erneut erkannt.
4. Neue Seiten werden als Auftrag (auftraege/<id>.json) für die Erkennung abgelegt.

Aufruf: python3 -m beschaffung.woche --zustand <ordner> [--quellen <json>] [--nur PENNY,REWE]
Ergebnis und Protokoll: <zustand>/archiv/letzter-abruf.json
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'beschaffung'

from .abruf import Fetcher, FetchError, discover, images_to_pdf, MAX_PDF_BYTES  # noqa: E402

HERE = Path(__file__).resolve().parent
DATE = re.compile(r'(\d{1,2})\.(\d{1,2})\.(\d{2,4})?')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    with os.fdopen(fd, 'w') as f:
        json.dump(value, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(name, path)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, ValueError):
        return default


def week_id(today=None):
    today = today or datetime.date.today()
    year, week, _ = today.isocalendar()
    return f'{year}-KW{week:02d}'


def validity(text, today=None):
    """Gültigkeit aus 'gültig vom 24.11. bis 29.11.2026' o. ä.; sonst (None, None)."""
    today = today or datetime.date.today()
    m = re.search(r'(?:gültig|gilt|angebote)\D{0,25}?(\d{1,2}\.\d{1,2}\.(?:\d{2,4})?)\s*(?:bis|-|–)\s*(?:[A-Za-zÄÖÜäöüß]+\.?,?\s*)?(\d{1,2}\.\d{1,2}\.(?:\d{2,4})?)', text, re.I)
    if not m:
        return None, None

    def parse(value, fallback_year):
        d = DATE.match(value)
        year = int(d[3]) if d[3] else fallback_year
        year += 2000 if year < 100 else 0
        try:
            return datetime.date(year, int(d[2]), int(d[1]))
        except ValueError:
            return None
    end = parse(m[2], today.year)
    start = parse(m[1], end.year if end else today.year)
    if start and end and start > end:
        start = start.replace(year=start.year - 1)
    return (start.isoformat() if start else None), (end.isoformat() if end else None)


# Preise wie 1.89, 2,29, -.99, 5.- ; kein Datum (24.11. / 24.11.2026) und keine Versionsnummern.
PRICE_TOKEN = re.compile(r'(?<![\d.,])(?:\d{1,3}|[-–])\s?[.,]\s?(?:\d{2}|[-–])(?![\d.])')


def count_prices(texts):
    """Anzahl gedruckter Preisangaben (inkl. Grundpreise) in Texten einer Seite."""
    return sum(len(PRICE_TOKEN.findall(t)) for t in texts if isinstance(t, str))


PREFER_PAGE = re.compile(r'aktionsprospekt|wochenangebot|filialangebot|angebote-ab|aktuell|kw[-_ ]?\d{1,2}|cw\d{1,2}|handzettel', re.I)


def image_size(raw):
    """(Breite, Höhe) eines Bildes oder None."""
    import io
    from PIL import Image
    try:
        with Image.open(io.BytesIO(raw)) as im:
            return im.size
    except Exception:
        return None


def dhash(image):
    """64-Bit-Differenz-Hash einer Seitenansicht (robust gegen Neukodierung)."""
    small = image.convert('L').resize((9, 8))
    px = list(small.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return f'{bits:016x}'


def hamming(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count('1')


def text_key(text):
    value = re.sub(r'\s+', ' ', text.casefold()).strip()
    return sha(value.encode()) if len(value) >= 40 else None


def fingerprints(fitz, raw):
    from PIL import Image
    out = []
    with fitz.open(stream=raw, filetype='pdf') as doc:
        for index, page in enumerate(doc, 1):
            scale = 160 / max(1, page.rect.width)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            image = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            text = page.get_text()
            out.append({'page': index, 'dhash': dhash(image), 'text_sha': text_key(text), 'text_chars': len(text),
                        'preise_text': count_prices([text])})
    return out


def check_pdf(fitz, raw, source):
    """Prüft ein PDF als vollständigen Prospekt; liefert Metadaten oder Grund der Ablehnung."""
    if raw[:5] != b'%PDF-' or len(raw) > MAX_PDF_BYTES:
        return None, 'kein PDF oder zu groß'
    try:
        with fitz.open(stream=raw, filetype='pdf') as doc:
            if doc.needs_pass:
                return None, 'verschlüsselt'
            pages = len(doc)
            texts = [doc[i].get_text() for i in range(min(pages, 10))]
            text = ' '.join(texts[:4])
    except Exception as exc:
        return None, 'nicht lesbar: ' + str(exc)[:120]
    if pages < source.get('min_seiten', 4):
        return None, f'nur {pages} Seiten'
    words = source.get('erkennung', [])
    has_text = len(text.strip()) >= 200
    if words and has_text and not any(w.casefold() in text.casefold() for w in words):
        return None, 'Händlername nicht im Prospekttext'
    from .einordnung import classify, acceptable
    kind = classify(texts)
    if kind['art'] == 'sonderprospekt':
        return None, f"Sonderprospekt laut Inhalt (Reise/Tarif/Spielwaren: {kind['sonder']} Begriffe, Lebensmittel: {kind['lebensmittel']})"
    if not acceptable(kind):
        return None, f"kein Lebensmittel-Wochenprospekt laut Inhalt (Lebensmittelbegriffe {kind['lebensmittel']}, Grundpreise {kind['grundpreise']})"
    start, end = validity(text)
    return {'pages': pages, 'valid_from': start, 'valid_to': end, 'text_checked': has_text and bool(words), 'art': kind}, None


def run(state, sources_path=None, only=None, fitz=None, fetcher_factory=None, today=None, log=print):
    import fcntl
    state = Path(state)
    (state / 'archiv').mkdir(parents=True, exist_ok=True)
    # Zeitplan und Hauptlauf können gleichzeitig abrufen; das Archiv hat nur einen Schreiber.
    with (state / 'archiv' / '.abruf.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _run(state, sources_path, only, fitz, fetcher_factory, today, log)


def load_config(state, sources_path=None):
    """Paketkonfiguration plus eigene Ergänzungen aus <zustand>/quellen-eigene.json.

    Die Programmdateien sind per Prüfsumme geschützt. Eigene Startadressen (z. B. die
    Handzettel-Seite eines bestimmten Markts) gehören deshalb in den Zustandsordner:
      {"haendler": {"EDEKA": {"start": ["https://…"], "hosts": ["…"]}, "NETTO": {"aktiv": true}}}
    Eigene Startadressen werden zuerst versucht; Hosts werden ergänzt.
    """
    config = read_json(sources_path or HERE / 'quellen.json')
    own = read_json(Path(state) / 'quellen-eigene.json', {}) or {}
    for retailer, extra in (own.get('haendler') or {}).items():
        if not isinstance(extra, dict):
            continue
        base = config['haendler'].setdefault(retailer, {'aktiv': True, 'start': [], 'hosts': [], 'erkennung': [retailer.lower()]})
        if extra.get('start'):
            base['start'] = list(dict.fromkeys(list(extra['start']) + base.get('start', [])))
        if extra.get('hosts'):
            base['hosts'] = list(dict.fromkeys(base.get('hosts', []) + list(extra['hosts'])))
        for key in ('aktiv', 'erkennung', 'min_seiten', 'max_anfragen', 'tiefe'):
            if key in extra:
                base[key] = extra[key]
    if isinstance(own.get('webangebote'), dict):
        config['webangebote'] = dict(config.get('webangebote') or {}, **own['webangebote'])
    if own.get('viewer_hosts'):
        config['viewer_hosts'] = list(dict.fromkeys(config.get('viewer_hosts', []) + list(own['viewer_hosts'])))
    return config


def _run(state, sources_path, only, fitz, fetcher_factory, today, log):
    archive = state / 'archiv'
    config = load_config(state, sources_path)
    if fitz is None:
        # Dieselbe private PDF-Laufzeit wie der Hauptlauf (wird bei Bedarf installiert).
        from quellen import _fitz
        fitz = _fitz(HERE.parent, state, None)
    index = read_json(archive / 'index.json', {'pdfs': {}, 'pages': []})
    week = week_id(today)
    report = {'woche': week, 'zeit': time.time(), 'haendler': {}, 'neue_pdfs': [], 'neue_seiten': 0, 'unveraenderte_seiten': 0}
    job_pages = []
    for retailer, source in config['haendler'].items():
        if not source.get('aktiv', True) or (only and retailer not in only):
            continue
        entry = {'status': 'keine_quelle', 'pdfs': [], 'abgelehnt': [], 'fehler': []}
        report['haendler'][retailer] = entry
        hosts = list(dict.fromkeys(source.get('hosts', []) + config.get('viewer_hosts', [])))
        fetcher = (fetcher_factory or Fetcher)(hosts, max_requests=source.get('max_anfragen', 30))
        try:
            found = discover(source, fetcher, max_depth=source.get('tiefe', 2))
        except FetchError as exc:
            entry['fehler'].append(str(exc))
            continue
        entry['abrufe'] = fetcher.log
        entry['fehler'] += found['errors']
        entry['kandidaten'] = found.get('kandidaten', {})
        entry['fremde_hosts'] = found.get('fremde_hosts', {})
        from .abruf import flyer_relevant
        exclude = re.compile(source['ausschluss'], re.I) if source.get('ausschluss') else None
        entry['api_versuche'] = found.get('api', [])
        # Kandidat: (adresse, pdf-bytes, prospektseite, zusatz). Sonderprospekte werden verworfen.
        candidates = []
        for url, raw, page in found['pdfs']:
            if flyer_relevant(url, page, exclude=exclude):
                candidates.append((url, raw, page, {}))
            else:
                entry['abgelehnt'].append({'url': url, 'sha256': sha(raw), 'grund': 'Sonderprospekt (Ausschlussliste)'})
        # Seitenbildfolgen, wenn kein PDF vorliegt: nur hochaufgelöste Seiten, bis zu max_prospekte Prospekte.
        min_height = source.get('min_bildhoehe', 1200)
        sequences = [q for q in found['sequences'] if flyer_relevant(q['page'], *q['images'][:1], exclude=exclude)]
        sequences.sort(key=lambda q: (-bool(PREFER_PAGE.search(q['page'])), -len(q['images'])))
        used_pages = set()
        while not candidates and sequences or (sequences and len(candidates) < source.get('max_prospekte', 3) and all(c[3].get('bildfolge') for c in candidates)):
            best = sequences.pop(0)
            if best['page'] in used_pages:
                continue
            images = []
            wanted = best['images'][:source.get('max_bildseiten', 80)]
            # Seitenbilder haben ein eigenes Anfragebudget (die Linksuche hat ihres ggf. verbraucht).
            fetcher.max_requests = max(fetcher.max_requests, fetcher.requests + len(wanted))
            for url in wanted:
                try:
                    data, _, _ = fetcher.get(url, 25 * 1024 ** 2)
                except FetchError as exc:
                    entry['fehler'].append({'url': url, 'error': str(exc)})
                    images = []
                    break
                if not images:
                    size = image_size(data)
                    if not size or max(size) < min_height:
                        entry['abgelehnt'].append({'url': url, 'sha256': sha(data), 'grund': f'Bildfolge zu klein ({size}), mindestens {min_height} px'})
                        break
                images.append(data)
            if len(images) >= source.get('min_seiten', 4):
                used_pages.add(best['page'])
                height = max(image_size(images[0]))
                # Identität der Bildfolge aus den Originalbildern, nicht aus dem erzeugten PDF.
                identity = sha(''.join(sha(raw) for raw in images).encode())
                if identity in index.get('sequences', {}):
                    known = index['sequences'][identity]
                    entry['pdfs'].append({'url': 'bilder:' + best['images'][0], 'sha256': known, 'status': 'bekannt', 'prospekt_url': best['page']})
                    entry['status'] = 'bekannt'
                    continue
                pdf = images_to_pdf(images)
                index.setdefault('sequences', {})[identity] = sha(pdf)
                candidates.append(('bilder:' + best['images'][0], pdf, best['page'], {'bildfolge': True, 'bildhoehe': height}))
                entry.setdefault('bildfolgen', []).append({'seiten': len(images), 'erste_url': best['images'][0], 'prospekt_url': best['page'], 'bildhoehe': height})
                for i, raw in enumerate(images, 1):
                    path = archive / 'bilder' / retailer / f'{sha(images[0])[:12]}-{i:03d}.jpg'
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
        for url, raw, flyer_page, extra in candidates:
            digest = sha(raw)
            if digest in index['pdfs']:
                entry['pdfs'].append({'url': url, 'sha256': digest, 'status': 'bekannt', 'prospekt_url': flyer_page})
                entry['status'] = 'bekannt'
                continue
            meta, reason = check_pdf(fitz, raw, source)
            if meta is None:
                entry['abgelehnt'].append({'url': url, 'sha256': digest, 'grund': reason})
                continue
            path = archive / week / retailer / (digest[:16] + '.pdf')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            prints = fingerprints(fitz, raw)
            pages_new = 0
            for fp in prints:
                previous = _same_page(index['pages'], retailer, fp, exclude_pdf=digest)
                record = dict(fp, retailer=retailer, pdf_sha256=digest, week=week, unchanged_from=previous)
                index['pages'].append(record)
                if previous:
                    report['unveraenderte_seiten'] += 1
                else:
                    pages_new += 1
                    job_pages.append(dict({'retailer': retailer, 'pdf_sha256': digest, 'pdf_path': str(path), 'pdf_page_1based': fp['page'],
                                           'valid_from': meta['valid_from'], 'valid_to': meta['valid_to'], 'source_url': url,
                                           'prospekt_url': flyer_page}, **({'bildhoehe': extra['bildhoehe']} if 'bildhoehe' in extra else {})))
            item = dict(meta, url=url, sha256=digest, path=str(path), week=week, retailer=retailer, fetched=time.time(), new_pages=pages_new,
                        prospekt_url=flyer_page, **extra)
            index['pdfs'][digest] = item
            entry['pdfs'].append(dict(item, status='neu'))
            entry['status'] = 'neu'
            report['neue_pdfs'].append(digest)
            report['neue_seiten'] += pages_new
            log(f'{retailer}: neuer Prospekt {meta["pages"]} Seiten, {pages_new} neue Seiten ({url[:80]})')
        if entry['status'] == 'keine_quelle':
            log(f'{retailer}: kein verwendbarer Prospekt gefunden ({len(entry["fehler"])} Fehler, {len(entry["abgelehnt"])} abgelehnt)')
        if source.get('angebotsseiten') and (config.get('webangebote') or {}).get('aktiv'):
            # Zweite, unabhängige Quelle: Angebotsliste der Händler-Webseite direkt in die Datenbank.
            from .angebotsliste import collect
            web_fetcher = (fetcher_factory or Fetcher)(hosts, max_requests=source.get('max_angebotsanfragen', 80))
            try:
                offers, web = collect(source, web_fetcher, max_pages=source.get('max_angebotsseiten', 60))
                import datenbank
                datenbank.import_web_offers(state, retailer, offers, week=week)
                entry['webangebote'] = web
                log(f'{retailer}: {len(offers)} Angebote von der Händler-Webseite ({len(web["seiten"])} Seiten)')
            except Exception as exc:
                entry['webangebote'] = {'fehler': [{'fehler': str(exc)[:200]}], 'seiten': [], 'angebote': 0}
    write_json(archive / 'index.json', index)
    if job_pages:
        job_id = week + '-' + sha(json.dumps(job_pages, sort_keys=True).encode())[:10]
        write_json(state / 'auftraege' / (job_id + '.json'), {'id': job_id, 'woche': week, 'seiten': job_pages, 'erstellt': time.time()})
        report['auftrag'] = job_id
    write_json(archive / 'letzter-abruf.json', report)
    history = read_json(archive / 'abrufprotokoll.json', [])
    history.append({k: report[k] for k in ('woche', 'zeit', 'neue_seiten', 'unveraenderte_seiten')} | {'auftrag': report.get('auftrag'),
                    'haendler': {r: e['status'] for r, e in report['haendler'].items()}})
    write_json(archive / 'abrufprotokoll.json', history[-200:])
    return report


def _same_page(pages, retailer, fp, exclude_pdf=None):
    for old in reversed(pages):
        if old['retailer'] != retailer or old.get('unchanged_from') or old['pdf_sha256'] == exclude_pdf:
            continue
        same_text = fp['text_sha'] and fp['text_sha'] == old.get('text_sha')
        close = hamming(fp['dhash'], old['dhash']) <= 3
        if same_text and close or (not fp['text_sha'] and not old.get('text_sha') and hamming(fp['dhash'], old['dhash']) == 0):
            return {'pdf_sha256': old['pdf_sha256'], 'page': old['page'], 'week': old['week']}
    return None


def spread_order(n):
    """Prüfreihenfolge, die einen Prospekt gleichmäßig abdeckt (Mitte, Viertel, Achtel, ...)."""
    order, seen, denominator = [], set(), 2
    while len(order) < n:
        for numerator in range(1, denominator, 2):
            index = min(n - 1, int(numerator * n / denominator))
            if index not in seen:
                seen.add(index)
                order.append(index)
        denominator *= 2
        if denominator > 4 * max(1, n):
            order += [i for i in range(n) if i not in seen]
            break
    return order


MIN_PRICES = 4


def select(job, mode='alle', per_retailer=3, done=(), density=None, min_prices=MIN_PRICES, log=None):
    """Seitenauswahl für einen Erkennungslauf: alle neuen Seiten oder Stichprobe je Händler.

    Mit `density(page) -> Anzahl gedruckter Preise` werden Seiten ohne Angebote
    (Titel, Rezepte, Marken-, Coupon- oder Serviceseiten) übersprungen. Die Dichte wird
    nur so lange ermittelt, bis je Händler genug Angebotsseiten gefunden sind.
    """
    done = set(done)
    pages = [p for p in job['seiten'] if (p['pdf_sha256'], p['pdf_page_1based']) not in done]
    if mode == 'alle':
        if density is None:
            return pages
        kept, skipped = [], []
        for page in pages:
            count = density(page)
            if count is not None and count >= min_prices:
                kept.append(dict(page, preise_auf_seite=count))
            else:
                skipped.append((page['retailer'], page['pdf_page_1based'], count))
        if log:
            for retailer in sorted({p['retailer'] for p in pages}):
                own = [s for s in skipped if s[0] == retailer]
                log(f"{retailer}: {sum(p['retailer'] == retailer for p in kept)} Angebotsseiten, {len(own)} Seiten ohne Angebote übersprungen "
                    f"({', '.join(f'S.{n}: {c}' for _, n, c in sorted(own)[:12])})")
        return kept
    chosen = []
    for retailer in sorted({p['retailer'] for p in pages}):
        own = sorted((p for p in pages if p['retailer'] == retailer), key=lambda p: (p['pdf_sha256'], p['pdf_page_1based']))
        if density is None:
            # Titelseite (Seite 1) enthält meist kaum Einzelpreise; Stichprobe beginnt dahinter.
            if own and own[0]['pdf_page_1based'] == 1 and len(own) > per_retailer + 1:
                own = own[1:]
            if len(own) <= per_retailer:
                chosen += own
                continue
            picks = sorted({round((i + 1) * len(own) / (per_retailer + 1)) - 1 for i in range(per_retailer)})
            chosen += [own[i] for i in picks]
            continue
        found, skipped = [], []
        for index in spread_order(len(own)):
            page = own[index]
            count = density(page)
            if count is not None and count >= min_prices:
                found.append(dict(page, preise_auf_seite=count))
                if len(found) == per_retailer:
                    break
            else:
                skipped.append((page['pdf_page_1based'], count))
        if log:
            log(f"{retailer}: {len(found)} Angebotsseiten gewählt, {len(skipped)} Seiten ohne Angebote übersprungen "
                f"({', '.join(f'S.{n}: {c}' for n, c in sorted(skipped)[:12])})")
        chosen += sorted(found, key=lambda p: (p['pdf_sha256'], p['pdf_page_1based']))
    return chosen


def summary(state):
    """Lesbare Zusammenfassung des letzten Abrufs (zum Kopieren in den Chat)."""
    report = read_json(Path(state) / 'archiv' / 'letzter-abruf.json')
    if not report:
        return 'Noch kein Abruf protokolliert.'
    out = [f"Abruf {report['woche']} · neue Seiten {report['neue_seiten']} · unverändert {report['unveraenderte_seiten']}"]
    for retailer, e in report['haendler'].items():
        out.append(f"== {retailer}: {e['status']}")
        for a in e.get('abrufe', [])[:14]:
            out.append(f"   {a.get('status')} {a.get('server', '')} {a.get('url', '')[:110]} {a.get('error', '')[:60]}".rstrip())
        if len(e.get('abrufe', [])) > 14:
            out.append(f"   … {len(e['abrufe']) - 14} weitere Anfragen")
        for url in e.get('api_versuche', [])[:4]:
            out.append(f"   Datenschnittstelle: {url[:120]}")
        shown = 0
        for url, k in e.get('kandidaten', {}).items():
            if not (k['links'] or k['pdfs'] or k['bildfolgen']) or shown >= 5:
                continue
            shown += 1
            out.append(f"   Seite {url[:100]}: PDFs {len(k['pdfs'])}, Bildfolgen {k['bildfolgen']}")
            for link in (k['pdfs'] + k['links'])[:6]:
                out.append(f"      -> {link[:120]}")
        for host, url in list(e.get('fremde_hosts', {}).items())[:8]:
            out.append(f"   übersprungener fremder Host: {host} ({url[:100]})")
        for b in e.get('bildfolgen', [])[:3]:
            out.append(f"   Bildfolge: {b['seiten']} Seiten, {b['bildhoehe']} px, aus {b['prospekt_url'][:90]}")
        for r in e.get('abgelehnt', [])[:6]:
            out.append(f"   abgelehnt: {r['grund']} ({r['url'][:90]})")
        for p in e.get('pdfs', [])[:4]:
            out.append(f"   Prospekt {p.get('status')}: {p.get('pages', '?')} Seiten {p.get('valid_from')}–{p.get('valid_to')} {(p.get('prospekt_url') or p.get('url', ''))[:90]}")
        web = e.get('webangebote')
        if web:
            out.append(f"   Webseiten-Angebote: {web.get('angebote', 0)} aus {len(web.get('seiten', []))} Seiten")
            for page in web.get('seiten', [])[:6]:
                out.append(f"      {page['angebote']:>4} {','.join(page['methoden']) or '-'} {page['url'][:100]}")
            for f in web.get('fehler', [])[:3]:
                out.append(f"      Fehler: {f.get('url', '')[:80]} {f.get('fehler', '')[:80]}")
            for example in web.get('beispiele', [])[:5]:
                out.append(f"      z. B. {example}")
    return '\n'.join(out)


def main():
    ap = argparse.ArgumentParser(description='Prospekte selbstständig abrufen und archivieren')
    ap.add_argument('--zustand', required=True)
    ap.add_argument('--quellen')
    ap.add_argument('--nur')
    ap.add_argument('--bericht', action='store_true', help='nur den letzten Abruf zusammenfassen')
    args = ap.parse_args()
    if args.bericht:
        print(summary(args.zustand))
        return
    report = run(args.zustand, args.quellen, set(args.nur.split(',')) if args.nur else None)
    print(summary(args.zustand))


if __name__ == '__main__':
    main()
