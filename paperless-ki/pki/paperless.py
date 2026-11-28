"""Schlanker Paperless-ngx-REST-Client (nur Standardbibliothek)."""
import json
import urllib.error
import urllib.parse
import urllib.request

KINDS = ('correspondents', 'document_types', 'tags')


class PaperlessError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise PaperlessError('Paperless leitet die API um. Bitte die direkte Adresse (z.B. http://IP:8000) eintragen.')


class Paperless:
    def __init__(self, url, token, timeout=60):
        self.base = url.rstrip('/') + '/'
        self.token = token
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    # -- Transport -----------------------------------------------------------------
    def _url(self, path, params=None):
        if path.startswith(('http://', 'https://')):
            # 'next'-Links koennen eine andere Hostangabe tragen (Reverse Proxy); nur Pfad uebernehmen.
            parts = urllib.parse.urlsplit(path)
            path = parts.path.lstrip('/') + ('?' + parts.query if parts.query else '')
        url = urllib.parse.urljoin(self.base, path.lstrip('/'))
        if params:
            url += ('&' if '?' in url else '?') + urllib.parse.urlencode(params)
        return url

    def request(self, method, path, body=None, params=None, raw=False, timeout=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {'Authorization': 'Token ' + self.token, 'Accept': 'application/json'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(self._url(path, params), data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=timeout or self.timeout) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read(2000).decode('utf-8', errors='replace')
            if exc.code in (401, 403):
                raise PaperlessError(f'Paperless verweigert den Zugriff (HTTP {exc.code}). Token prüfen.') from None
            raise PaperlessError(f'Paperless HTTP {exc.code} bei {method} {path}: {detail[:300]}') from None
        except urllib.error.URLError as exc:
            raise PaperlessError(f'Paperless nicht erreichbar ({self.base}): {exc.reason}') from None
        if raw:
            return payload
        return json.loads(payload) if payload else None

    def get(self, path, **params):
        return self.request('GET', path, params=params or None)

    def all(self, path, **params):
        params.setdefault('page_size', 100)
        result, url, seen = [], path, set()
        data = self.get(url, **params)
        while True:
            if isinstance(data, list):
                return result + data
            if not isinstance(data, dict) or not isinstance(data.get('results'), list):
                raise PaperlessError('Unerwartetes Antwortformat der Paperless-API.')
            result.extend(data['results'])
            url = data.get('next')
            if not url:
                return result
            if url in seen:
                raise PaperlessError('Paperless-Seitenweiterschaltung läuft im Kreis.')
            seen.add(url)
            data = self.get(url)

    # -- Fachliche Aufrufe ------------------------------------------------------------
    def catalogues(self):
        return {kind: self.all(f'api/{kind}/') for kind in KINDS}

    def document(self, doc_id):
        return self.get(f'api/documents/{int(doc_id)}/')

    def documents(self, **filters):
        return self.all('api/documents/', **filters)

    def inbox_documents(self, inbox_ids):
        if not inbox_ids:
            return []
        return self.documents(tags__id__in=','.join(str(i) for i in sorted(inbox_ids)), ordering='added')

    def suggestions(self, doc_id):
        """Vorschlaege des eingebauten Paperless-Klassifikators; Fehler sind nicht schlimm."""
        try:
            value = self.get(f'api/documents/{int(doc_id)}/suggestions/')
            return value if isinstance(value, dict) else {}
        except (PaperlessError, ValueError):
            return {}

    def similar(self, doc_id, limit=12):
        """'Mehr wie dieses' aus dem Paperless-Volltextindex; Fehler sind nicht schlimm."""
        try:
            data = self.get('api/documents/', more_like_id=int(doc_id), page_size=limit)
            rows = data.get('results', []) if isinstance(data, dict) else []
            return [r for r in rows if isinstance(r, dict) and r.get('id') != doc_id]
        except (PaperlessError, ValueError):
            return []

    def by_correspondent(self, corr_id, limit=6):
        try:
            data = self.get('api/documents/', correspondent__id=int(corr_id), ordering='-created',
                            page_size=limit)
            return data.get('results', []) if isinstance(data, dict) else []
        except (PaperlessError, ValueError):
            return []

    def download(self, doc_id, original=False):
        return self.request('GET', f'api/documents/{int(doc_id)}/download/',
                            params={'original': 'true'} if original else None, raw=True, timeout=120)

    def thumbnail(self, doc_id):
        return self.request('GET', f'api/documents/{int(doc_id)}/thumb/', raw=True)

    def current_user(self):
        try:
            value = self.get('api/ui_settings/')
            user = value.get('user') if isinstance(value, dict) else None
            return user if isinstance(user, dict) else {}
        except (PaperlessError, ValueError):
            return {}

    def patch_document(self, doc_id, changes):
        return self.request('PATCH', f'api/documents/{int(doc_id)}/', body=changes)

    def create(self, kind, name, matching=6, users=None):
        body = {'name': name, 'matching_algorithm': matching}
        if matching not in (0, 6):
            body['match'] = ''
        if kind == 'tags':
            body['is_inbox_tag'] = False
        if users:
            body['set_permissions'] = {'view': {'users': users, 'groups': []},
                                       'change': {'users': users, 'groups': []}}
        return self.request('POST', f'api/{kind}/', body=body)

    def delete(self, kind, obj_id):
        return self.request('DELETE', f'api/{kind}/{int(obj_id)}/')


# -- Hilfen fuer Dokumentfelder ---------------------------------------------------------
def created_date(doc):
    """Ausstellungsdatum als 'JJJJ-MM-TT' (alte API: created_date bzw. Datum+Uhrzeit)."""
    value = doc.get('created_date') or doc.get('created') or ''
    return value[:10] if isinstance(value, str) else ''


def date_field(doc):
    """Welches Feld beim Schreiben das Datum traegt (abhaengig von der Paperless-Version)."""
    if 'created_date' in doc:
        return 'created_date'
    return 'created'


def snapshot(doc):
    """Die Felder, die dieses Programm aendern darf, fuer Journal und Ruecknahme."""
    return {'title': doc.get('title'), 'correspondent': doc.get('correspondent'),
            'document_type': doc.get('document_type'), 'tags': sorted(doc.get('tags') or []),
            'created': created_date(doc)}
