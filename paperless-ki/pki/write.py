"""Ablageplan nach Paperless schreiben: nur Metadaten, mit Journal, Nachkontrolle und Ruecknahme."""
import datetime as dt
import json
import os
from pathlib import Path

from . import names, paperless


LABELS = {'correspondents': 'Korrespondent', 'document_types': 'Dokumenttyp', 'tags': 'Tag'}


class Journal:
    def __init__(self, path):
        self.path = Path(path)

    def add(self, **event):
        event['zeit'] = dt.datetime.now().astimezone().isoformat(timespec='seconds')
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())

    def events(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding='utf-8').splitlines() if line.strip()]


class Writer:
    def __init__(self, api, cats, cfg, journal):
        self.api = api
        self.cats = cats
        self.cfg = cfg
        self.journal = journal

    def ensure(self, kind, name):
        """Vorhandenen Eintrag gleichen Namens wiederverwenden, sonst anlegen."""
        fresh = self.api.all(f'api/{kind}/')
        self.cats[kind] = fresh
        same = [r for r in fresh if names.plain(r['name']) == names.plain(name)]
        if len(same) == 1:
            return same[0]['id']
        if len(same) > 1:
            raise ValueError(f'Mehrere Einträge ({LABELS[kind]}) heißen "{name}".')
        created = self.api.create(kind, name, self.cfg['zuordnung_neuer_objekte'], self.cfg['berechtigungen_user_ids'])
        self.journal.add(ereignis='angelegt', art=kind, id=created['id'], name=name)
        self.cats[kind].append(created)
        print(f'   angelegt: {LABELS[kind]} "{name}"', flush=True)
        return created['id']

    def apply(self, doc, plan):
        """Gibt (status, aenderungen) zurueck. status: abgelegt | pruefen | unveraendert | uebersprungen."""
        fresh = self.api.document(doc['id'])
        if fresh.get('modified') != doc.get('modified'):
            self.journal.add(ereignis='uebersprungen', id=doc['id'], grund='Seit der Analyse geändert.')
            return 'uebersprungen', {}
        if fresh.get('user_can_change') is False:
            self.journal.add(ereignis='uebersprungen', id=doc['id'], grund='Keine Schreibrechte.')
            return 'uebersprungen', {}

        changes = {}
        corr, kind = plan['korrespondent'], plan['dokumenttyp']
        if corr['aktion'] == 'neu':
            corr['id'] = self.ensure('correspondents', corr['name'])
        if corr['aktion'] in ('setzen', 'neu') and corr['id'] != fresh.get('correspondent'):
            changes['correspondent'] = corr['id']
        if kind['aktion'] == 'neu':
            kind['id'] = self.ensure('document_types', kind['name'])
        if kind['aktion'] in ('setzen', 'neu') and kind['id'] != fresh.get('document_type'):
            changes['document_type'] = kind['id']
        if plan['datum']['aktion'] == 'setzen' and plan['datum']['wert'] != paperless.created_date(fresh):
            changes[paperless.date_field(fresh)] = plan['datum']['wert']
        if plan['titel']['aktion'] == 'setzen' and plan['titel']['wert'] != fresh.get('title'):
            changes['title'] = plan['titel']['wert']

        tags = set(fresh.get('tags') or [])
        for tag in plan['tags']['hinzu']:
            if tag['neu']:
                tag['id'] = self.ensure('tags', tag['name'])
            tags.add(tag['id'])
        if self.cfg['marker_tag']:
            tags.add(self._tag(self.cfg['marker_tag']))
        complete = plan['vollstaendig']
        review = self.cfg['pruefen_tag']
        if complete:
            if self.cfg['posteingang_entfernen']:
                tags -= {t['id'] for t in self.cats['tags'] if t.get('is_inbox_tag')}
            if review:
                review_id = next((t['id'] for t in self.cats['tags'] if names.plain(t['name']) == names.plain(review)), None)
                tags.discard(review_id)
        elif review:
            tags.add(self._tag(review))
        if tags != set(fresh.get('tags') or []):
            changes['tags'] = sorted(tags)

        status = 'abgelegt' if complete else 'pruefen'
        if not changes:
            return 'unveraendert', {}
        self.journal.add(ereignis='aenderung', id=doc['id'], vorher=paperless.snapshot(fresh),
                         aenderungen=changes, modified_vorher=fresh.get('modified'))
        self.api.patch_document(doc['id'], changes)
        after = self.api.document(doc['id'])
        problems = verify(after, changes)
        if problems:
            self.journal.add(ereignis='abweichung', id=doc['id'], felder=problems)
            raise ValueError(f'Nachkontrolle von #{doc["id"]} weicht ab: {", ".join(problems)}. Journal prüfen.')
        self.journal.add(ereignis='geschrieben', id=doc['id'], nachher=paperless.snapshot(after),
                         modified=after.get('modified'))
        return status, changes

    def _tag(self, name):
        existing = [t for t in self.cats['tags'] if names.plain(t['name']) == names.plain(name)]
        return existing[0]['id'] if len(existing) == 1 else self.ensure('tags', name)


def verify(after, changes):
    problems = []
    for field, value in changes.items():
        if field == 'tags':
            ok = sorted(after.get('tags') or []) == sorted(value)
        elif field in ('created', 'created_date'):
            ok = paperless.created_date(after) == value
        else:
            ok = after.get(field) == value
        if not ok:
            problems.append(field)
    return problems


def rollback(api, source, journal, delete_objects=False):
    """Aenderungen eines Laufs zuruecknehmen, sofern das Dokument seitdem unveraendert ist."""
    events = Journal(source).events()
    written = {e['id']: e for e in events if e.get('ereignis') == 'geschrieben'}
    journal.add(ereignis='ruecknahme', quelle=str(source))
    restored = skipped = 0
    for event in reversed([e for e in events if e.get('ereignis') == 'aenderung']):
        doc_id, changes, before = event['id'], event['aenderungen'], event['vorher']
        try:
            current = api.document(doc_id)
        except paperless.PaperlessError as exc:
            print(f'#{doc_id}: nicht lesbar ({exc}); übersprungen.')
            skipped += 1
            continue
        done = written.get(doc_id)
        expected = done['nachher'] if done else None
        # Ohne Bestaetigung (Abbruch waehrend des Schreibens) zaehlt, ob die Zielwerte anliegen.
        if (expected is not None and paperless.snapshot(current) != expected) or \
                (expected is None and verify(current, changes)):
            print(f'#{doc_id}: inzwischen anders bearbeitet; bleibt wie es ist.')
            journal.add(ereignis='ruecknahme_uebersprungen', id=doc_id)
            skipped += 1
            continue
        revert = {}
        for field in changes:
            revert[field] = before['created'] if field in ('created', 'created_date') else before[field]
        api.patch_document(doc_id, revert)
        if verify(api.document(doc_id), revert):
            raise ValueError(f'Rücknahme von #{doc_id} konnte nicht bestätigt werden.')
        journal.add(ereignis='zurueckgenommen', id=doc_id, felder=sorted(revert))
        print(f'#{doc_id}: vorherige Werte wiederhergestellt ({", ".join(sorted(revert))}).')
        restored += 1
    created = [e for e in events if e.get('ereignis') == 'angelegt']
    for event in created:
        label = f'{LABELS.get(event["art"], event["art"])} "{event["name"]}" (#{event["id"]})'
        if not delete_objects:
            print(f'Angelegt in diesem Lauf, bleibt bestehen: {label}')
            continue
        try:
            row = api.get(f'api/{event["art"]}/{event["id"]}/')
        except paperless.PaperlessError:
            continue
        if row.get('document_count'):
            print(f'Bleibt (wird von {row["document_count"]} Dokumenten genutzt): {label}')
            continue
        api.delete(event['art'], event['id'])
        journal.add(ereignis='geloescht', art=event['art'], id=event['id'], name=event['name'])
        print(f'Gelöscht (ungenutzt): {label}')
    print(f'Rücknahme: {restored} Dokumente wiederhergestellt, {skipped} unverändert gelassen.')
    return restored, skipped
