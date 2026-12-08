"""Verbindung zum Modell auf dem Jetson: Ollama-HTTP-API, optional ueber einen SSH-Tunnel."""
import base64
import json
import re
import select
import socket
import subprocess
import time
import urllib.error
import urllib.request

from . import config as config_mod


class JetsonError(RuntimeError):
    pass


class Ollama:
    def __init__(self, url, model, num_ctx=8192, think=False, temperature=0.1, timeout=600):
        self.url = url.rstrip('/')
        self.model = model
        self.num_ctx = num_ctx
        self.think = think
        self.temperature = temperature
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.calls = 0
        self.seconds = 0.0

    def _post(self, path, body, timeout=None):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with self.opener.open(req, timeout=timeout or self.timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read(1000).decode('utf-8', errors='replace')
            raise JetsonError(f'Ollama HTTP {exc.code}: {detail[:300]}') from None
        except socket.timeout:
            raise JetsonError(f'Zeitüberschreitung nach {timeout or self.timeout} s bei {path}.') from None
        except (urllib.error.URLError, ConnectionError) as exc:
            raise JetsonError(f'Ollama nicht erreichbar ({self.url}): {getattr(exc, "reason", exc)}') from None

    def _get(self, path, timeout=10):
        try:
            with self.opener.open(self.url + path, timeout=timeout) as response:
                return json.loads(response.read())
        except (urllib.error.URLError, socket.timeout, ConnectionError, ValueError) as exc:
            raise JetsonError(f'Ollama nicht erreichbar ({self.url}): {getattr(exc, "reason", exc)}') from None

    def models(self):
        return [m.get('name') or m.get('model') for m in self._get('/api/tags').get('models', [])]

    def wait_ready(self, seconds=120):
        deadline = time.monotonic() + seconds
        last = None
        while True:
            try:
                names = self.models()
                if self.model not in names:
                    raise JetsonError(f'Modell {self.model} ist auf dem Jetson nicht installiert '
                                      f'(vorhanden: {", ".join(n for n in names if n) or "keine"}).')
                return
            except JetsonError as exc:
                if 'nicht installiert' in str(exc):
                    raise
                last = exc
            if time.monotonic() >= deadline:
                raise JetsonError(f'Jetson/Ollama nicht bereit: {last}')
            time.sleep(min(5, max(0.2, deadline - time.monotonic())))

    def chat(self, system, user, schema, images=None, num_predict=700):
        """Ein Modellaufruf mit JSON-Schema. Liefert (antwort_dict, statistik)."""
        message = {'role': 'user', 'content': user}
        if images:
            message['images'] = [base64.b64encode(img).decode() for img in images]
        body = {
            'model': self.model, 'stream': False, 'think': bool(self.think), 'keep_alive': '10m',
            'format': schema,
            'messages': [{'role': 'system', 'content': system}, message],
            'options': {'num_ctx': self.num_ctx, 'num_predict': num_predict,
                        'temperature': self.temperature, 'top_p': 0.9, 'top_k': 20, 'seed': 42},
        }
        started = time.monotonic()
        reply = self._post('/api/chat', body)
        elapsed = time.monotonic() - started
        self.calls += 1
        self.seconds += elapsed
        content = (reply.get('message') or {}).get('content', '')
        seconds = lambda key: round((reply.get(key) or 0) / 1e9, 1)
        stats = {'sekunden': round(elapsed, 1), 'prompt_tokens': reply.get('prompt_eval_count'),
                 'antwort_tokens': reply.get('eval_count'), 'abbruch': reply.get('done_reason'),
                 'ladezeit_s': seconds('load_duration'), 'prompt_s': seconds('prompt_eval_duration'),
                 'antwort_s': seconds('eval_duration')}
        return parse_json(content), stats, content

    def unload(self):
        try:
            self._post('/api/generate', {'model': self.model, 'keep_alive': 0, 'stream': False}, timeout=30)
        except JetsonError:
            pass


def parse_json(text):
    if not isinstance(text, str):
        raise JetsonError('Leere Modellantwort.')
    clean = text.strip()
    if clean.startswith('```'):
        clean = clean.split('\n', 1)[-1].rsplit('```', 1)[0]
    # Denkmodelle koennen vor dem JSON Text ausgeben; das erste vollstaendige Objekt zaehlt.
    start = clean.find('{')
    if start > 0:
        clean = clean[start:]
    try:
        value = json.loads(clean)
    except ValueError:
        try:
            value, _ = json.JSONDecoder().raw_decode(clean)
        except ValueError:
            raise JetsonError('Modellantwort ist kein gültiges JSON: ' + text[:200]) from None
    if not isinstance(value, dict):
        raise JetsonError('Modellantwort ist kein JSON-Objekt.')
    return value


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _port_open(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=1):
            return True
    except OSError:
        return False


HELPER_VERSION = 2  # jetson/jetson_sitzung.py, meldet sich mit 'HALLO <n>'


class Tunnel:
    """ssh -L zum Ollama des Jetson.

    Mit sitzung=True startet der eingeschraenkte Schluessel auf dem Jetson den Helfer jetson_sitzung.py:
    Er reserviert Ollama (gemeinsame Sperren, Speichergrenzen, Schutzdienst angehalten), meldet 'BEREIT'
    und stellt alles wieder her, sobald diese Verbindung endet - auch bei Abbruch oder Netzproblemen.
    """
    SSH = 'ssh'

    def __init__(self, target, key, remote_port=11434, session=False, wait_seconds=1500):
        self.target = target
        self.key = config_mod.home_path(key)
        self.remote_port = remote_port
        self.session = session
        self.wait_seconds = wait_seconds
        self.process = None
        self.port = None
        self.helper_version = 0

    def __enter__(self):
        if not self.key.is_file():
            raise JetsonError(f'SSH-Schlüssel für den Jetson fehlt: {self.key}. install.py erneut ausführen.')
        self.port = _free_port()
        args = [self.SSH, '-T', '-i', str(self.key), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=15',
                '-o', 'ServerAliveCountMax=4', '-o', 'StrictHostKeyChecking=accept-new',
                '-L', f'127.0.0.1:{self.port}:127.0.0.1:{self.remote_port}', self.target]
        if not self.session:
            args.insert(1, '-N')
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE if self.session else subprocess.DEVNULL,
                                        stdout=subprocess.PIPE if self.session else subprocess.DEVNULL,
                                        stderr=subprocess.PIPE)
        try:
            if self.session:
                self._await_session()
            self._await_port()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _failure(self, prefix):
        error = self.process.stderr.read().decode('utf-8', errors='replace').strip() if self.process.stderr else ''
        return JetsonError(prefix + (error[-300:] or 'unbekannt'))

    def _await_session(self):
        deadline = time.monotonic() + self.wait_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise JetsonError('Jetson-Sitzung meldet sich nicht (Zeitüberschreitung).')
            ready, _, _ = select.select([self.process.stdout], [], [], min(remaining, 5))
            if not ready:
                continue
            line = self.process.stdout.readline().decode('utf-8', errors='replace').strip()
            if not line:
                raise self._failure('SSH-Verbindung zum Jetson fehlgeschlagen: ')
            word, _, rest = line.partition(' ')
            if word == 'HALLO':
                self.helper_version = int(rest) if rest.isdigit() else 0
            elif word == 'BEREIT':
                if self.helper_version < HELPER_VERSION:
                    print('Hinweis: Der Helfer auf dem Jetson ist veraltet und nimmt keine Rücksicht auf den '
                          'Sprachassistenten. Bitte install.py ausführen und den Jetson-Helfer aktualisieren.', flush=True)
                return
            if word == 'WARTE':
                print('Jetson: ' + rest, flush=True)
            elif word == 'BESETZT':
                raise JetsonError('Jetson besetzt: ' + rest)
            elif word == 'FEHLER':
                raise JetsonError('Jetson-Sitzung: ' + rest)

    def _await_port(self):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise self._failure('SSH-Tunnel zum Jetson fehlgeschlagen: ')
            if _port_open(self.port):
                return
            time.sleep(0.3)
        raise JetsonError('SSH-Tunnel zum Jetson kam nicht zustande (Zeitüberschreitung).')

    @property
    def url(self):
        return f'http://127.0.0.1:{self.port}'

    def __exit__(self, *exc):
        if not self.process:
            return False
        if self.process.poll() is None:
            self._stop()
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream:
                stream.close()
        return False

    def _stop(self):
        if self.session:
            # Verbindung sauber beenden; der Helfer stellt den Jetson dann wieder her.
            try:
                self.process.stdin.close()
                self.process.wait(150)
                return
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.process.terminate()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def magic_packet(mac, broadcast='255.255.255.255'):
    if not re.fullmatch(r'(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}', mac or ''):
        raise JetsonError('Ungültige MAC-Adresse für Wake-on-LAN.')
    packet = b'\xff' * 6 + bytes.fromhex(re.sub('[:-]', '', mac)) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for port in (9, 7):
            sock.sendto(packet, (broadcast, port))
