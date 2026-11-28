"""Home Assistant über die REST-API (Langzeit-Zugangstoken, keine Zusatzintegration in HA nötig).

Verwendet:
  GET  /api/                                        Verbindung prüfen
  GET  /api/states                                  To-do-Listen zur Auswahl finden (todo.*)
  GET  /api/states/<todo>                           unterstützte Funktionen (Beschreibung ja/nein)
  POST /api/services/todo/get_items?return_response offene Einträge lesen
  POST /api/services/todo/update_item               Eintrag umbenennen / Beschreibung setzen (über die uid)
  POST /api/services/todo/add_item                  Wunsch im Angebot auf die Einkaufsliste setzen
  POST /api/services/todo/remove_item               eigenen Wunsch-Eintrag wieder entfernen (Angebot vorbei)
  POST /api/states/<sensor>                         Übersicht für das Dashboard (Sensor mit Attributen)
Funktioniert mit jeder To-do-Liste in HA (Einkaufsliste, Lokale To-do-Liste, Bring!, …).
"""
import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener, HTTPSHandler

# TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
BESCHREIBUNG_MOEGLICH = 64


class HAFehler(RuntimeError):
    pass


class HomeAssistant:
    def __init__(self, url, token, ssl_pruefen=True, timeout=20):
        teile = urlsplit(url)
        if teile.scheme not in ('http', 'https') or not teile.netloc:
            raise HAFehler(f'Ungültige Home-Assistant-Adresse: {url!r} (Beispiel: http://homeassistant.local:8123)')
        self.url = url.rstrip('/')
        self.token = token
        self.timeout = timeout
        handler = [ProxyHandler({})]  # Heimnetz: nie über einen Proxy
        if teile.scheme == 'https' and not ssl_pruefen:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            handler.append(HTTPSHandler(context=ctx))
        self.opener = build_opener(*handler)

    def _anfrage(self, methode, pfad, daten=None):
        req = Request(self.url + pfad, method=methode,
                      data=None if daten is None else json.dumps(daten).encode(),
                      headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                raw = r.read(8 * 1024 * 1024)
        except HTTPError as exc:
            text = exc.read(2000).decode('utf-8', 'replace')
            if exc.code == 401:
                raise HAFehler('Home Assistant lehnt den Zugangstoken ab (401). Neuen Langzeit-Token im HA-Profil erstellen.') from None
            if exc.code == 404:
                raise HAFehler(f'Nicht gefunden (404): {pfad}. Stimmt der Name der Liste? {text[:200]}') from None
            raise HAFehler(f'Home Assistant meldet {exc.code} für {pfad}: {text[:300]}') from None
        except (URLError, TimeoutError, OSError) as exc:
            raise HAFehler(f'Home Assistant nicht erreichbar ({self.url}): {getattr(exc, "reason", exc)}') from None
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            raise HAFehler(f'Unerwartete Antwort von Home Assistant für {pfad}: {raw[:200]!r}') from None

    def pruefen(self):
        antwort = self._anfrage('GET', '/api/')
        if not isinstance(antwort, dict) or 'message' not in antwort:
            raise HAFehler('Unerwartete Antwort auf /api/ – ist das die Adresse von Home Assistant?')
        return antwort['message']

    def todo_listen(self):
        zustaende = self._anfrage('GET', '/api/states') or []
        return [{'entity_id': z['entity_id'], 'name': z.get('attributes', {}).get('friendly_name') or z['entity_id'],
                 'offen': z.get('state'), 'funktionen': z.get('attributes', {}).get('supported_features', 0)}
                for z in zustaende if str(z.get('entity_id', '')).startswith('todo.')]

    def zustand(self, entity_id):
        return self._anfrage('GET', f'/api/states/{entity_id}')

    def beschreibung_moeglich(self, entity_id):
        z = self.zustand(entity_id) or {}
        return bool(int(z.get('attributes', {}).get('supported_features', 0) or 0) & BESCHREIBUNG_MOEGLICH)

    def eintraege(self, entity_id, status=('needs_action',)):
        """Einträge: [{'uid', 'summary', 'status', 'description'?}, …]; Standard: nur offene."""
        antwort = self._anfrage('POST', '/api/services/todo/get_items?return_response',
                                {'entity_id': entity_id, 'status': list(status)})
        # HA ab 2024.8: {"changed_states": [...], "service_response": {...}}; ältere Versionen: Antwort direkt
        daten = antwort.get('service_response', antwort) if isinstance(antwort, dict) else {}
        liste = (daten.get(entity_id) or {}).get('items')
        if liste is None:
            raise HAFehler(f'Liste {entity_id} lieferte keine Einträge (Antwort: {str(antwort)[:200]})')
        return [e for e in liste if e.get('uid') and isinstance(e.get('summary'), str)]

    def eintrag_aendern(self, entity_id, uid, neuer_name=None, beschreibung=None, beschreibung_setzen=False):
        daten = {'entity_id': entity_id, 'item': uid}
        if neuer_name is not None:
            daten['rename'] = neuer_name
        if beschreibung_setzen:
            daten['description'] = beschreibung or ''
        if len(daten) == 2:
            return
        self._anfrage('POST', '/api/services/todo/update_item', daten)

    def eintrag_hinzufuegen(self, entity_id, text, beschreibung=None):
        daten = {'entity_id': entity_id, 'item': text}
        if beschreibung:
            daten['description'] = beschreibung
        self._anfrage('POST', '/api/services/todo/add_item', daten)

    def eintrag_entfernen(self, entity_id, uid):
        self._anfrage('POST', '/api/services/todo/remove_item', {'entity_id': entity_id, 'item': [uid]})

    def sensor_setzen(self, entity_id, zustand, attribute):
        self._anfrage('POST', f'/api/states/{entity_id}', {'state': zustand, 'attributes': attribute})
