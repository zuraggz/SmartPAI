"""SQLite storage. One connection guarded by a lock; writes go through tx()."""
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, session_token TEXT UNIQUE,
    phone TEXT, address TEXT, city TEXT, created_at REAL NOT NULL, email TEXT,
    current_conversation INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS whitelist (
    user_id TEXT NOT NULL, position INTEGER NOT NULL, domain TEXT NOT NULL,
    PRIMARY KEY (user_id, domain)
);
CREATE TABLE IF NOT EXISTS chat (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, role TEXT NOT NULL,
    text TEXT NOT NULL, meta TEXT, created_at REAL NOT NULL,
    conversation INTEGER DEFAULT 1          -- "New chat" starts the next number; old ones stay as history
);
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, brief TEXT NOT NULL, status TEXT NOT NULL,
    watch_until REAL NOT NULL, last_search_at REAL, no_match_notified INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS offers (
    id TEXT PRIMARY KEY, request_id TEXT NOT NULL, user_id TEXT NOT NULL, rank INTEGER NOT NULL,
    candidate TEXT NOT NULL, ranking TEXT NOT NULL, checkout TEXT NOT NULL,
    amount_minor INTEGER NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL,
    reason TEXT, created_at REAL NOT NULL, expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY, offer_id TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL,
    amount_minor INTEGER NOT NULL, currency TEXT NOT NULL, approved_at REAL NOT NULL,
    device_id TEXT, biometric INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, amount_minor INTEGER NOT NULL,
    currency TEXT NOT NULL, kind TEXT NOT NULL, offer_id TEXT, external_id TEXT UNIQUE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL, provider TEXT NOT NULL,
    provider_ref TEXT, amount_minor INTEGER NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL,
    offer_id TEXT, external_id TEXT UNIQUE, created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS payment_methods (
    user_id TEXT PRIMARY KEY, type TEXT NOT NULL, rec_id TEXT NOT NULL,
    card_mask TEXT, expiry TEXT, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, offer_id TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL, status TEXT NOT NULL,
    shop_order_number TEXT, shop_domain TEXT, title TEXT, total_minor INTEGER NOT NULL,
    currency TEXT NOT NULL, delivery_estimate TEXT, order_url TEXT,
    user_charge_ref TEXT, shop_payment_ref TEXT, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, kind TEXT NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, offer_id TEXT, created_at REAL NOT NULL,
    read INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ai_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, model TEXT NOT NULL,
    input_tokens INTEGER, output_tokens INTEGER, web_searches INTEGER, cost_micro_usd INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS security_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT, site TEXT, url TEXT, quote TEXT,
    created_at REAL NOT NULL
);
"""

MIGRATIONS = [
    "ALTER TABLE requests ADD COLUMN search_count INTEGER DEFAULT 0",
    "ALTER TABLE requests ADD COLUMN source TEXT DEFAULT 'demo'",
    "ALTER TABLE users ADD COLUMN email TEXT",
    "ALTER TABLE users ADD COLUMN current_conversation INTEGER DEFAULT 1",
    "ALTER TABLE chat ADD COLUMN conversation INTEGER DEFAULT 1",
    "CREATE INDEX IF NOT EXISTS chat_by_conversation ON chat (user_id, conversation, id)",
    # daily research (app/daily.py): one row per request the user asked to re-search every day
    """CREATE TABLE IF NOT EXISTS daily_research (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE,
        enabled INTEGER NOT NULL DEFAULT 1, run_at TEXT NOT NULL,      -- HH:MM, Tbilisi time
        next_run_at REAL NOT NULL, last_run_at REAL, last_result TEXT, last_new INTEGER,
        runs INTEGER DEFAULT 0, expires_at REAL NOT NULL, expired_notified INTEGER DEFAULT 0,
        created_at REAL NOT NULL)""",
    # items already shown for a daily research, with the lowest price shown
    """CREATE TABLE IF NOT EXISTS research_seen (
        research_id TEXT NOT NULL, item_key TEXT NOT NULL, price_minor INTEGER NOT NULL,
        created_at REAL NOT NULL, PRIMARY KEY (research_id, item_key))""",
]

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def connect(path: Path | str) -> None:
    """(Re)open the database. Tests pass ':memory:'."""
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA foreign_keys = ON")
        _conn.executescript(SCHEMA)
        for ddl in MIGRATIONS:  # columns added after the first release; ignore if present
            try:
                _conn.execute(ddl)
            except sqlite3.OperationalError:
                pass


def conn() -> sqlite3.Connection:
    if _conn is None:
        raise RuntimeError("database not connected")
    return _conn


@contextmanager
def tx():
    """A write transaction. BEGIN IMMEDIATE takes the write lock up front, so two
    purchases can never both read the same balance (CLAUDE.md Appendix C.2)."""
    with _lock:
        c = conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")


def query(sql: str, params=()) -> list[dict]:
    with _lock:
        return [dict(r) for r in conn().execute(sql, params).fetchall()]


def query_one(sql: str, params=()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def now() -> float:
    return time.time()


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def loads(text: str | None):
    return json.loads(text) if text else None
