import sqlite3
from flask import g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL,
  first_name TEXT DEFAULT '', last_name TEXT DEFAULT '', phone TEXT DEFAULT '',
  zip TEXT DEFAULT '', city TEXT DEFAULT '', state TEXT DEFAULT '', resume_url TEXT DEFAULT '',
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS ledger(      -- append-only: balance = SUM(amount)
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, amount INTEGER NOT NULL,
  reason TEXT NOT NULL, ref TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS applications(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, job_url TEXT NOT NULL, job_title TEXT, company TEXT,
  run_id TEXT, tsenta_application_id TEXT, status TEXT NOT NULL DEFAULT 'queued',
  sandbox INTEGER NOT NULL DEFAULT 1, refunded INTEGER NOT NULL DEFAULT 0,
  consent_at TEXT NOT NULL, detail TEXT, error TEXT,
  created TEXT DEFAULT CURRENT_TIMESTAMP, updated TEXT DEFAULT CURRENT_TIMESTAMP);
"""

def get_db(path="app.db"):
    if "db" not in g:
        g.db = sqlite3.connect(path)
        g.db.row_factory = sqlite3.Row
    return g.db

def close_db(_=None):
    db = g.pop("db", None)
    if db:
        db.close()

def init_db(path="app.db"):
    c = sqlite3.connect(path); c.executescript(SCHEMA)
    have = {r[1] for r in c.execute("PRAGMA table_info(users)")}
    for col in ("auth_us", "needs_sponsor"):       # '' = unknown, 'yes', 'no'
        if col not in have:
            c.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT DEFAULT ''")
    c.commit(); c.close()

def balance(db, uid):
    return db.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=?", (uid,)).fetchone()[0]
