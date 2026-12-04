from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from app.config import Settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('reader', 'editor', 'admin')),
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    title_locked INTEGER NOT NULL DEFAULT 0,
    authors TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    quality TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    char_count INTEGER NOT NULL DEFAULT 0,
    byte_size INTEGER NOT NULL DEFAULT 0,
    original_name TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id),
    ordinal INTEGER NOT NULL,
    page_start INTEGER NOT NULL,
    page_end INTEGER NOT NULL,
    section TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    is_reference INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    text_hash TEXT NOT NULL,
    embedding BLOB,
    embed_model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    content='chunks',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    parent_id INTEGER,
    note TEXT NOT NULL DEFAULT '',
    chunk_count INTEGER NOT NULL DEFAULT 0,
    document_count INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshot_chunks (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    chunk_id INTEGER NOT NULL REFERENCES chunks(id),
    PRIMARY KEY (snapshot_id, chunk_id)
);

CREATE TABLE IF NOT EXISTS version_pointer (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    snapshot_id INTEGER REFERENCES snapshots(id)
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL,
    document_id INTEGER,
    status TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS search_sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    snapshot_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    snapshot_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_messages (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES qa_sessions(id),
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    insufficient INTEGER NOT NULL,
    citations_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id, active);
CREATE INDEX IF NOT EXISTS idx_snapshot_chunks_snap ON snapshot_chunks(snapshot_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, id);
"""

ADVANCED_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    document_id INTEGER REFERENCES documents(id),
    chunk_id INTEGER,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS material_packs (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS material_items (
    id INTEGER PRIMARY KEY,
    pack_id INTEGER NOT NULL REFERENCES material_packs(id),
    section TEXT NOT NULL DEFAULT '',
    excerpt TEXT NOT NULL,
    page_start INTEGER,
    page_end INTEGER,
    title TEXT NOT NULL,
    authors TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    chunk_id INTEGER,
    snapshot_id INTEGER,
    document_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_documents (
    collection_id INTEGER NOT NULL REFERENCES collections(id),
    document_id INTEGER NOT NULL REFERENCES documents(id),
    PRIMARY KEY (collection_id, document_id)
);

CREATE INDEX IF NOT EXISTS idx_notes_owner ON notes(user_id, document_id);
CREATE INDEX IF NOT EXISTS idx_packs_owner ON material_packs(user_id);
CREATE INDEX IF NOT EXISTS idx_items_pack ON material_items(pack_id);
"""


def connect(settings: Settings) -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def migrate(settings: Settings) -> None:
    conn = connect(settings)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            conn.executescript(SCHEMA)
            conn.execute("INSERT OR IGNORE INTO version_pointer (id, snapshot_id) VALUES (1, NULL)")
            conn.execute("PRAGMA user_version = 1")
            version = 1
        if version < 2:
            conn.executescript(ADVANCED_SCHEMA)
            conn.execute("PRAGMA user_version = 2")
            version = 2
        if version < 3:
            conn.execute("ALTER TABLE documents ADD COLUMN category TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE documents ADD COLUMN kind TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE documents ADD COLUMN direction TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE documents ADD COLUMN keywords TEXT NOT NULL DEFAULT ''")
            conn.execute("PRAGMA user_version = 3")
            version = 3
        if version < 4:
            conn.execute("ALTER TABLE documents ADD COLUMN origin TEXT NOT NULL DEFAULT ''")
            conn.execute("PRAGMA user_version = 4")
            version = 4
        if version < 5:
            conn.execute("ALTER TABLE documents ADD COLUMN doi TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE documents ADD COLUMN doi_locked INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute("PRAGMA user_version = 5")
            version = 5
        if version < 6:
            conn.execute("ALTER TABLE documents ADD COLUMN understanding TEXT NOT NULL DEFAULT ''")
            conn.execute("PRAGMA user_version = 6")
            version = 6
        if version < 7:
            conn.execute("ALTER TABLE material_items ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            conn.execute("PRAGMA user_version = 7")
    finally:
        conn.close()


@contextmanager
def transaction(settings: Settings) -> Iterator[sqlite3.Connection]:
    conn = connect(settings)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
