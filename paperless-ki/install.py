#!/usr/bin/env python3
"""Paperless-KI auf dem Raspberry einrichten oder aktualisieren.

    python3 -B -u install.py            Einrichtung mit Rueckfragen
    python3 -B -u install.py --ja       alle Vorschlaege uebernehmen
    python3 -B -u install.py --vollstaendig
                                        bei vorhandener Installation trotzdem alles neu einrichten
    python3 -B -u install.py --zuruecksetzen
                                        Zeitplan aus, alten 6.x-Tagesplan wieder an

Die Installation schreibt nichts nach Paperless und startet keinen schreibenden Lauf.
Auf dem Jetson wird nur ein eingeschraenkter SSH-Schluessel hinterlegt (nur Tunnel zu Ollama).
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

SOURCE = Path(__file__).resolve().parent
TARGET = Path.home() / 'paperless-ki'
PROGRAM = ['paperless_ki.py', 'install.py', 'README.md', 'config.beispiel.json', 'TESTERGEBNIS.txt', 'pki', 'jetson',
           'tests']
KEEP = {'config.json', 'arbeitsstand.sqlite3', 'laeufe', 'jetson_tunnel_key', 'jetson_tunnel_key.pub', 'installation.json'}
OLD_CONFIG = Path.home() / 'paperless-lokal-v4.1' / 'paperless_config.json'
UNIT_DIR = Path.home() / '.config' / 'systemd' / 'user'
OLD_TIMER = 'paperless-ki-v6.timer'
YES = False
JETSON = 'user@192.168.178.210'


def say(text=''):
    print(text, flush=True)


def ask(question, default=''):
    if YES:
        return default
    hint = f' [{default}]' if default else ''
    try:
        value = input(f'{question}{hint}: ').strip()
    except EOFError:
        value = ''
    return value or default


def confirm(question, default=True):
    if YES:
        return default
    value = ask(question + (' (J/n)' if default else ' (j/N)')).lower()
    return default if not value else value in ('j', 'ja', 'y', 'yes')


def run_quiet(args, **kwargs):
    try:
        return subprocess.run(args, capture_output=True, text=True, **kwargs)
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(args, 1, '', str(exc))


def systemctl(*args):
    return run_quiet(['systemctl', '--user', *args])


def copy_program():
    if SOURCE == TARGET:
        say('Programm liegt bereits in ~/paperless-ki.')
        return
    TARGET.mkdir(mode=0o700, exist_ok=True)
    existing = [p for p in PROGRAM if (TARGET / p).exists()]
    if existing:
        backup = TARGET / f'.sicherung-{time.strftime("%Y%m%d-%H%M%S")}'
        backup.mkdir()
        for name in existing:
            shutil.move(str(TARGET / name), str(backup / name))
        say(f'Bisherige Programmdateien gesichert: {backup}')
    for name in PROGRAM:
        src = SOURCE / name
        if src.is_dir():
            shutil.copytree(src, TARGET / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        elif src.exists():
            shutil.copy2(src, TARGET / name)
    say(f'Programm installiert: {TARGET}')


def load_pki():
    sys.path.insert(0, str(TARGET))
    from pki import config, jetson, paperless  # noqa: F401
    return config, jetson, paperless


def old_values():
    try:
        data = json.loads(OLD_CONFIG.read_text())
    except (OSError, ValueError):
        return {}
    result = {'paperless_url': data.get('PAPERLESS_URL'), 'paperless_token': data.get('PAPERLESS_TOKEN')}
    users = data.get('PAPERLESS_REVIEW_USER_IDS')
    if isinstance(users, str):
        try:
            result['berechtigungen_user_ids'] = [int(v) for v in users.replace('[', '').replace(']', '').split(',') if v.strip()]
        except ValueError:
            pass
    return {k: v for k, v in result.items() if v}


def unit_scope(unit):
    for scope in ([], ['--user']):
        out = run_quiet(['systemctl', *scope, 'show', unit, '--property=LoadState'])
        if 'LoadState=loaded' in out.stdout:
            return 'user' if scope else 'system'
    return None


def make_config(config, paperless):
    path = TARGET / 'config.json'
    if path.exists():
        cfg = json.loads(path.read_text())
        say('Vorhandene Konfiguration bleibt erhalten: ' + str(path))
        return cfg
    say('\n— Konfiguration —')
    old = old_values()
    if old:
        say(f'Paperless-Zugang aus der bisherigen Installation übernommen ({OLD_CONFIG}).')
    cfg = {'paperless_url': old.get('paperless_url') or ask('Paperless-Adresse', 'http://127.0.0.1:8000')}
    cfg['paperless_token'] = old.get('paperless_token') or getpass.getpass('Paperless-API-Token (Profil → API-Token): ').strip()
    if old.get('berechtigungen_user_ids'):
        cfg['berechtigungen_user_ids'] = old['berechtigungen_user_ids']
    api = paperless.Paperless(cfg['paperless_url'], cfg['paperless_token'])
    try:
        cats = api.catalogues()
        say(f'Paperless erreichbar: {len(cats["correspondents"])} Korrespondenten, '
            f'{len(cats["document_types"])} Dokumenttypen, {len(cats["tags"])} Tags.')
    except paperless.PaperlessError as exc:
        raise SystemExit(f'Paperless nicht erreichbar: {exc}')
    user = api.current_user()
    guess = ' '.join(x for x in (user.get('first_name'), user.get('last_name')) if x)
    say('\nDas Modell muss wissen, wer im Haushalt wohnt: diese Namen sind Empfänger, nie Absender.')
    names = ask('Namen im Haushalt, mit Komma getrennt (z.B. "Max Muster, Erika Muster")', guess)
    cfg['eigene_namen'] = [n.strip() for n in names.split(',') if n.strip()]
    persons = [t['name'] for t in cats['tags'] if any(t['name'].casefold() == n.split()[0].casefold()
                                                       for n in cfg['eigene_namen'] if n.split())]
    if persons:
        cfg['personen_tags'] = persons
        say('Personen-Tags erkannt (nur setzen, wenn die Person im Dokument steht): ' + ', '.join(persons))
    target = ask('Jetson-SSH-Ziel', JETSON)
    cfg['ssh_tunnel'] = {'aktiv': True, 'ziel': target, 'schluessel': 'jetson_tunnel_key', 'remote_port': 11434}
    if unit_scope('paperless-daily.service'):
        cfg['warte_auf_dienst'] = 'paperless-daily.service'
        say('paperless-daily.service gefunden: Die KI startet erst nach dem heutigen Import.')
    cfg['uhrzeit'] = ask('Tägliche Startzeit', '08:30')
    config.validate(config._merge(config.DEFAULTS, cfg))
    config.save(cfg, path)
    say(f'Konfiguration gespeichert: {path} (nur für dich lesbar)')
    return cfg


def wake_jetson(cfg, config):
    wrapper = config.home_path(cfg.get('wol', {}).get('wrapper') or '~/jetson-wol/wol_demand.py')
    if wrapper.is_file() and wrapper.with_name('wol_config.json').is_file():
        say('Wecke den Jetson über die vorhandene WoL-Steuerung ...')
        subprocess.run([sys.executable, '-B', '-u', str(wrapper), 'wake'])


HELPER_PATH = '/usr/local/lib/paperless-ki/jetson_sitzung.py'


def remote_script(tunnel, public, session):
    """Ein Shell-Skript fuer den Jetson: Helfer + sudo-Regel (optional) und Schluesselzeile hinterlegen."""
    import base64
    b64 = lambda text: base64.b64encode(text.encode()).decode()
    user = tunnel['ziel'].split('@')[0] if '@' in tunnel['ziel'] else getpass.getuser()
    command = f'sudo -n /usr/bin/python3 -I {HELPER_PATH}' if session else '/bin/false'
    line = f'restrict,port-forwarding,permitopen="127.0.0.1:{tunnel["remote_port"]}",command="{command}" {public}'
    blob = public.split()[1]
    parts = ['set -e', 'T=$(mktemp -d)']
    if session:
        helper = (TARGET / 'jetson' / 'jetson_sitzung.py').read_text()
        rule = f'{user} ALL=(root) NOPASSWD: /usr/bin/python3 -I {HELPER_PATH}\n'
        parts += [f'echo {b64(helper)} | base64 -d > $T/h.py', f'echo {b64(rule)} | base64 -d > $T/s',
                  'sudo install -d -m 0755 /usr/local/lib/paperless-ki',
                  f'sudo install -o root -g root -m 0755 $T/h.py {HELPER_PATH}',
                  'sudo visudo -cf $T/s >/dev/null',
                  'sudo install -o root -g root -m 0440 $T/s /etc/sudoers.d/paperless-ki']
    parts += [f'K=$(echo {b64(line)} | base64 -d)', 'mkdir -p ~/.ssh', 'chmod 700 ~/.ssh', 'touch ~/.ssh/authorized_keys',
              f'grep -vF "{blob}" ~/.ssh/authorized_keys > $T/ak || true', 'printf "%s\\n" "$K" >> $T/ak',
              'install -m 0600 $T/ak ~/.ssh/authorized_keys', 'rm -rf $T', 'echo JETSON-EINRICHTUNG-OK']
    return '; '.join(parts), line


def setup_tunnel(cfg, config, jetson):
    tunnel = config._merge(config.DEFAULTS, cfg)['ssh_tunnel']
    if not tunnel.get('aktiv'):
        say('SSH-Tunnel ist abgeschaltet; nutze ollama_url direkt.')
        return
    key = config.home_path(tunnel['schluessel'])
    if not shutil.which('ssh') or not shutil.which('ssh-keygen'):
        say('ssh/ssh-keygen fehlen: sudo apt install openssh-client, danach install.py erneut starten.')
        return
    if not key.exists():
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'paperless-ki-tunnel', '-f', str(key)], check=True)
        say(f'Eigener SSH-Schlüssel für den Tunnel erzeugt: {key}')
    wake_jetson(cfg, config)
    if test_tunnel(tunnel, jetson):
        return
    public = key.with_suffix('.pub').read_text().strip()
    say('\nJetzt wird der Jetson vorbereitet. Dabei fragt er nach deinem SSH- und sudo-Kennwort.')
    say('Es wird hinterlegt:')
    say('  - ein Schlüssel, der NUR den Tunnel zu Ollama öffnen darf (keine Anmeldung, keine Befehle),')
    say(f'  - der kleine Helfer {HELPER_PATH}: Er reserviert Ollama für die Dauer eines Laufs')
    say('    (gemeinsame Sperren, Speichergrenzen wie 6.x) und stellt danach alles wieder her.')
    session = confirm('Helfer mit einrichten (empfohlen)?')
    if not confirm('Jetson jetzt vorbereiten?'):
        say('Übersprungen. Später: install.py erneut starten.')
        return
    script, line = remote_script(tunnel, public, session)
    result = subprocess.run(['ssh', '-t', '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=15',
                             tunnel['ziel'], script])
    if result.returncode != 0:
        say('Vorbereitung fehlgeschlagen. Diese Zeile kann auch von Hand in ~/.ssh/authorized_keys des Jetson:')
        say(line)
        return
    cfg.setdefault('ssh_tunnel', {}).update(tunnel, sitzung=session)
    config.save(cfg, TARGET / 'config.json')
    tunnel['sitzung'] = session
    if not test_tunnel(tunnel, jetson):
        say('Tunnel klappt noch nicht. Läuft Ollama auf dem Jetson (systemctl status ollama)?')


def test_tunnel(tunnel, jetson):
    try:
        with jetson.Tunnel(tunnel['ziel'], tunnel['schluessel'], tunnel['remote_port'],
                           session=tunnel.get('sitzung', False), wait_seconds=120) as t:
            models = jetson.Ollama(t.url, '').models()
        say(f'Tunnel zum Jetson steht. Modelle dort: {", ".join(m for m in models if m)}')
        return True
    except jetson.JetsonError as exc:
        say(f'Tunnel noch nicht möglich: {exc}')
        return False


def write_units(cfg):
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    when = cfg.get('uhrzeit') or '08:30'
    hour, minute = (int(x) for x in when.split(':'))
    python = shutil.which('python3') or '/usr/bin/python3'
    (UNIT_DIR / 'paperless-ki.service').write_text(f'''[Unit]
Description=Paperless-KI: neue Dokumente mit dem Jetson einordnen
After=network-online.target
StartLimitIntervalSec=5h
StartLimitBurst=4

[Service]
Type=oneshot
WorkingDirectory=%h/paperless-ki
Environment=PYTHONIOENCODING=utf-8
ExecStart={python} -B -u %h/paperless-ki/paperless_ki.py lauf
TimeoutStartSec=3h
Restart=on-failure
RestartSec=20min
RestartPreventExitStatus=1
UMask=0077
''')
    (UNIT_DIR / 'paperless-ki.timer').write_text(f'''[Unit]
Description=Paperless-KI täglich

[Timer]
OnCalendar=*-*-* {hour:02d}:{minute:02d}:00
Persistent=true
AccuracySec=1min

[Install]
WantedBy=timers.target
''')
    systemctl('daemon-reload')
    linger = run_quiet(['loginctl', 'show-user', getpass.getuser(), '--property=Linger'])
    if 'Linger=yes' not in linger.stdout:
        say('Hinweis: Damit der Zeitplan ohne Anmeldung läuft: sudo loginctl enable-linger ' + getpass.getuser())
    return f'{hour:02d}:{minute:02d}'


def offer_page_image(cfg, config):
    try:
        result = json.loads((TARGET / 'doktor.json').read_text())
    except (OSError, ValueError):
        return
    if not result.get('bild_ok') or cfg.get('seitenbild'):
        return
    say(f'\nDer Jetson verarbeitet Seitenbilder (Test: {result.get("bild_sekunden")} s). Mit Bild erkennt das '
        'Modell Logos und Briefköpfe besser, braucht aber etwas länger.')
    if shutil.which('pdftoppm') is None:
        say('Für gute Seitenbilder: sudo apt install poppler-utils (sonst nur das kleine Vorschaubild).')
    if confirm('Seitenbild einschalten?'):
        cfg['seitenbild'] = True
        config.save(cfg, TARGET / 'config.json')


def state():
    path = TARGET / 'installation.json'
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save_state(value):
    (TARGET / 'installation.json').write_text(json.dumps(value, indent=2))


def schedule(cfg):
    when = write_units(cfg)
    record = state()
    old = systemctl('is-enabled', OLD_TIMER).stdout.strip()
    if old in ('enabled', 'enabled-runtime'):
        say(f'\nDer bisherige Tagesplan ({OLD_TIMER}) ist aktiv. Zwei KIs sollten nicht gleichzeitig ablegen.')
        if confirm('Bisherigen Tagesplan abschalten (jederzeit umkehrbar)?'):
            systemctl('disable', '--now', OLD_TIMER)
            record['alter_timer_abgeschaltet'] = True
            say(f'{OLD_TIMER} abgeschaltet. Wieder an: systemctl --user enable --now {OLD_TIMER}')
    if confirm(f'Täglichen Lauf um {when} Uhr aktivieren?'):
        systemctl('enable', '--now', 'paperless-ki.timer')
        record['timer_aktiv'] = True
        say(systemctl('list-timers', '--no-pager', 'paperless-ki.timer').stdout.strip() or 'Zeitplan aktiv.')
    save_state(record)


def reset():
    systemctl('disable', '--now', 'paperless-ki.timer')
    say('Zeitplan der Paperless-KI abgeschaltet.')
    record = state()
    if record.get('alter_timer_abgeschaltet'):
        systemctl('enable', '--now', OLD_TIMER)
        record['alter_timer_abgeschaltet'] = False
        say(f'Bisheriger Tagesplan {OLD_TIMER} wieder eingeschaltet.')
    record['timer_aktiv'] = False
    save_state(record)


def update(config):
    """Vorhandene Installation: Programm ersetzen, Zeitplan neu schreiben, Jetson-Helfer nur als Datei erneuern.

    Ollama auf dem Jetson wird dabei weder angehalten noch neu gestartet - geht also auch tagsueber,
    wenn der Sprachassistent laeuft.
    """
    cfg = json.loads((TARGET / 'config.json').read_text())
    when = write_units(cfg)
    if systemctl('is-active', 'paperless-ki.timer').stdout.strip() == 'active':
        systemctl('restart', 'paperless-ki.timer')  # neue Uhrzeit sofort einplanen
    say(f'Zeitplan aus der Konfiguration übernommen: täglich {when} Uhr (Ein/Aus bleibt wie bisher).')
    tunnel = config._merge(config.DEFAULTS, cfg)['ssh_tunnel']
    key = config.home_path(tunnel['schluessel'])
    if not (tunnel.get('aktiv') and tunnel.get('sitzung')):
        say('Kein Jetson-Helfer eingerichtet; auf dem Jetson ist nichts zu tun.')
    elif not key.with_suffix('.pub').exists() or not shutil.which('ssh'):
        say('Tunnel-Schlüssel oder ssh fehlt; Jetson-Helfer nicht aktualisiert (install.py --vollstaendig).')
    else:
        say('\nNeue Fassung des Jetson-Helfers: Er wartet jetzt, bis kein anderes Modell geladen und genug Speicher')
        say('frei ist (z.B. Sprachassistent aktiv), statt Ollama einfach neu zu starten. Das Aktualisieren kopiert')
        say('nur eine Datei, nichts wird neu gestartet. Der Jetson fragt nach SSH- und sudo-Kennwort.')
        if confirm('Jetson-Helfer jetzt aktualisieren?'):
            wake_jetson(cfg, config)
            script, line = remote_script(tunnel, key.with_suffix('.pub').read_text().strip(), True)
            result = subprocess.run(['ssh', '-t', '-o', 'ConnectTimeout=15', tunnel['ziel'], script])
            say('Jetson-Helfer aktualisiert.' if result.returncode == 0 else
                'Aktualisieren fehlgeschlagen; später erneut install.py starten.')
    say('\nNur aktualisiert – Ollama auf dem Jetson wurde nicht angefasst.')
    say('Prüfen, wenn der Sprachassistent ruht (z.B. abends):')
    say('  python3 ~/paperless-ki/paperless_ki.py doktor')
    say('  python3 ~/paperless-ki/paperless_ki.py pruefen --limit 3')


def main():
    global YES, JETSON
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--ja', action='store_true', help='alle Vorschlaege ohne Rueckfrage uebernehmen')
    parser.add_argument('--zuruecksetzen', action='store_true')
    parser.add_argument('--jetson', default=JETSON, help='SSH-Ziel des Jetson, Standard ' + JETSON)
    parser.add_argument('--vollstaendig', action='store_true',
                        help='auch bei vorhandener Installation alles neu einrichten und testen')
    args = parser.parse_args()
    YES = args.ja
    JETSON = args.jetson
    os.umask(0o077)
    if os.geteuid() == 0 and os.environ.get('PAPERLESS_KI_TEST_ROOT') != '1':
        raise SystemExit('Bitte als normaler Benutzer ausführen, nicht mit sudo.')
    if sys.version_info < (3, 9):
        raise SystemExit('Python 3.9 oder neuer erforderlich.')
    if args.zuruecksetzen:
        reset()
        return
    say('Paperless-KI – Einrichtung auf dem Raspberry')
    copy_program()
    config, jetson, paperless = load_pki()
    if (TARGET / 'config.json').exists() and not args.vollstaendig and confirm(
            '\nVorhandene Installation gefunden. Nur aktualisieren, ohne Ollama auf dem Jetson neu zu starten?'):
        update(config)
        return
    cfg = make_config(config, paperless)
    setup_tunnel(cfg, config, jetson)
    say('\n— Diagnose —')
    subprocess.run([sys.executable, '-B', '-u', str(TARGET / 'paperless_ki.py'), 'doktor'])
    offer_page_image(cfg, config)
    if confirm('\nVorschau mit 3 Dokumenten aus dem Posteingang starten (schreibt nichts)?'):
        subprocess.run([sys.executable, '-B', '-u', str(TARGET / 'paperless_ki.py'), 'pruefen', '--limit', '3'])
    say('\n— Zeitplan —')
    schedule(cfg)
    say('\nFERTIG. Befehle:')
    say('  python3 ~/paperless-ki/paperless_ki.py pruefen --limit 5   Vorschau, schreibt nichts')
    say('  python3 ~/paperless-ki/paperless_ki.py lauf                jetzt ablegen')
    say('  python3 ~/paperless-ki/paperless_ki.py rueckgaengig        letzten Lauf zurücknehmen')
    say('  python3 ~/paperless-ki/paperless_ki.py status')


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit('\nAbgebrochen.')
