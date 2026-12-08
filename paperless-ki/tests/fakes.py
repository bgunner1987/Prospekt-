"""Simuliertes Paperless-ngx und simuliertes Ollama fuer Tests (echte HTTP-Server auf localhost)."""
import copy
import datetime as dt
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = 'test-token-1234567890'


def tiny_pdf(text='Testseite'):
    """Kleinstes gueltiges PDF mit einer Textzeile (fuer pdftoppm)."""
    stream = f'BT /F1 24 Tf 72 720 Td ({text}) Tj ET'.encode()
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R '
               b'/Resources << /Font << /F1 5 0 R >> >> >>',
               b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    for offset in offsets:
        out += f'{offset:010d} 00000 n \n'.encode()
    out += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return bytes(out)


class _Server:
    def __init__(self, handler_cls):
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), handler_cls)
        self.httpd.owner = self
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f'http://127.0.0.1:{self.httpd.server_address[1]}'

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, value=None, raw=None, ctype='application/json'):
        data = raw if raw is not None else json.dumps(value).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        length = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(length)) if length else None


class FakePaperless(_Server):
    """Genug Paperless-API fuer den kompletten Ablauf, mit Protokoll aller Schreibzugriffe."""

    def __init__(self, legacy_dates=False):
        self.legacy = legacy_dates
        self.lock = threading.Lock()
        self.objects = {'correspondents': {}, 'document_types': {}, 'tags': {}}
        self.docs = {}
        self.writes = []
        self.next_id = 100
        self.suggest = {}
        self.similar = {}
        self.files = {}
        self.clock = 0
        super().__init__(PaperlessHandler)

    def add(self, kind, name, **extra):
        self.next_id += 1
        row = {'id': self.next_id, 'name': name, 'matching_algorithm': 6, 'document_count': 0, **extra}
        self.objects[kind][row['id']] = row
        return row['id']

    def add_doc(self, doc_id, title, content, tags=(), correspondent=None, document_type=None,
                created='2024-06-01', original_file_name=None):
        doc = {'id': doc_id, 'title': title, 'content': content, 'tags': list(tags),
               'correspondent': correspondent, 'document_type': document_type,
               'original_file_name': original_file_name or (title + '.pdf'), 'page_count': 1,
               'added': f'2024-06-{doc_id % 28 + 1:02d}T10:00:00+02:00', 'user_can_change': True}
        self._set_created(doc, created)
        self._touch(doc)
        self.docs[doc_id] = doc
        return doc

    def _set_created(self, doc, value):
        if self.legacy:
            doc['created'] = value + 'T00:00:00+02:00'
            doc['created_date'] = value
        else:
            doc['created'] = value

    def _touch(self, doc):
        self.clock += 1
        doc['modified'] = f'2024-07-01T10:00:{self.clock:02d}.000000+02:00'

    def edit(self, doc_id, **fields):
        """Simuliert eine Bearbeitung durch den Benutzer."""
        with self.lock:
            self.docs[doc_id].update(fields)
            self._touch(self.docs[doc_id])

    def counts(self):
        for kind in ('correspondents', 'document_types', 'tags'):
            for row in self.objects[kind].values():
                field = {'correspondents': 'correspondent', 'document_types': 'document_type'}.get(kind)
                if field:
                    row['document_count'] = sum(d[field] == row['id'] for d in self.docs.values())
                else:
                    row['document_count'] = sum(row['id'] in d['tags'] for d in self.docs.values())


class PaperlessHandler(_Handler):
    @property
    def fake(self):
        return self.server.owner

    def _auth(self):
        if self.headers.get('Authorization') != 'Token ' + TOKEN:
            self._send(401, {'detail': 'Invalid token.'})
            return False
        return True

    def _page(self, rows, query):
        size = int(query.get('page_size', ['25'])[0])
        page = int(query.get('page', ['1'])[0])
        chunk = rows[(page - 1) * size: page * size]
        nxt = None
        if page * size < len(rows):
            q = {k: v[0] for k, v in query.items()}
            q['page'] = str(page + 1)
            nxt = f'http://paperless.example:8000{self.path.split("?")[0]}?' + urllib.parse.urlencode(q)
        return {'count': len(rows), 'next': nxt, 'previous': None, 'results': copy.deepcopy(chunk)}

    def do_GET(self):
        if not self._auth():
            return
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        parts = [p for p in url.path.split('/') if p]
        fake = self.fake
        with fake.lock:
            fake.counts()
            if parts == ['api', 'ui_settings']:
                return self._send(200, {'user': {'id': 3, 'username': 'benutzer', 'first_name': 'Max',
                                                 'last_name': 'Muster'}})
            if len(parts) == 2 and parts[1] in fake.objects:
                rows = sorted(fake.objects[parts[1]].values(), key=lambda r: r['id'])
                return self._send(200, self._page(rows, query))
            if len(parts) == 3 and parts[1] in fake.objects:
                row = fake.objects[parts[1]].get(int(parts[2]))
                return self._send(200, row) if row else self._send(404, {'detail': 'Not found.'})
            if parts == ['api', 'documents']:
                rows = sorted(fake.docs.values(), key=lambda d: d['added'])
                if 'tags__id__in' in query:
                    wanted = {int(i) for i in query['tags__id__in'][0].split(',')}
                    rows = [d for d in rows if set(d['tags']) & wanted]
                if 'more_like_id' in query:
                    ids = fake.similar.get(int(query['more_like_id'][0]), [])
                    rows = [fake.docs[i] for i in ids if i in fake.docs]
                if 'correspondent__id' in query:
                    rows = [d for d in rows if d['correspondent'] == int(query['correspondent__id'][0])]
                return self._send(200, self._page(rows, query))
            if len(parts) >= 3 and parts[1] == 'documents':
                doc = fake.docs.get(int(parts[2]))
                if not doc:
                    return self._send(404, {'detail': 'Not found.'})
                if len(parts) == 3:
                    return self._send(200, copy.deepcopy(doc))
                if parts[3] == 'suggestions':
                    return self._send(200, fake.suggest.get(doc['id'], {'correspondents': [], 'tags': [],
                                                                         'document_types': [], 'dates': []}))
                if parts[3] == 'download':
                    return self._send(200, raw=fake.files.get(doc['id'], b'%PDF-kaputt'), ctype='application/pdf')
                if parts[3] == 'thumb':
                    return self._send(404, {'detail': 'none'})
        self._send(404, {'detail': 'Not found.'})

    def do_POST(self):
        if not self._auth():
            return
        parts = [p for p in urllib.parse.urlsplit(self.path).path.split('/') if p]
        body = self._body()
        fake = self.fake
        with fake.lock:
            if len(parts) == 2 and parts[1] in fake.objects:
                fake.writes.append(('POST', parts[1], body))
                extra = {k: v for k, v in body.items() if k not in ('name', 'set_permissions')}
                ident = fake.add(parts[1], body['name'], **extra)
                return self._send(201, fake.objects[parts[1]][ident])
        self._send(404, {'detail': 'Not found.'})

    def do_PATCH(self):
        if not self._auth():
            return
        parts = [p for p in urllib.parse.urlsplit(self.path).path.split('/') if p]
        body = self._body()
        fake = self.fake
        with fake.lock:
            doc = fake.docs.get(int(parts[2]))
            fake.writes.append(('PATCH', doc['id'], body))
            for key, value in body.items():
                if key == 'created_date':
                    if not fake.legacy:
                        return self._send(400, {'created_date': ['unknown field']})
                    fake._set_created(doc, value)
                elif key == 'created':
                    if fake.legacy:
                        return self._send(400, {'created': ['Datetime has wrong format.']})
                    fake._set_created(doc, value)
                else:
                    doc[key] = value
            fake._touch(doc)
            return self._send(200, copy.deepcopy(doc))

    def do_DELETE(self):
        if not self._auth():
            return
        parts = [p for p in urllib.parse.urlsplit(self.path).path.split('/') if p]
        fake = self.fake
        with fake.lock:
            fake.writes.append(('DELETE', parts[1], int(parts[2])))
            fake.objects[parts[1]].pop(int(parts[2]), None)
        self._send(204, raw=b'')


class FakeOllama(_Server):
    """Antwortet je Dokument mit vorbereiteten JSON-Antworten (respond(body) -> dict)."""

    def __init__(self, respond, models=('qwen3.5:4b-q4_K_M',)):
        self.respond = respond
        self.models = list(models)
        self.requests = []
        self.reject_images = False
        self.loaded = []
        super().__init__(OllamaHandler)


class OllamaHandler(_Handler):
    def do_GET(self):
        if self.path == '/api/tags':
            return self._send(200, {'models': [{'name': m} for m in self.server.owner.models]})
        if self.path == '/api/version':
            return self._send(200, {'version': '0.0-test'})
        if self.path == '/api/ps':
            return self._send(200, {'models': [{'name': m} for m in self.server.owner.loaded]})
        self._send(404, {'error': 'not found'})

    def do_POST(self):
        body = self._body()
        fake = self.server.owner
        fake.requests.append((self.path, body))
        if self.path == '/api/generate':
            return self._send(200, {'done': True})
        if self.path == '/api/chat':
            if fake.reject_images and any(m.get('images') for m in body['messages']):
                return self._send(500, {'error': 'failed to process inputs: image decode'})
            answer = fake.respond(body)
            return self._send(200, {'message': {'role': 'assistant', 'content': json.dumps(answer, ensure_ascii=False)},
                                    'done': True, 'done_reason': 'stop', 'prompt_eval_count': 1234, 'eval_count': 99})
        self._send(404, {'error': 'not found'})


def today():
    return dt.date.today()
