"""Daten für den Abgleich sammeln (auf dem Pi, als user ohne sudo). Liest nur, ändert nichts.

In die ZIP kommen: die Angebotstabelle der Woche (mit den Suchbegriffen vom Rig) und aus Home Assistant die Sensoren der
Angebote-Wunschliste (Wünsche, Einkaufseinträge und welche Angebote ihnen zugeordnet wurden). Keine Schlüssel, keine
Passwörter. Der Zugang zu Home Assistant ist derselbe wie bei der Home-Assistant-Prüfung (~/ha-pruefung/zugang).
"""
import http.server
import io
import json
import os
import re
import secrets
import socket
import subprocess
import time
import zipfile
from pathlib import Path

ZUSTAND = Path(os.environ.get('AF_ZUSTAND') or Path.home() / 'angebotsfinder-mehrseiten-060/zustand')
HA = os.environ.get('HA_IP', '192.168.178.104')
MINUTEN = 15
AUF_HA = r'''
import json, os, urllib.request
t = os.environ.get("SUPERVISOR_TOKEN")
for p in ("/run/s6/container_environment/SUPERVISOR_TOKEN", "/var/run/s6/container_environment/SUPERVISOR_TOKEN"):
    if not t and os.path.exists(p):
        t = open(p).read().strip()
r = urllib.request.Request("http://supervisor/core/api/states", headers={"Authorization": "Bearer " + (t or "")})
s = json.load(urllib.request.urlopen(r, timeout=60))
print("DATEN" + json.dumps([x for x in s if {"im_angebot", "rezepte_gelesen", "gewaehlt_text"} & set(x["attributes"])
                           or "angebote_wunschliste" in x["entity_id"]]))
'''


def zugang():
    """(ssh-Optionen, Ziel) wie bei der Home-Assistant-Prüfung, sonst Nachfrage; None = ohne Home Assistant."""
    try:
        ziel, port, datei = ((Path.home() / 'ha-pruefung/zugang').read_text().split('\n') + ['', '', ''])[:3]
    except OSError:
        ziel = port = datei = ''
    if not ziel:
        try:
            with open('/dev/tty', 'r+b', buffering=0) as tty:
                tty.write(f'SSH-Benutzer von Home Assistant {HA} (leer = hassio): '.encode())
                name = tty.readline().decode().strip() or 'hassio'
        except OSError:
            return None
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9._-]*', name):
            return None
        ziel = f'{name}@{HA}'
    return (['-p', port] if port else []) + (['-i', datei] if datei else []), ziel


def aus_home_assistant():
    z = zugang()
    if z is None:
        return None, 'kein Zugang'
    optionen, ziel = z
    print(f'Frage Home Assistant ({ziel}) …', flush=True)
    befehl = 'if [ "$(id -u)" = 0 ]; then python3 -I -; else sudo -n python3 -I -; fi'
    try:
        p = subprocess.run(['ssh', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new', *optionen, ziel, befehl],
                           input=AUF_HA, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)[:200]
    zeile = next((x for x in p.stdout.splitlines() if x.startswith('DATEN')), None)
    if zeile is None:
        return None, (p.stderr or p.stdout).strip()[-300:] or f'ssh-Rückgabe {p.returncode}'
    return json.loads(zeile[5:]), None


def sammeln():
    """(ZIP-Inhalt, Zeilen für das Terminal)"""
    puffer, sagen = io.BytesIO(), []
    with zipfile.ZipFile(puffer, 'w', zipfile.ZIP_DEFLATED) as z:
        tabelle = ZUSTAND / 'angebotstabelle.csv'
        info = {'erstellt': time.strftime('%Y-%m-%d %H:%M'), 'paket': None, 'fehler': []}
        if tabelle.is_file():
            roh = tabelle.read_bytes()
            z.writestr('angebotstabelle.csv', roh)
            info['tabelle_vom'] = time.strftime('%Y-%m-%d %H:%M', time.localtime(tabelle.stat().st_mtime))
            sagen.append(f'Angebotstabelle: {roh.count(10)} Zeilen, vom {info["tabelle_vom"]}')
        else:
            info['fehler'].append(f'{tabelle} fehlt')
            sagen.append(f'Angebotstabelle FEHLT ({tabelle})')
        try:
            info['paket'] = os.path.basename(os.readlink(ZUSTAND.parent / 'aktuell'))
        except OSError:
            pass
        sensoren, fehler = aus_home_assistant()
        if sensoren:
            z.writestr('home_assistant.json', json.dumps(sensoren, ensure_ascii=False, indent=1))
            sagen.append(f'Home Assistant: {len(sensoren)} Sensoren der Angebote-Wunschliste')
        else:
            info['fehler'].append('Home Assistant: ' + (fehler or 'keine Sensoren der Angebote-Wunschliste gefunden'))
            sagen.append(info['fehler'][-1])
        z.writestr('info.json', json.dumps(info, ensure_ascii=False, indent=1))
    return puffer.getvalue(), sagen


def eigene_adresse():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((HA, 9))  # schickt nichts, wählt nur die Netzkarte zum Heimnetz
        return s.getsockname()[0]


def anbieten(inhalt):
    pfad = '/' + secrets.token_urlsafe(9) + '/abgleich-daten.zip'

    class Seite(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != pfad:
                return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type', 'application/zip')
            self.send_header('Content-Disposition', 'attachment; filename="abgleich-daten.zip"')
            self.send_header('Content-Length', str(len(inhalt)))
            self.end_headers()
            self.wfile.write(inhalt)

        def log_message(self, *_):
            pass

    with http.server.HTTPServer((os.environ.get('AF_BIND') or eigene_adresse(), 0), Seite) as server:
        server.timeout = 1
        print(f'\nHIER HERUNTERLADEN (am Handy im WLAN, {MINUTEN} Minuten lang, beenden mit Strg+C):\n'
              f'http://{server.server_address[0]}:{server.server_port}{pfad}', flush=True)
        ende = time.monotonic() + MINUTEN * 60
        try:
            while time.monotonic() < ende:
                server.handle_request()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    daten, zeilen = sammeln()
    print(*zeilen, sep='\n', flush=True)
    anbieten(daten)
