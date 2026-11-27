import sqlite3
from pathlib import Path
from contextlib import contextmanager

@contextmanager
def connection(directory, workspace):
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path / f'{workspace}.sqlite', timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA journal_mode=WAL')
    db.executescript('''
    CREATE TABLE IF NOT EXISTS imports (
      id TEXT PRIMARY KEY, filename TEXT NOT NULL, account TEXT NOT NULL,
      created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, result TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS statements (
      id INTEGER PRIMARY KEY, batch TEXT NOT NULL REFERENCES imports(id), row_number INTEGER NOT NULL,
      account TEXT NOT NULL, date TEXT NOT NULL, description TEXT NOT NULL,
      amount INTEGER NOT NULL CHECK(amount>0 AND amount<=10000000000),
      kind TEXT NOT NULL CHECK(kind IN ('debit','credit')), fingerprint TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS statement_fingerprint ON statements(fingerprint);
    CREATE INDEX IF NOT EXISTS statement_date ON statements(date);
    CREATE TABLE IF NOT EXISTS ledger (
      id INTEGER PRIMARY KEY, account TEXT NOT NULL, date TEXT NOT NULL, description TEXT NOT NULL,
      amount INTEGER NOT NULL CHECK(amount>0 AND amount<=10000000000),
      kind TEXT NOT NULL CHECK(kind IN ('debit','credit')),
      statement_id INTEGER UNIQUE REFERENCES statements(id) ON DELETE SET NULL
    );
    ''')
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
