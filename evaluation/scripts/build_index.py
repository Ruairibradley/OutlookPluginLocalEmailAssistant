"""
build_index.py

Builds a clean ChromaDB and SQLite index from the evaluation email corpus (synthetic E001-E050 or Enron EN001-EN050) for the offline
retrieval. Does not import backend package at all, avoids Windows torch/WMI import hang that occurs importing full backend. Indexing logic
replicates backend behaviour exactly using the same constants, chunk size 320 words, 10% overlap, BGE-small.

Usage (run from the project root):
python evaluation/scripts/build_index.py --corpus synthetic
python evaluation/scripts/build_index.py --corpus enron
python evaluation/scripts/build_index.py --corpus both

Output under evaluation/indexes/:
synthetic/emails.db, synthetic/chroma/
enron/emails.db, enron/chroma/
"""

import os
import re
import sys
import json
import time
import sqlite3
import argparse
import shutil
import numpy as np
from pathlib import Path
from typing import List, Dict, Any, Optional


SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
REPO_ROOT = EVAL_DIR.parent

SYNTHETIC_EMAIL_DIR = EVAL_DIR / "Email_source_files" / "synthetic_email_files" / "Core_50_emails"
ENRON_EMAIL_DIR = EVAL_DIR / "Email_source_files" / "enron_emails" / "parsed_emails"

# evaluation indexes go here, never touches the production data/ directory
INDEX_BASE = EVAL_DIR / "indexes"
RUNS_DIR = EVAL_DIR / "runs"
INDEX_LOG = RUNS_DIR / "index_log.jsonl"

# must match backend/email_processor.py exactly so evaluation indexes are
# built identically to production ingestion
COLLECTION_NAME = "emails"
EMAIL_CHUNK_WORDS = 320
EMAIL_CHUNK_OVERLAP = 0.10
EMBED_MODEL = "BAAI/bge-small-en-v1.5"

CORPUS_CONFIG = {
    "synthetic": {
        "email_dir": SYNTHETIC_EMAIL_DIR,
        "id_pattern": r"^E\d{3}$",
        "label": "Synthetic (E001-E050)",
        "index_dir": INDEX_BASE / "synthetic",
    },
    "enron": {
        "email_dir": ENRON_EMAIL_DIR,
        "id_pattern": r"^EN\d{3}$",
        "label": "Enron (EN001-EN050)",
        "index_dir": INDEX_BASE / "enron",
    },
}


def chunk_by_words(text: str, chunk_words: int, overlap_ratio: float) -> List[str]:
    """
    Split text into overlapping word-based chunks.
    Replicates backend _chunk_by_words() so evaluation indexes are chunked
    identically to production ingestion.
    """
    if not text:
        return []
    words = text.split()
    if not words:
        return []
    chunk_words = max(50, int(chunk_words))
    overlap_ratio = max(0.0, min(float(overlap_ratio), 0.5))
    overlap = int(chunk_words * overlap_ratio)
    step = max(1, chunk_words - overlap)
    chunks: List[str] = []
    for start in range(0, len(words), step):
        end = start + chunk_words
        chunk = " ".join(words[start:end]).strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(words):
            break
    return chunks


def make_chunk_id(message_id: str, idx: int) -> str:
    """Chunk ID in the same format as backend _chunk_id(): '{message_id}::c{idx}'"""
    return f"{message_id}::c{idx}"


def parse_email_file(filepath: Path, email_id: str) -> Optional[Dict[str, Any]]:
    """
    Parse a plain-text evaluation email file into a normalised dict.

    Handles both synthetic format (E001-E050, subject only) and Enron format
    (EN001-EN050, subject/from/date headers). The returned content string mirrors
    what backend _normalize_message() produces so chunking and embedding match production.
    """
    try:
        raw = filepath.read_text(encoding="utf-8", errors="replace").strip()
    except Exception as e:
        print(f"couldn't read {filepath.name}: {e}")
        return None

    lines = raw.splitlines()
    subject = ""
    sender = ""
    date_str = ""
    body_lines: List[str] = []
    in_body = False
    past_id = False

    for line in lines:
        stripped = line.strip()

        if not past_id:
            if stripped:
                past_id = True
            continue

        if not in_body:
            if stripped == "":
                if subject:
                    in_body = True
                continue
            if stripped.startswith("Subject:"):
                subject = stripped[len("Subject:"):].strip()
            elif stripped.startswith("From:"):
                sender = stripped[len("From:"):].strip()
            elif stripped.startswith("Date:"):
                date_str = stripped[len("Date:"):].strip()
        else:
            body_lines.append(line)

    body = "\n".join(body_lines).strip()

    # content format matches backend _normalize_message() exactly
    content = (
        f"Subject: {subject}\n"
        f"From: {sender}\n"
        f"Received: {date_str}\n\n"
        f"{body}"
    ).strip()

    return {
        "message_id": email_id,
        "subject": subject,
        "sender": sender,
        "received_dt": date_str,
        "weblink": f"eval://{email_id}",
        "content": content,
    }


def load_emails(corpus: str) -> List[Dict[str, Any]]:
    """Load and parse all email files for the given corpus, sorted by ID."""
    config = CORPUS_CONFIG[corpus]
    email_dir = config["email_dir"]
    pattern = re.compile(config["id_pattern"], re.IGNORECASE)

    if not email_dir.exists():
        print(f"email directory not found: {email_dir}")
        sys.exit(1)

    txt_files = sorted([
        f for f in email_dir.glob("*.txt")
        if pattern.match(f.stem.upper())
    ])

    if not txt_files:
        print(f"no matching .txt files found in {email_dir}")
        sys.exit(1)

    print(f"found {len(txt_files)} email files")

    emails = []
    for f in txt_files:
        msg = parse_email_file(f, f.stem.upper())
        if msg:
            emails.append(msg)
        else:
            print(f"skipping {f.name}: parse failed")

    return emails


def build_sqlite(db_path: Path, emails: List[Dict[str, Any]], ingestion_id: str, now: str) -> float:
    """
    Write email metadata to a fresh SQLite database. Schema mirrors backend database.py so retrieval scripts query it the same
    way as production. Returns elapsed time in milliseconds.
    """
    if db_path.exists():
        db_path.unlink()

    t = time.perf_counter()
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS emails (
            message_id   TEXT PRIMARY KEY,
            folder_id    TEXT,
            subject      TEXT,
            sender       TEXT,
            received_dt  TEXT,
            weblink      TEXT,
            content      TEXT,
            ingestion_id TEXT,
            ingested_at  TEXT
        );
        CREATE TABLE IF NOT EXISTS ingestions (
            ingestion_id TEXT PRIMARY KEY,
            created_at   TEXT,
            label        TEXT,
            mode         TEXT,
            email_count  INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS meta (
            key   TEXT PRIMARY KEY,
            value TEXT
        );
    """)

    cur = conn.cursor()
    for m in emails:
        cur.execute(
            """INSERT OR REPLACE INTO emails
               (message_id, folder_id, subject, sender, received_dt,
                weblink, content, ingestion_id, ingested_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (m["message_id"], None, m["subject"], m["sender"],
             m["received_dt"], m["weblink"], m["content"],
             ingestion_id, now),
        )

    cur.execute(
        "INSERT OR REPLACE INTO ingestions VALUES (?,?,?,?,?)",
        (ingestion_id, now, f"Eval: {ingestion_id}", "EVAL", len(emails)),
    )
    cur.execute(
        "INSERT OR REPLACE INTO meta VALUES ('last_updated',?)", (now,)
    )
    conn.commit()
    conn.close()
    return (time.perf_counter() - t) * 1000.0


def build_index(corpus: str) -> None:
    """
    Build a clean evaluation index for the given corpus.

    Five steps: load and parse email files, write metadata to SQLite,
    chunk content, embed chunks with BGE-small, write embeddings to ChromaDB.
    Timing for each step is printed and logged to evaluation/runs/index_log.jsonl.
    """
    config = CORPUS_CONFIG[corpus]
    index_dir = config["index_dir"]
    label = config["label"]

    index_dir.mkdir(parents=True, exist_ok=True)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)

    sqlite_path = index_dir / "emails.db"
    chroma_dir = index_dir / "chroma"

    print(f"\nbuilding index: {label}")
    print(f"sqlite -> {sqlite_path}")
    print(f"chroma -> {chroma_dir}")
    print(f"model  -> {EMBED_MODEL}\n")

    t_total = time.perf_counter()

    print("loading emails")
    emails = load_emails(corpus)
    print(f"{len(emails)} emails loaded\n")

    print("writing to sqlite")
    ingestion_id = f"eval_{corpus}_{int(time.time())}"
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    sql_ms = build_sqlite(sqlite_path, emails, ingestion_id, now)
    print(f"done ({sql_ms:.0f} ms)\n")

    print("chunking emails")
    t_chunk = time.perf_counter()
    chunk_ids: List[str] = []
    chunk_texts: List[str] = []

    for m in emails:
        chunks = chunk_by_words(m["content"], EMAIL_CHUNK_WORDS, EMAIL_CHUNK_OVERLAP)
        for i, c in enumerate(chunks):
            chunk_ids.append(make_chunk_id(m["message_id"], i))
            chunk_texts.append(c)

    chunk_ms = (time.perf_counter() - t_chunk) * 1000.0
    print(f"{len(chunk_texts)} chunks created ({chunk_ms:.0f} ms)\n")

    # first load can be slow
    print("loading embedding model")
    t_embed = time.perf_counter()
    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(EMBED_MODEL, device="cpu")

    print(f"model ready, embedding {len(chunk_texts)} chunks")
    vectors = model.encode(
        chunk_texts,
        normalize_embeddings=True,
        show_progress_bar=True,
        batch_size=64,
    )
    vectors = np.asarray(vectors, dtype=np.float32)
    embed_ms = (time.perf_counter() - t_embed) * 1000.0
    print(f"done ({embed_ms:.0f} ms)\n")

    # rebuild chroma from scratch each run so there's no stale data
    print("writing to chromadb")
    t_chroma = time.perf_counter()

    if chroma_dir.exists():
        shutil.rmtree(chroma_dir)
    chroma_dir.mkdir(parents=True, exist_ok=True)

    import chromadb
    client = chromadb.PersistentClient(path=str(chroma_dir))
    collection = client.get_or_create_collection(name=COLLECTION_NAME)

    batch_size = 100
    for i in range(0, len(chunk_ids), batch_size):
        collection.add(
            ids=chunk_ids[i:i+batch_size],
            embeddings=vectors[i:i+batch_size].tolist(),
            documents=chunk_texts[i:i+batch_size],
        )

    chroma_ms = (time.perf_counter() - t_chroma) * 1000.0
    print(f"done ({chroma_ms:.0f} ms)\n")

    total_ms = (time.perf_counter() - t_total) * 1000.0
    throughput = len(emails) / (total_ms / 1000.0) if total_ms > 0 else 0

    log_entry = {
        "event": "build_index",
        "corpus": corpus,
        "label": label,
        "timestamp": now,
        "emails_ingested": len(emails),
        "chunk_count": len(chunk_ids),
        "total_ms": round(total_ms, 2),
        "embedding_ms": round(embed_ms, 2),
        "sqlite_ms": round(sql_ms, 2),
        "chroma_ms": round(chroma_ms, 2),
        "throughput_eps": round(throughput, 3),
    }

    with open(INDEX_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(log_entry) + "\n")

    print(f"done: {label}")
    print(f"emails  : {len(emails)}")
    print(f"chunks  : {len(chunk_ids)}")
    print(f"total   : {total_ms/1000:.1f}s")
    print(f"embed   : {embed_ms/1000:.1f}s")
    print(f"sqlite  : {sql_ms:.0f}ms")
    print(f"chroma  : {chroma_ms:.0f}ms")
    print(f"eps     : {throughput:.2f} emails/sec")
    print(f"index   -> {index_dir}")
    print(f"log     -> {INDEX_LOG}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Build evaluation indexes for offline retrieval.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python evaluation/scripts/build_index.py --corpus synthetic
  python evaluation/scripts/build_index.py --corpus enron
  python evaluation/scripts/build_index.py --corpus both

run from the project root directory.
        """
    )
    parser.add_argument(
        "--corpus",
        choices=["synthetic", "enron", "both"],
        required=True,
        help="which corpus to index, use 'both' to build both sequentially"
    )
    args = parser.parse_args()

    if args.corpus == "both":
        build_index("synthetic")
        build_index("enron")
    else:
        build_index(args.corpus)


if __name__ == "__main__":
    main()