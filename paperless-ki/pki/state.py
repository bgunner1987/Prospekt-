"""Arbeitsstand: welche Dokumente schon bearbeitet wurden (SQLite neben dem Programm)."""
import datetime as dt
import sqlite3


class State:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path))
        self.db.execute('''CREATE TABLE IF NOT EXISTS dokumente(
            id INTEGER PRIMARY KEY, modified TEXT, status TEXT, versuche INTEGER DEFAULT 0,
            version TEXT, zeit TEXT, info TEXT)''')
        self.db.commit()

    def close(self):
        self.db.close()

    def row(self, doc_id):
        cur = self.db.execute('SELECT modified,status,versuche FROM dokumente WHERE id=?', (doc_id,))
        value = cur.fetchone()
        return None if value is None else {'modified': value[0], 'status': value[1], 'versuche': value[2]}

    def due(self, doc, max_attempts):
        """Neu im Posteingang, oder technisch gescheitert und noch Versuche frei."""
        row = self.row(doc['id'])
        if row is None:
            return True
        return row['status'] == 'fehler' and row['versuche'] < max_attempts

    def mark(self, doc, status, version, info=''):
        row = self.row(doc['id'])
        attempts = (row['versuche'] if row else 0) + (1 if status == 'fehler' else 0)
        self.db.execute('''INSERT INTO dokumente(id,modified,status,versuche,version,zeit,info) VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET modified=excluded.modified,status=excluded.status,
            versuche=excluded.versuche,version=excluded.version,zeit=excluded.zeit,info=excluded.info''',
                        (doc['id'], doc.get('modified'), status, attempts, version,
                         dt.datetime.now().astimezone().isoformat(timespec='seconds'), info[:500]))
        self.db.commit()

    def counts(self):
        return dict(self.db.execute('SELECT status,COUNT(*) FROM dokumente GROUP BY status').fetchall())
