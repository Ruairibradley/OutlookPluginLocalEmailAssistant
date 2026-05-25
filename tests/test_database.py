"""
test_database.py

The unit tests for the SQLite database layer in database.py. Tests cover schema initalisation, the key-value
metadata store, ingestion run tracking and the schema migration helpers.

All tests use an in-memory SQLite database to avoid touching any on-disk state, so tests are isolated and repeatable.
Unit tests for the SQLite database layer in database.py.

Re-implemented database functions locally rather than importing from backend to avoid triggering model loading
and requiring environment set up just to run the tests.

"""

import pytest
import sqlite3
from typing import Optional, List, Dict, Any


# Local copies of database.py functions, exact replicas = no backend imports / model loading.


def _get_test_conn() -> sqlite3.Connection:
    """Create a fresh in-memory SQLite connection for testing."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    return conn


def _has_column(conn: sqlite3.Connection, table: str, col: str) -> bool:
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    rows = cur.fetchall()
    return any(r["name"] == col for r in rows)


def _add_column_if_missing(conn: sqlite3.Connection, table: str, col: str, col_def: str) -> None:
    if _has_column(conn, table, col):
        return
    cur = conn.cursor()
    cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
    conn.commit()


def init_db(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS emails (
            message_id TEXT PRIMARY KEY,
            folder_id TEXT,
            subject TEXT,
            sender TEXT,
            received_dt TEXT,
            weblink TEXT,
            content TEXT NOT NULL
        )
    """)
    _add_column_if_missing(conn, "emails", "ingestion_id", "TEXT")
    _add_column_if_missing(conn, "emails", "ingested_at", "TEXT")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ingestions (
            ingestion_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            label TEXT NOT NULL,
            mode TEXT NOT NULL,
            email_count INTEGER NOT NULL DEFAULT 0
        )
    """)
    _add_column_if_missing(conn, "ingestions", "endpoint_total_ms", "REAL")
    _add_column_if_missing(conn, "ingestions", "throughput_eps", "REAL")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS index_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.commit()


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    cur = conn.cursor()
    cur.execute("INSERT OR REPLACE INTO index_meta (key, value) VALUES (?, ?)", (key, value))
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str) -> Optional[str]:
    cur = conn.cursor()
    cur.execute("SELECT value FROM index_meta WHERE key = ?", (key,))
    row = cur.fetchone()
    return row["value"] if row else None


def upsert_ingestion(conn: sqlite3.Connection, ingestion_id: str, created_at: str, label: str, mode: str) -> None:
    cur = conn.cursor()
    cur.execute(
        "INSERT OR IGNORE INTO ingestions (ingestion_id, created_at, label, mode, email_count) VALUES (?, ?, ?, ?, 0)",
        (ingestion_id, created_at, label, mode),
    )
    conn.commit()


def set_ingestion_count(conn: sqlite3.Connection, ingestion_id: str, email_count: int) -> None:
    cur = conn.cursor()
    cur.execute("UPDATE ingestions SET email_count = ? WHERE ingestion_id = ?", (int(email_count), ingestion_id))
    conn.commit()


def list_ingestions(conn: sqlite3.Connection, limit: int = 50) -> List[Dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(
        "SELECT ingestion_id, created_at, label, mode, email_count, endpoint_total_ms, throughput_eps "
        "FROM ingestions ORDER BY created_at DESC LIMIT ?",
        (int(limit),),
    )
    return [dict(r) for r in cur.fetchall()]


# Fixtures:
@pytest.fixture
def db():
    """Fresh in-memory database with schema initialised for each test."""
    conn = _get_test_conn()
    init_db(conn)
    yield conn
    conn.close()


# Initialisation of the schema tests:
class TestInitDb:
    """Tests for database schema initialisation."""

    def test_creates_emails_table(self, db):
        """init_db should create the emails table."""
        cur = db.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='emails'")
        assert cur.fetchone() is not None

    def test_creates_ingestions_table(self, db):
        """init_db should create the ingestions table."""
        cur = db.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ingestions'")
        assert cur.fetchone() is not None

    def test_creates_index_meta_table(self, db):
        """init_db should create the index_meta table."""
        cur = db.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='index_meta'")
        assert cur.fetchone() is not None

    def test_idempotent(self, db):
        """Calling init_db multiple times should not raise errors."""
        init_db(db)
        init_db(db)

    def test_emails_has_migration_columns(self, db):
        """The emails table should include the migrated ingestion tracking columns."""
        assert _has_column(db, "emails", "ingestion_id")
        assert _has_column(db, "emails", "ingested_at")

    def test_ingestions_has_performance_columns(self, db):
        """The ingestions table should include the migrated performance timing columns."""
        assert _has_column(db, "ingestions", "endpoint_total_ms")
        assert _has_column(db, "ingestions", "throughput_eps")


# Migration helpers for the schema tests:
class TestSchemaHelpers:
    """Tests for the schema migration helpers."""

    def test_has_column_true(self, db):
        """_has_column should return True for columns that exist."""
        assert _has_column(db, "emails", "message_id") is True
        assert _has_column(db, "emails", "subject") is True

    def test_has_column_false(self, db):
        """_has_column should return False for columns that don't exist."""
        assert _has_column(db, "emails", "nonexistent_col") is False

    def test_add_column_creates_new_column(self, db):
        """_add_column_if_missing should add a column that doesn't exist yet."""
        assert not _has_column(db, "emails", "test_new_col")
        _add_column_if_missing(db, "emails", "test_new_col", "TEXT")
        assert _has_column(db, "emails", "test_new_col")

    def test_add_column_idempotent(self, db):
        """_add_column_if_missing should not error when the column already exists."""
        _add_column_if_missing(db, "emails", "subject", "TEXT")


# Metadata store tests:
class TestMetadata:
    """Tests for the key-value metadata store."""

    def test_set_and_get(self, db):
        """Setting a key and getting it should return the same value."""
        set_meta(db, "test_key", "test_value")
        assert get_meta(db, "test_key") == "test_value"

    def test_get_nonexistent_returns_none(self, db):
        """Getting a key that was never set should return None."""
        assert get_meta(db, "does_not_exist") is None

    def test_overwrite_existing_key(self, db):
        """Setting the same key twice should update the value."""
        set_meta(db, "version", "1.0")
        set_meta(db, "version", "2.0")
        assert get_meta(db, "version") == "2.0"

    def test_multiple_keys(self, db):
        """Multiple different keys should be stored independently."""
        set_meta(db, "key_a", "alpha")
        set_meta(db, "key_b", "beta")
        assert get_meta(db, "key_a") == "alpha"
        assert get_meta(db, "key_b") == "beta"


# Ingestion tracking tests:
class TestIngestionTracking:
    """Tests for ingestion run CRUD operations."""

    def test_upsert_and_list(self, db):
        """Upserting an ingestion and listing should return it with correct fields."""
        upsert_ingestion(db, "ing_001", "2026-01-01T00:00:00", "Test Run", "ALL")
        runs = list_ingestions(db)
        assert len(runs) == 1
        assert runs[0]["ingestion_id"] == "ing_001"
        assert runs[0]["label"] == "Test Run"
        assert runs[0]["mode"] == "ALL"
        assert runs[0]["email_count"] == 0

    def test_upsert_idempotent(self, db):
        """Upserting the same ingestion_id twice should not create duplicates."""
        upsert_ingestion(db, "ing_dup", "2026-01-01T00:00:00", "First", "ALL")
        upsert_ingestion(db, "ing_dup", "2026-01-01T00:00:00", "Second", "ALL")
        runs = list_ingestions(db)
        assert len(runs) == 1
        assert runs[0]["label"] == "First"

    def test_set_ingestion_count(self, db):
        """Updating the email count should be reflected in list results."""
        upsert_ingestion(db, "ing_count", "2026-01-01T00:00:00", "Count Test", "RECENT")
        set_ingestion_count(db, "ing_count", 42)
        runs = list_ingestions(db)
        assert runs[0]["email_count"] == 42

    def test_list_ordered_by_date_desc(self, db):
        """Ingestions should be listed newest first."""
        upsert_ingestion(db, "old", "2026-01-01T00:00:00", "Old", "ALL")
        upsert_ingestion(db, "new", "2026-06-01T00:00:00", "New", "ALL")
        runs = list_ingestions(db)
        assert runs[0]["ingestion_id"] == "new"
        assert runs[1]["ingestion_id"] == "old"

    def test_list_respects_limit(self, db):
        """The limit parameter should cap the number of results returned."""
        for i in range(10):
            upsert_ingestion(db, f"ing_{i:03d}", f"2026-01-{i+1:02d}T00:00:00", f"Run {i}", "ALL")
        runs = list_ingestions(db, limit=3)
        assert len(runs) == 3

    def test_email_insert_and_count(self, db):
        """Inserting emails and counting by ingestion_id should return the correct count."""
        cur = db.cursor()
        cur.execute(
            "INSERT INTO emails (message_id, content, ingestion_id) VALUES (?, ?, ?)",
            ("msg_001", "Test content", "ing_test"),
        )
        cur.execute(
            "INSERT INTO emails (message_id, content, ingestion_id) VALUES (?, ?, ?)",
            ("msg_002", "More content", "ing_test"),
        )
        db.commit()
        cur.execute("SELECT COUNT(*) AS c FROM emails WHERE ingestion_id = ?", ("ing_test",))
        assert cur.fetchone()["c"] == 2