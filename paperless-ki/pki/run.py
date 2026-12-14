"""Der Lauf: Posteingang lesen, je Dokument ein Modellaufruf, Plan pruefen, schreiben, berichten."""
import contextlib
import datetime as dt
import json
import os
import random
import re
import subprocess
import time

from . import VERSION, config, dates, decide, jetson, names, paperless, prompt, render, report, state, wake, window, write

def runs_dir():
    return config.HOME / 'laeufe'


class Temporary(RuntimeError):
    """Jetson voruebergehend nicht erreichbar; spaeter erneut versuchen (Exit 75)."""


class ModelError(jetson.JetsonError):
    """Antwort unbrauchbar (z.B. Prompt abgeschnitten): Dokument nicht anfassen, naechster Lauf versucht es neu."""

    def __init__(self, message, raw=()):
        super().__init__(message)
        self.raw = list(raw)


SELFTEST_LETTER = '''Stadtwerke Musterstadt GmbH · Hafenstraße 1 · 12345 Musterstadt
{name}
Lindenweg 7
12345 Musterstadt
Musterstadt, 12.03.2025
Abschlagsrechnung Strom - Vertragskonto 100200300
Sehr geehrte Damen und Herren,
der monatliche Abschlag für Ihre Stromlieferung beträgt ab 01.04.2025 86,00 EUR.
Zahlbar bis 28.03.2025.
Mit freundlichen Grüßen
Stadtwerke Musterstadt GmbH - Amtsgericht Musterstadt HRB 4711'''


def connect_paperless(cfg):
    return paperless.Paperless(cfg['paperless_url'], cfg['paperless_token'])


def inbox_ids(cats):
    return {t['id'] for t in cats['tags'] if t.get('is_inbox_tag')}


def pending(cfg, api=None, cats=None, again=False):
    """Dokumente im Posteingang, die noch nicht bearbeitet wurden (ohne Jetson)."""
    api = api or connect_paperless(cfg)
    cats = cats or api.catalogues()
    docs = api.inbox_documents(inbox_ids(cats))
    if again:
        return docs
    st = state.State(config.HOME / 'arbeitsstand.sqlite3')
    try:
        return [d for d in docs if st.due(d, cfg['max_versuche'])]
    finally:
        st.close()


def _connect(cfg, stack):
    """Verbindung aufbauen; weckt den Jetson notfalls selbst per Magic Packet (wol.mac)."""
    tunnel_cfg = cfg['ssh_tunnel']
    mac = cfg['wol'].get('mac')
    deadline = time.monotonic() + max(30, cfg['wol'].get('warten_sekunden', 240))
    woken = False
    while True:
        attempt = contextlib.ExitStack()
        try:
            url = cfg['ollama_url']
            if tunnel_cfg.get('aktiv'):
                tunnel = attempt.enter_context(jetson.Tunnel(tunnel_cfg['ziel'], tunnel_cfg['schluessel'],
                                                             tunnel_cfg.get('remote_port', 11434),
                                                             session=tunnel_cfg.get('sitzung', False)))
                url = tunnel.url
                if tunnel.helper_version:  # fuer install.py: welche Helfer-Fassung laeuft auf dem Jetson
                    (config.HOME / 'jetson.json').write_text(json.dumps({'helfer': tunnel.helper_version}))
            llm = jetson.Ollama(url, cfg['modell'], cfg['num_ctx'], cfg['denken'], cfg['temperatur'],
                                cfg['timeout_sekunden'])
            llm.wait_ready(max(60, cfg['bereit_warten_sekunden']) if woken else cfg['bereit_warten_sekunden'])
            stack.push(attempt.pop_all())
            return llm
        except jetson.JetsonError as exc:
            attempt.close()
            message = str(exc)
            if 'nicht installiert' in message or 'fehlt:' in message:
                raise
            if 'besetzt' in message:
                raise Temporary(message) from None
            if mac and time.monotonic() < deadline:
                if not woken:
                    print('Jetson antwortet nicht; sende Wake-on-LAN ...', flush=True)
                jetson.magic_packet(mac, cfg['wol'].get('broadcast', '255.255.255.255'))
                woken = True
                time.sleep(15)
                continue
            raise Temporary(message) from None


@contextlib.contextmanager
def model(cfg):
    """Ollama-Verbindung (je nach Konfiguration ueber SSH-Tunnel); Modell wird am Ende entladen."""
    with contextlib.ExitStack() as stack:
        llm = _connect(cfg, stack)
        try:
            yield llm
        finally:
            llm.unload()  # damit der Jetson danach in den Standby darf


def _unit(unit):
    """Zustand eines systemd-Dienstes (System oder Benutzer): (scope, eigenschaften) oder (None, {})."""
    for scope in ('system', 'user'):
        args = ['systemctl'] + (['--user'] if scope == 'user' else []) + [
            'show', unit, '--property=LoadState,ActiveState,SubState,Result,ExecMainExitTimestamp']
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=20,
                                    env={**os.environ, 'LC_ALL': 'C', 'TZ': 'UTC'})
        except (OSError, subprocess.SubprocessError):
            return None, {}
        props = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
        if props.get('LoadState') == 'loaded':
            return scope, props
    return None, {}


def _finished_today(props):
    match = re.search(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})', props.get('ExecMainExitTimestamp', ''))
    if not match:
        return False
    when = dt.datetime.fromisoformat(match[1]).replace(tzinfo=dt.timezone.utc).astimezone()
    return when.date() == dt.datetime.now().astimezone().date()


def wait_for_unit(unit, minutes=45):
    """Erst Paperless-Import/Klassifikation des Tages, dann die KI (wie im bisherigen Tagesplan)."""
    deadline = time.monotonic() + minutes * 60
    told = started = False
    while time.monotonic() < deadline:
        scope, props = _unit(unit)
        if scope is None:
            print(f'{unit} nicht gefunden; Lauf beginnt ohne zu warten.', flush=True)
            return
        active, sub = props.get('ActiveState'), props.get('SubState')
        running = active in ('activating', 'deactivating', 'reloading') or (
            active == 'active' and sub not in ('exited', 'dead', 'elapsed', 'waiting'))
        if not running and _finished_today(props):
            return
        if not running and not started:
            # Wie der bisherige Tagesplan: heutigen Import nachholen (vorhandene sudo-Freigabe).
            print(f'{unit} lief heute noch nicht; starte ihn jetzt.', flush=True)
            # Genau die Befehlszeile der vorhandenen sudo-Regel (ohne Zusatzschalter); 'start' wartet bei
            # einem oneshot-Dienst bis zum Ende, deshalb im Hintergrund und den Zustand weiter abfragen.
            cmd = ['systemctl', '--user', 'start', unit] if scope == 'user' else \
                ['sudo', '-n', '/usr/bin/systemctl', 'start', unit]
            started = True
            starter = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(3)
            if starter.poll() not in (None, 0):
                print(f'{unit} konnte nicht gestartet werden; Lauf beginnt trotzdem.', flush=True)
                return
            continue
        elif running and not told:
            print(f'{unit} läuft noch; warte auf den Abschluss ...', flush=True)
            told = True
        time.sleep(15)
    print(f'{unit} ist nach {minutes} Minuten nicht fertig; Lauf beginnt trotzdem.', flush=True)


class Run:
    def __init__(self, cfg, apply, ids=None, limit=None, again=False):
        self.cfg = cfg
        self.apply = apply
        self.ids = ids
        self.limit = limit or cfg['max_dokumente']
        self.again = again
        self.api = connect_paperless(cfg)
        self.images_failed = False
        # Kontrollwort je Lauf: steht ganz oben im Prompt. Fehlt es in der Antwort, hat das Modell
        # den Anfang nicht gesehen (Kontext uebergelaufen) oder antwortet fehlerhaft.
        self.control = ''.join(random.choice('BCDFGHJKLMNPQRSTVWXZ') for _ in range(6))

    def healthy(self, answer, stats):
        control = str(answer.get('kontrolle', '')).strip().upper() == self.control
        tokens = stats.get('prompt_tokens')
        return control and not (type(tokens) is int and tokens >= self.cfg['num_ctx'] - 16)

    def selftest(self, llm, cats):
        """Probebrief mit bekannter Loesung: liefert das Modell auf dem Jetson gerade vernuenftige Antworten?"""
        text = SELFTEST_LETTER.format(name=(self.cfg['eigene_namen'] or ['Max Muster'])[0])
        doc = {'id': 0, 'title': 'Selbsttest', 'original_file_name': 'selbsttest.pdf', 'page_count': 1, 'tags': []}
        offered = prompt.offered_tags(cats, self.cfg, names.TextIndex(text), set())
        system, user = prompt.build(doc, cats, self.cfg, text=text, examples=[], suggestions={}, candidates=[],
                                    tags=offered, control=self.control)
        problem = ''
        for _ in range(2):
            try:
                answer, stats, raw = llm.chat(system, user, prompt.schema(self.cfg['max_tags_pro_dokument']))
            except jetson.JetsonError as exc:
                if 'nicht erreichbar' in str(exc):
                    raise Temporary(str(exc)) from None
                problem = str(exc)
                continue
            ok = (self.healthy(answer, stats)
                  and names.similarity(str(answer.get('korrespondent', '')), 'Stadtwerke Musterstadt') >= names.MATCH
                  and dates.parse(str(answer.get('datum', ''))) == dt.date(2025, 3, 12))
            if ok:
                print(f'Selbsttest des Modells bestanden ({stats["sekunden"]} s).', flush=True)
                return {'ok': True, 'sekunden': stats['sekunden']}
            problem = 'Antwort: ' + raw[:300]
        raise Temporary('Selbsttest des Modells auf dem Jetson fehlgeschlagen, keine Dokumente angefasst. ' + problem)

    def choose(self, llm, text, analysis):
        def ask(name, candidates):
            candidates = candidates[:6]
            try:
                answer, _, _ = llm.chat(prompt.CHOICE_SYSTEM, prompt.choice_prompt(name, analysis(), candidates, text),
                                        prompt.choice_schema(len(candidates)), num_predict=120)
            except jetson.JetsonError as exc:
                if 'nicht erreichbar' in str(exc):
                    raise
                return None
            pick = answer.get('wahl')
            return candidates[pick - 1] if type(pick) is int and 1 <= pick <= len(candidates) else None
        return ask

    def analyse(self, llm, doc, cats, inbox):
        text = doc.get('content') or ''
        index = names.TextIndex(text)
        suggestions = self.api.suggestions(doc['id'])
        review = names.plain(self.cfg['pruefen_tag'])
        review_ids = {t['id'] for t in cats['tags'] if names.plain(t['name']) == review}
        similar = [d for d in self.api.similar(doc['id'])
                   if not set(d.get('tags') or []) & (inbox | review_ids)][:self.cfg['beispiele']]
        corr_ids, tag_ids = prompt.related_ids(doc, suggestions, similar)
        candidates = prompt.correspondent_candidates(cats, index, corr_ids)
        offered = prompt.offered_tags(cats, self.cfg, index, tag_ids)
        image = None
        if self.cfg['seitenbild'] and not self.images_failed:
            image = render.first_page(self.api, doc, self.cfg['bild_max_px'])
        schema = prompt.schema(self.cfg['max_tags_pro_dokument'])

        def once(with_image, share):
            system, user = prompt.build(doc, cats, self.cfg, text=text, examples=similar, suggestions=suggestions,
                                        candidates=candidates, tags=offered, control=self.control, text_share=share,
                                        image_tokens=render.tokens(self.cfg['bild_max_px']) if with_image else 0)
            answer, stats, raw = llm.chat(system, user, schema, images=[image] if with_image else None)
            stats.update(prompt_zeichen=len(system) + len(user), text_zeichen=len(user.split('<<<\n', 1)[-1]),
                         geschaetzte_tokens=prompt.tokens_estimate(system + user), num_ctx=self.cfg['num_ctx'])
            return answer, stats, raw

        def ask(with_image):
            answer, stats, raw = once(with_image, 1.0)
            if self.healthy(answer, stats):
                return answer, stats, raw
            print(f'   Antwort ohne Kontrollwort ({stats.get("prompt_tokens")} Prompt-Token); '
                  'erneut mit halb so viel Text.', flush=True)
            answer2, stats2, raw2 = once(with_image, 0.5)
            if self.healthy(answer2, stats2):
                stats2.update(wiederholt=True, erste_antwort=raw[:2000])
                return answer2, stats2, raw2
            raise ModelError('Modellantwort unbrauchbar (Kontrollwort fehlt auch beim zweiten Versuch, '
                             f'{stats2.get("prompt_tokens")} Prompt-Token). Rohantworten im Bericht.', (raw, raw2))

        try:
            answer, stats, raw = ask(bool(image))
        except jetson.JetsonError as exc:
            if not image or 'nicht erreichbar' in str(exc) or isinstance(exc, ModelError):
                raise
            print(f'   Seitenbild abgelehnt ({str(exc)[:80]}); ab jetzt nur mit Text.', flush=True)
            self.images_failed = True
            image = None
            answer, stats, raw = ask(False)
        ans = decide.normalize(answer)
        plan = decide.plan(doc, cats, self.cfg, ans, text, index, image_used=bool(image), suggestions=suggestions,
                           choose=self.choose(llm, text, lambda: ans['analyse']))
        stats.update(bild=bool(image), roh=raw[:4000])
        return plan, stats, ans

    def execute(self):
        cfg = self.cfg
        cats = self.api.catalogues()
        inbox = inbox_ids(cats)
        if self.ids:
            docs = [self.api.document(i) for i in self.ids]
        else:
            if not inbox:
                print('In Paperless ist kein Posteingangs-Tag eingerichtet; nichts zu tun.')
                return 0
            docs = pending(cfg, self.api, cats, self.again)
        docs = docs[:self.limit]
        if not docs:
            print('Keine neuen Dokumente im Posteingang.', flush=True)
            return 0
        stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
        folder = runs_dir() / (stamp + ('-lauf' if self.apply else '-vorschau'))
        folder.mkdir(parents=True, exist_ok=True)
        journal = write.Journal(folder / 'journal.jsonl')
        journal.add(ereignis='lauf', version=VERSION, paperless=self.api.base, schreiben=self.apply,
                    modell=cfg['modell'])
        writer = write.Writer(self.api, cats, cfg, journal)
        st = state.State(config.HOME / 'arbeitsstand.sqlite3')
        summary = {'version': VERSION, 'modus': 'lauf' if self.apply else 'vorschau', 'dokumente': len(docs),
                   'abgelegt': 0, 'pruefen': 0, 'unveraendert': 0, 'uebersprungen': 0, 'fehler': 0}
        rows = []
        started = time.monotonic()
        # Vom Zeitplan gestartet: 10 Minuten vor Ende des Paperless-Fensters kein neues Dokument mehr beginnen.
        close = (window.end(cfg['zeitfenster'], tz=cfg['zeitzone'])
                 if os.environ.get('PAPERLESS_KI_ZEITPLAN') == '1' else None)
        stop_at = close - dt.timedelta(minutes=10) if close else None
        mode = 'SCHREIBT nach Paperless' if self.apply else 'Vorschau, schreibt nichts'
        print(f'Paperless-KI {VERSION}: {len(docs)} Dokument(e), Modell {cfg["modell"]}; {mode}.', flush=True)
        try:
            with wake.awake(cfg), model(cfg) as llm:
                if cfg['selbsttest']:
                    summary['selbsttest'] = 'fehlgeschlagen'
                    summary['selbsttest'] = self.selftest(llm, cats)
                for doc in docs:
                    if stop_at and window.now(cfg['zeitzone']) >= stop_at:
                        print('Das Paperless-Zeitfenster endet gleich; der Rest folgt im nächsten Fenster.', flush=True)
                        summary['zeitfenster_ende'] = True
                        break
                    if time.monotonic() - started > cfg['zeitbudget_minuten'] * 60:
                        print('Zeitbudget erreicht; der Rest folgt beim nächsten Lauf.', flush=True)
                        summary['zeitbudget_erreicht'] = True
                        break
                    row = {'id': doc['id'], 'titel_vorher': doc.get('title', '')}
                    rows.append(row)
                    try:
                        plan, stats, ans = self.analyse(llm, doc, cats, inbox)
                        row.update(plan=plan, modell=ans, statistik=stats)
                        report.console_plan(doc, plan)
                        if self.apply:
                            outcome, changes = writer.apply(doc, plan)
                            row['aenderungen'] = changes
                            if outcome != 'uebersprungen':
                                st.mark(doc, outcome, VERSION, plan.get('analyse', ''))
                        else:
                            outcome = 'vorschau'
                            summary['abgelegt' if plan['vollstaendig'] else 'pruefen'] += 1
                        row['ergebnis'] = outcome
                        if outcome in summary:
                            summary[outcome] += 1
                        report.console_outcome(plan, outcome, stats)
                    except (jetson.JetsonError, paperless.PaperlessError, ValueError, KeyError, TypeError) as exc:
                        if isinstance(exc, jetson.JetsonError) and 'nicht erreichbar' in str(exc):
                            raise Temporary(str(exc)) from None
                        message = f'{type(exc).__name__}: {exc}'
                        row.update(ergebnis='fehler', fehler=message)
                        if getattr(exc, 'raw', None):
                            row['modell_roh'] = [r[:4000] for r in exc.raw]
                        summary['fehler'] += 1
                        print(f'#{doc["id"]}: Fehler – {message}', flush=True)
                        if self.apply:
                            st.mark(doc, 'fehler', VERSION, message)
                        if isinstance(exc, ValueError) and 'Nachkontrolle' in str(exc):
                            raise
        except BaseException as exc:
            summary['abbruch'] = f'{type(exc).__name__}: {exc}'[:500]
            raise
        finally:
            st.close()
            summary['minuten'] = round((time.monotonic() - started) / 60, 1)
            report.write(folder, rows, summary, cfg['paperless_link_url'] or cfg['paperless_url'])
            done = sum(summary[k] for k in ('abgelegt', 'pruefen', 'unveraendert'))
            print(f'ERGEBNIS: {done} bearbeitet, davon {summary["abgelegt"]} '
                  f'{"abgelegt" if self.apply else "vollständig"}, {summary["pruefen"]} zur Prüfung; '
                  f'{summary["uebersprungen"]} übersprungen, {summary["fehler"]} Fehler; {summary["minuten"]} min.',
                  flush=True)
            print(f'Bericht: {folder / "bericht.html"}', flush=True)
        return 0
