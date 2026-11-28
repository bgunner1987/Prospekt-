"""Wiederkehrende Läufe über die Benutzer-crontab (ohne sudo, ohne angemeldete Sitzung).

Zwei Einträge, eindeutig markiert und bei erneutem Einrichten ersetzt:
  alle N Minuten  einkauf.py lauf   Liste lesen, Angebote abgleichen, Einträge ergänzen (schnell, ohne Jetson)
  alle M Minuten  einkauf.py ki     offene Fragen gebündelt am Jetson beantworten (nur wenn eingeschaltet)
"""
import shlex
import subprocess
import sys
from pathlib import Path

MARKE = '# einkaufsliste-angebote'


def aktuell():
    try:
        p = subprocess.run(['crontab', '-l'], capture_output=True, text=True)
    except OSError:
        return ''
    return p.stdout if p.returncode == 0 else ''


def zeilen(programm, zustand, minuten=5, ki_minuten=30, ki=False, python=sys.executable):
    log = Path(zustand) / 'lauf.log'
    basis = f'{shlex.quote(python)} -I -B {shlex.quote(str(programm))} --zustand {shlex.quote(str(zustand))}'
    out = [f'*/{int(minuten)} * * * * {basis} lauf --still >> {shlex.quote(str(log))} 2>&1 {MARKE}']
    if ki:
        out.append(f'7-59/{int(ki_minuten)} * * * * {basis} ki --still >> {shlex.quote(str(log))} 2>&1 {MARKE}')
    return out


def einrichten(programm, zustand, minuten=5, ki_minuten=30, ki=False):
    behalten = [z for z in aktuell().splitlines() if MARKE not in z]
    tabelle = '\n'.join(behalten + zeilen(programm, zustand, minuten, ki_minuten, ki)) + '\n'
    subprocess.run(['crontab', '-'], input=tabelle, text=True, check=True)
    return [z for z in tabelle.splitlines() if MARKE in z]


def entfernen():
    behalten = [z for z in aktuell().splitlines() if MARKE not in z]
    subprocess.run(['crontab', '-'], input='\n'.join(behalten) + ('\n' if behalten else ''), text=True, check=True)


def anzeigen():
    return [z for z in aktuell().splitlines() if MARKE in z]
