"""Richtet den wiederkehrenden Prospektabruf auf dem Server-Pi ein (ohne sudo).

Verwendet die Benutzer-crontab, damit der Abruf auch ohne angemeldete Sitzung und
ohne systemd-Linger läuft. Die Einträge sind durch Markierungen eindeutig und
werden bei erneutem Aufruf ersetzt, nicht verdoppelt.

  python3 beschaffung/zeitplan.py einrichten --zustand ~/angebotsfinder-060/zustand
  python3 beschaffung/zeitplan.py entfernen
  python3 beschaffung/zeitplan.py anzeigen
"""
import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

MARK = '# angebotsfinder-abruf'
DAYS = {'Mo-Sa': '1-6', 'Mo-So': '*', 'Mo-Fr': '1-5'}


def current():
    p = subprocess.run(['crontab', '-l'], capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else ''


def lines_for(root, state, plan, python=sys.executable):
    days = DAYS.get(plan.get('tage', 'Mo-Sa'), '1-6')
    log = Path(state) / 'archiv' / 'abruf.log'
    command = (f'{shlex.quote(python)} -I -B {shlex.quote(str(Path(root) / "beschaffung" / "woche.py"))} '
               f'--zustand {shlex.quote(str(state))} >> {shlex.quote(str(log))} 2>&1')
    # Uhrzeiten gelten in der Systemzeitzone des Pi (Raspberry Pi OS: Europe/Berlin).
    out = []
    for value in plan.get('uhrzeiten', ['06:40']):
        hour, minute = value.split(':')
        out.append(f'{int(minute)} {int(hour)} * * {days} {command} {MARK}')
    return out


def install(root, state, plan):
    Path(state, 'archiv').mkdir(parents=True, exist_ok=True)
    kept = [l for l in current().splitlines() if MARK not in l]
    table = '\n'.join(kept + lines_for(root, state, plan)) + '\n'
    subprocess.run(['crontab', '-'], input=table, text=True, check=True)
    return table


def remove():
    kept = [l for l in current().splitlines() if MARK not in l]
    subprocess.run(['crontab', '-'], input='\n'.join(kept) + ('\n' if kept else ''), text=True, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('aktion', choices=['einrichten', 'entfernen', 'anzeigen'])
    ap.add_argument('--zustand')
    args = ap.parse_args()
    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'beschaffung' / 'quellen.json').read_text()).get('zeitplan', {})
    if args.aktion == 'einrichten':
        if not args.zustand:
            raise SystemExit('--zustand fehlt')
        print(install(root, Path(args.zustand).expanduser().resolve(), plan))
    elif args.aktion == 'entfernen':
        remove()
    else:
        print('\n'.join(l for l in current().splitlines() if MARK in l) or 'Kein Abruf eingerichtet.')


if __name__ == '__main__':
    main()
