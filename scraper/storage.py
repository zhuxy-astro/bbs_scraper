"""Transactional SQLite archive storage shared by crawlers and readers."""
from contextlib import contextmanager
import json
import sqlite3
import tempfile
import os
from pathlib import Path


class Archive:
    def __init__(self, directory, readonly=False):
        self.db_path = Path(directory).resolve() / 'archive.sqlite3'
        self.readonly = readonly
        if self.db_path.exists():
            return
        if readonly:
            raise FileNotFoundError(self.db_path)
        directory = self.db_path.parent
        if (directory / 'manifest.json').exists() or any(directory.glob('*.csv')) or any((directory / 'jsons').glob('*.json')) or any((directory / 'entries').glob('*.json')):
            raise RuntimeError(f"Legacy archive at {directory}. Run python -m scraper.migrate first.")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(kind,key))')
            db.execute('PRAGMA user_version=1')

    @staticmethod
    def available(directory):
        return (Path(directory).resolve() / 'archive.sqlite3').is_file()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True, timeout=60) if self.readonly else sqlite3.connect(self.db_path, timeout=60)
        db.execute('PRAGMA busy_timeout=60000')
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, kind, key, default=None):
        with self.connect() as db:
            row = db.execute('SELECT value FROM records WHERE kind=? AND key=?', (kind, str(key))).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, kind, key, value):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)', (kind, str(key), json.dumps(value, ensure_ascii=False)))

    def items(self, kind):
        with self.connect() as db:
            rows = db.execute('SELECT key,value FROM records WHERE kind=? ORDER BY key', (kind,)).fetchall()
        return [(key, json.loads(value)) for key, value in rows]

    def replace(self, kind, items):
        with self.connect() as db:
            db.execute('DELETE FROM records WHERE kind=?', (kind,))
            db.executemany('INSERT INTO records VALUES (?,?,?)', [(kind, str(key), json.dumps(value, ensure_ascii=False)) for key, value in items])

    def update(self, kind, key, change):
        """Read and update one record under the SQLite write lock."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT value FROM records WHERE kind=? AND key=?', (kind, str(key))).fetchone()
            value = change(json.loads(row[0]) if row else None)
            db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)', (kind, str(key), json.dumps(value, ensure_ascii=False)))
        return value

    def snapshot(self, destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=destination.name + ".", suffix=".tmp", dir=destination.parent)
        os.close(descriptor)
        temp = Path(temporary)
        try:
            with self.connect() as source:
                target = sqlite3.connect(temp)
                try:
                    source.backup(target)
                finally:
                    target.close()
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)
