"""
database.py

SQLite database layer.

This handles all interactions with the local SQLite database, which acts as the structured metadata store alongside ChromaDB.
ChromaDB holds the full email content and metadata that gets returned to the user with search results.

Schema overview:
emails: one row per indexed email, stores content and metadata.
ingestions: one row per indexing run, tracks counts and timing.
index_meta: simple key-value store for global state (e.g. last_updated).
eval_runs: raw query logs written during dissertation evaluation runs.

The database path is set via SQLITE_PATH in the .env, defaulting to ./data/emails.db.
"""

import os
import sqlite3
from typing import Optional, List, Dict, Any

DB_PATH = os.getenv("SQLITE_PATH", "./data/emails.db")


def get_conn() -> sqlite3.Connection:
    """
    Open and return a connection to the local SQLite database. Creates the data directory if it doesn't exist yet. Sets row_factory
    to sqlite3.Row so columns can be accessed by name rather than index.
    """
    os.makedirs("./data", exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


# schema migration helpers, safe to add new columns to an existing db without recreating it

def _has_column(conn: sqlite3.Connection, table: str, col: str) -> bool:
    """Check whether a column already exists in the given table using PRAGMA."""
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    rows = cur.fetchall()
    return any(r["name"] == col for r in rows)


def _add_column_if_missing(conn: sqlite3.Connection, table: str, col: str, col_def: str) -> None:
    """
    Add a column to a table only if it doesn't already exist. Lets the schema grow incrementally without breaking databases created
    before the new column was introduced.
    """
    if _has_column(conn, table, col):
        return
    cur = conn.cursor()
    cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
    conn.commit()


def init_db(conn: sqlite3.Connection) -> None:
    """
    Create all tables if they don't already exist, and apply any missing column migrations. Safe to call on every startup, nothing is dropped
    or overwritten if the schema is already up to date.
    """
    cur = conn.cursor()

    # one row per indexed email, stores the content and metadata needed
    # to display results and open the email in Outlook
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

    # added after the initial schema
    _add_column_if_missing(conn, "emails", "ingestion_id", "TEXT")
    _add_column_if_missing(conn, "emails", "ingested_at", "TEXT")

    # one row per indexing run, so the user can see their indexing history
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ingestions (
            ingestion_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            label TEXT NOT NULL,
            mode TEXT NOT NULL,
            email_count INTEGER NOT NULL DEFAULT 0
        )
    """)

    # added performance timing for evaluation
    _add_column_if_missing(conn, "ingestions", "endpoint_total_ms", "REAL")
    _add_column_if_missing(conn, "ingestions", "throughput_eps", "REAL")  # emails per second

    # simple key-value store used to track the last_updated timestamp shown in the UI
    cur.execute("""
        CREATE TABLE IF NOT EXISTS index_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    # query logs written during evaluation runs, not used in production
    cur.execute("""
        CREATE TABLE IF NOT EXISTS eval_runs (
            run_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            query_text TEXT NOT NULL,
            k INTEGER NOT NULL,
            retrieved_subjects TEXT,
            ok INTEGER NOT NULL,
            endpoint_total_ms REAL,
            embedding_query_ms REAL,
            vector_search_ms REAL,
            llm_inference_ms REAL
        )
    """)

    conn.commit()


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    """Store or update a key-value entry in index_meta (e.g. last_updated timestamp)."""
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO index_meta (key, value) VALUES (?, ?)",
        (key, value),
    )
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str) -> Optional[str]:
    """Look up a value from index_meta by key. Returns None if the key doesn't exist."""
    cur = conn.cursor()
    cur.execute("SELECT value FROM index_meta WHERE key = ?", (key,))
    row = cur.fetchone()
    return row["value"] if row else None


def upsert_ingestion(conn: sqlite3.Connection, ingestion_id: str, created_at: str, label: str, mode: str) -> None:
    """
    Create a new ingestion run record if one doesn't already exist for this ID. Uses INSERT OR IGNORE so it's safe to call multiple times,
    only the first call creates the row. Count and timing stats are updated separately once the ingestion finishes.
    """
    cur = conn.cursor()
    cur.execute(
        """
        INSERT OR IGNORE INTO ingestions (ingestion_id, created_at, label, mode, email_count)
        VALUES (?, ?, ?, ?, 0)
        """,
        (ingestion_id, created_at, label, mode),
    )
    conn.commit()


def set_ingestion_count(conn: sqlite3.Connection, ingestion_id: str, email_count: int) -> None:
    """Update the email count for an ingestion run once processing is complete."""
    cur = conn.cursor()
    cur.execute(
        "UPDATE ingestions SET email_count = ? WHERE ingestion_id = ?",
        (int(email_count), ingestion_id),
    )
    conn.commit()


def set_ingestion_perf(conn: sqlite3.Connection, ingestion_id: str, endpoint_total_ms: float, throughput_eps: float) -> None:
    """
    Store the performance timing for a completed ingestion run. endpoint_total_ms is total wall-clock time; throughput_eps is emails
    per second, used for ingestion analysis.
    """
    cur = conn.cursor()
    cur.execute(
        "UPDATE ingestions SET endpoint_total_ms = ?, throughput_eps = ? WHERE ingestion_id = ?",
        (float(endpoint_total_ms), float(throughput_eps), ingestion_id),
    )
    conn.commit()


def list_ingestions(conn: sqlite3.Connection, limit: int = 50) -> List[Dict[str, Any]]:
    """
    Return recent ingestion runs newest first, used by the index management screen in the frontend to show the user their indexing history.
    """
    cur = conn.cursor()
    cur.execute(
        """
        SELECT ingestion_id, created_at, label, mode, email_count, endpoint_total_ms, throughput_eps
        FROM ingestions
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (int(limit),),
    )
    return [dict(r) for r in cur.fetchall()]


# evaluation logging, only active during eval runs and has no effect on production queries

def insert_eval_run(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    """
    Log a single query evaluation run to the database. Uses INSERT OR REPLACE so re-running with the same run_id overwrites
    the previous record rather than erroring.
    """
    cur = conn.cursor()
    cur.execute(
        """
        INSERT OR REPLACE INTO eval_runs (
            run_id, created_at, query_text, k, retrieved_subjects, ok,
            endpoint_total_ms, embedding_query_ms, vector_search_ms, llm_inference_ms
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.get("run_id"),
            row.get("created_at"),
            row.get("query_text"),
            int(row.get("k") or 4),
            row.get("retrieved_subjects") or "",
            int(row.get("ok") or 0),
            row.get("endpoint_total_ms"),
            row.get("embedding_query_ms"),
            row.get("vector_search_ms"),
            row.get("llm_inference_ms"),
        ),
    )
    conn.commit()


def list_eval_runs(conn: sqlite3.Connection, limit: int = 5000) -> List[Dict[str, Any]]:
    """Return evaluation run records in chronological order for analysis scripts."""
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM eval_runs ORDER BY created_at ASC LIMIT ?",
        (int(limit),),
    )
    return [dict(r) for r in cur.fetchall()]


def clear_eval_runs(conn: sqlite3.Connection) -> None:
    """Delete all evaluation run records, reset between runs."""
    cur = conn.cursor()
    cur.execute("DELETE FROM eval_runs")
    conn.commit()