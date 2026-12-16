"""SQLite storage: schema, connections and small query helpers.

Every connection enables foreign keys and WAL so the background thread and
HTTP requests can write concurrently. A process-wide lock serialises writes
that need read-modify-write semantics.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterator

from . import config

write_lock = threading.RLock()

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    full_name     TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS firms (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS memberships (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id   INTEGER NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role      TEXT NOT NULL CHECK (role IN ('owner','admin','accountant','client')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (firm_id, user_id)
);

CREATE TABLE IF NOT EXISTS clients (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id     INTEGER NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (firm_id, name)
);

CREATE TABLE IF NOT EXISTS client_assignments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id  INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('accountant','client','admin')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (client_id, user_id)
);

CREATE TABLE IF NOT EXISTS sessions (
    token           TEXT PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    active_firm_id  INTEGER REFERENCES firms(id),
    active_client_id INTEGER REFERENCES clients(id),
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id           INTEGER NOT NULL REFERENCES firms(id),
    client_id         INTEGER NOT NULL REFERENCES clients(id),
    uploader_id       INTEGER NOT NULL REFERENCES users(id),
    original_name     TEXT NOT NULL,
    sha256            TEXT NOT NULL,
    file_size         INTEGER NOT NULL,
    content_type      TEXT NOT NULL,
    storage_path      TEXT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('queued','processing','ready','failed')),
    extraction_status TEXT NOT NULL CHECK (extraction_status IN ('queued','processing','ready','failed')),
    indexing_status   TEXT NOT NULL CHECK (indexing_status IN ('queued','processing','ready','failed')),
    attempts          INTEGER NOT NULL DEFAULT 0,
    max_attempts      INTEGER NOT NULL DEFAULT 3,
    error             TEXT,
    index_version     INTEGER NOT NULL DEFAULT 0,
    uploaded_at       TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (firm_id, client_id, sha256)
);

CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id  INTEGER NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
    status       TEXT NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    started_at   TEXT,
    finished_at  TEXT,
    last_error   TEXT
);

CREATE TABLE IF NOT EXISTS pages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    text        TEXT NOT NULL,
    source_type TEXT NOT NULL,
    lines_json  TEXT NOT NULL DEFAULT '[]',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    UNIQUE (document_id, page_number)
);

CREATE TABLE IF NOT EXISTS extraction_tables (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    table_index INTEGER NOT NULL,
    headers_json TEXT NOT NULL,
    rows_json   TEXT NOT NULL,
    source_ref_json TEXT NOT NULL,
    UNIQUE (document_id, page_number, table_index)
);

CREATE TABLE IF NOT EXISTS invoice_fields (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    field_name  TEXT NOT NULL,
    field_value TEXT,
    page_number INTEGER,
    source_ref_json TEXT NOT NULL,
    UNIQUE (document_id, field_name)
);

CREATE TABLE IF NOT EXISTS line_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    row_index   INTEGER NOT NULL,
    sku         TEXT,
    description TEXT,
    quantity    TEXT,
    unit_price  TEXT,
    amount      TEXT,
    source_ref_json TEXT NOT NULL,
    UNIQUE (document_id, page_number, row_index)
);

CREATE TABLE IF NOT EXISTS warnings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER,
    code        TEXT NOT NULL,
    message     TEXT NOT NULL,
    source_ref_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS chunks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number  INTEGER NOT NULL,
    chunk_index  INTEGER NOT NULL,
    section      TEXT NOT NULL DEFAULT '',
    text         TEXT NOT NULL,
    bbox_json    TEXT NOT NULL DEFAULT '[]',
    source_ref_json TEXT NOT NULL,
    UNIQUE (document_id, page_number, chunk_index)
);

CREATE TABLE IF NOT EXISTS index_versions (
    firm_id    INTEGER NOT NULL,
    client_id  INTEGER NOT NULL,
    version    INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (firm_id, client_id)
);

CREATE TABLE IF NOT EXISTS query_cache (
    cache_key    TEXT PRIMARY KEY,
    firm_id      INTEGER NOT NULL,
    client_id    INTEGER NOT NULL,
    query        TEXT NOT NULL,
    index_version INTEGER NOT NULL,
    result_json  TEXT NOT NULL,
    hit_count    INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id     INTEGER NOT NULL,
    client_id   INTEGER NOT NULL,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    question    TEXT NOT NULL,
    answer_json TEXT NOT NULL,
    cache_hit   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_documents_scope ON documents(firm_id, client_id);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id);
CREATE INDEX IF NOT EXISTS idx_cache_scope ON query_cache(firm_id, client_id);
CREATE INDEX IF NOT EXISTS idx_chat_scope ON chat_messages(firm_id, client_id);
"""


def connect() -> sqlite3.Connection:
    """Open a new connection. Callers should close it (use db_session)."""
    config.ensure_directories()
    conn = sqlite3.connect(
        str(config.DATABASE_PATH), timeout=30, check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def db_session() -> Iterator[sqlite3.Connection]:
    """Generator dependency for FastAPI.

    FastAPI 0.135 wraps generator dependencies with ``contextmanager()`` itself,
    so this must stay a *plain* generator (do not decorate with @contextmanager).
    Use ``db_scope()`` when a ``with`` statement is needed outside FastAPI.
    """
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def db_scope() -> Iterator[sqlite3.Connection]:
    """Context-manager form of :func:`db_session` for worker/seed code."""
    with contextmanager(db_session)() as conn:
        yield conn


def init_db() -> None:
    config.ensure_directories()
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return default
