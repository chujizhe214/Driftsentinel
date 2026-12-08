import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get('DRIFTSENTINEL_DATA_DIR', ROOT / 'localdata')).resolve()
LOCAL = 'local'
DEMO = 'demo'
TABLES = ('datasets', 'models', 'experiments', 'settings', 'predictions')


def now():
    return datetime.now(timezone.utc).isoformat()


def uid(prefix):
    return prefix + '_' + uuid4().hex[:12]


@contextmanager
def connection():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATA_DIR / 'workspace.db', timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    (DATA_DIR / 'datasets').mkdir(parents=True, exist_ok=True)
    with connection() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('BEGIN IMMEDIATE')
        for table in TABLES:
            columns = db.execute(f'PRAGMA table_info({table})').fetchall()
            legacy = columns and not any(column['name'] == 'owner' for column in columns)
            if legacy:
                db.execute(f'ALTER TABLE {table} RENAME TO {table}_legacy')
            db.execute(f'''CREATE TABLE IF NOT EXISTS {table} (
                owner TEXT NOT NULL, id TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY (owner, id)
            )''')
            if legacy:
                db.execute(f'''INSERT INTO {table} (owner, id, document)
                    SELECT ?, id, document FROM {table}_legacy ORDER BY rowid''', (LOCAL,))
                db.execute(f'DROP TABLE {table}_legacy')
        db.execute('''UPDATE experiments SET document=json_set(document, '$.status', 'failed', '$.error', ?)
            WHERE json_extract(document, '$.status') IN ('queued', 'running')''',
            ('服务在实验完成前停止，请重新运行。',))


def put(table, document, owner=LOCAL):
    if table not in TABLES:
        raise ValueError('Invalid table')
    with connection() as db:
        db.execute(f'INSERT OR REPLACE INTO {table} (owner, id, document) VALUES (?, ?, ?)',
                   (owner, document['id'], json.dumps(document, ensure_ascii=False, allow_nan=False)))
    return document


def get(table, item_id, owner=LOCAL):
    with connection() as db:
        row = db.execute(f'SELECT document FROM {table} WHERE owner=? AND id=?', (owner, item_id)).fetchone()
    return json.loads(row['document']) if row else None


def all_items(table, owner=LOCAL):
    with connection() as db:
        rows = db.execute(f'SELECT document FROM {table} WHERE owner=? ORDER BY rowid DESC', (owner,)).fetchall()
    return [json.loads(row['document']) for row in rows]


def delete(table, item_id, owner=LOCAL):
    with connection() as db:
        db.execute(f'DELETE FROM {table} WHERE owner=? AND id=?', (owner, item_id))


def clear_experiments(owner):
    with connection() as db:
        db.execute('DELETE FROM experiments WHERE owner=?', (owner,))


def has_active_experiment(owner):
    with connection() as db:
        return db.execute('''SELECT 1 FROM experiments WHERE owner=?
            AND json_extract(document, '$.status') IN ('queued', 'running') LIMIT 1''', (owner,)).fetchone() is not None


def update_model(document, owner=LOCAL):
    with connection() as db:
        updated = db.execute('UPDATE models SET document=? WHERE owner=? AND id=?',
                             (json.dumps(document, ensure_ascii=False, allow_nan=False), owner, document['id']))
        return updated.rowcount == 1
