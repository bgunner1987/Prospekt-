"""Aus der Modellantwort wird ein konkreter Ablageplan. Hier entscheidet Code, nicht das Modell.

Grundsaetze:
- Vorhandene Katalogeintraege haben Vorrang; neue Eintraege nur mit Beleg im Dokument.
- Der Empfaenger (eigene Namen) wird nie Korrespondent.
- Ein Datum wird nur gesetzt, wenn es tatsaechlich im Text steht.
- Stimmen Modell und Paperless-Zuordnung ueberein, gilt das als bestaetigt.
- Nur wenn Korrespondent und Dokumenttyp sicher sind, verlaesst das Dokument den Posteingang.
"""
import difflib
import re
from pathlib import PurePath

from . import dates, names, paperless, prompt

LEVELS = {'niedrig': 0, 'mittel': 1, 'hoch': 2}
GENERIC = {'unbekannt', 'unklar', 'keine', 'kein', 'keiner', 'none', 'empfaenger', 'absender', 'kunde',
           'herr', 'frau', 'familie', 'na', 'privat', 'dokument', 'brief', 'schreiben', 'rechnung',
           'sonstiges', 'diverses', 'unknown'}
GENERIC_TYPE = {'unbekannt', 'unklar', 'keine', 'kein', 'keiner', 'none', 'unknown', 'dokument', 'sonstiges'}
STATUS = re.compile(r'^(un)?bezahlt$|^erledigt$|^offen$|^abgeschlossen$|^genehmigt$|^erstattet$|'
                    r'^(zu )?pruefen$|^wichtig$|^todo$|^neu$|^posteingang$|^inbox$')
FILE_TITLE = re.compile(r'^(scan|scanned|img|image|dok|doc|document|dokument|datei|file|brn|epson|canon|'
                        r'hp|scanner|unbenannt|untitled|neues dokument|pdf|page|seite|kopie|copy)\b')


def _text(value, limit):
    if not isinstance(value, str):
        return ''
    value = ' '.join(value.replace(' ', ' ').split()).strip(' "\'„“”«»')
    return value[:limit]


def normalize(answer):
    """Antwort auf erwartete Felder und Typen bringen; Unbrauchbares wird leer."""
    answer = answer if isinstance(answer, dict) else {}
    tags = answer.get('tags') if isinstance(answer.get('tags'), list) else []
    level = lambda v: v if v in LEVELS else 'niedrig'
    return {
        'analyse': _text(answer.get('analyse'), 500),
        'korrespondent': _text(answer.get('korrespondent'), 120),
        'korrespondent_sicherheit': level(answer.get('korrespondent_sicherheit')),
        'dokumenttyp': _text(answer.get('dokumenttyp'), 60),
        'dokumenttyp_sicherheit': level(answer.get('dokumenttyp_sicherheit')),
        'datum': _text(answer.get('datum'), 20),
        'datum_text': _text(answer.get('datum_text'), 60),
        'tags': [t for t in (_text(x, 40) for x in tags) if t][:8],
        'titel': _text(answer.get('titel'), 128),
    }


def generic_name(name):
    key = names.key(name)
    return (not key or len(key) < 2 or key.isdigit() or names.plain(name) in GENERIC
            or names.fold(name).strip() in GENERIC)


SALUTATIONS = {'herrn', 'herr', 'frau', 'familie', 'fam'}


def own_name(name, own):
    """Nennt das Modell den Empfaenger (Haushalt) statt des Absenders?"""
    raw = set(names.core_tokens(name))
    words = raw - SALUTATIONS
    household = set()
    for person in own:
        household.update(names.core_tokens(person))
        a, b = names.key(name), names.key(person)
        # Ganzer Name gleich (OCR-tolerant); ein Nachname allein ('Muster GmbH') reicht nicht.
        if a and b and difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.9:
            return True
    # 'Familie Muster', 'Herrn Max Muster', 'Max u. Erika Muster' - aber nicht 'Mueller GmbH'.
    return bool(words) and words <= household and (len(words) >= 2 or bool(raw & SALUTATIONS))


def generic_title(title, original):
    """Titel, die nur ein Dateiname oder Scanner-Name sind, darf das Programm ersetzen."""
    value = (title or '').strip()
    if not value:
        return True
    stem = PurePath(original or '').stem
    if stem and names.plain(stem) == names.plain(value):
        return True
    alnum = [c for c in value if c.isalnum()]
    if not any(c.isalpha() for c in value):
        return True
    if alnum and sum(c.isdigit() for c in alnum) / len(alnum) >= 0.4:
        return True
    flat = re.sub(r'[_\-.]+', ' ', names.fold(value))
    if FILE_TITLE.match(flat):
        return True
    return bool(re.search(r'\d{8}|\d{4}[-_.]\d{2}[-_.]\d{2}|\d{6}_\d{4,6}', value))


def _field(action, ident=None, name='', reason='', ok=False):
    return {'aktion': action, 'id': ident, 'name': name, 'grund': reason, 'ok': ok}


def _rowname(rows, ident):
    return next((r['name'] for r in rows if r['id'] == ident), '')


def correspondent(doc, cats, cfg, ans, index, image_used, suggestions, choose):
    rows = cats['correspondents']
    name = ans['korrespondent']
    level = LEVELS[ans['korrespondent_sicherheit']]
    enough = level >= LEVELS[cfg['mindest_sicherheit']]
    current = doc.get('correspondent')
    current_name = _rowname(rows, current)
    suggested = set((suggestions or {}).get('correspondents') or [])

    def keep(reason):
        return _field('behalten' if current else 'offen', current, current_name, reason, False)

    if not name or generic_name(name):
        return keep('Kein Absender erkannt.')
    if own_name(name, cfg['eigene_namen']):
        return keep(f'Modell nennt den Empfänger ({name}), nicht den Absender.')

    status, row, candidates = names.resolve(name, rows)
    if status == 'ambiguous':
        ids = [c['id'] for c in candidates]
        if current in ids:
            row = next(c for c in candidates if c['id'] == current)
        else:
            row = choose(name, candidates) if choose else None
            if row is None:
                return keep('Mehrere vorhandene Korrespondenten passen: ' + ', '.join(c['name'] for c in candidates))

    if row is not None:
        evidence = (index.contains_name(name) or index.contains_name(row['name']) or row['id'] in suggested
                    or row['id'] == current or (image_used and level == 2))
        if row['id'] == current:
            # Zustimmung zur Paperless-Zuordnung zaehlt nur mit Beleg (das Modell sieht sie im Prompt).
            if level >= 1 or index.contains_name(name) or index.contains_name(row['name']):
                return _field('behalten', row['id'], row['name'], 'Modell bestätigt die Paperless-Zuordnung.', True)
            return keep(f'{row["name"]} (von Paperless) ist nicht belegt.')
        if not evidence:
            return keep(f'{row["name"]} steht nicht im Dokumenttext.')
        if not enough:
            return keep(f'{row["name"]} nur mit Sicherheit "{ans["korrespondent_sicherheit"]}".')
        before = f' (vorher: {current_name})' if current else ''
        return _field('setzen', row['id'], row['name'], 'Vorhandener Korrespondent' + before + '.', True)

    # Kein passender Katalogeintrag.
    if current and names.similarity(name, current_name) >= 0.75:
        return _field('behalten', current, current_name, f'Modellname "{name}" entspricht der Paperless-Zuordnung.', enough)
    if not cfg['neue_korrespondenten']:
        return keep(f'"{name}" ist neu; neue Korrespondenten sind abgeschaltet.')
    if not (index.contains_name(name) or (image_used and level == 2)):
        return keep(f'Neuer Name "{name}" steht nicht im Dokumenttext.')
    if not enough:
        return keep(f'Neuer Name "{name}" nur mit Sicherheit "{ans["korrespondent_sicherheit"]}".')
    similar = names.related(name, rows)
    if similar and choose:
        # Vor einer Neuanlage: ist es doch ein vorhandener Eintrag mit anderer Schreibweise?
        row = choose(name, similar)
        if row is not None:
            before = f' (vorher: {current_name})' if current and current != row['id'] else ''
            action = 'behalten' if row['id'] == current else 'setzen'
            return _field(action, row['id'], row['name'], f'"{name}" ist ein vorhandener Korrespondent{before}.', True)
    return _field('neu', None, name, 'Neuer Korrespondent, im Dokument belegt.', True)


def document_type(doc, cats, cfg, ans):
    rows = cats['document_types']
    name = ans['dokumenttyp']
    level = LEVELS[ans['dokumenttyp_sicherheit']]
    enough = level >= LEVELS[cfg['mindest_sicherheit']]
    current = doc.get('document_type')
    current_name = _rowname(rows, current)

    def keep(reason):
        return _field('behalten' if current else 'offen', current, current_name, reason, False)

    if not name:
        return keep('Kein Dokumenttyp erkannt.')
    status, row, candidates = names.resolve_term(name, rows, compound=True)
    if status == 'ambiguous':
        row = next((c for c in candidates if c['id'] == current), None)
        if row is None:
            row = max(candidates, key=lambda c: c.get('document_count') or 0)
    if row is not None:
        if row['id'] == current:
            return _field('behalten', row['id'], row['name'], 'Modell bestätigt die Paperless-Zuordnung.', level >= 1)
        if not enough:
            return keep(f'{row["name"]} nur mit Sicherheit "{ans["dokumenttyp_sicherheit"]}".')
        before = f' (vorher: {current_name})' if current else ''
        return _field('setzen', row['id'], row['name'], 'Vorhandener Dokumenttyp' + before + '.', True)
    if current and names.similarity(name, current_name) >= 0.75:
        return _field('behalten', current, current_name, f'"{name}" entspricht der Paperless-Zuordnung.', enough)
    if names.fold(name).strip() in GENERIC_TYPE:
        return keep('Kein Dokumenttyp erkannt.')
    if not cfg['neue_dokumenttypen']:
        return keep(f'"{name}" ist neu; neue Dokumenttypen sind abgeschaltet.')
    if not enough:
        return keep(f'Neuer Typ "{name}" nur mit Sicherheit "{ans["dokumenttyp_sicherheit"]}".')
    if len(name) > 40:
        return keep(f'Neuer Typ "{name}" ist zu lang.')
    return _field('neu', None, name[:1].upper() + name[1:], 'Neuer Dokumenttyp.', True)


def date(doc, cfg, ans, text, image_used, today=None):
    current = paperless.created_date(doc)
    keep = lambda reason: {'aktion': 'behalten', 'wert': current, 'grund': reason}
    if not cfg['datum_setzen']:
        return keep('Datum setzen ist abgeschaltet.')
    value = dates.parse(ans['datum'], today) or dates.parse(ans['datum_text'], today)
    if not value:
        return keep('Kein Ausstellungsdatum erkannt.')
    if not dates.plausible(value, today):
        return keep(f'Datum {value.isoformat()} ist unplausibel.')
    if value not in dates.find_dates(text, today):
        if not (image_used and not text.strip()):
            return keep(f'Datum {value.isoformat()} steht so nicht im Text.')
    if value.isoformat() == current:
        return {'aktion': 'behalten', 'wert': current, 'grund': 'Paperless-Datum ist richtig.'}
    return {'aktion': 'setzen', 'wert': value.isoformat(),
            'grund': 'Im Text belegt' + (f' (vorher: {current})' if current else '') + '.'}


def title(doc, cfg, ans):
    current = doc.get('title') or ''
    new = ans['titel']
    keep = lambda reason: {'aktion': 'behalten', 'wert': current, 'grund': reason}
    if cfg['titel_setzen'] == 'nie':
        return keep('Titel setzen ist abgeschaltet.')
    if not new or len(names.key(new)) < 3:
        return keep('Kein brauchbarer Titelvorschlag.')
    if names.plain(new) == names.plain(current):
        return keep('Titel passt bereits.')
    if cfg['titel_setzen'] == 'wenn_dateiname' and not generic_title(current, doc.get('original_file_name')):
        return keep('Vorhandener Titel wurde bereits gepflegt.')
    return {'aktion': 'setzen', 'wert': new, 'grund': f'vorher: {current}'}


def tags(doc, cats, cfg, ans, index):
    blocked = prompt.blocked_tags(cfg)
    rows = [t for t in cats['tags'] if prompt.eligible_tag(t, blocked)]
    persons = {names.plain(p) for p in cfg.get('personen_tags', [])}
    existing = set(doc.get('tags') or [])
    added, rejected, new_count = [], [], 0
    for raw in ans['tags']:
        if len(added) >= cfg['max_tags_pro_dokument']:
            break
        plain = names.plain(raw)
        if plain in blocked or STATUS.match(names.fold(raw)) or not prompt.eligible_tag({'name': raw}, blocked):
            rejected.append((raw, 'Status- oder Systemtag'))
            continue
        status, row, candidates = names.resolve_term(raw, rows)
        if status == 'ambiguous':
            rejected.append((raw, 'mehrdeutig: ' + ', '.join(c['name'] for c in candidates)))
            continue
        target = row['name'] if row else raw
        if names.plain(target) in persons and not all(index.has(w) for w in names.core_tokens(target)):
            rejected.append((raw, 'Person wird im Dokument nicht genannt'))
            continue
        if row is not None:
            if row['id'] in existing or any(a.get('id') == row['id'] for a in added):
                continue
            added.append({'id': row['id'], 'name': row['name'], 'neu': False})
            continue
        if not cfg['neue_tags'] or new_count >= cfg['max_neue_tags_pro_dokument']:
            rejected.append((raw, 'neuer Tag nicht erlaubt'))
            continue
        if len(raw) > 30 or not any(c.isalpha() for c in raw) or any(names.plain(a['name']) == plain for a in added):
            rejected.append((raw, 'ungeeigneter Name'))
            continue
        added.append({'id': None, 'name': raw[:1].upper() + raw[1:], 'neu': True})
        new_count += 1
    return {'hinzu': added, 'verworfen': rejected}


def plan(doc, cats, cfg, ans, text, index, image_used=False, suggestions=None, choose=None, today=None):
    corr = correspondent(doc, cats, cfg, ans, index, image_used, suggestions, choose)
    kind = document_type(doc, cats, cfg, ans)
    result = {
        'korrespondent': corr,
        'dokumenttyp': kind,
        'datum': date(doc, cfg, ans, text, image_used, today),
        'titel': title(doc, cfg, ans),
        'tags': tags(doc, cats, cfg, ans, index),
        'analyse': ans['analyse'],
    }
    has_corr = corr['ok'] and (corr['id'] or corr['aktion'] == 'neu')
    has_kind = kind['ok'] and (kind['id'] or kind['aktion'] == 'neu')
    result['vollstaendig'] = bool(has_corr and has_kind)
    return result
