"""Bildmodelle auf einem Rechner mit mehreren Grafikkarten im Heimnetz ("Rig"), über die HTTP-Schnittstelle von Ollama.

Warum: Die Modelle auf dem Jetson (8 GB, Bildteil auf der CPU) treffen nur 70–80 % der Zuordnungen; für die
Zielrichtung 99 % braucht es Modelle der 30- bis 70-Milliarden-Klasse. Das Rig hat 56 GB Grafikspeicher
(2 × 12 + 4 × 8 GB). Ollama verteilt die Schichten eines großen Modells auf alle Karten; über die PCIe-x1-Riser gehen
dabei nur kleine Zwischenergebnisse, nur das einmalige Laden des Modells dauert länger.

Messung (Startblock mit AF_RIG_MESSUNG=1), ohne Handarbeit:
  1. Rig suchen: AF_RIG=<IP oder URL>, sonst Port 11434 im eigenen Heimnetz (/24), ohne den Jetson.
  2. Aufgaben aus allen von Hand geprüften Referenzseiten (pruefstand/rig_referenz.json), die im Prospektarchiv des Pi
     liegen: je Angebot die Auswahlfragen der Bildprüfung (p1, p2, n1) mit 896er-Ausschnitten, bei offenen Zeilen
     zusätzlich freies Lesen des Produktnamens (l1). Von den durch die Rechenprobe bestätigten Zeilen nur jede vierte
     (zur Kalibrierung), mit p1 und n1.
  3. Je Modell (AF_RIG_MODELLE, sonst MODELS): bei Bedarf auf dem Rig laden (/api/pull, kostenlos aus dem
     Ollama-Verzeichnis; danach läuft alles lokal), Fragen stellen, jede Antwort sofort speichern (ein Neustart setzt fort).
  4. Auswertung gegen die Referenz: Treffer je Frage, Regeln ("p1, p2 und n1 bestätigen"), Fehlerquote mit
     95-%-Obergrenze, Paare von Modellen, Korrekturvorschläge. STATE/rig/auswertung.txt und .json (auch in der
     Kurzdiagnose).
An der Wochentabelle ändert die Messung nichts.
"""
import concurrent.futures
import hashlib
import importlib.util
import ipaddress
import json
import math
import os
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import bildpruefung as B

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.9.6'
KEY_VERSION = '0.9.4'  # Schlüssel gespeicherter Antworten: bleibt, solange Fragen und Bilder gleich sind (Messung setzt fort)
PORT = 11434
REFERENCE = ROOT / 'pruefstand' / 'rig_referenz.json'
# Reihenfolge: zuerst die vielversprechenden Modelle, die sicher in 56 GB passen; das 72B-Modell (48,7 GB) danach, weil
# es knapp wird. Größen laut Ollama-Verzeichnis (29.11.2026): qwen3.5:27b 17,4 GB · qwen3-vl:32b-instruct 20,9 GB ·
# gemma4:31b 19,9 GB · qwen2.5vl:72b 48,7 GB · mistral-small3.2:24b 15,2 GB.
MODELS = ('qwen3.5:27b', 'qwen3-vl:32b-instruct', 'gemma4:31b', 'qwen2.5vl:72b', 'mistral-small3.2:24b')
EDGE = 896                # längste Bildkante (auf der Grafikkarte kein Engpass, kleine Schrift bleibt lesbar)
FRAME = 6                 # Rahmenstärke passend zur größeren Kante
# 0.9.28: Jede Antwortmöglichkeit steht im Bild. Bis 0.9.27 nahm der Ausschnitt nur Beschreibungen bis zum Vierfachen der
# Preishöhe auf; bei REWE stehen Preis und Text weiter auseinander, und bei 19 der 54 nicht bestätigten richtigen
# Referenzzeilen fehlte die richtige Beschreibung im Preisbild (bei 17 der richtige Preis im Namensbild).
# Größere Ausschnitte werden dafür nicht unter MIN_ZOOM verkleinert (8-pt-Schrift bleibt rund 16 Bildpunkte hoch),
# höchstens MAX_EDGE Bildpunkte (passt mit der Frage in num_ctx 4096).
MIN_ZOOM = 2.0
MAX_EDGE = 1344
CONFIRMED_SAMPLE = 4      # von den durch die Rechenprobe bestätigten Zeilen jede vierte
TOO_SLOW = 180            # Sekunden je Antwort (Median der ersten zehn): Modell liegt teils auf der CPU -> überspringen
TOO_INVALID = .5          # Anteil ungültiger Antworten (ab 20 Antworten): Modell läuft auf dem Rig nicht -> überspringen
MIN_VRAM = .9             # 0.9.21 (vorher .5): Anteil des Modells im Grafikspeicher, darunter abbrechen (Rest auf der CPU)
JETSON = '192.168.178.210'
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # Heimnetz: nie über einen Proxy


class PullError(RuntimeError):
    """Modell lässt sich nicht auf das Rig laden (Name unbekannt, Speicherplatz, …)."""


class ModelFailure(RuntimeError):
    """Das Rig beantwortet Anfragen an dieses Modell nicht (zu wenig Speicher, Zeitüberschreitung, …)."""


class RigGone(RuntimeError):
    """Rig seit längerer Zeit nicht erreichbar."""


class RigCrash(ModelFailure):
    """Wochenprüfung angehalten: das Modell ist auf dem Rig ausgefallen (llama-server beendet, HTTP 5xx, keine Antwort).
    Liegt nicht an Bild oder Frage; nichts davon ist gespeichert, der nächste Wochenlauf fragt weiter."""


WEEK_RETRY_PAUSE = 60  # Wochenprüfung: so lange nach einem Ausfall warten, bevor dieselbe Frage noch einmal gestellt wird


def transient(fehler):
    """Fehler am Rig statt an Bild oder Frage: HTTP-Fehler außer 400 (21.12.: „llama-server process has terminated:
    error loading model: vk::Queue::s…“, danach „timed out waiting for llama-server to start“) oder dreimal keine Antwort.
    HTTP 400 (Bild abgelehnt) und unlesbare Antworten hängen an der Frage und kämen beim nächsten Mal genauso."""
    text = str(fehler or '')
    return re.match(r'HTTP (?!400\b)\d{3}\b', text) is not None or text.startswith('Dreimal keine Antwort')


def _read(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def _write(path, data):
    B._atomic(path, json.dumps(data, ensure_ascii=False, indent=1))


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def rig_dir(state):
    d = Path(state) / 'rig'
    d.mkdir(parents=True, exist_ok=True)
    return d


def status(state, zustand, text, **extra):
    record = dict(_read(rig_dir(state) / 'status.json', {}) or {}, zustand=zustand, text=text, zeit=time.time(), **extra)
    _write(rig_dir(state) / 'status.json', record)
    print(time.strftime('%H:%M:%S'), text, flush=True)


# ---------------------------------------------------------------- Verbindung zum Rig

def normalize(value):
    value = value.strip().rstrip('/')
    if not re.match(r'^https?://', value):
        value = 'http://' + value
    if not re.search(r':\d+$', value.split('://', 1)[1]):
        value += f':{PORT}'
    return value


def call(url, path, body=None, timeout=30, method=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url + path, data=data, method=method or ('GET' if data is None else 'POST'),
                                 headers={'Content-Type': 'application/json'})
    with _OPENER.open(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}


def probe(url, timeout=1.5):
    try:
        v = call(url, '/api/version', timeout=timeout)
    except Exception:
        return None
    return v.get('version') if isinstance(v, dict) else None


def own_networks():
    """Eigene private IPv4-Netze, höchstens /24 um die eigene Adresse (Heimnetz, schnell abgesucht)."""
    try:
        out = subprocess.run(['ip', '-4', '-o', 'addr', 'show', 'scope', 'global'], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        out = ''
    nets = []
    for ip, prefix in re.findall(r'inet (\d+\.\d+\.\d+\.\d+)/(\d+)', out):
        addr = ipaddress.ip_address(ip)
        if addr.is_private and not addr.is_loopback:
            nets.append((ip, ipaddress.ip_network(f'{ip}/{max(24, int(prefix))}', strict=False)))
    return nets


def discover(exclude=(JETSON,), networks=None, port=PORT, workers=64, timeout=.8):
    networks = own_networks() if networks is None else networks
    own = {ip for ip, _ in networks}
    hosts = sorted({str(h) for _, net in networks for h in net.hosts()} - own - set(exclude), key=ipaddress.ip_address)

    def check(host):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                pass
        except OSError:
            return None
        url = f'http://{host}:{port}'
        version = probe(url, timeout=3)
        return (url, version) if version else None
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        return [r for r in pool.map(check, hosts) if r]


def find_rig(env=None):
    """(url, ollama-version, alle_funde). AF_RIG hat Vorrang; sonst Suche im Heimnetz."""
    env = os.environ if env is None else env
    if env.get('AF_RIG'):
        url = normalize(env['AF_RIG'])
        version = probe(url, timeout=5)
        return (url, version, [(url, version)]) if version else (None, None, [])
    found = discover()
    return (found[0][0], found[0][1], found) if found else (None, None, [])


# ---------------------------------------------------------------- Modelle auf dem Rig

def full_name(name):
    return name if ':' in name else name + ':latest'


def tags(url):
    return {m['name']: m for m in call(url, '/api/tags', timeout=60).get('models', [])}


def pull(url, model, say, attempts=6, pause=60):
    """Lädt ein Modell auf das Rig (Ollama setzt abgebrochene Downloads fort)."""
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url + '/api/pull', data=json.dumps({'model': model, 'stream': True}).encode(),
                                         headers={'Content-Type': 'application/json'})
            last = 0.0
            with _OPENER.open(req, timeout=1800) as r:
                for raw in r:
                    if not raw.strip():
                        continue
                    msg = json.loads(raw)
                    if msg.get('error'):
                        err = str(msg['error'])
                        if 'digest mismatch' in err or 'downloaded again' in err:
                            # 20.12.: qwen3-vl kam beschädigt an; Ollama verwirft die Datei, ein neuer Versuch lädt neu
                            raise ConnectionError('Prüfsumme falsch, Datei wird neu geladen')
                        raise PullError(err[:500])
                    if msg.get('status') == 'success':
                        return
                    if msg.get('total') and time.monotonic() - last > 20:
                        last = time.monotonic()
                        say(f"{model} wird auf das Rig geladen (einmalig, kostenlos): "
                            f"{(msg.get('completed') or 0) / 1e9:.1f} von {msg['total'] / 1e9:.1f} GB")
            raise ConnectionError('Download ohne Abschluss beendet')
        except PullError:
            raise
        except urllib.error.HTTPError as exc:
            raise PullError(f'HTTP {exc.code}: ' + exc.read().decode('utf-8', 'replace')[:400]) from None
        except (OSError, ConnectionError, ValueError) as exc:
            if attempt == attempts - 1:
                raise PullError('Download mehrfach unterbrochen: ' + str(exc)[:200]) from None
            say(f'{model}: Download unterbrochen ({str(exc)[:80]}), neuer Versuch in {pause} s')
            time.sleep(pause)


def residency(url, model):
    """Anteil des geladenen Modells im Grafikspeicher (1.0 = ganz auf den Grafikkarten) und Größe in Byte."""
    try:
        for m in call(url, '/api/ps', timeout=30).get('models', []):
            if full_name(model) in (m.get('name'), m.get('model')):
                return round(m.get('size_vram', 0) / max(1, m.get('size') or 1), 3), m.get('size')
    except Exception:
        pass
    return None, None


def unload(url, model):
    try:
        call(url, '/api/generate', {'model': model, 'keep_alive': 0}, timeout=120)
    except Exception:
        pass


# 0.9.26: Ollama 0.40 liest Bilder für Modelle auf dem llama.cpp-Weg (gemma4, qwen3.5) mit einem neuen Bildleser, der
# unsere JPEG-Ausschnitte (MuPDF, progressiv) ablehnt: „Failed to load image or audio file“, im Ollama-Protokoll
# „failed to decode buffer as either image/audio/video“. qwen3-vl (eigener Weg in Ollama) liest sie. Lehnt ein Modell ein
# JPEG ab, geht dasselbe Bild als PNG (verlustfrei aus dem JPEG, also dieselben Bildpunkte) noch einmal hin, und das
# Modell bekommt ab dann gleich PNG. Gespeicherte Antworten bleiben gültig: Schlüssel ist weiter das JPEG.
_png = None          # Umwandler JPEG -> PNG (braucht PyMuPDF; gesetzt von main/weekly_check)
_png_models = set()  # Modelle, die PNG bekommen


def use_png(fitz):
    global _png
    _png = (lambda data: fitz.Pixmap(data).tobytes('png')) if fitz is not None else None


def _image_rejected(code, text):
    return code == 400 and re.search(r'load image|decode buffer|image/audio', text, re.I) is not None


def chat(url, model, system, user, image, fmt, num_predict, timeout, num_ctx=4096):
    import base64

    def encoded(data):
        return [base64.b64encode(data).decode()]
    png = model in _png_models and _png is not None
    body = {'model': model, 'stream': False, 'think': False, 'keep_alive': '30m', 'format': fmt,
            'messages': [{'role': 'system', 'content': system},
                         {'role': 'user', 'content': user, 'images': encoded(_png(image) if png else image)}],
            'options': {'num_ctx': num_ctx, 'num_predict': num_predict, 'temperature': 0, 'top_p': .9, 'seed': 7}}
    for _ in range(3):
        try:
            return call(url, '/api/chat', body, timeout=timeout)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode('utf-8', 'replace')[:500]
            if exc.code == 400 and 'think' in text and 'think' in body:  # Modell ohne Denkmodus
                body.pop('think')
                continue
            if not png and _png is not None and _image_rejected(exc.code, text):
                try:
                    converted = _png(image)
                except Exception:  # noqa: BLE001 – nicht umwandelbar: Ablehnung wie bisher melden
                    raise ModelFailure(f'HTTP {exc.code}: {text}') from None
                png = True
                _png_models.add(model)
                body['messages'][1]['images'] = encoded(converted)
                continue
            raise ModelFailure(f'HTTP {exc.code}: {text}') from None
    raise ModelFailure('Anfrage abgelehnt')


def ask(url, model, system, user, image, fmt, num_predict, timeout, say, pause=60, give_up=7200, num_ctx=4096):
    """Eine Frage; wartet bei fehlender Verbindung (Rig startet neu, WLAN, …) bis zu zwei Stunden."""
    waited = timeouts = 0
    while True:
        try:
            return chat(url, model, system, user, image, fmt, num_predict, timeout, num_ctx=num_ctx)
        except (socket.timeout, TimeoutError):
            timeouts += 1
            if timeouts >= 3:
                raise ModelFailure('Dreimal keine Antwort innerhalb der Zeitgrenze') from None
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, 'reason', None), (socket.timeout, TimeoutError)):
                timeouts += 1
                if timeouts >= 3:
                    raise ModelFailure('Dreimal keine Antwort innerhalb der Zeitgrenze') from None
                continue
            if waited >= give_up:
                raise RigGone(str(exc)[:200]) from None
            say(f'Rig nicht erreichbar ({str(exc)[:80]}), neuer Versuch in {pause} s')
            time.sleep(pause)
            waited += pause
        except OSError as exc:
            if waited >= give_up:
                raise RigGone(str(exc)[:200]) from None
            say(f'Rig nicht erreichbar ({str(exc)[:80]}), neuer Versuch in {pause} s')
            time.sleep(pause)
            waited += pause


def _fragen():
    """Fragen wie auf dem Jetson (jetson/fragen.py), damit beide Wege exakt dasselbe fragen."""
    spec = importlib.util.spec_from_file_location('af_fragen', ROOT / 'jetson' / 'fragen.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- Aufgaben aus den Referenzseiten

def _code_ident():
    return _sha(b''.join((ROOT / 'angebote' / n).read_bytes() for n in ('pdfleser.py', 'bildpruefung.py', 'rig.py'))
                + (ROOT / 'jetson' / 'fragen.py').read_bytes())


def plan(state, fitz, pages=None, say=print):
    """Aufgaben und Ausschnitte (STATE/rig/plan.json, STATE/rig/bilder/). Wird nur bei geändertem Programm neu gebaut."""
    from .pdfleser import read_document
    from .messlauf import find_pdf
    d = rig_dir(state)
    pages = pages if pages is not None else _read(REFERENCE)['seiten']
    ident = _sha(json.dumps([VERSION, EDGE, FRAME, CONFIRMED_SAMPLE, pages, _code_ident()], sort_keys=True).encode())
    saved = _read(d / 'plan.json')
    if saved and saved.get('kennung') == ident and all((d / 'bilder' / f).is_file() for f in saved.get('dateien', [])):
        return saved
    images = d / 'bilder'
    images.mkdir(exist_ok=True)
    for old in images.glob('r*-*.jpg'):
        old.unlink()
    tasks, index, missing, names = [], {}, [], []
    confirmed_seen = 0
    by_pdf = {}
    for ref in pages:
        by_pdf.setdefault(ref['sha256'], []).append(ref)
    for n, (sha, refs) in enumerate(by_pdf.items()):
        path = find_pdf(state, sha)
        if path is None:
            missing.extend(refs)
            continue
        say(f'Aufgaben aus den Referenzseiten vorbereiten: Prospekt {n + 1} von {len(by_pdf)}')
        with fitz.open(path) as doc:
            for ref in refs:
                if not 1 <= ref['seite'] <= len(doc):
                    missing.append(ref)
                    continue
                result = read_document(doc, [ref['seite']], ref['haendler'])
                page = doc[ref['seite'] - 1]
                pw, ph = page.rect.width, page.rect.height
                for offer in result['seiten'][0]['angebote']:
                    if offer.get('varianten') or not offer.get('text_box') or not offer.get('kandidaten') \
                            or 'preis_und_name_in_einer_zeile' in offer['pruefungen']:
                        continue
                    confirmed = offer['status'] == 'bestaetigt'
                    if confirmed:
                        confirmed_seen += 1
                        if confirmed_seen % CONFIRMED_SAMPLE:
                            continue
                    tid = f'r{len(tasks):04d}'
                    seed = f"{ref['haendler']}|{ref['seite']}|{offer['preis_cent']}|{offer['name']}"
                    which = {id(c): i for i, c in enumerate(offer['kandidaten'])}
                    texts = B._order(offer['kandidaten'], seed)
                    prices = B._order(offer.get('preis_kandidaten') or [{'cents': offer['preis_cent'], 'box': offer['preis_box'], 'eigen': True}], seed)
                    p_boxes, n_boxes = [c['box'] for c in offer['kandidaten']], [c['box'] for c in prices]
                    p_img = B.crop(fitz, page, B.region(offer['preis_box'], p_boxes, pw, ph, keep=p_boxes), offer['preis_box'],
                                   edge=EDGE, frame=FRAME, min_zoom=MIN_ZOOM, max_edge=MAX_EDGE)
                    n_img = B.crop(fitz, page, B.region(offer['text_box'], n_boxes, pw, ph, keep=n_boxes), offer['text_box'],
                                   edge=EDGE, frame=FRAME, min_zoom=MIN_ZOOM, max_edge=MAX_EDGE)
                    (images / (tid + '-p.jpg')).write_bytes(p_img)
                    (images / (tid + '-n.jpg')).write_bytes(n_img)
                    names += [tid + '-p.jpg', tid + '-n.jpg']

                    def choice(qid, order):
                        opts = B._options(order, lambda x: x['text'])
                        return {'id': qid, 'art': 'preis', 'bild': tid + '-p.jpg', 'sha256': _sha(p_img), 'runde': 0,
                                'optionen': [{'key': o['key'], 'text': o['text']} for o in opts],
                                'erwartet': next(o['key'] for o in opts if o['eigen']),
                                'kandidat': {B.LETTERS[i]: which[id(x)] for i, x in enumerate(order)}}
                    questions = [choice('p1', texts)]
                    if len(texts) > 1 and not confirmed:
                        questions.append(choice('p2', texts[1:] + texts[:1]))
                    by_price = B._options(prices, lambda x: B.euro(x['cents']))
                    app = B.app_keys(prices, offer.get('app_preis_cent'))
                    questions.append({'id': 'n1', 'art': 'name', 'bild': tid + '-n.jpg', 'sha256': _sha(n_img), 'runde': 0,
                                      'optionen': [{'key': o['key'], 'text': o['text']} for o in by_price],
                                      'erwartet': next(o['key'] for o in by_price if o['eigen']),
                                      'preis': {B.LETTERS[i]: x['cents'] for i, x in enumerate(prices)},
                                      **({'auch': app} if app else {})})
                    if not confirmed:
                        questions.append({'id': 'l1', 'art': 'lesen', 'bild': tid + '-p.jpg', 'sha256': _sha(p_img), 'runde': 0,
                                          'optionen': [], 'erwartet': None})
                    tasks.append({'id': tid, 'weiter': 'nie', 'fragen': questions})
                    index[tid] = {'referenz': ref.get('referenz'), 'haendler': ref['haendler'], 'seite': ref['seite'], 'sha256': sha,
                                  'preis_cent': offer['preis_cent'], 'app_preis_cent': offer.get('app_preis_cent'),
                                  'artikel': offer['name'], 'beschreibung': offer.get('beschreibung') or '',
                                  'status': offer['status'], 'gruende': offer.get('gruende', []),
                                  'kandidaten': [c['text'] for c in offer['kandidaten']],
                                  'eigener_kandidat': next(i for i, c in enumerate(offer['kandidaten']) if c['eigen'])}
    # Offene Zeilen zuerst (sie entscheiden über die Regel), die bestätigte Stichprobe danach
    tasks.sort(key=lambda t: index[t['id']]['status'] == 'bestaetigt')
    job = {'version': VERSION, 'kennung': ident, 'edge': EDGE, 'erstellt': time.time(), 'tasks': tasks, 'index': index,
           'fehlende_seiten': missing, 'dateien': names}
    _write(d / 'plan.json', job)
    return job


# ---------------------------------------------------------------- Messung

def _answers_path(d, model):
    return d / 'antworten' / (re.sub(r'[^A-Za-z0-9._-]', '_', model) + '.jsonl')


def load_answers(d, model):
    out = {}
    path = _answers_path(d, model)
    if path.is_file():
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                a = json.loads(line)
                out[a['key']] = a
            except (ValueError, KeyError, TypeError):
                continue  # abgebrochene letzte Zeile
    return out


def key_of(digest, task, q, system, user):
    return _sha(json.dumps([KEY_VERSION, digest, task['id'], q['id'], q['sha256'], system, user], sort_keys=True).encode())


def plan_answers(d, model, job, digest=None, window=64, got=None):
    """Antworten eines Modells zu den Aufgaben des aktuellen Plans: {(aufgabe, frage): Antwort}.
    0.9.22: über den Schlüssel (Bild, Frage, Modell) statt über die laufende Nummer der Aufgabe. Kommt eine
    Referenzseite ins Archiv (20.12.: 145 statt 144 Seiten), verschieben sich die Nummern dahinter; bisher landeten
    die gespeicherten Antworten dann bei fremden Aufgaben. Eine Antwort unter einer anderen Nummer wird gefunden, wenn
    Bild und Frage gleich sind (Nummer bis `window` daneben). digest: nur Antworten dieser Modellfassung."""
    F = _fragen()
    got = load_answers(d, model) if got is None else got
    if digest is not None:
        got = {k: a for k, a in got.items() if a.get('digest') == digest}
    if not got:
        return {}
    digests = sorted({a.get('digest', '') for a in got.values()})
    out, used, todo = {}, set(), []
    for i, t in enumerate(job['tasks']):
        for q in t['fragen']:
            system, user = F.SYSTEM[q['art']], F.question(q)
            k = next((k for k in (key_of(dg, t, q, system, user) for dg in digests) if k in got), None)
            if k:
                out[(t['id'], q['id'])] = got[k]
                used.add(k)
            else:
                todo.append((i, t, q, system, user))
    left = set(got) - used
    for i, t, q, system, user in todo:
        if not left:
            break
        for j in sorted(range(max(0, i - window), i + window + 1), key=lambda j: abs(j - i)):
            k = next((k for k in (key_of(dg, {'id': f'r{j:04d}'}, q, system, user) for dg in digests) if k in left), None)
            if k:
                out[(t['id'], q['id'])] = got[k]
                left.discard(k)
                break
    return out


# ---------------------------------------------------------------- Vorrang der Wochenprüfung vor der Messung

def _priority_path(state):
    return rig_dir(state) / 'vorrang.json'


def claim_priority(state):
    _write(_priority_path(state), {'zeit': time.time(), 'pid': os.getpid()})


def release_priority(state):
    _priority_path(state).unlink(missing_ok=True)


def priority_active(state, max_age=900):
    """Läuft gerade die Bildprüfung der Wochentabelle auf dem Rig? Dann pausiert die Messung (sonst lädt Ollama bei jeder
    Frage abwechselnd zwei Modelle)."""
    info = _read(_priority_path(state))
    if not info or time.time() - info.get('zeit', 0) > max_age:
        return False
    try:
        os.kill(int(info.get('pid')), 0)
    except (OSError, TypeError, ValueError):
        return False
    return True


def ensure_model(state, url, model, say):
    """Modell vorhanden oder laden. Reicht der Speicherplatz des Rigs nicht, werden fertig gemessene Modelle, die diese
    Messung selbst geladen hat, wieder entfernt (nie vom Benutzer geladene)."""
    d = rig_dir(state)
    have = tags(url)
    if full_name(model) in have:
        return have[full_name(model)]
    try:
        pull(url, model, say)
    except PullError as exc:
        if not re.search(r'space|disk|speicher', str(exc), re.I):
            raise
        states = _read(d / 'modelle.json', {}) or {}
        victims = [m for m in (_read(d / 'gezogen.json', []) or []) if m != model and states.get(m, {}).get('zustand') in ('fertig', 'abgebrochen')]
        if not victims:
            raise
        for m in victims:
            say(f'Speicherplatz auf dem Rig knapp: entferne das bereits gemessene Modell {m}')
            try:
                call(url, '/api/delete', {'model': m}, method='DELETE', timeout=120)
            except Exception:
                pass
            states.setdefault(m, {})['entfernt'] = time.time()
        _write(d / 'modelle.json', states)
        pull(url, model, say)
    pulled = _read(d / 'gezogen.json', []) or []
    if model not in pulled:
        _write(d / 'gezogen.json', pulled + [model])
    have = tags(url)
    if full_name(model) not in have:
        raise PullError('Modell nach dem Laden nicht in der Liste des Rigs')
    return have[full_name(model)]


def _broken(answers):
    """Grund, wenn ein Modell überwiegend ungültig antwortet (0.9.5: qwen3-vl:32b scheitert mit 896er-Bildern an
    'cudaMalloc failed: out of memory' auf der ersten Karte und liefert sonst leere Antworten), sonst None."""
    answers = list(answers)
    bad = [a for a in answers if a.get('status') != 'observed']
    if len(answers) < 20 or len(bad) < TOO_INVALID * len(answers):
        return None
    reasons = {}
    for a in bad:
        text = re.sub(r'\s+', ' ', str(a.get('fehler') or ''))[:140]
        reasons[text] = reasons.get(text, 0) + 1
    common = max(reasons, key=reasons.get)
    return f'{len(bad)} von {len(answers)} Antworten ungültig (häufigster Fehler: {common})'


def _invalid_note(answers):
    """0.9.24: ungültige Antworten in der Auswertung zeigen (Anzahl, häufigster Fehler, betroffene Bilder)."""
    bad = [a for a in answers if a.get('status') != 'observed']
    if not bad:
        return ''
    reasons = {}
    for a in bad:
        text = re.sub(r'\s+', ' ', str(a.get('fehler') or 'ohne Text'))[:90]
        reasons.setdefault(text, []).append(a.get('bild'))
    common = max(reasons, key=lambda k: len(reasons[k]))
    images = sorted({b for b in reasons[common] if b})[:4]
    return (f" · davon {len(bad)} ungültig (häufigster Fehler, {len(reasons[common])}×: {common}"
            + (f"; Bilder {', '.join(images)}" if images else '') + ')')


def measure_model(state, url, model, job, say, evaluate_every=100, retry=False, base=None, on_evaluate=None, too_slow=TOO_SLOW,
                  unit='Fragen'):
    """Stellt alle Fragen an ein Modell. Liefert die Kennzahlen (Grafikspeicher, Sekunden je Antwort, Zustand).
    retry (0.9.21, Modell ausdrücklich in AF_RIG_MODELLE): ein abgebrochenes Modell neu versuchen und ungültige
    gespeicherte Antworten neu fragen (z. B. qwen3-vl:32b nach „out of memory“ mit drei Karten, jetzt mit vier).
    base/on_evaluate/too_slow/unit (0.9.32): eigener Ordner, eigene Auswertung und Grenzen für den Seitenblick."""
    F = _fragen()
    d = base or rig_dir(state)
    on_evaluate = on_evaluate or (lambda: evaluate(state))
    states = _read(d / 'modelle.json', {}) or {}
    info = states.get(model, {})
    if info.get('zustand') in ('fertig', 'abgebrochen') and info.get('plan') == job['kennung']:
        if not (retry and info.get('zustand') == 'abgebrochen'):
            return info
        say(f"{model}: neuer Versuch (vorher abgebrochen: {str(info.get('grund'))[:120]})")
    meta = ensure_model(state, url, model, say)
    digest = meta.get('digest', '')
    info = {'zustand': 'laeuft', 'plan': job['kennung'], 'digest': digest, 'groesse_gb': round((meta.get('size') or 0) / 1e9, 1),
            'parameter': (meta.get('details') or {}).get('parameter_size'), 'quantisierung': (meta.get('details') or {}).get('quantization_level')}
    states[model] = info
    _write(d / 'modelle.json', states)
    done = load_answers(d, model)
    moved = plan_answers(d, model, job, digest=digest, got=done)  # 0.9.22: auch unter alter Aufgabennummer
    todo = [(t, q) for t in job['tasks'] for q in t['fragen']]
    recent = []  # Antworten dieses Modells in Reihenfolge (gespeicherte zuerst), für die Prüfung auf ungültige Antworten
    total = len(todo)
    path = _answers_path(d, model)
    path.parent.mkdir(exist_ok=True)
    times, failures, new, last_say, replies = [], 0, 0, 0.0, 0
    with path.open('a', encoding='utf-8') as out:
        for n, (t, q) in enumerate(todo):
            system, user = F.SYSTEM[q['art']], F.question(q)
            key = key_of(digest, t, q, system, user)
            if key not in done and (t['id'], q['id']) in moved:
                done[key] = moved[(t['id'], q['id'])]
            if key in done and not (retry and done[key].get('status') != 'observed'):
                recent.append(done[key])
                if len(recent) == 20 and _broken(recent):
                    info.update(zustand='abgebrochen', grund=_broken(recent))
                    break
                continue
            paused = False
            while priority_active(state):
                if not paused:
                    status(state, 'pausiert', 'Pause: das Rig prüft gerade die Wochentabelle (Vorrang); die Messung geht danach weiter.')
                    paused = True
                time.sleep(15)
            image = (d / 'bilder' / q['bild']).read_bytes()
            first = replies == 0  # erste Antwort dieses Laufs: Modell wird geladen (lange Zeitgrenze, Grafikspeicher prüfen)
            started = time.monotonic()
            record = {'key': key, 'aufgabe': t['id'], 'frage': q['id'], 'modell': model, 'digest': digest, 'bild': q['bild']}
            try:
                reply = ask(url, model, system, user, image, F.schema(q), q.get('max_tokens') or (80 if q['art'] in F.FREE else 24),
                            3600 if first else q.get('zeitgrenze') or 900, say, num_ctx=q.get('kontext') or 4096)
                failures = 0
            except ModelFailure as exc:
                failures += 1
                # 0.9.24: HTTP 400 lehnt nur diese Anfrage ab (20.12.: „Failed to load image or audio file“ bei einem Bild),
                # das Modell läuft. Früher brach schon die erste solche Ablehnung das ganze Modell ab.
                if failures >= 5 or (first and not str(exc).startswith('HTTP 400')):
                    info.update(zustand='abgebrochen', grund=str(exc)[:400])
                    break
                reply = None
                record.update(status='invalid_reply', antwort=None, fehler=str(exc)[:300])
            seconds = time.monotonic() - started
            if reply is not None:
                content = (reply.get('message') or {}).get('content', '')
                record['stats'] = {k: reply.get(k) for k in ('total_duration', 'load_duration', 'prompt_eval_count', 'eval_count')}
                try:
                    record.update(status='observed', antwort=F.parse(content, q))
                except (ValueError, TypeError, KeyError) as exc:
                    record.update(status='invalid_reply', antwort=None, fehler=str(exc)[:200], roh=content[:300])
            record['sekunden'] = round(seconds, 1)
            out.write(json.dumps(record, ensure_ascii=False) + '\n')
            out.flush()
            done[key] = record
            new += 1
            if reply is not None:
                replies += 1
            if first and reply is not None:
                info['erste_antwort_sekunden'] = round(seconds)
                info['im_grafikspeicher'], size = residency(url, model)
                if size:
                    info['geladen_gb'] = round(size / 1e9, 1)
                if info['im_grafikspeicher'] is not None and info['im_grafikspeicher'] < MIN_VRAM:
                    # Teils auf der CPU: für die Wochenprüfung (rund 2000 Fragen je Modell) zu langsam (Treiber? zu groß?)
                    info.update(zustand='abgebrochen', grund=f"nur {round(100 * info['im_grafikspeicher'])} % im Grafikspeicher "
                                                              '(Rest auf der CPU) – Grafiktreiber prüfen oder Modell zu groß')
                    break
            elif reply is not None:
                times.append(seconds)
                info['sekunden_je_antwort'] = round(sorted(times)[len(times) // 2], 1)
            recent.append(record)
            if len(recent) >= 20 and len(recent) % 10 == 0 and _broken(recent[-40:]):
                info.update(zustand='abgebrochen', grund=_broken(recent[-40:]))
                break
            if len(times) == 10 and info['sekunden_je_antwort'] > too_slow:
                info.update(zustand='abgebrochen', grund=f"zu langsam ({info['sekunden_je_antwort']:.0f} s je Antwort; "
                                                          f"Anteil im Grafikspeicher {info.get('im_grafikspeicher')})")
                break
            if time.monotonic() - last_say > 10:
                last_say = time.monotonic()
                pace = info.get('sekunden_je_antwort') or round(seconds)
                status(state, 'messen', f'{model}: {n + 1} von {total} {unit} beantwortet · {pace} s je Antwort · '
                                        f'noch etwa {(total - n - 1) * pace / 3600:.1f} h für dieses Modell',
                       modell=model, fortschritt={'done': n + 1, 'total': total})
            if new % evaluate_every == 0:
                states[model] = info
                _write(d / 'modelle.json', states)
                on_evaluate()
    if info['zustand'] == 'laeuft':
        info['zustand'] = 'fertig'
    info['antworten'] = sum(1 for a in plan_answers(d, model, job, digest=digest).values() if a.get('status') == 'observed')
    states = _read(d / 'modelle.json', {}) or {}
    states[model] = info
    _write(d / 'modelle.json', states)
    return info


def models_from(env):
    return [m.strip() for m in (env.get('AF_RIG_MODELLE') or ','.join(MODELS)).split(',') if m.strip()]


def main(state, load_fitz, env=None):
    """Ganze Messung; True, wenn alle Modelle durch sind. Bricht nie die Wochentabelle ab."""
    env = os.environ if env is None else env
    d = rig_dir(state)
    say = lambda text: status(state, 'messen', text)  # noqa: E731
    status(state, 'suche', 'Rig im Heimnetz suchen (Ollama, Port 11434)')
    deadline = time.monotonic() + float(env.get('AF_RIG_WARTEN_STUNDEN') or 24) * 3600
    while True:
        url, version, found = find_rig(env)
        if url:
            break
        if time.monotonic() >= deadline:
            status(state, 'fehler', 'Kein Rig gefunden. Startblock erneut ausführen, sobald das Rig läuft.', rig=None, gefunden=[])
            return False
        # Der Pi darf vor dem Rig gestartet werden: weiter suchen, bis es erreichbar ist.
        status(state, 'suche', 'Rig noch nicht erreichbar – suche alle 2 Minuten weiter. Auf dem Rig: Ollama gestartet, '
                               '„Expose Ollama to the network“ bzw. OLLAMA_HOST=0.0.0.0, Port 11434 in der Windows-Firewall frei?')
        time.sleep(float(env.get('AF_RIG_SUCHPAUSE') or 120))
    status(state, 'gefunden', f'Rig gefunden: {url} (Ollama {version})', rig=url, ollama=version, gefunden=found)
    fitz = load_fitz()
    use_png(fitz)
    if env.get('AF_RIG_SEITENBLICK') == '1':
        from . import seitenblick
        return seitenblick.run(state, url, fitz, env)
    job = plan(state, fitz, say=lambda text: status(state, 'vorbereiten', text))
    if not job['tasks']:
        status(state, 'fehler', 'Keine der Referenzseiten liegt im Prospektarchiv des Pi.')
        return False
    questions = sum(len(t['fragen']) for t in job['tasks'])
    status(state, 'vorbereitet', f"{len(job['tasks'])} Angebote, {questions} Fragen je Modell "
                                 f"({len(job['fehlende_seiten'])} Referenzseiten fehlen im Archiv)")
    models = models_from(env)
    explicit = set(models) if env.get('AF_RIG_MODELLE') else set()
    for model in models:
        try:
            info = measure_model(state, url, model, job, say, retry=model in explicit)
            if info.get('zustand') == 'abgebrochen':
                say(f"{model}: abgebrochen – {info.get('grund')}")
        except PullError as exc:
            states = _read(d / 'modelle.json', {}) or {}
            states[model] = {'zustand': 'nicht_geladen', 'grund': str(exc)[:400], 'plan': job['kennung']}
            _write(d / 'modelle.json', states)
            say(f'{model}: nicht geladen – {str(exc)[:160]}')
        except RigGone as exc:
            evaluate(state)
            status(state, 'pausiert', f'Rig seit zwei Stunden nicht erreichbar ({str(exc)[:100]}). Startblock erneut ausführen '
                                      'setzt die Messung fort; gespeicherte Antworten bleiben erhalten.')
            return False
        finally:
            unload(url, model)
        evaluate(state)
    result = evaluate(state)
    status(state, 'fertig', 'Messung fertig. ' + (result or {}).get('kurz', '') + ' Bitte die Kurzdiagnose schicken.')
    return True


# ---------------------------------------------------------------- Bildprüfung der Wochentabelle auf dem Rig

DEFAULT_CHECK = ('qwen3.5:27b',)   # gemessen 0.9.4: 2,5 s je Antwort, keine falsche Bestätigung auf den ersten 100 offenen Zeilen
MAX_ERROR = .01                    # höchstens 1 % falsch bestätigte Zeilen auf den Referenzseiten (Zielrichtung 99 %)


def known_rig(state, env=None):
    """Adresse des Rigs: AF_RIG, sonst die zuletzt erreichte (rig/adresse.json, auch für den Wochenlauf aus der crontab
    ohne Startblock), sonst die von der Messung gefundene, sonst Suche im Heimnetz. None, wenn keins antwortet."""
    env = os.environ if env is None else env
    remember = lambda url: _write(rig_dir(state) / 'adresse.json', {'rig': url, 'zeit': time.time()}) or url  # noqa: E731
    if env.get('AF_RIG'):
        url = normalize(env['AF_RIG'])
        return remember(url) if probe(url, timeout=5) else None
    for saved in ((_read(rig_dir(state) / 'adresse.json', {}) or {}).get('rig'),
                  (_read(rig_dir(state) / 'status.json', {}) or {}).get('rig')):
        if saved and probe(saved, timeout=5):
            return remember(saved)
    found = discover()
    return remember(found[0][0]) if found else None


MAX_COUNTER = .02    # 0.9.30: Gegenproben – höchstens 2 % (95-%-Obergrenze) der künstlich falschen Zeilen bestätigt
MIN_COUNTER = 100    # so viele Gegenproben braucht eine Regel mindestens, um gewählt zu werden


def check_models(state, env=None, report=None):
    """(Modelle, Begründung) für die Wochenprüfung; die Regel dazu liefert check_plan."""
    models, _, why = check_plan(state, env, report)
    return models, why


def check_plan(state, env=None, report=None):
    """(Modelle, Regel, Begründung) für die Wochenprüfung. AF_RIG_PRUEFMODELLE legt die Modelle fest (Regel: drei Modelle
    zwei von drei, sonst streng; AF_RIG_PRUEFREGEL ändert sie). Sonst 0.9.30: unter den Sonntagsregeln der Auswertung
    (Paare und Dreiergruppen fertig gemessener Modelle verschiedener Familien) die, die die meisten richtigen offenen
    Zeilen bestätigt, solange sie höchstens 1 % falsch bestätigt und von den Gegenproben höchstens MAX_COUNTER
    (95-%-Obergrenze). Ohne solche Werte wie bisher: das beste Paar mit strenger Regel; ohne Messung DEFAULT_CHECK.
    report: die gerade gerechnete Auswertung (sonst rig/auswertung.json)."""
    env = os.environ if env is None else env
    if env.get('AF_RIG_PRUEFMODELLE'):
        models = [m.strip() for m in env['AF_RIG_PRUEFMODELLE'].split(',') if m.strip()]
        rule = env.get('AF_RIG_PRUEFREGEL') or ('zwei_von_drei' if len(models) == 3 else 'streng')
        return models, rule if rule in B.RULES else 'streng', 'festgelegt (AF_RIG_PRUEFMODELLE)'
    if report is None:
        report = _read(rig_dir(state) / 'auswertung.json', {}) or {}
    good = {}
    for model, r in (report.get('modelle') or {}).items():
        rule = (r.get('regeln') or {}).get('woche') or {}
        done = r.get('offene_zeilen_fertig', 0) >= .9 * max(1, report.get('offen', 1))
        confirmed = rule.get('bestaetigt_richtig', 0) + rule.get('bestaetigt_falsch', 0)
        if done and confirmed and rule.get('fehlerquote', 1) <= MAX_ERROR:
            good[model] = rule['bestaetigt_richtig'] / max(1, rule.get('richtige_zeilen', 1))
    # 0.9.22: Sonntags müssen beide Modelle zustimmen – also zählt, welches Paar zusammen die meisten richtigen Zeilen
    # bestätigt (bisher: die zwei besten Einzelmodelle). Gleichstand: das Paar der besseren Einzelmodelle.
    # 0.9.23: nie zwei Fassungen desselben Modells (qwen3.5:27b + qwen3.5:27b-q8_0 irren gemeinsam)
    options = []
    for x in report.get('sonntagsregeln') or []:
        ms, rule = x.get('modelle') or [], x.get('regel')
        ok, bad = x.get('bestaetigt_richtig', 0), x.get('bestaetigt_falsch', 0)
        if len(ms) < 2 or rule not in B.RULES or any(m not in good for m in ms) or len({family(m) for m in ms}) < len(ms):
            continue
        if not ok or bad / (ok + bad) > MAX_ERROR:
            continue
        if x.get('gegenproben', 0) < MIN_COUNTER or x.get('gegenproben_obergrenze_95', 1) > MAX_COUNTER:
            continue
        # Gleichstand: die einfachere Regel, weniger Modelle, bessere Einzelmodelle
        options.append(((ok, -B.RULES.index(rule), -len(ms), sum(good[m] for m in ms)), sorted(ms, key=lambda m: -good[m]), rule))
    if options:
        best = max(options, key=lambda o: o[0])
        return best[1], best[2], 'beste Regel nach Messung und Gegenproben auf den Referenzseiten'
    pairs = []
    for name, x in (report.get('paare') or {}).items():
        m1, _, m2 = name.partition(' + ')
        ok, bad = x.get('bestaetigt_richtig', 0), x.get('bestaetigt_falsch', 0)
        if m1 in good and m2 in good and family(m1) != family(m2) and ok and bad / (ok + bad) <= MAX_ERROR:
            pairs.append((ok / max(1, x.get('richtige_zeilen', 1)), good[m1] + good[m2], sorted((m1, m2), key=lambda m: -good[m])))
    if pairs:
        return max(pairs)[2], 'streng', 'bestes Paar nach Messung auf den Referenzseiten'
    if good:
        chosen = []
        for m in sorted(good, key=lambda m: -good[m]):
            if len(chosen) < 2 and all(family(m) != family(c) for c in chosen):
                chosen.append(m)
        return chosen, 'streng', 'nach Messung auf den Referenzseiten'
    return list(DEFAULT_CHECK), 'streng', 'Standard (noch keine fertige Messung)'


def family(model):
    """Modellfamilie: Name ohne Fassung (qwen3.5:27b-q8_0 -> qwen3.5)."""
    return model.split(':', 1)[0].split('/')[-1]


def _week_answer(F, q, model, url, say, asking):
    """Eine Frage der Wochenprüfung. Lehnt das Rig nur diese Anfrage ab (HTTP 400, Bild) oder ist die Antwort unlesbar,
    gilt das als ungültige Antwort und wird gespeichert. Fällt das Modell auf dem Rig aus, wird nichts gespeichert:
    Modell entladen, eine Pause, noch ein Versuch; fällt es wieder aus, RigCrash. Bis 0.9.28 wurde der Ausfall als
    ungültige Antwort gespeichert, und nach einem Absturz am Sonntag blieben alle übrigen Fragen der Woche ungefragt."""
    for attempt in (1, 2):
        try:
            reply = asking()
        except ModelFailure as exc:
            if not transient(exc):
                return {'status': 'invalid_reply', 'antwort': None, 'fehler': str(exc)[:200]}
            if attempt == 2 or str(exc).startswith('Dreimal'):  # nach dreimal keiner Antwort kein vierter Versuch
                raise RigCrash(f'{model} auf dem Rig ausgefallen ({str(exc)[:160]}); bisherige Antworten sind gespeichert, '
                               'der nächste Wochenlauf fragt weiter') from None
            say(f'{model}: Ausfall auf dem Rig ({str(exc)[:100]}), Modell neu laden, neuer Versuch in {WEEK_RETRY_PAUSE} s')
            unload(url, model)
            time.sleep(WEEK_RETRY_PAUSE)
            continue
        content = (reply.get('message') or {}).get('content', '')
        try:
            return {'status': 'observed', 'antwort': F.parse(content, q)}
        except (ValueError, TypeError, KeyError) as exc:
            return {'status': 'invalid_reply', 'antwort': None, 'fehler': str(exc)[:200]}


def _still_open(task, answers, models, mi, rule):
    """Muss Modell Nummer mi diese Zeile fragen? Nur, wenn seine Antworten die Entscheidung noch ändern können.
    streng: alle bisherigen Modelle haben bestanden. gegenfrage_einer: alle bisherigen haben beide Preisfragen bestanden.
    zwei_von_drei: noch keine zwei Modelle bestanden, und die übrigen können es noch auf zwei bringen."""
    if mi == 0:
        return True
    single = B.verdict(task, answers, models[:mi], regel=rule)['rig_einzeln']
    if rule == 'gegenfrage_einer':
        return all(p for p, _ in single.values())
    if rule == 'zwei_von_drei':
        passed = sum(1 for p, n in single.values() if p and n)
        return passed < 2 and passed + len(models) - mi >= 2
    return all(p and n for p, n in single.values())


def weekly_check(state, fitz, env=None, say=print):
    """Bildprüfung der Wochentabelle auf dem Rig: Ausschnitte mit 896 Bildpunkten, Fragen wie auf dem Jetson, Entscheidung
    nach der Rig-Regel (bildpruefung.apply(regel='rig')). Antworten werden je Bild gespeichert, ein Neustart setzt fort.
    Liefert die Zusammenfassung der Tabelle oder None, wenn keine Zeile zu prüfen ist."""
    env = os.environ if env is None else env
    url = known_rig(state, env)
    if not url:
        raise RigGone('Rig nicht erreichbar (Ollama auf Port 11434)')
    use_png(fitz)
    models, rule, why = check_plan(state, env)
    d = rig_dir(state) / 'woche'
    d.mkdir(exist_ok=True)
    for old in (d / 'bilder').glob('z*-*.jpg') if (d / 'bilder').is_dir() else []:
        old.unlink()
    job, files = B.plan(state, fitz, edge=EDGE, frame=FRAME, out_dir=d / 'bilder', alle_optionen=True, min_zoom=MIN_ZOOM,
                        max_edge=MAX_EDGE)
    if not job:
        return None
    F = _fragen()
    answers, started = [], time.time()
    claim_priority(state)
    try:
        for mi, model in enumerate(models):
            meta = ensure_model(state, url, model, say)
            digest = meta.get('digest', '')
            path = d / (re.sub(r'[^A-Za-z0-9._-]', '_', model) + '.jsonl')
            cache = {}
            if path.is_file():
                for line in path.read_text(encoding='utf-8').splitlines():
                    try:
                        a = json.loads(line)
                        if a.get('status') != 'observed' and transient(a.get('fehler')):
                            continue  # bis 0.9.28 gespeicherter Ausfall des Rigs: neu fragen
                        cache[a['key']] = a
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
            # Spätere Modelle fragen nur Zeilen, die sie noch bestätigen können (_still_open).
            # verdict() erwartet nur die Antworten DIESER Zeile (0.9.7 bekam alle: das zweite Modell fragte nur 9 von 30
            # Zeilen, die das erste bestätigt hatte – zufällig die, deren letzte Antworten passten)
            mine = {}
            for a in answers:
                mine.setdefault(a['aufgabe'], []).append(a)
            todo = [(t, q) for t in job['tasks'] if _still_open(t, mine.get(t['id'], []), models, mi, rule) for q in t['fragen']]
            times = []
            with path.open('a', encoding='utf-8') as out:
                for n, (t, q) in enumerate(todo):
                    claim_priority(state)
                    system, user = F.SYSTEM[q['art']], F.question(q)
                    key = _sha(json.dumps([KEY_VERSION, 'woche', digest, q['sha256'], system, user], sort_keys=True).encode())
                    record = cache.get(key)
                    if record is None:
                        t0 = time.monotonic()
                        image = files[q['bild']]
                        image = image.read_bytes() if isinstance(image, Path) else image
                        record = _week_answer(F, q, model, url, say, lambda: ask(
                            url, model, system, user, image, F.schema(q), 80 if q['art'] in F.FREE else 24,
                            3600 if not times else 900, say))
                        record.update(key=key, sekunden=round(time.monotonic() - t0, 1))
                        out.write(json.dumps(record, ensure_ascii=False) + '\n')
                        out.flush()
                        times.append(record['sekunden'])
                    answers.append({'aufgabe': t['id'], 'frage': q['id'], 'modell': model, 'antwort': record.get('antwort'),
                                    'status': record.get('status'), 'fehler': record.get('fehler')})
                    pace = sorted(times)[len(times) // 2] if times else 0
                    say(f'Bildprüfung auf dem Rig · {model} ({mi + 1}/{len(models)}) · {n + 1}/{len(todo)} Fragen'
                        + (f' · {pace:.1f} s je Antwort' if pace else ''))
        report = {'antworten': answers, 'rig': url, 'modelle': models, 'pruefregel': rule, 'auswahl': why,
                  'sekunden': round(time.time() - started)}
        _write(d / 'bericht.json', report)
        summary = B.apply(state, report, regel='rig')
        summary['bildpruefung'].update(rig=url, auswahl=why)
        return summary
    finally:
        release_priority(state)


# ---------------------------------------------------------------- Auswertung gegen die Referenz

STOP = {'je', 'oder', 'und', 'versch', 'sorten', 'mit', 'der', 'die', 'das', 'den', 'für', 'aus', 'von', 'vom', 'im', 'in', 'ca', 'stück',
        'packung', 'pckg', 'kg', 'ml', 'fl', 'st', 'ein', 'eine', 'auf', 'zum', 'zur', 'bzw', 'z', 'b'}


def norm(text):  # wie pruefstand/pdf_messung.norm
    return re.sub(r'\s+', ' ', re.sub(r'[*¹²³“„»«"]', '', text.casefold().replace('\xad', ''))).replace('- ', '-')


def _tokens(text):
    return [t for t in re.findall(r'[a-zäöüß0-9]+', norm(text)) if len(t) >= 3 and t not in STOP]


def pick(answer, candidates, minimum=.34, margin=.15):
    """Welche Beschreibung hat das Modell frei gelesen? (wie pruefstand/messlauf_auswertung.pick)"""
    def score(c):
        a, cn = _tokens(answer), norm(c)
        ct = [t for t in _tokens(c) if len(t) >= 4]
        return sum(1 for t in a if t in cn or any(x in t for x in ct)) / len(a) if a else 0.0
    s = sorted(((score(c), i) for i, c in enumerate(candidates)), reverse=True)
    if not s or s[0][0] < minimum or (len(s) > 1 and s[0][0] - s[1][0] < margin):
        return None
    return s[0][1]


def upper_bound(k, n, conf=.95):
    """Einseitige obere Grenze der Fehlerquote (Clopper-Pearson) bei k Fehlern in n Fällen."""
    if n <= 0 or k >= n:
        return 1.0

    def cdf(p):
        return sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log1p(-p))
                   for i in range(k + 1))
    lo, hi = k / n, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if cdf(mid) > 1 - conf:
            lo = mid
        else:
            hi = mid
    return hi


def _reference_offers(index):
    refs, out = {}, {}
    for info in index.values():
        name = info.get('referenz')
        if name and name not in refs:
            refs[name] = _read(ROOT / 'pruefstand' / name, {}) or {}
    for name, data in refs.items():
        for page in data.get('seiten', []):
            out.setdefault((name, page['haendler'], page['seite']), []).extend(page['angebote'])
    return out


def is_collective(info, offers):
    """Zeile entspricht einer Sammelzeile der Referenz ("Kochtopf ab 19,99"): darf vorkommen, zählt weder richtig noch falsch
    (wie pruefstand/csv_messung.py). 0.9.4 hatte sie als falsch gezählt und so drei Fehlbestätigungen vorgetäuscht."""
    t = norm(info['artikel'] + ' ' + info['beschreibung'])
    prices = (info['preis_cent'], info.get('app_preis_cent'))
    return any(o.get('sammel') and o['preis'] in prices and all(w in t for w in norm(o['name']).split()) for o in offers)


def truth(info, offers):
    """Richtigkeit der eigenen Zuordnung, jeder Alternative (gleicher Preis) und die richtigen Preise der eigenen Beschreibung."""
    offers = [o for o in offers if not o.get('sammel')]

    def matches(text):
        t = norm(text)
        return [o for o in offers if all(w in t for w in norm(o['name']).split())]
    prices = (info['preis_cent'], info.get('app_preis_cent'))
    own = matches(info['artikel'] + ' ' + info['beschreibung'])
    own_ok = any(o['preis'] in prices for o in own)
    alt = [own_ok if i == info['eigener_kandidat'] else any(o['preis'] in prices for o in matches(c)) for i, c in enumerate(info['kandidaten'])]
    right_prices = {o['preis'] for o in own} | {o['app'] for o in own if o.get('app')}
    return own_ok, alt, right_prices


def judge(q, answer, info, alt, right_prices):
    """'richtig' / 'falsch' / 'unklar' (freie Antwort keiner Beschreibung zuzuordnen) / 'ungueltig'."""
    if answer is None:
        return 'ungueltig'
    own = info['eigener_kandidat']
    if q['art'] == 'preis':
        if answer == 'X':
            return 'falsch' if any(alt) else 'richtig'
        if alt[own]:  # Zuordnung der Textebene richtig: ein Nachbar mit zufällig gleichem Preis zählt nicht als Treffer
            return 'richtig' if q['kandidat'][answer] == own else 'falsch'
        return 'richtig' if alt[q['kandidat'][answer]] else 'falsch'
    if q['art'] == 'name':
        if answer == 'X':
            return 'falsch' if set(q['preis'].values()) & right_prices else 'richtig'
        if q['preis'][q['erwartet']] in right_prices:
            return 'richtig' if answer == q['erwartet'] else 'falsch'
        return 'richtig' if q['preis'][answer] in right_prices else 'falsch'
    p = pick(answer, info['kandidaten'])
    return 'unklar' if p is None else ('richtig' if alt[p] else 'falsch')


def _own(q, answer, info):
    if answer is None:
        return False
    if q['art'] == 'lesen':
        return pick(answer, info['kandidaten']) == info['eigener_kandidat']
    return answer == q['erwartet'] or answer in (q.get('auch') or ())


WEEK_RULE = ('p1', 'p2', 'n1/X')


def _short(text, n):
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    return text if len(text) <= n else text[:n - 1] + '…'


QUESTION_NAMES = {'p1': 'p1 (Preis -> Beschreibung)', 'p2': 'p2 (dieselbe Frage, Beschreibungen anders sortiert)',
                  'n1': 'n1 (Beschreibung -> Preis)'}


def _verdict(q, record, info):
    """(lehnt ab?, Kurztext) einer gespeicherten Antwort nach der Wochenregel (wie rule_ok mit WEEK_RULE).
    l1 (freies Lesen) entscheidet sonntags nicht mit und lehnt nie ab."""
    observed = bool(record) and record.get('status') == 'observed'
    answer = record.get('antwort') if observed else None
    if q['art'] == 'lesen':
        if not observed:
            return False, f"{q['id']} ungültig"
        p = pick(answer, info['kandidaten'])
        mark = '?' if p is None else '✓' if p == info['eigener_kandidat'] else '✗'
        return False, f"{q['id']} {mark} „{_short(answer, 45)}“"
    if not observed:
        return True, f"{q['id']} ✗ ungültig ({_short((record or {}).get('fehler') or 'keine Antwort', 50)})"
    options = {o['key']: o['text'] for o in q['optionen']}
    want = q['erwartet']
    if answer == want:
        return False, f"{q['id']} ✓"
    if answer in (q.get('auch') or ()):
        return False, f"{q['id']} ✓ (App-Preis {options.get(answer, '?')})"
    if answer == 'X':
        return (False, f"{q['id']} ✓ (X)") if q['art'] == 'name' else (True, f"{q['id']} ✗ X (keine passt) statt {want}")
    if q['art'] == 'name':
        return True, f"{q['id']} ✗ {answer} {options.get(answer, '?')} statt {want} {options.get(want, '?')}"
    return True, f"{q['id']} ✗ {answer} „{_short(options.get(answer, '?'), 45)}“ statt {want}"


def _row_verdicts(models, rule, open_ids, tasks, complete, passes, answer_of):
    """0.9.33: je offene Zeile [bestätigt nach der Sonntagsregel, alle Modelle wählen in allen Preisfragen dieselbe andere
    Beschreibung] – so entscheidet die Wochenprüfung (bildpruefung.verdict 'rig_ok' und 'rig_anders'). Grundlage der
    Seitenblick-Regel (angebote/seitenblick.py)."""
    out = {}
    for tid in open_ids:
        if not all(complete(m, tid) for m in models):
            continue
        picks = []
        for m in models:
            for q in tasks[tid]['fragen']:
                if q['art'] == 'preis':
                    a = answer_of(m, tid, q['id'])
                    picks.append(None if a in (None, 'X', q['erwartet']) else (q.get('kandidat') or {}).get(a))
        other = len(picks) >= 2 and all(p is not None for p in picks) and len(set(picks)) == 1
        out[tid] = [bool(B.rig_rule([passes(m, tid) for m in models], rule)), other]
    return out


def _unconfirmed(models, why, open_ids, index, tasks, facts, answered, rule='streng'):
    """0.9.27: Woran scheitern die richtigen offenen Zeilen in der Sonntagsprüfung? Je Zeile die Antworten der
    Sonntagsmodelle auf jede Frage; vorne die Zählung nach Frage, Modell, Händler und Grund (rig/nicht_bestaetigt.txt).
    0.9.30: bestätigt ist eine Zeile nach der Sonntagsregel (rule), nicht mehr nur, wenn kein Modell ablehnt."""
    width = max(len(m) for m in models)

    def complete(tid):
        return all((tid, q['id']) in answered[m] for m in models for q in tasks[tid]['fragen'])

    def row(tid):
        info = index[tid]
        text = (info['artikel'] + ' ' + info['beschreibung']).strip()
        out = [f"{tid} · {info['haendler']} S. {info['seite']} · {B.euro(info['preis_cent'])}"
               + (f" (App {B.euro(info['app_preis_cent'])})" if info.get('app_preis_cent') else '')
               + f" · „{_short(text, 70)}“ · {info['status']}"
               + (f" ({', '.join(info['gruende'])})" if info.get('gruende') else '')]
        rejected = {}
        for m in models:
            parts, bad = [], []
            for q in tasks[tid]['fragen']:
                blocked, part = _verdict(q, answered[m].get((tid, q['id'])), info)
                parts.append(part)
                if blocked:
                    bad.append(q)
            rejected[m] = bad
            out.append(f"  {m:{width}}  " + ' · '.join(parts))
        passes = [(not any(q['art'] == 'preis' for q in rejected[m]), not any(q['art'] == 'name' for q in rejected[m])) for m in models]
        rejected = {m: [q['id'] for q in bad] for m, bad in rejected.items()}
        rejected[None] = B.rig_rule(passes, rule)
        n1 = next((q for q in tasks[tid]['fragen'] if q['id'] == 'n1'), None)
        out.append(f"  Bilder {tid}-p.jpg, {tid}-n.jpg" + (f" (n {n1['sha256'][:10]})" if n1 else '') + f" · PDF {info['sha256'][:16]}")
        return out, rejected

    done = [tid for tid in open_ids if complete(tid)]
    rows, wrong_rows, missed = [], [], []
    by_question, by_who, by_store, by_status, by_reason = {}, {}, {}, {}, {}
    right = wrong = wrong_confirmed = 0
    for tid in done:
        out, rejected = row(tid)
        confirmed = rejected.pop(None)
        refused = [m for m in models if rejected[m]]
        if not facts[tid][0]:
            wrong += 1
            wrong_confirmed += confirmed
            wrong_rows += out + ['  -> ' + ('BESTÄTIGT (falsch!)' if confirmed else 'abgelehnt von ' + ', '.join(refused)), '']
            continue
        right += 1
        if confirmed:
            continue
        missed.append(tid)
        rows += out + ['']
        who = ('beide' if len(models) == 2 else 'alle') if len(refused) == len(models) > 1 else ' + '.join(refused)
        who = 'nur ' + who if len(refused) == 1 and len(models) > 1 else who
        by_who[who] = by_who.get(who, 0) + 1
        for qid in sorted({qid for m in refused for qid in rejected[m]}):
            entry = by_question.setdefault(qid, {'zeilen': 0, **{m: 0 for m in models}})
            entry['zeilen'] += 1
            for m in refused:
                entry[m] += qid in rejected[m]
        info = index[tid]
        by_store[info['haendler'].upper()] = by_store.get(info['haendler'].upper(), 0) + 1
        by_status[info['status']] = by_status.get(info['status'], 0) + 1
        for g in info.get('gruende') or ['ohne Grund']:
            by_reason[g] = by_reason.get(g, 0) + 1
    count = lambda d: ' · '.join(f'{k} {v}' for k, v in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))) or '–'  # noqa: E731
    lines = [f"Nicht bestätigte Zeilen der Sonntagsprüfung · {' + '.join(models)} · Regel: {B.RULE_NAMES.get(rule, rule)} ({why})",
             f"Richtige offene Zeilen: {right} · bestätigt {right - len(missed)} · nicht bestätigt {len(missed)}"
             + (f" · ohne vollständige Antworten (nicht gezählt): {len(open_ids) - len(done)}" if len(done) < len(open_ids) else ''),
             f"Abgelehnt von: {count(by_who)}",
             'Abgelehnte Fragen (eine Zeile kann mehrfach zählen):']
    for qid in sorted(by_question, key=lambda k: -by_question[k]['zeilen']):
        e = by_question[qid]
        lines.append(f"  {QUESTION_NAMES.get(qid, qid)}: {e['zeilen']} Zeilen (" + ', '.join(f'{m} {e[m]}' for m in models) + ')')
    lines += [f"Nach Händler: {count(by_store)}", f"Nach Status: {count(by_status)}", f"Nach Grund im Leser: {count(by_reason)}",
              'Zeichen: ✓ angenommen · ✗ abgelehnt · (X) Preisfrage mit „keiner passt“ (zählt sonntags nicht als Ablehnung) · '
              'l1 liest frei und entscheidet nicht mit (✓/✗ = passt zur eigenen Beschreibung, ? = unklar)', '',
              f"Falsch zugeordnete offene Zeilen laut Referenz: {wrong} · davon bestätigt: {wrong_confirmed}", ''] + wrong_rows
    lines += ['Nicht bestätigte richtige Zeilen:', ''] + rows
    summary = {'modelle': list(models), 'regel': rule, 'richtig': right, 'nicht_bestaetigt': missed, 'nicht_bestaetigt_anzahl': len(missed),
               'fragen': by_question, 'abgelehnt_von': by_who, 'haendler': by_store, 'falsch': wrong, 'falsch_bestaetigt': wrong_confirmed}
    return lines, summary


def _counter_cases(open_ids, index, tasks, facts):
    """0.9.30: Gegenproben. Unter den richtigen offenen Referenzzeilen sind nur fünf falsch zugeordnete – zu wenige, um
    zu sehen, wie oft eine Regel Falsches durchlässt. Deshalb künstlich falsche Zeilen aus vorhandenen Antworten: T1
    (Beschreibung D) und T2 (Preis N) sind richtig zugeordnete offene Zeilen derselben Seite; die Zeile „D kostet N“
    ist falsch. Ihre Preisfragen sind die von T2 (Ausschnitt um N, D steht unter den Antworten), ihre Gegenfrage die
    von T1 (Ausschnitt um D, N steht unter den Antworten). Ein Modell hätte sie bestätigt, wenn es bei T2 in beiden
    Reihenfolgen D gewählt hat (p) und bei T1 N oder „keiner passt“ (n). Kostet keine Rig-Zeit."""
    by_page = {}
    for tid in open_ids:
        if facts[tid][0]:
            by_page.setdefault((index[tid]['sha256'], index[tid]['seite']), []).append(tid)
    cases = []
    for group in by_page.values():
        for t1 in group:
            i1 = index[t1]
            text = i1['kandidaten'][i1['eigener_kandidat']]
            names = [q for q in tasks[t1]['fragen'] if q['art'] == 'name']
            for t2 in group:
                i2 = index[t2]
                if t2 == t1 or text == i2['kandidaten'][i2['eigener_kandidat']] \
                        or i2['preis_cent'] in (i1['preis_cent'], i1.get('app_preis_cent')):
                    continue  # gleiche Beschreibung oder gleicher Preis: die Zeile wäre nicht falsch
                prices = [q for q in tasks[t2]['fragen'] if q['art'] == 'preis']
                p = {q['id']: next((o['key'] for o in q['optionen'] if o['text'] == text), None) for q in prices}
                wanted = {i2['preis_cent'], i2.get('app_preis_cent')} - {None}
                n = {q['id']: [k for k, c in (q.get('preis') or {}).items() if c in wanted] for q in names}
                if prices and names and all(p.values()) and all(n.values()):
                    cases.append({'beschreibung_von': t1, 'preis_von': t2, 'p': p, 'n': {k: v + ['X'] for k, v in n.items()}})
    return cases


def evaluate(state):
    d = rig_dir(state)
    job = _read(d / 'plan.json')
    if not job:
        return None
    index, tasks = job['index'], {t['id']: t for t in job['tasks']}
    offers = _reference_offers(index)
    facts, collective = {}, set()
    for tid, info in index.items():
        page_offers = offers.get((info.get('referenz'), info['haendler'], info['seite']), [])
        own_ok, alt, right_prices = truth(info, page_offers)
        facts[tid] = (own_ok, alt, right_prices)
        if is_collective(info, page_offers):
            collective.add(tid)
    open_ids = [tid for tid in index if index[tid]['status'] != 'bestaetigt' and tid not in collective]
    open_right = sum(1 for tid in open_ids if facts[tid][0])
    states = _read(d / 'modelle.json', {}) or {}
    answered = {}
    for model in list(states) + [m for m in MODELS if m not in states]:
        got = load_answers(d, model)
        if got:
            answered[model] = plan_answers(d, model, job, got=got)
    report = {'stand': time.time(), 'aufgaben': len(index), 'offen': len(open_ids), 'offen_richtig': open_right,
              'offen_falsch': len(open_ids) - open_right, 'fehlende_seiten': len(job.get('fehlende_seiten', [])), 'modelle': {}, 'paare': {}}
    lines = [f"Rig-Messung · {len(index)} Angebote auf {len({(i['sha256'], i['seite']) for i in index.values()})} Referenzseiten"
             f" ({report['fehlende_seiten']} Seiten fehlen im Archiv des Pi)",
             f"Offene Zeilen (ohne Rechenprobe): {len(open_ids)}, davon laut Referenz richtig zugeordnet {open_right}, falsch {len(open_ids) - open_right}"
             f" ({len(collective)} Sammelzeilen wie „Kochtopf ab 19,99“ nicht gezählt)",
             '']

    def answer_of(model, tid, qid):
        a = answered[model].get((tid, qid))
        return None if not a or a.get('status') != 'observed' else a.get('antwort')

    def passes(model, tid):
        """(Preisfragen bestanden, Gegenfrage bestanden) wie in der Wochenprüfung (bildpruefung.verdict)."""
        task = tasks[tid]
        price = [q for q in task['fragen'] if q['art'] == 'preis']
        name = [q for q in task['fragen'] if q['art'] == 'name']
        return (bool(price) and all(answer_of(model, tid, q['id']) == q['erwartet'] for q in price),
                all(answer_of(model, tid, q['id']) in {q['erwartet'], 'X', *(q.get('auch') or ())} for q in name))

    def fake(model, case):
        """Dasselbe für eine Gegenprobe (künstlich falsche Zeile, _counter_cases)."""
        return (all(answer_of(model, case['preis_von'], qid) == key for qid, key in case['p'].items()),
                all(answer_of(model, case['beschreibung_von'], qid) in keys for qid, keys in case['n'].items()))

    def rule_ok(model, tid, qids):
        task = tasks[tid]
        if qids == WEEK_RULE:  # wie die Wochenprüfung (bildpruefung.verdict 'rig_ok'): Gegenfrage darf "X" sagen
            return all(passes(model, tid))
        need = [q for q in task['fragen'] if q['id'] in qids]
        return bool(need) and all(_own(q, answer_of(model, tid, q['id']), index[tid]) for q in need)

    def complete(model, tid):
        return all((tid, q['id']) in answered[model] for q in tasks[tid]['fragen'])

    best = None
    for model, got in answered.items():
        info = states.get(model, {})
        per_q = {}
        for tid, task in tasks.items():
            group = 'offen' if index[tid]['status'] != 'bestaetigt' else 'bestaetigt'
            for q in task['fragen']:
                if (tid, q['id']) not in got:
                    continue
                v = judge(q, answer_of(model, tid, q['id']), index[tid], facts[tid][1], facts[tid][2])
                per_q.setdefault(f"{q['id']}_{group}", {}).setdefault(v, 0)
                per_q[f"{q['id']}_{group}"][v] += 1
        rules = {}
        done_open = [tid for tid in open_ids if complete(model, tid)]
        for name, qids in (('woche', WEEK_RULE), ('p1+p2+n1', ('p1', 'p2', 'n1')), ('p1+p2+n1+l1', ('p1', 'p2', 'n1', 'l1')), ('p1+p2', ('p1', 'p2'))):
            ok = sum(1 for tid in done_open if facts[tid][0] and rule_ok(model, tid, qids))
            bad = sum(1 for tid in done_open if not facts[tid][0] and rule_ok(model, tid, qids))
            right = sum(1 for tid in done_open if facts[tid][0])
            rules[name] = {'bestaetigt_richtig': ok, 'richtige_zeilen': right, 'bestaetigt_falsch': bad,
                           'falsche_zeilen': len(done_open) - right, 'fehlerquote': round(bad / max(1, ok + bad), 4),
                           'fehlerquote_obergrenze_95': round(upper_bound(bad, ok + bad), 4)}
        # Korrekturvorschläge: p1 und p2 wählen übereinstimmend dieselbe andere Beschreibung. Auf einer richtigen Zeile
        # ist jeder Vorschlag schädlich (die richtige Zeile ginge verloren), auch wenn der Nachbar zufällig gleich viel kostet.
        fix_ok = fix_bad = fix_harm = 0
        for tid in done_open:
            qs = {q['id']: q for q in tasks[tid]['fragen']}
            if 'p2' not in qs:
                continue
            a1, a2 = answer_of(model, tid, 'p1'), answer_of(model, tid, 'p2')
            if a1 in (None, 'X') or a2 in (None, 'X'):
                continue
            j1, j2 = qs['p1']['kandidat'][a1], qs['p2']['kandidat'][a2]
            if j1 == j2 != index[tid]['eigener_kandidat']:
                if facts[tid][0]:
                    fix_harm += 1
                elif facts[tid][1][j1]:
                    fix_ok += 1
                else:
                    fix_bad += 1
        # Ausblenden wahrscheinlicher Zeilen bei Widerspruch (p1 oder p2 wählt etwas anderes)
        hide_right = hide_wrong = 0
        for tid in done_open:
            if index[tid]['status'] != 'wahrscheinlich':
                continue
            if any(answer_of(model, tid, q['id']) not in (None, q['erwartet'], 'X') for q in tasks[tid]['fragen'] if q['art'] == 'preis'):
                if facts[tid][0]:
                    hide_right += 1
                else:
                    hide_wrong += 1
        report['modelle'][model] = {'zustand': info.get('zustand'), 'grund': info.get('grund'), 'antworten': len(got),
                                    'offene_zeilen_fertig': len(done_open), 'sekunden_je_antwort': info.get('sekunden_je_antwort'),
                                    'im_grafikspeicher': info.get('im_grafikspeicher'), 'geladen_gb': info.get('geladen_gb'),
                                    'fragen': per_q, 'regeln': rules,
                                    'korrektur': {'richtig': fix_ok, 'falsch': fix_bad, 'auf_richtiger_zeile': fix_harm},
                                    'ausblenden_wahrscheinlich': {'richtige_zeilen_verloren': hide_right, 'falsche_zeilen_ausgeblendet': hide_wrong}}
        r = rules['woche']
        acc = lambda k: (lambda c: f"{100 * c.get('richtig', 0) / max(1, sum(c.values())):.1f} %" if c else '–')(per_q.get(k, {}))  # noqa: E731
        lines += [f"{model}  [{info.get('zustand') or '?'}{' – ' + info['grund'] if info.get('grund') else ''}]",
                  f"  {len(got)} Antworten · {'?' if info.get('sekunden_je_antwort') is None else info['sekunden_je_antwort']} s je Antwort"
                  f" (erste mit Laden {info.get('erste_antwort_sekunden', '?')} s) · im Grafikspeicher: "
                  f"{'?' if info.get('im_grafikspeicher') is None else str(round(100 * info['im_grafikspeicher'])) + ' %'}"
                  + _invalid_note(got.values()),
                  f"  Treffer offene Zeilen: p1 {acc('p1_offen')} · p2 {acc('p2_offen')} · n1 {acc('n1_offen')} · l1 {acc('l1_offen')}"
                  f" · bestätigte Stichprobe: p1 {acc('p1_bestaetigt')} · n1 {acc('n1_bestaetigt')}"]
        for name, x in rules.items():
            lines.append(f"  Regel {name:12} bestätigt {x['bestaetigt_richtig']} von {x['richtige_zeilen']} richtigen offenen Zeilen, "
                         f"fälschlich {x['bestaetigt_falsch']} von {x['falsche_zeilen']} falschen · Fehlerquote {100 * x['fehlerquote']:.2f} % "
                         f"(95-%-Obergrenze {100 * x['fehlerquote_obergrenze_95']:.1f} %)")
        lines += [f"  Korrekturvorschläge (p1 und p2 einig auf andere Beschreibung): auf falschen Zeilen {fix_ok} richtig, {fix_bad} falsch;"
                  f" auf richtigen Zeilen {fix_harm} (schädlich; zugleich Schätzung, wie oft p1+p2 eine falsche Zuordnung"
                  f" bestätigen würden: {100 * fix_harm / max(1, len([t for t in done_open if facts[t][0]])):.1f} %)",
                  f"  Wahrscheinliche Zeilen mit Widerspruch: {hide_wrong} falsche zu Recht ausgeblendet, {hide_right} richtige verloren", '']
        if len(done_open) >= .9 * len(open_ids) and (best is None or (r['fehlerquote_obergrenze_95'], -r['bestaetigt_richtig']) < best[1]):
            best = (model, (r['fehlerquote_obergrenze_95'], -r['bestaetigt_richtig']))
    names = list(answered)
    done_models = [m for m in names if sum(1 for tid in open_ids if complete(m, tid)) >= .9 * max(1, len(open_ids))]
    for i, m1 in enumerate(names):
        for m2 in names[i + 1:]:
            both = [tid for tid in open_ids if complete(m1, tid) and complete(m2, tid)]
            if not both:
                continue
            ok = sum(1 for tid in both if facts[tid][0] and rule_ok(m1, tid, WEEK_RULE) and rule_ok(m2, tid, WEEK_RULE))
            bad = sum(1 for tid in both if not facts[tid][0] and rule_ok(m1, tid, WEEK_RULE) and rule_ok(m2, tid, WEEK_RULE))
            right = sum(1 for tid in both if facts[tid][0])
            report['paare'][f'{m1} + {m2}'] = {'bestaetigt_richtig': ok, 'richtige_zeilen': right, 'bestaetigt_falsch': bad,
                                               'falsche_zeilen': len(both) - right, 'fehlerquote_obergrenze_95': round(upper_bound(bad, ok + bad), 4)}
            if m1 not in done_models or m2 not in done_models:  # fertig gemessene Paare stehen unten bei den Sonntagsregeln
                lines.append(f"Paar {m1} + {m2} (teilweise gemessen): bestätigt {ok} von {right} richtigen, fälschlich {bad} von "
                             f"{len(both) - right} falschen (95-%-Obergrenze {100 * upper_bound(bad, ok + bad):.1f} %)")
    if best:
        r = report['modelle'][best[0]]['regeln']['woche']
        report['kurz'] = (f"Bestes Einzelmodell {best[0]}: {r['bestaetigt_richtig']} von {r['richtige_zeilen']} richtigen offenen Zeilen bestätigt, "
                          f"{r['bestaetigt_falsch']} falsch bestätigt.")
    # 0.9.30: Sonntagsregeln – jede Regel mit jedem Paar bzw. jeder Dreiergruppe fertig gemessener Modelle verschiedener
    # Familien, gezählt an den richtigen und falschen offenen Zeilen und an den Gegenproben
    cases = _counter_cases(open_ids, index, tasks, facts)
    report['gegenproben'] = len(cases)
    combos = [((m,), 'einzeln') for m in done_models]
    for i, m1 in enumerate(done_models):
        for j in range(i + 1, len(done_models)):
            m2 = done_models[j]
            if family(m1) == family(m2):
                continue
            combos += [((m1, m2), 'streng'), ((m1, m2), 'gegenfrage_einer')]
            combos += [((m1, m2, m3), 'zwei_von_drei') for m3 in done_models[j + 1:] if family(m3) not in (family(m1), family(m2))]
    table = []
    for ms, rule in combos:
        r = 'streng' if rule == 'einzeln' else rule
        rows = [tid for tid in open_ids if all(complete(m, tid) for m in ms)]
        hits = [tid for tid in rows if B.rig_rule([passes(m, tid) for m in ms], r)]
        fakes = [c for c in cases if all(complete(m, c['preis_von']) and complete(m, c['beschreibung_von']) for m in ms)]
        fake_ok = sum(1 for c in fakes if B.rig_rule([fake(m, c) for m in ms], r))
        right = sum(1 for tid in rows if facts[tid][0])
        table.append({'modelle': list(ms), 'regel': rule, 'bestaetigt_richtig': sum(1 for tid in hits if facts[tid][0]),
                      'richtige_zeilen': right, 'bestaetigt_falsch': sum(1 for tid in hits if not facts[tid][0]),
                      'falsche_zeilen': len(rows) - right, 'gegenproben': len(fakes), 'gegenproben_bestaetigt': fake_ok,
                      'gegenproben_obergrenze_95': round(upper_bound(fake_ok, len(fakes)), 4)})
    table.sort(key=lambda x: (-x['bestaetigt_richtig'], x['gegenproben_bestaetigt'], len(x['modelle'])))
    report['sonntagsregeln'] = table
    chosen, rule, why = check_plan(state, report=report)
    chosen = [m for m in chosen if m in answered]
    if table:
        lines += ['', f"Sonntagsregeln (fertig gemessene Modelle) · Gegenproben: {len(cases)} künstlich falsche Zeilen (Beschreibung einer "
                      'richtigen Zeile mit dem Preis einer Nachbarzeile derselben Seite, aus den vorhandenen Antworten) · gewählt wird die '
                      f"Regel mit den meisten Bestätigungen bei höchstens {100 * MAX_ERROR:.0f} % falsch und höchstens "
                      f"{100 * MAX_COUNTER:.0f} % der Gegenproben (95-%-Obergrenze), immer mit mindestens zwei Modellen"]
        for x in table:
            mark = '→' if (sorted(x['modelle']), x['regel']) == (sorted(chosen), rule) else ' '
            lines.append(f"{mark} {' + '.join(x['modelle'])} · {B.RULE_NAMES.get(x['regel'], x['regel'])}: {x['bestaetigt_richtig']} von "
                         f"{x['richtige_zeilen']} richtigen bestätigt · falsch bestätigt: {x['bestaetigt_falsch']} von {x['falsche_zeilen']} echten, "
                         f"{x['gegenproben_bestaetigt']} von {x['gegenproben']} Gegenproben "
                         f"(95-%-Obergrenze {100 * x['gegenproben_obergrenze_95']:.1f} %)")
    if chosen:
        listing, report['nicht_bestaetigt'] = _unconfirmed(chosen, why, open_ids, index, tasks, facts, answered, rule=rule)
        B._atomic(d / 'nicht_bestaetigt.txt', '\n'.join(listing) + '\n')
        u = report['nicht_bestaetigt']
        report['sonntag'] = {'modelle': chosen, 'regel': rule, 'auswahl': why, 'bestaetigt_richtig': u['richtig'] - u['nicht_bestaetigt_anzahl'],
                             'richtige_zeilen': u['richtig'], 'zeilen': _row_verdicts(chosen, rule, open_ids, tasks, complete, passes, answer_of)}
        lines += ['', f"Sonntagsprüfung mit {' + '.join(chosen)} ({B.RULE_NAMES.get(rule, rule)}): {u['nicht_bestaetigt_anzahl']} von "
                      f"{u['richtig']} richtigen offenen Zeilen nicht bestätigt; je Zeile die Antworten in rig/nicht_bestaetigt.txt"]
        report['kurz'] = (report.get('kurz', '') + f" Sonntag: {' + '.join(chosen)}, {B.RULE_NAMES.get(rule, rule)} – "
                          f"{u['richtig'] - u['nicht_bestaetigt_anzahl']} von {u['richtig']} richtigen offenen Zeilen.").strip()
    _write(d / 'auswertung.json', report)
    B._atomic(d / 'auswertung.txt', '\n'.join(lines) + '\n')
    return report


# ---------------------------------------------------------------- Suchbegriffe je Angebot (einmal je Woche)

TAG_SYSTEM = (
    'Du ordnest Artikel aus deutschen Supermarkt- und Drogerieprospekten Einkaufsbegriffen zu. Gib für jeden Artikel '
    '1 bis 5 Begriffe an, wie jemand sie auf einen Einkaufszettel schreibt: zuerst den genauesten Gattungsbegriff, dann '
    'gängige Synonyme, zuletzt höchstens einen Oberbegriff, den man so auf einen Zettel schreibt (Schokolade, Käse, '
    'Waschmittel). Beispiele: "Kerrygold Original Irische Butter" -> ["Butter"]; "Kerrygold Extra" -> ["Streichfett", '
    '"Butterersatz"]; "M&M\'S Peanut" -> ["Schokolinsen", "Schokodragees", "Schokolade"]; "Tempo Classic" -> '
    '["Taschentücher"]; "Hakle Kamille" -> ["Toilettenpapier", "Klopapier"]; "Meggle Kräuterbutter" -> ["Kräuterbutter"]; '
    '"Edelstahl-Pfanne Ø 28 cm" -> ["Pfanne"]. Keine Marken, keine Mengen, keine Eigenschaften wie "lecker" oder '
    '"günstig", keine zu allgemeinen Begriffe wie Lebensmittel, Süßigkeiten, Getränke, Drogerieartikel, Angebot. Keine '
    'verwandten anderen Produkte: Küchentücher sind kein Toilettenpapier, Taschentücher kein Toilettenpapier, Schoko-Eier '
    'keine Eier, Katzenfutter kein Lachs. Keine Zutaten und keine Füllungen, nur das Produkt selbst: "Börekstangen | '
    'Strudelteigrolle, gefüllt mit Rinderhackfleisch" -> ["Börek"], nicht Hackfleisch; "Lasagne Bolognese" -> '
    '["Lasagne", "Fertiggericht"]; "Schnittkäse aus Heumilch" -> ["Käse"], nicht Milch. Ist der Artikel unklar, gib eine leere Liste. Nur JSON: {"1": [...], "2": [...]}')
TAG_VERSION = 3  # Stand der Anweisung (nicht im Schlüssel: gespeicherte Begriffe bleiben gültig)


def text_chat(url, model, system, user, fmt, num_predict, timeout=600):
    body = {'model': model, 'stream': False, 'think': False, 'keep_alive': '30m', 'format': fmt,
            'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
            'options': {'num_ctx': 4096, 'num_predict': num_predict, 'temperature': 0, 'seed': 7}}
    try:
        return call(url, '/api/chat', body, timeout=timeout)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode('utf-8', 'replace')[:300]
        if exc.code == 400 and 'think' in text:
            body.pop('think')
            return call(url, '/api/chat', body, timeout=timeout)
        raise ModelFailure(f'HTTP {exc.code}: {text}') from None


def _tag_key(r):
    # ohne TAG_VERSION: die schon vergebenen Begriffe (erstes Mal: über 2000 Artikel, gut eine Stunde) bleiben gültig;
    # die genauere Anweisung gilt für neue Artikel, Fehlgriffe fängt der Abgleich in Home Assistant ab
    return _sha(json.dumps([r.get('artikel') or '', (r.get('beschreibung') or '')[:80]], ensure_ascii=False).encode())[:16]


def suchbegriffe_aus_cache(state, rows):
    """Bekannte Suchbegriffe (frühere Wochen) ohne Rig setzen; liefert die Anzahl versehener Zeilen."""
    cache = _read(Path(state) / 'rig' / 'suchbegriffe.json', {}) or {}
    n = 0
    for r in rows:
        if not r.get('suchbegriffe') and cache.get(_tag_key(r)):
            r['suchbegriffe'] = cache[_tag_key(r)]
            n += 1
    return n


def _tag_answer(url, model, user, fmt, num_predict, say):
    """Eine Anfrage nach Suchbegriffen. Fällt das Modell aus oder antwortet nicht: entladen, Pause, noch ein Versuch, dann
    RigCrash. Bis 0.9.36 wurde jede Anfrage einzeln übersprungen – bei einem toten Modell je bis zu 10 Minuten."""
    for attempt in (1, 2):
        try:
            return text_chat(url, model, TAG_SYSTEM, user, fmt, num_predict)
        except (ModelFailure, OSError) as exc:
            if isinstance(exc, ModelFailure) and not transient(exc):
                raise
            if attempt == 2:
                raise RigCrash(f'{model} auf dem Rig ausgefallen ({str(exc)[:160]})') from None
            say(f'{model}: Ausfall auf dem Rig ({str(exc)[:100]}), Modell neu laden, neuer Versuch in {WEEK_RETRY_PAUSE} s')
            unload(url, model)
            time.sleep(WEEK_RETRY_PAUSE)


def _tag_models(state, url, env):
    """Modelle für die Suchbegriffe, der Reihe nach: die der Wochenprüfung, dann das bewährte Standardmodell. Nur schon
    geladene Modelle; das erste gilt immer (wie bisher)."""
    wanted = list(dict.fromkeys([*check_models(state, env)[0], *DEFAULT_CHECK]))
    have = tags(url)
    return [m for i, m in enumerate(wanted) if i == 0 or full_name(m) in have]


def suchbegriffe(state, url, model, rows, say=print, batch=20):
    """Setzt row['suchbegriffe'] für alle rows. Antworten je Artikeltext in rig/suchbegriffe.json (über Wochen gültig);
    gefragt werden nur unbekannte Texte. Liefert die Anzahl neu gefragter Artikel."""
    path = rig_dir(state) / 'suchbegriffe.json'
    cache = _read(path, {}) or {}
    todo, seen = [], set()
    for r in rows:
        k = _tag_key(r)
        if k not in cache and k not in seen and (r.get('artikel') or '').strip():
            todo.append(r)
            seen.add(k)
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        user = '\n'.join(f"{n + 1}: {r['artikel'][:90]}" + (f" | {r['beschreibung'][:80]}" if r.get('beschreibung') else '')
                         for n, r in enumerate(part))
        keys = [str(n + 1) for n in range(len(part))]
        fmt = {'type': 'object', 'required': keys, 'additionalProperties': False,
               'properties': {k: {'type': 'array', 'maxItems': 5, 'items': {'type': 'string', 'maxLength': 40}} for k in keys}}
        try:
            reply = _tag_answer(url, model, user, fmt, 40 * len(part), say)
            antwort = json.loads((reply.get('message') or {}).get('content') or '{}')
        except RigCrash:
            raise
        except (ModelFailure, ValueError) as exc:
            say(f'Suchbegriffe: Anfrage übersprungen ({str(exc)[:80]})')
            continue
        for n, r in enumerate(part):
            werte = antwort.get(str(n + 1)) if isinstance(antwort, dict) else None
            if isinstance(werte, list):
                sauber = []
                for w in werte:
                    w = re.sub(r'\s+', ' ', str(w)).strip(' .,;')
                    if 2 <= len(w) <= 40 and w.lower() not in {x.lower() for x in sauber}:
                        sauber.append(w)
                cache[_tag_key(r)] = sauber[:5]
        _write(path, cache)
        say(f'Suchbegriffe auf dem Rig: {min(i + batch, len(todo))} von {len(todo)} neuen Artikeln')
    for r in rows:
        r['suchbegriffe'] = cache.get(_tag_key(r), [])
    return len(todo)


def suchbegriffe_ergaenzen(state, env=None, say=print):
    """Nach der Bildprüfung: alle angezeigten Zeilen der Wochentabelle mit Suchbegriffen versehen und neu schreiben
    (CSV-Spalte „Suchbegriffe“, die die Home-Assistant-Integration für den Abgleich nutzt)."""
    from .wochentabelle import visible, write_outputs
    env = os.environ if env is None else env
    url = known_rig(state, env)
    if not url:
        raise RigGone('Rig nicht erreichbar (Ollama auf Port 11434)')
    table = _read(Path(state) / 'angebotstabelle.json')
    if not table:
        return 0
    rows, models = [r for r in table['angebote'] if visible(r)], _tag_models(state, url, env)
    claim_priority(state)
    try:
        for i, model in enumerate(models):
            try:
                neu = suchbegriffe(state, url, model, rows, say)
                break
            except RigCrash as exc:
                if i + 1 == len(models):
                    # was bis zum Ausfall beantwortet ist, trotzdem in die Tabelle
                    if suchbegriffe_aus_cache(state, rows):
                        write_outputs(state, table)
                    raise
                say(f'{str(exc)[:200]} – Suchbegriffe mit {models[i + 1]}')
    finally:
        release_priority(state)
    table['zusammenfassung']['suchbegriffe'] = {'modell': model, 'neu_gefragt': neu, 'zeit': time.time()}
    write_outputs(state, table)
    return neu
