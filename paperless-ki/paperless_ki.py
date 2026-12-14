#!/usr/bin/env python3
"""Paperless-KI: neue Paperless-Dokumente mit dem Modell auf dem Jetson einordnen.

  pruefen       Vorschau: zeigt, was passieren wuerde, schreibt nichts
  lauf          taeglicher Lauf: schreibt Korrespondent, Dokumenttyp, Datum, Titel und Tags
  rueckgaengig  einen Lauf zuruecknehmen (Standard: den letzten)
  status        Posteingang, Arbeitsstand, letzte Laeufe, Zeitplan
  bericht       warum ein Dokument so eingeordnet wurde (Rohantwort, Begruendungen)
  doktor        Verbindungen und Modell pruefen
"""
import argparse
import contextlib
import fcntl
import getpass
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from pki import VERSION, config, jetson, paperless, render, run, window, write

OLD_LOCK = Path.home() / 'paperless-lokal-v4.1/v6/prozess.lock'


@contextlib.contextmanager
def exclusive():
    """Nur ein Lauf gleichzeitig; sperrt auch den alten 6.x-Client, damit nie zwei KIs schreiben."""
    with contextlib.ExitStack() as stack:
        for path in (config.HOME / 'lauf.lock', OLD_LOCK):
            if path == OLD_LOCK and not path.parent.is_dir():
                continue
            stream = stack.enter_context(path.open('a'))
            deadline = time.monotonic() + 90
            while True:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise run.Temporary('Ein anderer Paperless-Lauf ist aktiv (' + str(path) + ').') from None
                    time.sleep(2)
        yield


def wol_wrapper(cfg):
    """Vorhandene Jetson-WoL-Steuerung: weckt den Jetson und haelt ihn waehrend des Laufs wach."""
    if os.environ.get('PAPERLESS_KI_WOL') == '1':
        return None
    path = config.home_path(cfg['wol'].get('wrapper') or '')
    if path.is_file() and path.with_name('wol_config.json').is_file():
        return path
    return None


def via_wol(cfg, argv):
    wrapper = wol_wrapper(cfg)
    if not wrapper:
        return
    print('Wecke den Jetson über die WoL-Steuerung ...', flush=True)
    os.environ['PAPERLESS_KI_WOL'] = '1'
    script = str(Path(__file__).resolve())
    os.execv(sys.executable, [sys.executable, '-B', '-u', str(wrapper), 'run', '--',
                              sys.executable, '-B', '-u', script, *argv])


def ids_arg(value):
    try:
        ids = [int(v) for v in value.split(',') if v.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError('IDs als Liste, z.B. 12,15,20') from None
    if not ids or any(i <= 0 for i in ids):
        raise argparse.ArgumentTypeError('IDs als Liste, z.B. 12,15,20')
    return ids


def scheduled():
    """Vom Zeitplan gestartet (die Service-Unit setzt PAPERLESS_KI_ZEITPLAN=1), nicht von Hand."""
    return os.environ.get('PAPERLESS_KI_ZEITPLAN') == '1'


def cmd_process(cfg, args, argv):
    apply = args.befehl == 'lauf'
    if scheduled() and not window.inside(cfg['zeitfenster']):
        # z.B. nachgeholter Lauf nach einem Neustart am Tag: Jetson gehoert dann dem Sprachassistenten.
        print(f'Außerhalb des Paperless-Zeitfensters {cfg["zeitfenster"]}; der Jetson wird nicht geweckt. '
              'Die Dokumente kommen im nächsten Fenster dran.', flush=True)
        return 0
    if apply and cfg['warte_auf_dienst'] and not args.ids:
        run.wait_for_unit(cfg['warte_auf_dienst'])
    with exclusive():
        if not args.ids and os.environ.get('PAPERLESS_KI_WOL') != '1':
            # Leerer Posteingang weckt den Jetson nicht.
            if not run.pending(cfg, again=args.erneut):
                print('Keine neuen Dokumente im Posteingang.', flush=True)
                return 0
    if wol_wrapper(cfg):
        via_wol(cfg, argv)
    with exclusive():
        return run.Run(cfg, apply, ids=args.ids, limit=args.limit, again=args.erneut).execute()


def latest_run():
    runs = sorted(p for p in run.runs_dir().glob('*-lauf') if (p / 'journal.jsonl').exists())
    return runs[-1] if runs else None


def cmd_rollback(cfg, args):
    folder = Path(args.lauf).expanduser() if args.lauf else latest_run()
    if folder is None:
        raise SystemExit('Kein schreibender Lauf gefunden.')
    source = folder / 'journal.jsonl' if folder.is_dir() else folder
    if not source.is_file():
        raise SystemExit(f'Journal nicht gefunden: {source}')
    api = run.connect_paperless(cfg)
    events = write.Journal(source).events()
    if not events or events[0].get('paperless') != api.base:
        raise SystemExit('Dieses Journal gehört zu einer anderen Paperless-Adresse.')
    print(f'Nehme Lauf {source.parent.name} zurück ...')
    with exclusive():
        journal = write.Journal(source.parent / 'ruecknahme.jsonl')
        write.rollback(api, source, journal, delete_objects=args.objekte_loeschen)
    return 0


def cmd_report(args):
    """Warum wurde ein Dokument so eingeordnet? Rohantwort, Begruendungen und Kennzahlen eines Laufs."""
    runs = sorted(p for p in run.runs_dir().glob('*') if (p / 'bericht.json').exists())
    if args.lauf:
        runs = [p for p in runs if p.name == args.lauf or str(p) == args.lauf]
    elif args.id:
        runs = [p for p in runs if any(d.get('id') == args.id for d in
                                       json.loads((p / 'bericht.json').read_text(encoding='utf-8'))['dokumente'])]
    if not runs:
        raise SystemExit('Kein passender Lauf gefunden.')
    folder = runs[-1]
    data = json.loads((folder / 'bericht.json').read_text(encoding='utf-8'))
    print(f'Lauf {folder.name}: ' + json.dumps(data['zusammenfassung'], ensure_ascii=False))
    for row in data['dokumente']:
        if args.id and row.get('id') != args.id:
            continue
        print(f'\n#{row["id"]} "{row.get("titel_vorher", "")}" -> {row.get("ergebnis")}')
        if row.get('fehler'):
            print('  Fehler: ' + row['fehler'])
        stats = dict(row.get('statistik') or {})
        raw = stats.pop('roh', None) or row.get('modell_roh')
        first = stats.pop('erste_antwort', None)
        if stats:
            print('  Kennzahlen: ' + ', '.join(f'{k}={v}' for k, v in stats.items()))
            if type(stats.get('prompt_tokens')) is int and stats['prompt_tokens'] >= stats.get('num_ctx', 8192) - 16:
                print('  !! Prompt hat den Kontext gefuellt: Ollama hat den Anfang abgeschnitten.')
        plan = row.get('plan') or {}
        for key in ('korrespondent', 'dokumenttyp', 'datum', 'titel'):
            if key in plan:
                f = plan[key]
                print(f'  {key:<13} {f.get("aktion"):<9} {f.get("name") or f.get("wert") or "-"}  | {f.get("grund", "")}')
        if plan.get('tags'):
            print('  tags          ' + json.dumps(plan['tags'], ensure_ascii=False))
        if first:
            print('  Erste Antwort (verworfen): ' + first)
        if raw:
            print('  Rohantwort des Modells: ' + (raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)))
        elif row.get('modell'):
            print('  Modellantwort (aufbereitet): ' + json.dumps(row['modell'], ensure_ascii=False))
    return 0


def cmd_status(cfg):
    api = run.connect_paperless(cfg)
    cats = api.catalogues()
    todo = run.pending(cfg, api, cats)
    print(f'Paperless-KI {VERSION}')
    print(f'Paperless: {api.base} · {len(cats["correspondents"])} Korrespondenten, '
          f'{len(cats["document_types"])} Dokumenttypen, {len(cats["tags"])} Tags')
    print(f'Posteingang: {len(todo)} Dokument(e) warten auf die KI.')
    db = config.HOME / 'arbeitsstand.sqlite3'
    if db.exists():
        from pki import state
        st = state.State(db)
        print('Bisher bearbeitet: ' + (', '.join(f'{k}: {v}' for k, v in sorted(st.counts().items())) or '-'))
        st.close()
    runs = [f for f in sorted(run.runs_dir().glob('*')) if (f / 'bericht.json').exists()][-5:]
    print('Letzte Läufe:' if runs else 'Letzte Läufe: noch keiner.')
    for folder in runs:
        s = json.loads((folder / 'bericht.json').read_text(encoding='utf-8'))['zusammenfassung']
        print(f'  {folder.name}: {s.get("abgelegt", 0)} abgelegt, {s.get("pruefen", 0)} zur Prüfung, '
              f'{s.get("fehler", 0)} Fehler, {s.get("minuten", "?")} min'
              + (f' – ABBRUCH: {s["abbruch"]}' if s.get('abbruch') else ''))

    def ask(*command):
        try:
            return subprocess.run(command, capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return '?'
    enabled = ask('systemctl', '--user', 'is-enabled', 'paperless-ki.timer') or 'nicht eingerichtet'
    print(f'Zeitplan paperless-ki.timer: {enabled}, Startzeit {cfg["uhrzeit"]}, Fenster {cfg["zeitfenster"] or "-"}')
    print(ask('systemctl', '--user', 'list-timers', '--all', '--no-pager', 'paperless-ki.timer', 'paperless-ki-v6.timer'))
    last = ask('systemctl', '--user', 'show', 'paperless-ki.service', '--property=Result,ExecMainStatus,ExecMainExitTimestamp')
    print('Letzter Zeitplan-Lauf: ' + ' '.join(last.split()))
    if 'Linger=yes' not in ask('loginctl', 'show-user', getpass.getuser(), '--property=Linger'):
        print('!! Linger ist aus: Der Zeitplan läuft nur, solange du angemeldet bist. '
              'Einschalten: sudo loginctl enable-linger ' + getpass.getuser())
    if enabled != 'enabled':
        print('!! Der tägliche Lauf ist nicht aktiv. Einschalten: python3 -B -u ~/paperless-ki/install.py')
    return 0


def cmd_doctor(cfg):
    ok = True
    print(f'Paperless-KI {VERSION} – Diagnose')
    try:
        api = run.connect_paperless(cfg)
        cats = api.catalogues()
        inbox = [t['name'] for t in cats['tags'] if t.get('is_inbox_tag')]
        print(f'[ok] Paperless {api.base}: {len(cats["correspondents"])} Korrespondenten, '
              f'{len(cats["document_types"])} Typen, {len(cats["tags"])} Tags')
        print(f'[{"ok" if inbox else "!!"}] Posteingangs-Tag: {", ".join(inbox) or "keiner eingerichtet"}')
        ok &= bool(inbox)
        user = api.current_user()
        if user:
            print(f'[ok] API-Benutzer: {user.get("username")}')
    except paperless.PaperlessError as exc:
        print(f'[!!] Paperless: {exc}')
        return 1
    if not cfg['eigene_namen']:
        print('[!!] eigene_namen ist leer: Das Modell weiß nicht, wer der Empfänger ist.')
    import shutil
    print(f'[{"ok" if shutil.which("pdftoppm") else "--"}] pdftoppm für Seitenbilder '
          f'({"vorhanden" if shutil.which("pdftoppm") else "fehlt: sudo apt install poppler-utils"})')
    wrapper = wol_wrapper(cfg)
    print(f'[ok] WoL-Steuerung: {wrapper}' if wrapper else '[--] Keine WoL-Steuerung gefunden (Jetson muss wach sein).')
    try:
        with run.model(cfg) as llm:
            print(f'[ok] Ollama erreichbar, Modell {cfg["modell"]} vorhanden')
            answer, stats, _ = llm.chat('Antworte nur im JSON-Schema.', 'Setze ok auf true.',
                                        {'type': 'object', 'properties': {'ok': {'type': 'boolean'}},
                                         'required': ['ok'], 'additionalProperties': False}, num_predict=20)
            good = answer.get('ok') is True
            print(f'[{"ok" if good else "!!"}] Testantwort in {stats["sekunden"]} s: {answer}')
            ok &= good
            result = {'text_ok': good, 'text_sekunden': stats['sekunden']}
            try:
                answer, stats, _ = llm.chat('Antworte nur im JSON-Schema.', 'Welche Farbe hat der Balken im Bild?',
                                            {'type': 'object', 'properties': {'farbe': {'type': 'string', 'maxLength': 20}},
                                             'required': ['farbe'], 'additionalProperties': False},
                                            images=[render.test_page(cfg['bild_max_px'])], num_predict=20)
                result.update(bild_ok=True, bild_sekunden=stats['sekunden'])
                print(f'[ok] Seitenbild-Test in {stats["sekunden"]} s (Antwort: {answer.get("farbe")}); '
                      f'seitenbild ist {"an" if cfg["seitenbild"] else "aus"}')
            except jetson.JetsonError as exc:
                result['bild_ok'] = False
                print(f'[--] Seitenbild nicht möglich, es geht auch ohne: {str(exc)[:160]}')
            (config.HOME / 'doktor.json').write_text(json.dumps(result))
    except (run.Temporary, jetson.JetsonError) as exc:
        print(f'[!!] Jetson/Ollama: {exc}')
        ok = False
    print('Alles bereit.' if ok else 'Bitte die markierten Punkte prüfen.')
    return 0 if ok else 1


def main(argv=None):
    os.umask(0o077)
    with contextlib.suppress(AttributeError, ValueError):
        sys.stdout.reconfigure(errors='replace')
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='befehl', required=True)
    for name in ('pruefen', 'lauf'):
        item = sub.add_parser(name)
        item.add_argument('--limit', type=int, help='hoechstens so viele Dokumente')
        item.add_argument('--ids', type=ids_arg, help='nur diese Dokument-IDs, z.B. 12,15')
        item.add_argument('--erneut', action='store_true', help='auch bereits bearbeitete Posteingangsdokumente')
    item = sub.add_parser('rueckgaengig')
    item.add_argument('lauf', nargs='?', help='Laufordner unter laeufe/ (Standard: letzter Lauf)')
    item.add_argument('--objekte-loeschen', action='store_true', help='in dem Lauf angelegte, ungenutzte Eintraege loeschen')
    sub.add_parser('status')
    item = sub.add_parser('bericht', help='Details eines Laufs: Rohantworten, Begruendungen, Kennzahlen')
    item.add_argument('lauf', nargs='?', help='Laufordner (Standard: letzter Lauf)')
    item.add_argument('--id', type=int, help='nur dieses Dokument (sucht den letzten Lauf mit diesem Dokument)')
    sub.add_parser('doktor')
    args = parser.parse_args(argv)
    try:
        cfg = config.load()
        if args.befehl in ('pruefen', 'lauf'):
            return cmd_process(cfg, args, argv)
        if args.befehl == 'rueckgaengig':
            return cmd_rollback(cfg, args)
        if args.befehl == 'status':
            return cmd_status(cfg)
        if args.befehl == 'bericht':
            return cmd_report(args)
        if args.befehl == 'doktor':
            via_wol(cfg, argv)
            return cmd_doctor(cfg)
    except run.Temporary as exc:
        print(f'Jetson gerade nicht verfügbar, später erneut: {exc}', flush=True)
        return 75
    except (paperless.PaperlessError, jetson.JetsonError, config.ConfigError, ValueError) as exc:
        print(f'Abbruch: {exc}', flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
