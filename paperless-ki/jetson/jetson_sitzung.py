#!/usr/bin/python3
"""Paperless-KI-Sitzung auf dem Jetson: reserviert Ollama, solange die SSH-Verbindung des Pi besteht.

Wird ueber den eingeschraenkten SSH-Schluessel des Pi gestartet (sudo, feste Befehlszeile).
Ablauf:
  1. die beiden gemeinsamen Produktionssperren nehmen (wie 6.x, WoL-Waechter und Angebotsfinder),
  2. den KI-Schutzdienst paperless-guard anhalten, damit kein anderer Client parallel ein Modell laedt,
  3. Ollama mit den Speichergrenzen der 6.x-Produktion neu starten (Drop-in nur unter /run),
  4. 'BEREIT' melden und warten, bis der Pi die Verbindung schliesst,
  5. alles wiederherstellen: Modell entladen, Drop-in entfernen, Ollama neu starten, Schutzdienst starten.
Ein Neustart des Jetson stellt den Normalzustand ebenfalls her, weil das Drop-in unter /run liegt.
"""
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.request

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
    streams = take_locks()
    if streams is None:
        say('BESETZT anderer KI-Auftrag auf dem Jetson dauert an')
        return 75
    if any(p.exists() for p in FOREIGN):
        say('BESETZT ein 6.x-Auftrag ist noch aktiv')
        return 75
    guard_was_active = active(GUARD)
    state = {'restored': False}

    def restore():
        if state['restored']:
            return
        state['restored'] = True
        unload_all()
        DROPIN.unlink(missing_ok=True)
        systemctl('daemon-reload')
        systemctl('restart', 'ollama.service')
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
