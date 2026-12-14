#!/usr/bin/python3
"""Paperless-KI-Sitzung auf dem Jetson: reserviert Ollama, solange die SSH-Verbindung des Pi besteht.

Wird ueber den eingeschraenkten SSH-Schluessel des Pi gestartet (sudo, feste Befehlszeile).
Ablauf:
  1. die beiden gemeinsamen Produktionssperren nehmen (wie 6.x, WoL-Waechter und Angebotsfinder),
  1a. warten, bis kein anderes Modell geladen und genug Speicher frei ist (z.B. Sprachassistent aktiv);
      bis dahin wird NICHTS angefasst, notfalls 'BESETZT' und der Pi versucht es spaeter,
  2. den KI-Schutzdienst paperless-guard anhalten, damit kein anderer Client parallel ein Modell laedt,
  3. Ollama mit den Speichergrenzen der 6.x-Produktion neu starten (Drop-in nur unter /run),
  4. 'BEREIT' melden und warten, bis der Pi die Verbindung schliesst; faellt der freie Speicher dabei
     unter die Notgrenze, wird Ollama sofort angehalten (Schutz fuer Sprachassistent und System),
  5. alles wiederherstellen wie vorgefunden: Modell entladen, Drop-in entfernen, Ollama neu starten
     (oder wieder anhalten, wenn es vorher aus war), Schutzdienst wieder starten.
Ein Neustart des Jetson stellt den Normalzustand ebenfalls her, weil das Drop-in unter /run liegt.
"""
import fcntl
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import threading
import time
import urllib.request

VERSION = 3

TEST = os.environ.get('SUDO_USER') is None and os.environ.get('PAPERLESS_KI_SITZUNG_TEST') == '1'
ROOT = Path(os.environ['PAPERLESS_KI_SITZUNG_ROOT']) if TEST else Path('/')
SYSTEMCTL = os.environ.get('PAPERLESS_KI_SYSTEMCTL', '/usr/bin/systemctl') if TEST else '/usr/bin/systemctl'
OLLAMA = os.environ.get('PAPERLESS_KI_OLLAMA', 'http://127.0.0.1:11434') if TEST else 'http://127.0.0.1:11434'
WAIT = int(os.environ.get('PAPERLESS_KI_WARTEN', '1200')) if TEST else 1200

LOCKS = (ROOT / 'run/paperless-production-priority-v1.lock', ROOT / 'run/paperless-production-v6.lock')
FOREIGN = (ROOT / 'run/paperless-resource-test.active',)
DROPIN = ROOT / 'run/systemd/system/ollama.service.d/zz-paperless-ki.conf'
CONF = ('[Service]\nMemoryHigh=5368709120\nMemoryMax=5905580032\n'
        'Environment="OLLAMA_MAX_LOADED_MODELS=1"\nEnvironment="OLLAMA_NUM_PARALLEL=1"\n')
GUARD = 'paperless-guard.service'
MAX_SECONDS = 4 * 3600
MEMINFO = ROOT / 'proc/meminfo'
SETTINGS = ROOT / 'etc/paperless-ki-sitzung.json'  # optional, root-eigen: {"frei_mib": 5000, "notgrenze_mib": 450}
FREE_WAIT = int(os.environ.get('PAPERLESS_KI_WARTEN', '600')) if TEST else 600


def settings():
    value = {'frei_mib': 5000, 'notgrenze_mib': 450}
    try:
        if SETTINGS.is_file() and not SETTINGS.is_symlink() and (TEST or SETTINGS.stat().st_uid == 0):
            extra = json.loads(SETTINGS.read_text())
            value.update({k: int(v) for k, v in extra.items() if k in value and type(v) is int and v > 0})
    except (OSError, ValueError):
        pass
    return value


def available_mib():
    for line in MEMINFO.read_text().splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1]) // 1024
    raise RuntimeError('MemAvailable fehlt in /proc/meminfo')


def say(message):
    try:
        print(message, flush=True)
    except (BrokenPipeError, OSError):
        pass


def systemctl(*args):
    return subprocess.run([SYSTEMCTL, *args], capture_output=True, text=True, timeout=180)


def active(unit):
    return systemctl('is-active', '--quiet', unit).returncode == 0


def api(path, body=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(OLLAMA + path, data=data, headers={'Content-Type': 'application/json'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as response:
        return json.loads(response.read() or b'{}')


def ollama_ready(seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            api('/api/version', timeout=3)
            return True
        except OSError:
            time.sleep(1)
    return False


def unload_all():
    try:
        for row in api('/api/ps').get('models', []):
            api('/api/generate', {'model': row.get('name') or row.get('model'), 'keep_alive': 0, 'stream': False}, 40)
    except (OSError, ValueError):
        pass


def loaded_models():
    try:
        return [m.get('name') or m.get('model') for m in api('/api/ps').get('models', [])]
    except (OSError, ValueError):
        return []  # Ollama gerade nicht erreichbar: es haelt dann auch kein Modell


def pi_gone(seconds):
    """Wartet bis zu 'seconds'; True, wenn der Pi die Verbindung inzwischen beendet hat."""
    try:
        ready, _, _ = select.select([sys.stdin], [], [], seconds)
        return bool(ready) and os.read(sys.stdin.fileno(), 4096) == b''
    except (OSError, ValueError):
        time.sleep(seconds)
        return False


def wait_until_free(need):
    """Erst anfangen, wenn niemand Ollama nutzt und genug Speicher frei ist. Gibt den Hinderungsgrund zurueck."""
    deadline = time.monotonic() + FREE_WAIT
    told = 0
    while True:
        models = loaded_models()
        free = available_mib()
        if models:
            reason = 'Ollama wird gerade genutzt (geladen: ' + ', '.join(m for m in models if m) + ')'
        elif free < need:
            reason = f'nur {free} MiB Speicher frei, gebraucht {need} MiB (Sprachassistent aktiv?)'
        else:
            return None
        if time.monotonic() >= deadline:
            return reason
        if time.monotonic() >= told:
            say('WARTE ' + reason)
            told = time.monotonic() + 60
        if pi_gone(max(0.2, min(10, deadline - time.monotonic()))):
            return 'Pi hat die Verbindung beendet'


def watchdog(limit, state):
    """Notbremse: wird der Speicher knapp, Ollama sofort anhalten statt das System zu gefaehrden."""
    while not state['restored']:
        try:
            if available_mib() < limit:
                systemctl('stop', 'ollama.service')
                state['notstopp'] = True
                print(f'NOTSTOPP weniger als {limit} MiB frei, Ollama angehalten', file=sys.stderr, flush=True)
                return
        except (OSError, RuntimeError, ValueError):
            pass
        time.sleep(2)


def take_locks():
    streams = []
    deadline = time.monotonic() + WAIT
    told = 0
    for path in LOCKS:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            raise RuntimeError('Sperrdatei ist ein Verweis: ' + str(path))
        stream = open(path, 'a')
        streams.append(stream)
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return None
                if time.monotonic() >= told:
                    say('WARTE anderer KI-Auftrag auf dem Jetson (z.B. Bildpruefung oder Suche) laeuft noch')
                    told = time.monotonic() + 60
                time.sleep(2)
    return streams


def main():
    if os.geteuid() != 0 and not TEST:
        say('FEHLER Jetson-Sitzung braucht root (sudo-Regel fehlt?)')
        return 1
    say(f'HALLO {VERSION}')
    streams = take_locks()
    if streams is None:
        say('BESETZT anderer KI-Auftrag auf dem Jetson dauert an')
        return 75
    if any(p.exists() for p in FOREIGN):
        say('BESETZT ein 6.x-Auftrag ist noch aktiv')
        return 75
    limits = settings()
    busy = wait_until_free(limits['frei_mib'])
    if busy:
        say('BESETZT ' + busy)
        return 75
    guard_was_active = active(GUARD)
    ollama_was_active = active('ollama.service')
    state = {'restored': False, 'notstopp': False}

    def restore():
        if state['restored']:
            return
        state['restored'] = True
        unload_all()
        DROPIN.unlink(missing_ok=True)
        systemctl('daemon-reload')
        # Zustand wie vorgefunden: lief Ollama vorher nicht (GPU beim Sprachassistenten), bleibt es aus.
        systemctl('restart' if ollama_was_active else 'stop', 'ollama.service')
        if guard_was_active:
            systemctl('start', GUARD)

    def stop(*_):
        raise SystemExit(0)

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGALRM):
        signal.signal(sig, stop)
    try:
        if guard_was_active:
            systemctl('stop', GUARD)
        DROPIN.parent.mkdir(parents=True, exist_ok=True)
        temp = DROPIN.with_name('.' + DROPIN.name + '.tmp')
        temp.write_text(CONF)
        os.replace(temp, DROPIN)
        systemctl('daemon-reload')
        systemctl('restart', 'ollama.service')
        if not ollama_ready():
            say('FEHLER Ollama startet nicht')
            return 1
        threading.Thread(target=watchdog, args=(limits['notgrenze_mib'], state), daemon=True).start()
        say('BEREIT')
        signal.alarm(MAX_SECONDS)
        sys.stdin.buffer.read()  # endet, wenn der Pi die Verbindung schliesst
        return 0
    finally:
        restore()
        say('ENDE')
        for stream in streams:
            stream.close()


if __name__ == '__main__':
    raise SystemExit(main())
