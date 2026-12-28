"""Neue Seitenauswahl anfordern: laufenden Pi-Lauf archivieren, Archiv und Wissen behalten.

Anfordern (eines von beiden):
  * Knopf "Andere Seiten auswählen" auf der Fortschrittsseite
  * touch ~/angebotsfinder-mehrseiten-060/zustand/neue-auswahl-angefordert

Beim nächsten Start (Startblock) werden die eigenen Hintergrundprozesse des alten Laufs
beendet und dessen Dateien nach zustand/fruehere-laeufe/<zeit>/ verschoben. Erhalten
bleiben: Prospektarchiv, Aufträge, bereits verwendete Seiten (werden nicht erneut gewählt),
Angebotsdichte, Uploads, PDF-/OCR-Laufzeit, OCR-Speicherpunkte je Bildprüfsumme,
SSH-Optionen und die laufende Webansicht.
"""
import json
import os
import shutil
import signal
import time
from pathlib import Path

REQUEST = 'neue-auswahl-angefordert'
KEEP = {'archiv', 'auftraege', 'verwendete-seiten.json', 'angebotsdichte.json', 'uploads', 'sources', 'download-cache',
        'fresh-checkpoints', 'preview-060.json', 'server.log', 'preview-server.lock', 'ssh.json', 'fruehere-laeufe',
        'client.lock', 'process-client.json', REQUEST, 'angebote.db', 'angebote.csv', 'prospektart.json', 'quellen-eigene.json',
        'rig', 'rig.log', 'rig.lock', 'process-rig.json',  # Rig-Messung läuft über Laufwechsel hinweg weiter
        'wochenlauf.json', 'wochenlauf.log', 'rig-strom.json'}  # Steckdose des Rigs (rigstrom.py)  # Wochenlauf (0.9.13): welche Woche mit welchen Prospekten ausgewertet ist
KEEP_PREFIX = ('pdf-runtime', 'python-pakete', '.quellen-')


def requested(state):
    return (Path(state) / REQUEST).exists()


def _stop(state, role, wait=30):
    from autonomy.activity import process_identity
    info = json.loads((state / f'process-{role}.json').read_text()) if (state / f'process-{role}.json').is_file() else {}
    pid, start = info.get('pid'), info.get('start')
    if not pid or not start or pid == os.getpid() or process_identity(pid) != start:
        return False
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and process_identity(pid) == start:
        time.sleep(.5)
    if process_identity(pid) == start:
        os.kill(pid, signal.SIGKILL)
    return True


OWNER = 'lauf.json'
# Dateien, an denen ein begonnener oder fertiger Lauf erkennbar ist.
RUN_MARKERS = ('selected-sources-plan.json', 'dataset-ready.json', 'complete.json', 'cpu-ready.json', 'vision-plan.json',
               'work', 'index.html', 'analysis.json')


def foreign_run(state, release, code):
    """Gehört der vorhandene Lauf zu einem anderen Programmpaket? (Läufe ohne Kennzeichnung: ja.)"""
    state = Path(state)
    if not any((state / name).exists() for name in RUN_MARKERS):
        return False
    try:
        owner = json.loads((state / OWNER).read_text())
    except (OSError, ValueError):
        return True
    return owner.get('release') != release or owner.get('paket') != code


def claim_run(state, release, code):
    """Kennzeichnet den (neuen oder fortgesetzten) Lauf mit dem Programmpaket."""
    path = Path(state) / OWNER
    try:
        owner = json.loads(path.read_text())
    except (OSError, ValueError):
        owner = {}
    if owner.get('release') == release and owner.get('paket') == code:
        return owner
    owner = {'release': release, 'paket': code, 'begonnen': time.time()}
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(owner))
    tmp.replace(path)
    return owner


def archive_run(state, reason='Neue Seitenauswahl angefordert', force=False, mark_used=True, release_unfinished=False):
    """Verschiebt den bisherigen Lauf; liefert den Zielordner oder None ohne Anforderung.

    force: auch ohne Anforderung (neues Programmpaket). mark_used=False: die Seiten des alten Laufs bleiben
    wählbar, damit das neue Paket sie mit dem neuen Programmstand erneut auswertet. release_unfinished: Pakete bis
    0.7.0 markierten Seiten schon beim Vorbereiten als verwendet; die Seiten eines abgebrochenen Laufs werden
    wieder freigegeben.
    """
    state = Path(state)
    if not (force or requested(state)):
        return None
    stopped = [role for role in ('cpu', 'collect', 'finish', 'rigcheck') if _stop(state, role)]
    dest = state / 'fruehere-laeufe' / time.strftime('%Y%m%d-%H%M%S')
    dest.mkdir(parents=True, exist_ok=True)
    moved = []
    for entry in sorted(state.iterdir()):
        if entry.name in KEEP or entry.name.startswith(KEEP_PREFIX) or entry.is_symlink():
            continue
        shutil.move(str(entry), str(dest / entry.name))
        moved.append(entry.name)
    pages = []
    plan = dest / 'selected-sources-plan.json'
    if plan.is_file():
        selected = json.loads(plan.read_text()).get('pages', [])
        pages = [{'retailer': p['retailer'], 'pdf_page_1based': p['pdf_page_1based']} for p in selected]
    if plan.is_file() and release_unfinished and not mark_used:
        used_path = state / 'verwendete-seiten.json'
        if used_path.is_file():
            mine = {(p.get('pdf_sha256'), p.get('pdf_page_1based')) for p in selected}
            used = [u for u in json.loads(used_path.read_text()) if (u.get('pdf_sha256'), u.get('pdf_page_1based')) not in mine]
            tmp = used_path.with_suffix('.tmp')
            tmp.write_text(json.dumps(used, ensure_ascii=False))
            tmp.replace(used_path)
    if plan.is_file() and mark_used:
        # Auch ein nicht fertig vorbereiteter Lauf gilt als verwendet: diese Seiten nicht erneut wählen.
        used_path = state / 'verwendete-seiten.json'
        used = json.loads(used_path.read_text()) if used_path.is_file() else []
        known = {(u['pdf_sha256'], u['pdf_page_1based']) for u in used}
        for p in selected:
            if p.get('pdf_sha256') and (p['pdf_sha256'], p['pdf_page_1based']) not in known:
                used.append({'pdf_sha256': p['pdf_sha256'], 'pdf_page_1based': p['pdf_page_1based'], 'retailer': p['retailer']})
        tmp = used_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(used, ensure_ascii=False))
        tmp.replace(used_path)
    (dest / 'archivierung.json').write_text(json.dumps({'grund': reason, 'zeit': time.time(), 'beendete_prozesse': stopped,
                                                       'verschoben': moved, 'fruehere_seiten': pages}, ensure_ascii=False, indent=1))
    (state / REQUEST).unlink(missing_ok=True)
    return dest
