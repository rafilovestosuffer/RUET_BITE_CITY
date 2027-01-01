"""Storage. PostgreSQL in production (DATABASE_URL); SQLite only when no URL is set (unit tests, a laptop).

All SQL in the project is written in the subset both understand (`ON CONFLICT`, `CASE`, `RETURNING`),
with `?` placeholders that this module translates for PostgreSQL. Everything the service knows is
here, so a restart loses nothing.
"""
import json
import os
import sqlite3
import threading
import time
from typing import Any, Iterable

from ..config import DB_PATH

DATABASE_URL = os.getenv("DATABASE_URL", "")
IS_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

_lock = threading.RLock()
_sqlite: sqlite3.Connection | None = None
_pool = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS runs (
  run_key TEXT PRIMARY KEY, city TEXT, run_id TEXT, gen INTEGER, status TEXT DEFAULT 'JOINING',
  starts_at TEXT, ends_at TEXT, spm INTEGER, last_n INTEGER DEFAULT 0, first_seen REAL, swept INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS events (
  run_key TEXT, n INTEGER, kind TEXT, at TEXT, payload TEXT, digest TEXT,
  status TEXT DEFAULT 'new', error TEXT, received REAL, PRIMARY KEY (run_key, n));
CREATE TABLE IF NOT EXISTS messages (
  run_key TEXT, message_id TEXT, bank TEXT, customer_id TEXT, customer_name TEXT, accounts TEXT,
  text TEXT, transfer_ref TEXT, attachments TEXT, at TEXT, understanding TEXT, case_id TEXT,
  handled TEXT, PRIMARY KEY (run_key, message_id));
CREATE TABLE IF NOT EXISTS cases (
  run_key TEXT, case_id TEXT, kind TEXT, status TEXT DEFAULT 'OPEN', outcome TEXT, bank TEXT,
  banks TEXT DEFAULT '[]', customer_id TEXT, stolen INTEGER DEFAULT 0, frozen INTEGER DEFAULT 0,
  escaped INTEGER DEFAULT 0, confidence REAL, urgent INTEGER DEFAULT 0, unsure INTEGER DEFAULT 0,
  headline TEXT, opened_at TEXT, closed_at TEXT, state TEXT DEFAULT '{}', linked TEXT DEFAULT '[]',
  message_to_caller TEXT, report_to_bank TEXT, PRIMARY KEY (run_key, case_id));
CREATE TABLE IF NOT EXISTS case_steps (
  id SERIAL_KEY, run_key TEXT, case_id TEXT, message_id TEXT, at_city TEXT,
  at_real REAL, actor TEXT, step TEXT, result TEXT, reasons TEXT DEFAULT '[]', evidence TEXT DEFAULT '[]',
  basis TEXT, unsure TEXT DEFAULT '[]', banks TEXT DEFAULT '[]', detail TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS actions (
  idem TEXT PRIMARY KEY, run_key TEXT, case_id TEXT, type TEXT, body TEXT, purpose TEXT,
  status TEXT DEFAULT 'PLANNED', action_id TEXT, ready_at TEXT, result TEXT, tries INTEGER DEFAULT 0,
  error TEXT, created REAL);
CREATE TABLE IF NOT EXISTS freezes (
  run_key TEXT, freeze_id TEXT, case_id TEXT, account_id TEXT, bank TEXT, amount INTEGER, kind TEXT,
  status TEXT, basis TEXT, evidence TEXT DEFAULT '[]', ours INTEGER DEFAULT 1, updated TEXT,
  PRIMARY KEY (run_key, freeze_id));
CREATE TABLE IF NOT EXISTS trace_edges (
  run_key TEXT, case_id TEXT, ref TEXT, from_account TEXT, from_bank TEXT, to_account TEXT, to_bank TEXT,
  amount INTEGER, stolen_part INTEGER, at TEXT, PRIMARY KEY (run_key, case_id, ref));
CREATE TABLE IF NOT EXISTS documents (
  doc_id TEXT PRIMARY KEY, issuer TEXT, title TEXT, issued TEXT, effective TEXT, replaces TEXT,
  format TEXT, text TEXT, digest TEXT);
CREATE TABLE IF NOT EXISTS rule_cards (doc_id TEXT PRIMARY KEY, digest TEXT, card TEXT, cost REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS rule_overrides (
  run_key TEXT, doc_id TEXT, withdrawn TEXT, issuer TEXT, card TEXT, document TEXT, at TEXT,
  PRIMARY KEY (run_key, doc_id));
CREATE TABLE IF NOT EXISTS run_lessons (
  run_key TEXT, bank TEXT, basis TEXT, reason TEXT, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS notices (
  id SERIAL_KEY, bank TEXT, title TEXT, body TEXT, updated REAL, created_by TEXT);
CREATE TABLE IF NOT EXISTS llm_calls (
  id SERIAL_KEY, run_key TEXT, case_id TEXT, message_id TEXT, purpose TEXT,
  model TEXT, tokens_in INTEGER, tokens_out INTEGER, cost REAL, ms INTEGER, ok INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS banks (bank_id TEXT PRIMARY KEY, name TEXT, status TEXT DEFAULT 'ACTIVE');
CREATE TABLE IF NOT EXISTS users (
  id SERIAL_KEY, email TEXT UNIQUE, name TEXT, pw TEXT, role TEXT, bank_id TEXT,
  status TEXT DEFAULT 'PENDING', created REAL);
CREATE TABLE IF NOT EXISTS corrections (
  id SERIAL_KEY, bank TEXT, run_key TEXT, case_id TEXT, step_id INTEGER,
  decision TEXT, pattern TEXT, reason_code TEXT, note TEXT, officer TEXT, at REAL);
CREATE TABLE IF NOT EXISTS failures (
  id SERIAL_KEY, run_key TEXT, case_id TEXT, bank TEXT, what TEXT, detail TEXT, at REAL, handled TEXT);
CREATE INDEX IF NOT EXISTS ix_steps_case ON case_steps (run_key, case_id, id);
CREATE INDEX IF NOT EXISTS ix_events_status ON events (status);
CREATE INDEX IF NOT EXISTS ix_actions_aid ON actions (run_key, action_id);
CREATE INDEX IF NOT EXISTS ix_llm_case ON llm_calls (run_key, case_id)
"""


def _schema() -> list[str]:
    text = SCHEMA
    if IS_POSTGRES:
        text = text.replace("SERIAL_KEY", "BIGSERIAL PRIMARY KEY").replace(" REAL", " DOUBLE PRECISION")
    else:
        text = text.replace("SERIAL_KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    return [s.strip() for s in text.split(";") if s.strip()]


def _sql(sql: str) -> str:
    return sql.replace("%", "%%").replace("?", "%s") if IS_POSTGRES else sql


def init() -> None:
    """Open the database and create the tables if they are missing."""
    global _sqlite, _pool
    with _lock:
        if IS_POSTGRES and _pool is None:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
            _pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=6, kwargs={"autocommit": True, "row_factory": dict_row}, open=True)
            _pool.wait(timeout=30)
            with _pool.connection() as c:
                for statement in _schema():
                    c.execute(statement)
                c.execute("ALTER TABLE failures ADD COLUMN IF NOT EXISTS handled TEXT")   # databases made before this column
        elif not IS_POSTGRES and _sqlite is None:
            DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            _sqlite = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
            _sqlite.row_factory = sqlite3.Row
            _sqlite.execute("PRAGMA journal_mode=WAL")
            _sqlite.execute("PRAGMA synchronous=FULL")
            _sqlite.execute("PRAGMA busy_timeout=5000")
            for statement in _schema():
                _sqlite.execute(statement)
            if "handled" not in {r["name"] for r in _sqlite.execute("PRAGMA table_info(failures)")}:
                _sqlite.execute("ALTER TABLE failures ADD COLUMN handled TEXT")


def conn() -> None:
    init()


def rows(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    init()
    if IS_POSTGRES:
        with _pool.connection() as c:
            return list(c.execute(_sql(sql), tuple(params)).fetchall())
    with _lock:
        return [dict(r) for r in _sqlite.execute(sql, tuple(params)).fetchall()]


def row(sql: str, params: Iterable[Any] = ()) -> dict | None:
    found = rows(sql, params)
    return found[0] if found else None


def run(sql: str, params: Iterable[Any] = ()) -> int:
    """Execute a write; returns the number of rows changed."""
    init()
    if IS_POSTGRES:
        with _pool.connection() as c:
            return c.execute(_sql(sql), tuple(params)).rowcount
    with _lock:
        return _sqlite.execute(sql, tuple(params)).rowcount


def insert(sql: str, params: Iterable[Any] = ()) -> int:
    """Insert into a table with a generated id and return that id."""
    found = rows(sql + " RETURNING id", params)
    return found[0]["id"]


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def loads(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def get_setting(key: str, default: str | None = None) -> str | None:
    found = row("SELECT value FROM settings WHERE key=?", (key,))
    return found["value"] if found else default


def set_setting(key: str, value: str) -> None:
    run("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def now() -> float:
    return time.time()
