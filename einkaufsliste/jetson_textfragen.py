"""Textfragen der Einkaufsliste am lokalen Ollama des Jetson – nur, wenn der Jetson frei ist.

Wird vom Pi per SSH übergeben (python3 -I -B -, als user, ohne sudo) und läuft nur so lange wie die Fragen.
Nichts wird installiert, gestartet, gestoppt oder heruntergeladen. Whisper bleibt unangetastet.

Vor dem ersten Modellaufruf muss alles stimmen, sonst Antwort 'uebersprungen' mit Grund:
  1. nicht in einer Sperrzeit (Paperless 01:55–04:15) und, falls angegeben, in einem erlaubten Zeitfenster
  2. kein Paperless-Import/-Klassifikationsjob aktiv
  3. die Sperre des Angebotsfinders (/run/angebotsfinder-jetson.lock) ist frei; sie wird während der Fragen
     gehalten. Startet der Bildlauf in dieser Zeit, pausiert er geordnet und setzt später selbst fort.
     Gibt es die Sperre nicht, darf kein Bildlauf wartend oder angehalten sein (report.json).
  4. Ollama läuft bereits und das Modell ist vorhanden (kein automatischer Download)
  5. kein anderes Modell ist geladen (Paperless, Bildprüfung …)
  6. genug freier Arbeitsspeicher (MemAvailable) für das Modell neben dem laufenden Whisper
Während der Fragen: Zeitbudget und Mindestspeicher werden laufend geprüft. Danach wird das Modell entladen.
Kompatibel mit Python 3.8 (JetPack 5) und neuer.
"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

OLLAMA = 'http://127.0.0.1:11434'
SPERRE = '/run/angebotsfinder-jetson.lock'
BERICHT = '/var/lib/angebotsfinder-mehrseiten-060/report.json'
MEMINFO = '/proc/meminfo'
RUHEND = ('done', 'error', 'interrupted')   # Bildlauf beendet; 'queued'/'paused' kann jederzeit fortsetzen
NOTRESERVE_MIB = 700
MODELL_MUSTER = re.compile(r'^[A-Za-z0-9._:/-]{1,80}$')
_OPENER = build_opener(ProxyHandler({}))


def _ollama(basis, pfad, daten=None, timeout=10):
    req = Request(basis.rstrip('/') + pfad, data=None if daten is None else json.dumps(daten).encode(),
                  headers={'Content-Type': 'application/json'})
    with _OPENER.open(req, timeout=timeout) as r:
        roh = r.read(4 * 1024 * 1024)
    return json.loads(roh) if roh else {}


def frei_mib(meminfo=MEMINFO):
    try:
        with open(meminfo) as f:
            for zeile in f:
                if zeile.startswith('MemAvailable:'):
                    return int(zeile.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _minuten(text):
    h, m = text.strip().split(':')
    return int(h) * 60 + int(m)


def _im_fenster(jetzt_min, fenster):
    a, b = (_minuten(x) for x in fenster.split('-'))
    return a <= jetzt_min < b if a <= b else (jetzt_min >= a or jetzt_min < b)


def ortszeit_minuten():
    try:
        from zoneinfo import ZoneInfo
        from datetime import datetime
        t = datetime.now(ZoneInfo('Europe/Berlin'))
        return t.hour * 60 + t.minute
    except Exception:  # Python 3.8 oder fehlende Zeitzonendaten: Systemzeit des Jetson
        t = time.localtime()
        return t.tm_hour * 60 + t.tm_min


def paperless_jobs():
    """Wie beim Angebotsfinder: laufende Paperless-Import-/Klassifikationsdienste (Gateways zählen nicht)."""
    try:
        p = subprocess.run(['systemctl', 'list-units', '--type=service', '--state=active,activating,deactivating',
                            '--no-legend', '--plain', '--no-pager'], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode:
        return None
    jobs = []
    for zeile in p.stdout.splitlines():
        felder = zeile.split()
        if not felder or 'paperless' not in felder[0].casefold():
            continue
        if any(w in felder[0].casefold() for w in ('import', 'classif', 'klassif', 'batch', 'night', 'nacht', '-job', '-task')):
            jobs.append(felder[0])
    return jobs


def _bericht_status(pfad):
    try:
        with open(pfad) as f:
            return json.load(f).get('status')
    except (OSError, ValueError, AttributeError):
        return None


def _sperre_nehmen(pfad, bericht):
    """(Dateiobjekt oder None, Grund oder None). Das Dateiobjekt hält die Sperre bis zum Schließen."""
    status = _bericht_status(bericht)
    if status == 'restoration_pending':
        return None, 'Der Angebotsfinder stellt gerade die Spracherkennung wieder her.'
    if not os.path.exists(pfad):
        if status and status not in RUHEND:
            return None, f'Ein Bildlauf des Angebotsfinders ist im Zustand "{status}" und kann jederzeit starten.'
        return None, None
    if os.path.islink(pfad):
        return None, 'Die Sperrdatei ist eine Verknüpfung.'
    try:
        f = open(pfad, 'r')  # flock geht auch lesend; die Datei gehört root
    except OSError as exc:
        return None, f'Sperre des Angebotsfinders nicht lesbar ({exc.__class__.__name__}).'
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None, 'Die Bildprüfung des Angebotsfinders läuft gerade.'
    return f, None


def ausfuehren(anfrage, ollama=OLLAMA, auf_jetson=True, sperre=SPERRE, bericht=BERICHT, meminfo=MEMINFO,
               uhr=None, jobs=None):
    start = time.monotonic()
    diagnose = {'auf_jetson': auf_jetson}
    ergebnis = {'status': 'uebersprungen', 'grund': None, 'antworten': {}, 'diagnose': diagnose}
    modell = str(anfrage.get('modell', ''))
    if not MODELL_MUSTER.match(modell):
        ergebnis.update(status='fehler', grund='Ungültiger Modellname.')
        return ergebnis
    aufgaben = anfrage.get('aufgaben') or []
    if not isinstance(aufgaben, list) or len(aufgaben) > 200:
        ergebnis.update(status='fehler', grund='Ungültige Aufgabenliste.')
        return ergebnis
    budget = max(10, min(int(anfrage.get('budget_s', 240)), 1800))
    jetzt = ortszeit_minuten() if uhr is None else uhr
    for fenster in anfrage.get('sperrzeiten') or []:
        if _im_fenster(jetzt, fenster):
            ergebnis['grund'] = f'Sperrzeit {fenster} (Paperless/Nachtbetrieb hat Vorrang).'
            return ergebnis
    erlaubt = anfrage.get('erlaubt') or []
    if erlaubt and not any(_im_fenster(jetzt, f) for f in erlaubt):
        ergebnis['grund'] = 'Außerhalb der erlaubten Zeitfenster ' + ', '.join(erlaubt) + '.'
        return ergebnis
    halter = None
    if auf_jetson:
        laufend = paperless_jobs() if jobs is None else jobs
        if laufend:
            ergebnis['grund'] = 'Paperless arbeitet gerade (' + ', '.join(laufend[:3]) + ').'
            return ergebnis
        halter, grund = _sperre_nehmen(sperre, bericht)
        if grund:
            ergebnis['grund'] = grund
            return ergebnis
        diagnose['sperre_gehalten'] = halter is not None
    geladen_von_uns = False
    try:
        try:
            diagnose['ollama'] = _ollama(ollama, '/api/version', timeout=4).get('version')
        except (URLError, HTTPError, OSError, ValueError):
            ergebnis['grund'] = 'Ollama läuft gerade nicht (wird nicht automatisch gestartet).'
            return ergebnis
        namen = {m.get('name') for m in _ollama(ollama, '/api/tags').get('models', [])}
        if modell not in namen:
            ergebnis['grund'] = f'Modell {modell} ist nicht vorhanden (kein automatischer Download).'
            return ergebnis
        geladen = [m.get('name') or m.get('model') for m in _ollama(ollama, '/api/ps').get('models', [])]
        diagnose['geladen_vorher'] = geladen
        fremd = [g for g in geladen if g != modell]
        if fremd:
            ergebnis['grund'] = 'Ein anderes Modell ist geladen (' + ', '.join(fremd) + '); es wird nicht verdrängt.'
            return ergebnis
        frei = frei_mib(meminfo) if auf_jetson else None
        diagnose['frei_mib_vorher'] = frei
        if auf_jetson and modell not in geladen:
            if frei is None or frei < int(anfrage.get('min_frei_mib', 5000)):
                ergebnis['grund'] = f'Zu wenig freier Speicher ({frei} MiB, nötig {anfrage.get("min_frei_mib", 5000)} MiB).'
                return ergebnis
        if anfrage.get('nur_pruefen'):
            ergebnis.update(status='bereit', grund='Alle Prüfungen bestanden; es wurde kein Modell geladen.')
            return ergebnis
        geladen_von_uns = modell not in geladen
        think = True
        for a in aufgaben:
            if time.monotonic() - start > budget:
                ergebnis['grund'] = 'Zeitbudget aufgebraucht; Rest beim nächsten Mal.'
                break
            if auf_jetson:
                frei = frei_mib(meminfo)
                if frei is not None and frei < NOTRESERVE_MIB:
                    ergebnis['grund'] = f'Speicher wird knapp ({frei} MiB); abgebrochen.'
                    break
            daten = {'model': modell, 'stream': False, 'format': 'json', 'keep_alive': '2m',
                     'messages': [{'role': 'system', 'content': str(a.get('system', ''))[:4000]},
                                  {'role': 'user', 'content': str(a.get('prompt', ''))[:12000]}],
                     'options': {'temperature': 0, 'num_ctx': int(anfrage.get('num_ctx', 4096)),
                                 'num_predict': max(16, min(int(a.get('max_tokens', 400)), 1500))}}
            if think:
                daten['think'] = False
            rest = max(5, budget - (time.monotonic() - start))
            try:
                antwort = _ollama(ollama, '/api/chat', daten, timeout=min(300, rest + 30))
            except HTTPError as exc:
                text = exc.read(500).decode('utf-8', 'replace')
                if think and 'think' in text:  # Modell ohne Denkmodus: ohne das Feld wiederholen
                    think = False
                    daten.pop('think', None)
                    antwort = _ollama(ollama, '/api/chat', daten, timeout=min(300, rest + 30))
                else:
                    ergebnis['grund'] = f'Ollama meldet {exc.code}: {text[:200]}'
                    break
            except (URLError, OSError, ValueError) as exc:
                ergebnis['grund'] = f'Ollama-Fehler: {exc}'
                break
            ergebnis['antworten'][str(a.get('id'))] = str((antwort.get('message') or {}).get('content', ''))[:20000]
        n = len(ergebnis['antworten'])
        ergebnis['status'] = 'ok' if n == len(aufgaben) else ('teilweise' if n else ergebnis['status'])
        if ergebnis['status'] == 'uebersprungen' and not ergebnis['grund']:
            ergebnis['grund'] = 'Keine Antwort erhalten.'
        return ergebnis
    finally:
        if geladen_von_uns:
            try:
                _ollama(ollama, '/api/generate', {'model': modell, 'keep_alive': 0, 'stream': False}, timeout=60)
                diagnose['entladen'] = True
            except Exception:
                diagnose['entladen'] = False
        if halter is not None:
            halter.close()
        diagnose['dauer_s'] = round(time.monotonic() - start, 1)
        diagnose['frei_mib_nachher'] = frei_mib(meminfo) if auf_jetson else None


def haupt(anfrage_text, **optionen):
    try:
        ergebnis = ausfuehren(json.loads(anfrage_text), **optionen)
    except Exception as exc:  # Rückmeldung immer als eine JSON-Zeile
        ergebnis = {'status': 'fehler', 'grund': f'{exc.__class__.__name__}: {exc}'[:500], 'antworten': {}}
    sys.stdout.write(json.dumps(ergebnis, ensure_ascii=False) + '\n')
    sys.stdout.flush()


if __name__ == '__main__' and len(sys.argv) > 1 and sys.argv[1] not in ('-', ''):
    with open(sys.argv[1]) as datei:
        haupt(datei.read())
