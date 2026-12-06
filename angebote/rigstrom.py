"""Strom fürs Rig über eine schaltbare Steckdose (Home Assistant), ohne Schlüssel auf dem Pi.

Der Pi sagt nur, wann er das Rig braucht und wann es sicher aus ist; schalten tut Home Assistant (Integration
Angebote-Wunschliste, Option „Steckdose des Rigs“). Dazu liegt zustand/rig-strom.json auf der Webansicht:

  {"bedarf": true,  "grund": "Wochenlauf 2026-KW50", "bis": <Zeit>}        -> Home Assistant schaltet die Steckdose ein
  {"bedarf": false, "heruntergefahren": true, "zeit": <Zeit>}             -> Home Assistant schaltet sie wieder aus

Ablauf im Wochenlauf (sonntags): Bedarf melden, auf das Rig warten (BIOS: „Restore on AC Power Loss = Power On“, dann
startet es mit dem Strom), Bildprüfung und Suchbegriffe, dann das Rig per SSH herunterfahren
(`sudo -n systemctl poweroff`, eingerichtet mit einer sudoers-Regel nur für diesen Befehl) und erst melden, wenn es
mindestens AUS_SEKUNDEN lang weder auf Ollama noch auf SSH antwortet. Erst dann darf der Strom weg. Klappt das
Herunterfahren nicht, bleibt die Steckdose an (lieber Strom verbraucht als ein hart abgeschaltetes System).

Home Assistant schaltet nur aus, was es selbst eingeschaltet hat: Wer das Rig von Hand anschaltet, behält es an.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

DATEI = 'rig-strom.json'
BEDARF_MINUTEN = 150          # so lange gilt eine Anforderung, wenn danach nichts mehr kommt
HOCHFAHREN_SEKUNDEN = 600     # so lange wartet der Wochenlauf auf das Rig
AUS_SEKUNDEN = 60             # so lange muss das Rig still sein, bevor der Strom weg darf
HERUNTERFAHREN_SEKUNDEN = 300
VERSUCHE_JE_WOCHE = 2         # Steckdose höchstens zweimal je Woche anfordern (kein Ein-Aus-Pendeln)


def _lesen(state):
    try:
        return json.loads((Path(state) / DATEI).read_text())
    except (OSError, ValueError):
        return {}


def _schreiben(state, daten):
    p = Path(state) / DATEI
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=1))
    tmp.replace(p)
    return daten


def status(state):
    return _lesen(state)


def bedarf_aktiv(state, jetzt=None):
    d = _lesen(state)
    return bool(d.get('bedarf')) and (jetzt or time.time()) < d.get('bis', 0)


def angefordert(state):
    """Hat der Wochenlauf das Rig angefordert und noch nicht freigegeben? Unabhängig von „bis“: Eine ganze Woche
    auf dem Rig dauert Stunden (6.12.: 07:30 bis nach 16 Uhr) – auch danach muss es heruntergefahren werden."""
    return bool(_lesen(state).get('bedarf'))


def verlaengern(state, jetzt=None, alle=300):
    """Während das Rig arbeitet: Anforderung gültig halten (höchstens alle `alle` Sekunden geschrieben)."""
    jetzt = jetzt or time.time()
    d = _lesen(state)
    if d.get('bedarf') and jetzt - d.get('verlaengert', 0) >= alle:
        d.update(bis=jetzt + BEDARF_MINUTEN * 60, verlaengert=jetzt)
        _schreiben(state, d)


def anfordern(state, grund, woche, jetzt=None):
    """Bedarf melden. False, wenn diese Woche schon VERSUCHE_JE_WOCHE-mal angefordert wurde."""
    jetzt = jetzt or time.time()
    d = _lesen(state)
    versuche = d.get('versuche', 0) if d.get('woche') == woche else 0
    if d.get('bedarf') and d.get('woche') == woche and jetzt < d.get('bis', 0):
        return True  # läuft schon
    if versuche >= VERSUCHE_JE_WOCHE:
        return False
    _schreiben(state, {'bedarf': True, 'grund': grund, 'woche': woche, 'versuche': versuche + 1, 'seit': jetzt,
                       'bis': jetzt + BEDARF_MINUTEN * 60, 'heruntergefahren': False, 'phase': 'einschalten',
                       'text': 'Rig wird gebraucht: ' + grund})
    return True


def melden(state, **werte):
    d = _lesen(state)
    d.update(werte, zeit=time.time())
    return _schreiben(state, d)


def _offen(host, port, timeout=3):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ssh_ziel(state, url, env=None):
    """user@host für das Herunterfahren: AF_RIG_SSH (wird gemerkt), sonst gemerkt, sonst user@<Rig-Adresse>."""
    env = os.environ if env is None else env
    p = Path(state) / 'rig' / 'ssh-ziel.json'
    if env.get('AF_RIG_SSH'):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({'ziel': env['AF_RIG_SSH']}))
        return env['AF_RIG_SSH']
    try:
        return json.loads(p.read_text())['ziel']
    except (OSError, ValueError, KeyError):
        return 'user@' + (urlparse(url).hostname or '')


def herunterfahren(state, url, ziel=None, warten=HERUNTERFAHREN_SEKUNDEN, still=AUS_SEKUNDEN, ausfuehren=None,
                   offen=None, schlafen=time.sleep, uhr=time.monotonic):
    """Rig per SSH herunterfahren und warten, bis es still ist. (True, Text) erst, wenn Ollama und SSH mindestens
    `still` Sekunden nicht antworten; sonst (False, Grund) – dann bleibt der Strom an."""
    ausfuehren = ausfuehren or (lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=60))
    offen = offen or _offen
    host = urlparse(url).hostname
    port = urlparse(url).port or 11434
    ziel = ziel or ssh_ziel(state, url)
    befehl = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new', ziel,
              'sudo', '-n', 'systemctl', 'poweroff']
    try:
        r = ausfuehren(befehl)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f'SSH nicht ausführbar: {exc}'
    fehler = ((getattr(r, 'stderr', '') or '') + (getattr(r, 'stdout', '') or '')).strip()
    # 255 = Verbindung beim Herunterfahren abgerissen (normal); Passwortabfrage/abgelehnt = Einrichtung fehlt
    if getattr(r, 'returncode', 0) not in (0, 255) or 'password' in fehler.lower() or 'permission denied' in fehler.lower():
        return False, f'Herunterfahren abgelehnt ({ziel}): {fehler[:200]} – SSH-Schlüssel und sudoers-Regel einrichten'
    beginn, ruhig_seit = uhr(), None
    while uhr() - beginn < warten:
        an = offen(host, port) or offen(host, 22)
        if an:
            ruhig_seit = None
        elif ruhig_seit is None:
            ruhig_seit = uhr()
        elif uhr() - ruhig_seit >= still:
            return True, f'Rig heruntergefahren ({ziel}), seit {still} s still'
        schlafen(5)
    return False, f'Rig nach {warten} s noch erreichbar – Strom bleibt an'
