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

Stromzyklus (0.9.20): War die Steckdose schon an, das Rig aber aus (13.12.: nach dem Herunterfahren der Vorwoche blieb
der Strom an), startet es nicht – „Power On“ im BIOS greift nur, wenn der Strom wiederkommt. Antwortet das Rig nach
HOCHFAHREN_SEKUNDEN weder auf Ollama noch auf SSH, meldet der Pi einen Stromzyklus:

  {"bedarf": true, "zyklus": <Zeit>, "zyklus_aus": 600, ...}   -> Home Assistant: aus, 10 Minuten warten, wieder an

Antwortet SSH oder Ollama, läuft das Rig: dann nie Strom weg. Höchstens ZYKLEN_JE_WOCHE Zyklen je Woche.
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
ZYKLUS_AUS_SEKUNDEN = 600     # Stromzyklus: so lange bleibt die Steckdose aus, bevor sie wieder angeht
ZYKLEN_JE_WOCHE = 2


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
    # AF_RIG_ANFORDERN=1: von Hand gestarteter Nachhol-Lauf darf das Rig auch öfter anfordern (die crontab setzt es nie)
    if versuche >= VERSUCHE_JE_WOCHE and os.environ.get('AF_RIG_ANFORDERN') != '1':
        return False
    zyklen = d.get('zyklen', 0) if d.get('woche') == woche else 0
    _schreiben(state, {'bedarf': True, 'grund': grund, 'woche': woche, 'versuche': versuche + 1, 'seit': jetzt, 'zyklen': zyklen,
                       'bis': jetzt + BEDARF_MINUTEN * 60, 'heruntergefahren': False, 'phase': 'einschalten',
                       'text': 'Rig wird gebraucht: ' + grund})
    return True


def stromzyklus(state, jetzt=None):
    """Home Assistant bitten, die Steckdose aus- und nach ZYKLUS_AUS_SEKUNDEN wieder einzuschalten. False ohne
    Anforderung oder wenn diese Woche schon ZYKLEN_JE_WOCHE-mal."""
    jetzt = jetzt or time.time()
    d = _lesen(state)
    if not d.get('bedarf') or d.get('zyklen', 0) >= ZYKLEN_JE_WOCHE:
        return False
    d.update(zyklus=jetzt, zyklus_aus=ZYKLUS_AUS_SEKUNDEN, zyklen=d.get('zyklen', 0) + 1,
             bis=max(d.get('bis', 0), jetzt + BEDARF_MINUTEN * 60), phase='stromzyklus', zeit=jetzt,
             text=f'Rig nicht hochgekommen – Steckdose aus, nach {ZYKLUS_AUS_SEKUNDEN // 60} Minuten wieder an')
    _schreiben(state, d)
    return True


def gemerkte_adresse(state):
    for name in ('adresse.json', 'status.json'):
        try:
            url = json.loads((Path(state) / 'rig' / name).read_text()).get('rig')
        except (OSError, ValueError, AttributeError):
            url = None
        if url:
            return url
    return None


def antwortet(url, offen=None):
    """Antwortet das Rig auf Ollama oder SSH? Dann läuft es (vielleicht nur Ollama nicht): kein Strom weg."""
    if not url:
        return False
    offen = offen or _offen
    teile = urlparse(url if '://' in url else 'http://' + url)
    return bool(teile.hostname) and (offen(teile.hostname, teile.port or 11434) or offen(teile.hostname, 22))


def bereitstellen(state, woche, finden, offen=None, schlafen=time.sleep, uhr=time.monotonic, grund=None):
    """Rig anfordern (Wochenlauf, ab 0.9.21 auch die Rig-Messung) und warten, bis es antwortet (finden() -> Adresse
    oder None). Kommt es nicht hoch und antwortet auch nicht auf SSH: Stromzyklus und noch einmal warten.
    `woche` zählt die Versuche (höchstens VERSUCHE_JE_WOCHE). (Adresse | None, Text)."""
    if not anfordern(state, grund or 'Wochenlauf ' + woche, woche):
        return None, f'Rig diese Woche schon {VERSUCHE_JE_WOCHE}-mal angefordert – ohne Rig weiter.'

    def warten(sekunden):
        ende = uhr() + sekunden
        while uhr() < ende:
            schlafen(20)
            try:
                url = finden()
            except Exception:  # noqa: BLE001 – Netz kurz weg: weiter warten
                url = None
            if url:
                return url
        return None

    url, zyklus = warten(HOCHFAHREN_SEKUNDEN), False
    if not url:
        if antwortet(gemerkte_adresse(state), offen):
            melden(state, phase='nicht_erreichbar', text='Rig antwortet auf SSH, Ollama aber nicht – kein Stromzyklus')
            return None, 'Rig antwortet auf SSH, Ollama aber nicht – Tabelle ohne Rig, neuer Versuch in einer Stunde.'
        if stromzyklus(state):
            zyklus = True
            url = warten(ZYKLUS_AUS_SEKUNDEN + HOCHFAHREN_SEKUNDEN + 60)
    if url:
        melden(state, phase='laeuft', text=f'Rig läuft ({url}) · Wochenlauf')
        return url, ('Rig nach Stromzyklus (Steckdose aus und wieder an) erreichbar' if zyklus else
                     'Rig eingeschaltet und erreichbar') + f' ({url}).'
    melden(state, phase='nicht_erreichbar',
           text='Rig nicht erreichbar' + (' – auch nicht nach Stromzyklus' if zyklus else '') +
                ' (Steckdose? BIOS „Restore on AC Power Loss: Power On“?)')
    return None, ('Rig auch nach Stromzyklus nicht erreichbar' if zyklus else 'Rig nach 10 Minuten nicht erreichbar') + \
        ' – Tabelle ohne Rig, neuer Versuch in einer Stunde.'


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
