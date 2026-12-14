"""Konfiguration: eine JSON-Datei neben dem Programm, fehlende Werte kommen aus DEFAULTS."""
import copy
import json
import os
import re
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
CONFIG_PATH = HOME / 'config.json'

SICHERHEIT = ('niedrig', 'mittel', 'hoch')
CLOCK = r'(?:[01]?\d|2[0-3]):[0-5]\d'

DEFAULTS = {
    # Paperless auf dem Raspberry
    'paperless_url': 'http://127.0.0.1:8000',
    'paperless_token': '',
    'paperless_link_url': '',  # fuer Links im Bericht, leer = paperless_url
    # Modell auf dem Jetson
    'ollama_url': 'http://127.0.0.1:11434',
    'ssh_tunnel': {
        'aktiv': True,
        'ziel': 'user@192.168.178.210',
        'schluessel': 'jetson_tunnel_key',
        'remote_port': 11434,
        'sitzung': True,  # Jetson-Helfer reserviert Ollama fuer die Dauer des Laufs (install.py richtet ihn ein)
    },
    'wol': {
        'wrapper': '~/jetson-wol/wol_demand.py',  # vorhandene WoL-Steuerung, wird automatisch genutzt
        'mac': '',                                 # nur ohne WoL-Steuerung: eigenes Magic Packet
        'broadcast': '255.255.255.255',
        'warten_sekunden': 240,
    },
    'modell': 'qwen3.5:4b-q4_K_M',
    'num_ctx': 8192,
    'denken': False,
    'temperatur': 0.1,
    'seitenbild': False,  # erste Seite als Bild; doktor prueft, ob der Jetson das schafft
    'bild_max_px': 1024,
    'timeout_sekunden': 600,
    'bereit_warten_sekunden': 30,  # so lange auf Ollama warten, wenn der Jetson gerade aufwacht
    # Wer im Haushalt wohnt: diese Namen sind Empfaenger, nicht Korrespondent.
    'eigene_namen': [],
    # Ablage
    'marker_tag': 'GPT',
    'pruefen_tag': 'GPT-Unklar',
    'nie_setzen_tags': ['bezahlt', 'unbezahlt', 'offen', 'erledigt', 'abgeschlossen', 'wichtig',
                        'todo', 'in bearbeitung', 'genehmigt', 'erstattet', 'eingereicht'],
    'tag_hinweise': {},
    'personen_tags': [],  # Tags fuer Personen: nur wenn der Name im Dokument steht
    'neue_korrespondenten': True,
    'neue_dokumenttypen': True,
    'neue_tags': True,
    'max_tags_pro_dokument': 3,
    'max_neue_tags_pro_dokument': 1,
    'datum_setzen': True,
    'titel_setzen': 'wenn_dateiname',  # immer | wenn_dateiname | nie
    'posteingang_entfernen': True,
    'mindest_sicherheit': 'mittel',
    'zuordnung_neuer_objekte': 6,  # Paperless matching_algorithm: 6 = Automatisch
    'berechtigungen_user_ids': [],
    # Lauf
    'uhrzeit': '02:05',  # taeglicher Start (wird vom Installer in den Zeitplan geschrieben)
    # Paperless-Fenster auf dem Jetson: nur dann gibt der Sprachassistent die GPU frei (Angebotsfinder: 01:55-04:15).
    # Zeitplan-Laeufe starten nur darin und beginnen 10 Minuten vor dem Ende kein neues Dokument mehr.
    'zeitfenster': '01:55-04:15',
    'zeitzone': 'Europe/Berlin',  # fuer uhrzeit und zeitfenster; der Raspberry selbst laeuft auf GMT
    'zeitbudget_minuten': 60,
    'max_dokumente': 200,
    'beispiele': 4,
    'warte_auf_dienst': '',  # z.B. paperless-daily.service: erst nach dessen heutigem Abschluss
    'max_versuche': 3,
    'selbsttest': True,  # Probebrief zu Beginn jedes Laufs: erkennt ein falsch antwortendes Modell
}


class ConfigError(ValueError):
    pass


def _merge(base, extra):
    result = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _merge(result[k], v)
        else:
            result[k] = v
    return result


def load(path=None):
    path = Path(path or os.environ.get('PAPERLESS_KI_CONFIG') or CONFIG_PATH)
    if not path.is_file():
        raise ConfigError(f'Konfiguration fehlt: {path}. Zuerst install.py ausführen.')
    if path.stat().st_mode & 0o077:
        raise ConfigError(f'Konfiguration enthält den Paperless-Token und braucht private Rechte: chmod 600 {path}')
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ConfigError(f'Konfiguration ist kein gültiges JSON: {exc}') from None
    if not isinstance(raw, dict):
        raise ConfigError('Konfiguration muss ein JSON-Objekt sein.')
    cfg = _merge(DEFAULTS, raw)
    cfg['_path'] = str(path)
    validate(cfg)
    return cfg


def validate(cfg):
    def need(cond, message):
        if not cond:
            raise ConfigError(message)
    need(isinstance(cfg['paperless_url'], str) and cfg['paperless_url'].startswith(('http://', 'https://')),
         'paperless_url muss mit http:// oder https:// beginnen.')
    need(isinstance(cfg['paperless_token'], str) and len(cfg['paperless_token']) >= 10,
         'paperless_token fehlt.')
    need(isinstance(cfg['modell'], str) and cfg['modell'], 'modell fehlt.')
    need(type(cfg['num_ctx']) is int and 2048 <= cfg['num_ctx'] <= 65536, 'num_ctx ungueltig.')
    need(cfg['titel_setzen'] in ('immer', 'wenn_dateiname', 'nie'),
         'titel_setzen: immer, wenn_dateiname oder nie.')
    need(cfg['mindest_sicherheit'] in SICHERHEIT, 'mindest_sicherheit: niedrig, mittel oder hoch.')
    need(isinstance(cfg['eigene_namen'], list) and all(isinstance(n, str) for n in cfg['eigene_namen']),
         'eigene_namen muss eine Liste von Namen sein.')
    need(isinstance(cfg['tag_hinweise'], dict), 'tag_hinweise muss ein Objekt {Tag: Hinweis} sein.')
    need(isinstance(cfg['nie_setzen_tags'], list), 'nie_setzen_tags muss eine Liste sein.')
    need(isinstance(cfg['personen_tags'], list), 'personen_tags muss eine Liste sein.')
    for field in ('max_tags_pro_dokument', 'max_neue_tags_pro_dokument', 'zeitbudget_minuten',
                  'max_dokumente', 'beispiele', 'max_versuche', 'bild_max_px', 'timeout_sekunden',
                  'bereit_warten_sekunden'):
        need(type(cfg[field]) is int and cfg[field] >= 0, f'{field} muss eine ganze Zahl >= 0 sein.')
    need(isinstance(cfg['uhrzeit'], str) and re.fullmatch(CLOCK, cfg['uhrzeit']),
         'uhrzeit im Format HH:MM, z.B. 02:05.')
    need(cfg['zeitfenster'] == '' or (isinstance(cfg['zeitfenster'], str)
                                      and re.fullmatch(CLOCK + '-' + CLOCK, cfg['zeitfenster'])),
         'zeitfenster im Format HH:MM-HH:MM, z.B. 01:55-04:15, oder leer.')
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(cfg['zeitzone'])
    except Exception:
        raise ConfigError(f'zeitzone unbekannt: {cfg["zeitzone"]!r} (z.B. Europe/Berlin).') from None
    ids = cfg['berechtigungen_user_ids']
    need(isinstance(ids, list) and all(type(i) is int and i > 0 for i in ids),
         'berechtigungen_user_ids muss eine Liste von Benutzer-IDs sein.')


def save(cfg, path=None):
    path = Path(path or cfg.get('_path') or CONFIG_PATH)
    data = {k: v for k, v in cfg.items() if not k.startswith('_')}
    temp = path.with_name('.' + path.name + '.tmp')
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    os.replace(temp, path)


def home_path(value):
    """Relative Pfade gelten ab Programmordner, ~ ab Benutzerverzeichnis."""
    path = Path(os.path.expanduser(str(value)))
    return path if path.is_absolute() else HOME / path
