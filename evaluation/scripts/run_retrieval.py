"""
run_retrieval.py

Offline retrieval evaluation.

This file runs all queries from a query CSV against a pre-build evaluation index using one of the three retrieval systems (BM25, dense, or hybrid)
and writes per-query results to CSV for metrics computation afterwards. It does not import the backend package, but replicates the three
retrieval modes directly using chromadb, sqlite3, sentence_transformers and rank_bm25, the exact same libraries used internally in the backend.

Usage (run from project root):
python evaluation/scripts/run_retrieval.py --corpus synthetic --system dense
python evaluation/scripts/run_retrieval.py --corpus synthetic --system bm25
python evaluation/scripts/run_retrieval.py --corpus synthetic --system hybrid
python evaluation/scripts/run_retrieval.py --corpus enron --system dense
python evaluation/scripts/run_retrieval.py --corpus enron --system bm25
python evaluation/scripts/run_retrieval.py --corpus enron --system hybrid

Output:
evaluation/runs/{system}/{corpus}_results.csv
evaluation/runs/retrieval_log.jsonl

Parameters matched to backend:
RETRIEVAL_INTERNAL_K = 20, RETRIEVAL_RETURN_K = 4,
RERANK_TOP_CHUNKS = 20, RRF_K = 60,
EMAIL_CHUNK_WORDS = 320, EMAIL_CHUNK_OVERLAP = 0.10,
EMBED_MODEL = BAAI/bge-small-en-v1.5
"""

import os
import re
import csv
import sys
import json
import time
import sqlite3
import argparse
import numpy as np
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional


SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
REPO_ROOT = EVAL_DIR.parent

INDEX_BASE = EVAL_DIR / "indexes"
RUNS_DIR = EVAL_DIR / "runs"
CORE_DATA = EVAL_DIR / "core_data"
RETLOG = RUNS_DIR / "retrieval_log.jsonl"

QUERY_FILES = {
    "synthetic": CORE_DATA / "synthetic_queries_w_gt.csv",
    "enron": CORE_DATA / "enron_queries_w_gt.csv",
}

# constants matching backend/email_processor.py exactly
COLLECTION_NAME = "emails"
RETRIEVAL_INTERNAL_K = 20
RETRIEVAL_RETURN_K = 4
RERANK_TOP_CHUNKS = 20
RRF_K = 60
EMAIL_CHUNK_WORDS = 320
EMAIL_CHUNK_OVERLAP = 0.10
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
CROSS_ENCODER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"

# lazy model load to avoid first use slow load.
_embedder = None
_reranker = None


def get_embedder():
    global _embedder
    if _embedder is None:
        print("loading embedding model...")
        from sentence_transformers import SentenceTransformer
        _embedder = SentenceTransformer(EMBED_MODEL, device="cpu")
        print("embedding model ready")
    return _embedder


def get_reranker():
    global _reranker
    if _reranker is None:
        print("loading cross-encoder reranker...")
        from sentence_transformers import CrossEncoder
        _reranker = CrossEncoder(CROSS_ENCODER_MODEL, device="cpu")
        print("cross-encoder ready")
    return _reranker


def embed_query(query: str) -> np.ndarray:
    """Embed a single query string to a normalised float32 vector."""
    model = get_embedder()
    vec = model.encode([query], normalize_embeddings=True)
    return np.asarray(vec[0], dtype=np.float32)


def get_chroma_collection(chroma_dir: Path):
    """Open the ChromaDB collection from the evaluation index."""
    import chromadb
    client = chromadb.PersistentClient(path=str(chroma_dir))
    collection = client.get_or_create_collection(name=COLLECTION_NAME)
    return collection


def get_sqlite_conn(db_path: Path) -> sqlite3.Connection:
    """Open the SQLite evaluation index database."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def fetch_email_metadata(conn: sqlite3.Connection, message_id: str) -> Optional[Dict[str, Any]]:
    """Fetch a single email's metadata from SQLite by message_id."""
    cur = conn.cursor()
    cur.execute(
        "SELECT message_id, subject, sender, received_dt, content FROM emails WHERE message_id = ?",
        (message_id,),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def load_all_emails(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Load all emails from SQLite, used to build the BM25 corpus."""
    cur = conn.cursor()
    cur.execute("SELECT message_id, content FROM emails ORDER BY message_id")
    return [dict(r) for r in cur.fetchall()]


def message_id_from_chunk_id(chunk_id: str) -> str:
    """Extract the parent email message_id from a chunk_id."""
    return chunk_id.split("::c", 1)[0]


def retrieve_dense(
    query: str,
    collection,
    conn: sqlite3.Connection,
    return_k: int = RETRIEVAL_RETURN_K,
    internal_k: int = RETRIEVAL_INTERNAL_K,
) -> Tuple[List[str], Dict[str, Any]]:
    """
    Dense vector retrieval with cross-encoder reranking.
    Replicates the production search_emails() pipeline exactly: embed query,
    ANN search in ChromaDB, rerank top chunks with cross-encoder, aggregate
    to email level and return top return_k.
    """
    timings = {}

    t = time.perf_counter()
    qvec = embed_query(query)
    timings["embedding_ms"] = round((time.perf_counter() - t) * 1000, 2)

    t = time.perf_counter()
    results = collection.query(
        query_embeddings=[qvec.tolist()],
        n_results=internal_k,
        include=["distances", "documents"],
    )
    timings["vector_search_ms"] = round((time.perf_counter() - t) * 1000, 2)

    ids = (results.get("ids") or [[]])[0]
    dists = (results.get("distances") or [[]])[0]
    docs = (results.get("documents") or [[]])[0]

    candidates: List[Tuple[str, str, float]] = []
    for i, cid in enumerate(ids):
        text = docs[i] if i < len(docs) else ""
        dist = float(dists[i]) if i < len(dists) else 1.0
        candidates.append((cid, text, dist))

    t = time.perf_counter()
    topn = min(RERANK_TOP_CHUNKS, len(candidates))
    pairs = [(query, text) for cid, text, _ in candidates[:topn] if text]

    if pairs:
        reranker = get_reranker()
        scores = reranker.predict(pairs)
        reranked = [
            (candidates[i][0], candidates[i][1], float(scores[i]))
            for i in range(len(pairs))
        ]
        reranked.sort(key=lambda x: x[2], reverse=True)
    else:
        reranked = []

    timings["rerank_ms"] = round((time.perf_counter() - t) * 1000, 2)

    # aggregate to email level, keep best chunk per email
    if reranked:
        best_by_email: Dict[str, float] = {}
        for cid, _, score in reranked:
            mid = message_id_from_chunk_id(cid)
            if mid not in best_by_email or score > best_by_email[mid]:
                best_by_email[mid] = score
        ranked = sorted(best_by_email, key=lambda m: best_by_email[m], reverse=True)
    else:
        best_by_dist: Dict[str, float] = {}
        for cid, _, dist in candidates:
            mid = message_id_from_chunk_id(cid)
            if mid not in best_by_dist or dist < best_by_dist[mid]:
                best_by_dist[mid] = dist
        ranked = sorted(best_by_dist, key=lambda m: best_by_dist[m])

    return ranked[:return_k], timings


def build_bm25_index(emails: List[Dict[str, Any]]):
    """
    Build a BM25 index over all email content strings.
    Tokenises by whitespace, matching the same text stored in ChromaDB.
    Returns (bm25_model, ordered_message_ids).
    """
    from rank_bm25 import BM25Okapi
    ordered_ids = [m["message_id"] for m in emails]
    tokenised = [m["content"].lower().split() for m in emails]
    bm25 = BM25Okapi(tokenised)
    return bm25, ordered_ids


def retrieve_bm25(
    query: str,
    bm25,
    ordered_ids: List[str],
    return_k: int = RETRIEVAL_RETURN_K,
) -> Tuple[List[str], Dict[str, Any]]:
    """
    BM25 keyword retrieval. Tokenises the query and scores all emails,
    returning the top return_k by BM25 score.
    """
    timings = {}

    t = time.perf_counter()
    query_tokens = query.lower().split()
    scores = bm25.get_scores(query_tokens)
    timings["bm25_ms"] = round((time.perf_counter() - t) * 1000, 2)

    ranked_indices = np.argsort(scores)[::-1]
    ranked_ids = [ordered_ids[i] for i in ranked_indices[:return_k]]

    return ranked_ids, timings


def retrieve_hybrid(
    query: str,
    collection,
    conn: sqlite3.Connection,
    bm25,
    ordered_ids: List[str],
    return_k: int = RETRIEVAL_RETURN_K,
    internal_k: int = RETRIEVAL_INTERNAL_K,
    rrf_k: int = RRF_K,
) -> Tuple[List[str], Dict[str, Any]]:
    """
    Hybrid BM25 + dense retrieval with RRF fusion and cross-encoder reranking.

    Replicates the production hybrid pipeline: ANN search, BM25 search,
    RRF fusion of both ranked lists, cross-encoder reranking of the top
    fused candidates, then return the top return_k emails.

    RRF score formula: sum(1 / (rrf_k + rank)) across systems.
    Reference: Cormack, Clarke and Buettcher (2009).
    """
    timings = {}

    t = time.perf_counter()
    qvec = embed_query(query)
    results = collection.query(
        query_embeddings=[qvec.tolist()],
        n_results=internal_k,
        include=["distances", "documents"],
    )
    timings["embedding_ms"] = round((time.perf_counter() - t) * 1000, 2)
    timings["vector_search_ms"] = timings["embedding_ms"]

    ids = (results.get("ids") or [[]])[0]
    dists = (results.get("distances") or [[]])[0]
    docs = (results.get("documents") or [[]])[0]

    dense_candidates: List[Tuple[str, str, float]] = []
    for i, cid in enumerate(ids):
        text = docs[i] if i < len(docs) else ""
        dist = float(dists[i]) if i < len(dists) else 1.0
        dense_candidates.append((cid, text, dist))

    # aggregate dense candidates to email level
    dense_email_dist: Dict[str, float] = {}
    dense_email_text: Dict[str, str] = {}
    for cid, text, dist in dense_candidates:
        mid = message_id_from_chunk_id(cid)
        if mid not in dense_email_dist or dist < dense_email_dist[mid]:
            dense_email_dist[mid] = dist
            dense_email_text[mid] = text

    dense_ranked = sorted(dense_email_dist, key=lambda m: dense_email_dist[m])

    t = time.perf_counter()
    query_tokens = query.lower().split()
    bm25_scores = bm25.get_scores(query_tokens)
    timings["bm25_ms"] = round((time.perf_counter() - t) * 1000, 2)

    bm25_ranked_indices = np.argsort(bm25_scores)[::-1][:internal_k]
    bm25_ranked = [ordered_ids[i] for i in bm25_ranked_indices]

    # RRF fusion, accumulate scores from both ranked lists
    t = time.perf_counter()
    rrf_scores: Dict[str, float] = {}

    for rank, mid in enumerate(dense_ranked):
        rrf_scores[mid] = rrf_scores.get(mid, 0.0) + 1.0 / (rrf_k + rank + 1)

    for rank, mid in enumerate(bm25_ranked):
        rrf_scores[mid] = rrf_scores.get(mid, 0.0) + 1.0 / (rrf_k + rank + 1)

    fused_ranked = sorted(rrf_scores, key=lambda m: rrf_scores[m], reverse=True)
    timings["rrf_ms"] = round((time.perf_counter() - t) * 1000, 2)

    t = time.perf_counter()
    topn = min(RERANK_TOP_CHUNKS, len(fused_ranked))
    pairs = []
    for mid in fused_ranked[:topn]:
        # prefer dense chunk text, fall back to SQLite content if not available
        text = dense_email_text.get(mid, "")
        if not text:
            row = fetch_email_metadata(conn, mid)
            text = (row["content"] or "")[:500] if row else ""
        pairs.append((query, text, mid))

    if pairs:
        reranker = get_reranker()
        ce_scores = reranker.predict([(q, t) for q, t, _ in pairs])
        reranked = [(pairs[i][2], float(ce_scores[i])) for i in range(len(pairs))]
        reranked.sort(key=lambda x: x[1], reverse=True)
        final_ranked = [mid for mid, _ in reranked]
    else:
        final_ranked = fused_ranked

    timings["rerank_ms"] = round((time.perf_counter() - t) * 1000, 2)

    return final_ranked[:return_k], timings


def load_queries(corpus: str) -> List[Dict[str, Any]]:
    """Load the query CSV for the given corpus."""
    path = QUERY_FILES[corpus]
    if not path.exists():
        print(f"query file not found: {path}")
        sys.exit(1)

    queries = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            queries.append({
                "query_id": row["query_id"],
                "query_text": row["query_text"],
                "ground_truth_eids": row["ground_truth_eids"],
                "cardinality": int(row["cardinality"]),
            })
    return queries


def write_results(results: List[Dict[str, Any]], corpus: str, system: str) -> Path:
    """Write per-query retrieval results to CSV."""
    out_dir = RUNS_DIR / system
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{corpus}_results.csv"

    fieldnames = [
        "query_id", "query_text", "ground_truth_eids", "cardinality",
        "retrieved_1", "retrieved_2", "retrieved_3", "retrieved_4",
        "system", "corpus", "timestamp_ms",
    ]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    return out_path


def run_retrieval(corpus: str, system: str) -> None:
    """
    Run all queries for a corpus through the specified retrieval system
    and write results to CSV.
    """
    index_dir = INDEX_BASE / corpus
    sqlite_path = index_dir / "emails.db"
    chroma_dir = index_dir / "chroma"

    print(f"\ncorpus: {corpus}  system: {system}")
    print(f"index: {index_dir}\n")

    if not sqlite_path.exists():
        print(f"index not found at {sqlite_path}")
        print(f"run build_index.py --corpus {corpus} first")
        sys.exit(1)

    print("loading queries...")
    queries = load_queries(corpus)
    print(f"{len(queries)} queries loaded\n")

    print("opening index...")
    conn = get_sqlite_conn(sqlite_path)
    collection = get_chroma_collection(chroma_dir)
    all_emails = load_all_emails(conn)
    print(f"{len(all_emails)} emails in index\n")

    bm25 = None
    ordered_ids = None
    if system in ("bm25", "hybrid"):
        print("building bm25 index...")
        t_bm25 = time.perf_counter()
        bm25, ordered_ids = build_bm25_index(all_emails)
        print(f"done ({(time.perf_counter() - t_bm25) * 1000:.0f} ms)\n")

    if system in ("dense", "hybrid"):
        get_embedder()
        get_reranker()

    print(f"running {len(queries)} queries\n")
    print(f"{'query':<8} {'retrieved':<50} {'ms':>7}")
    print("-" * 70)

    results = []
    log_entries = []
    total_ms = 0.0
    t_run_start = time.perf_counter()

    for q in queries:
        qid = q["query_id"]
        qtext = q["query_text"]
        t_q = time.perf_counter()

        if system == "dense":
            ranked, timings = retrieve_dense(qtext, collection, conn)
        elif system == "bm25":
            ranked, timings = retrieve_bm25(qtext, bm25, ordered_ids)
        elif system == "hybrid":
            ranked, timings = retrieve_hybrid(qtext, collection, conn, bm25, ordered_ids)
        else:
            raise ValueError(f"unknown system: {system}")

        query_ms = round((time.perf_counter() - t_q) * 1000, 2)
        total_ms += query_ms

        # pad retrieved list to 4 slots
        retrieved = (ranked + ["", "", "", ""])[:4]

        result_row = {
            "query_id": qid,
            "query_text": qtext,
            "ground_truth_eids": q["ground_truth_eids"],
            "cardinality": q["cardinality"],
            "retrieved_1": retrieved[0],
            "retrieved_2": retrieved[1],
            "retrieved_3": retrieved[2],
            "retrieved_4": retrieved[3],
            "system": system,
            "corpus": corpus,
            "timestamp_ms": query_ms,
        }
        results.append(result_row)

        log_entries.append({
            "event": "retrieval",
            "query_id": qid,
            "corpus": corpus,
            "system": system,
            "query_text": qtext,
            "ground_truth_eids": q["ground_truth_eids"],
            "cardinality": q["cardinality"],
            "retrieved": ranked,
            "query_ms": query_ms,
            **timings,
        })

        retrieved_str = " | ".join(r for r in ranked) if ranked else "(none)"
        print(f"{qid:<8} {retrieved_str:<50} {query_ms:>7.1f}")

    total_run_ms = (time.perf_counter() - t_run_start) * 1000.0
    avg_ms = total_ms / len(queries) if queries else 0

    out_path = write_results(results, corpus, system)

    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    with open(RETLOG, "a", encoding="utf-8") as f:
        for entry in log_entries:
            f.write(json.dumps(entry) + "\n")

    print(f"\ndone: {len(queries)} queries in {total_run_ms / 1000:.1f}s ({avg_ms:.1f} ms avg)")
    print(f"results -> {out_path}")
    print(f"log -> {RETLOG}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Run offline retrieval evaluation.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python evaluation/scripts/run_retrieval.py --corpus synthetic --system dense
  python evaluation/scripts/run_retrieval.py --corpus synthetic --system bm25
  python evaluation/scripts/run_retrieval.py --corpus synthetic --system hybrid
  python evaluation/scripts/run_retrieval.py --corpus enron --system dense

run from the project root, build indexes first with build_index.py
        """
    )
    parser.add_argument("--corpus", choices=["synthetic", "enron"], required=True)
    parser.add_argument("--system", choices=["bm25", "dense", "hybrid"], required=True)
    args = parser.parse_args()
    run_retrieval(args.corpus, args.system)


if __name__ == "__main__":
    main()