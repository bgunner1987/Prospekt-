"""Testhilfen: nachgebautes Home Assistant (REST-API) und nachgebautes Ollama, beide lokal im Thread."""
import json
import re
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

PROGRAMM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROGRAMM))
BEISPIEL = PROGRAMM / 'beispiele' / 'angebotstabelle-beispiel.csv'


class _Server:
    def __init__(self, handler_klasse):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler_klasse)
        self.server.daten = self
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server.server_port}'

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class _Basis(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, daten):
        roh = json.dumps(daten).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def _koerper(self):
        n = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(n)) if n else None


class FakeHA(_Server):
    """Eine To-do-Liste wie in Home Assistant. Token: 'geheim'."""

    def __init__(self, eintraege, entity='todo.einkaufsliste', beschreibung=False, alte_antwortform=False):
        self.entity = entity
        self.beschreibung = beschreibung
        self.alte_antwortform = alte_antwortform
        self.items = [{'uid': uuid.uuid4().hex, 'summary': s, 'status': 'needs_action'} for s in eintraege]
        self.aufrufe = []
        self.sensoren = {}
        self.fehler_bei_update = False
        super().__init__(self._handler())

    def text(self):
        return [i['summary'] for i in self.items]

    def item(self, anfang):
        return next(i for i in self.items if i['summary'].startswith(anfang))

    def _handler(self):
        fake = self

        class H(_Basis):
            def _auth(self):
                if self.headers.get('Authorization') != 'Bearer geheim':
                    self._json(401, {'message': 'Unauthorized'})
                    return False
                return True

            def do_GET(self):
                if not self._auth():
                    return
                pfad = urlsplit(self.path).path
                fake.aufrufe.append(('GET', pfad, None))
                if pfad == '/api/':
                    return self._json(200, {'message': 'API running.'})
                if pfad == '/api/states':
                    return self._json(200, [self._zustand(), {'entity_id': 'light.kueche', 'state': 'on', 'attributes': {}}])
                if pfad == f'/api/states/{fake.entity}':
                    return self._json(200, self._zustand())
                return self._json(404, {'message': 'Entity not found.'})

            def _zustand(self):
                return {'entity_id': fake.entity, 'state': str(sum(i['status'] == 'needs_action' for i in fake.items)),
                        'attributes': {'friendly_name': 'Einkaufsliste', 'supported_features': 15 | (64 if fake.beschreibung else 0)}}

            def do_POST(self):
                if not self._auth():
                    return
                teile = urlsplit(self.path)
                daten = self._koerper()
                fake.aufrufe.append(('POST', teile.path, daten))
                if teile.path == '/api/services/todo/get_items':
                    if daten.get('entity_id') != fake.entity:
                        return self._json(400, {'message': 'unknown entity'})
                    if teile.query != 'return_response':
                        return self._json(400, {'message': 'Service call requires responses but caller did not ask for responses'})
                    items = []
                    for i in fake.items:
                        if i['status'] in daten.get('status', ['needs_action']):
                            items.append({k: v for k, v in i.items() if v is not None})
                    antwort = {fake.entity: {'items': items}}
                    return self._json(200, antwort if fake.alte_antwortform else {'changed_states': [], 'service_response': antwort})
                if teile.path == '/api/services/todo/update_item':
                    if fake.fehler_bei_update:
                        return self._json(500, {'message': 'kaputt'})
                    item = next((i for i in fake.items if daten['item'] in (i['uid'], i['summary'])), None)
                    if item is None:
                        return self._json(400, {'message': 'Unable to find to-do list item'})
                    if 'description' in daten and not fake.beschreibung:
                        return self._json(400, {'message': 'Entity does not support setting field: description'})
                    if 'rename' in daten:
                        item['summary'] = daten['rename'].strip()  # HA kürzt Leerzeichen am Rand
                    if 'description' in daten:
                        item['description'] = daten['description'] or None
                    return self._json(200, [])
                m = re.fullmatch(r'/api/states/(sensor\.[a-z0-9_]+)', teile.path)
                if m:
                    fake.sensoren[m.group(1)] = daten
                    return self._json(201, {'entity_id': m.group(1), 'state': str(daten['state'])})
                return self._json(404, {'message': 'not found'})

        return H


class FakeOllama(_Server):
    """Ollama-API mit einfachen, regelbasierten Antworten (wie ein sehr braves Sprachmodell)."""

    def __init__(self, modelle=('qwen3.5:4b-q4_K_M',), geladen=(), ohne_think=False):
        self.modelle = list(modelle)
        self.geladen = list(geladen)
        self.ohne_think = ohne_think
        self.chats = []
        self.entladen = []
        self.nein = {'Meggle'}          # Angebote mit diesem Wort "passen nicht"
        self.einordnung = {'Hakle': ['Toilettenpapier'], 'Comfort': ['Toilettenpapier']}
        super().__init__(self._handler())

    def _antwort(self, prompt):
        if '"oberbegriff"' in prompt:
            eintrag = re.search(r'steht: "([^"]+)"', prompt).group(1)
            if 'rolle' in eintrag.lower():
                return {'oberbegriff': 'Toilettenpapier', 'suchwoerter': ['Toilettenpapier', 'Klopapier'], 'nicht': ['Küchenrolle']}
            return {'oberbegriff': eintrag, 'suchwoerter': [eintrag]}
        if 'Welche dieser Angebote' in prompt:
            out = {}
            for b, text in re.findall(r'^([A-H]): (.+)$', prompt, re.M):
                if any(w in text for w in self.nein):
                    out[b] = {'passt': False}
                else:
                    out[b] = {'passt': True, 'kurz': text.split()[0].capitalize()}
            return out
        if 'Ordne jedem' in prompt:
            out = {}
            for n, text in re.findall(r'^(\d+): (.+)$', prompt, re.M):
                out[n] = next((v for k, v in self.einordnung.items() if k in text), ['Sonstiges'])
            return out
        return {}

    def _handler(self):
        fake = self

        class H(_Basis):
            def do_GET(self):
                if self.path == '/api/version':
                    return self._json(200, {'version': '0.12.0'})
                if self.path == '/api/tags':
                    return self._json(200, {'models': [{'name': m} for m in fake.modelle]})
                if self.path == '/api/ps':
                    return self._json(200, {'models': [{'name': m} for m in fake.geladen]})
                return self._json(404, {})

            def do_POST(self):
                daten = self._koerper()
                if self.path == '/api/chat':
                    if fake.ohne_think and 'think' in daten:
                        return self._json(400, {'error': f'"{daten["model"]}" does not support thinking'})
                    fake.chats.append(daten)
                    if daten['model'] not in fake.geladen:
                        fake.geladen.append(daten['model'])
                    inhalt = json.dumps(fake._antwort(daten['messages'][-1]['content']), ensure_ascii=False)
                    return self._json(200, {'message': {'role': 'assistant', 'content': inhalt}, 'done': True})
                if self.path == '/api/generate' and daten.get('keep_alive') == 0:
                    fake.entladen.append(daten['model'])
                    fake.geladen = [m for m in fake.geladen if m != daten['model']]
                    return self._json(200, {'done': True})
                return self._json(404, {})

        return H
