"""
email_processor.py

Core RAG pipeline module.

This module handles the two primary operations of the system:

Ingestion: takes raw email messages from the Microsoft Graph API, normalises them, splits them into overlapping chunks, embeds the chunks
using a local sentence-transformer model, and stores the results in ChromaDB (vectors) and SQLite (metadata).

Retrieval: takes a natural language query, embeds it, performs approximate nearest-neighbour search in ChromaDB, optionally combines
with BM25 lexical retrieval via Reciprocal Rank Fusion, optionally reranks with a cross-encoder,
and returns the most relevant emails with metadata and snippets.

The retrieval pipeline supports two modes controlled by environment variables:
Dense only (USE_HYBRID=0): ANN search + cross-encoder reranking.
Hybrid RRF (USE_HYBRID=1): BM25 + ANN fused via RRF + cross-encoder reranking.

All processing runs locally on-device with no data sent to external services.

Configuration via environment variables:
EMAIL_CHUNK_WORDS: target word count per chunk, defaults to 320.
EMAIL_CHUNK_OVERLAP: overlap ratio between adjacent chunks, defaults to 0.10.
RETRIEVAL_INTERNAL_K: chunks retrieved from ChromaDB per query, defaults to 20.
RETRIEVAL_RETURN_K: emails returned to the caller, defaults to 4.
RERANK_TOP_CHUNKS: chunks passed to the cross-encoder, defaults to 20.
USE_HYBRID: set to "1" to enable BM25 + dense RRF fusion, defaults to 1.
RRF_K: RRF smoothing constant, defaults to 60.
"""

import os
import re
import time
import json
import numpy as np
from typing import Dict, Any, List, Optional, Tuple
from rank_bm25 import BM25Okapi
from .chroma_service import get_client
from .database import (
    get_conn,
    init_db,
    set_meta,
    get_meta,
    upsert_ingestion,
    set_ingestion_count,
    list_ingestions as db_list_ingestions,
)
from .embedding_service import embed_texts
from .timing_utils import timer
from .cross_encoder_reranker import enabled as rerank_enabled, rerank as cross_rerank


# ChromaDB collection name used throughout the pipeline
COLLECTION_NAME = "emails"

# 320 words is roughly 256-400 tokens for typical email text,
# which fits within the 512-token limit of the embedding model
EMAIL_CHUNK_WORDS = int(os.getenv("EMAIL_CHUNK_WORDS", "320"))
EMAIL_CHUNK_OVERLAP = float(os.getenv("EMAIL_CHUNK_OVERLAP", "0.10"))  # 10% overlap between chunks

# retrieve more chunks than returned so the reranker has candidates to work with
# before collapsing to email level
RETRIEVAL_INTERNAL_K = int(os.getenv("RETRIEVAL_INTERNAL_K", "20"))  # ANN search depth
RETRIEVAL_RETURN_K = int(os.getenv("RETRIEVAL_RETURN_K", "4"))        # final emails returned to caller

# how many ANN candidates to pass to the cross-encoder, more improves recall at latency cost,
# must be <= RETRIEVAL_INTERNAL_K
RERANK_TOP_CHUNKS = int(os.getenv("RERANK_TOP_CHUNKS", "20"))

# hybrid retrieval: BM25 + dense RRF fusion before cross-encoder reranking.
# RRF_K is the smoothing constant, standard value is 60.
USE_HYBRID = os.getenv("USE_HYBRID", "1").strip() not in ("0", "false", "False")
RRF_K = int(os.getenv("RRF_K", "60"))


def _now_iso() -> str:
    """Return the current local time as an ISO 8601 string."""
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _strip_html(html: str) -> str:
    """
    Convert an HTML email body to plain text using regex-based tag stripping.

    Avoids external dependencies like BeautifulSoup to keep the system lightweight. Good enough for indexing purposes,
    retains all meaningful text content  even if the formatting isn't perfect.
    """
    if not html:
        return ""

    # remove script and style blocks entirely before stripping tags
    html = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html)

    text = re.sub(r"(?s)<[^>]*>", " ", html)

    text = (
        text.replace("&nbsp;", " ")
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
    )

    return re.sub(r"\s+", " ", text).strip()


def _normalize_message(m: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Normalise a raw Microsoft Graph API message object into a flat dict.

    Extracts the fields needed for indexing and builds a single content string combining subject, sender, date and body text.
    This is what gets chunked and embedded. Prefers the full body over bodyPreview since the Graph API
    truncates bodyPreview to 255 characters.
    """
    msg_id = m.get("id")
    if not msg_id:
        return None

    # sender address is nested a few layers deep
    try:
        sender = (m.get("from") or {}).get("emailAddress", {}).get("address", "") or ""
    except Exception:
        sender = ""

    subject = m.get("subject") or ""
    received_dt = m.get("receivedDateTime") or ""
    weblink = m.get("webLink") or ""
    body_preview = m.get("bodyPreview") or ""

    body_obj = m.get("body") or {}
    body_type = (body_obj.get("contentType") or "").lower()
    body_content = body_obj.get("content") or ""

    if body_content:
        body_text = _strip_html(body_content) if body_type == "html" else body_content.strip()
    else:
        # fall back if full body not available
        body_text = body_preview.strip()

    # including subject, sender and date in the content string improves retrieval
    # for queries that reference these fields
    content = f"Subject: {subject}\nFrom: {sender}\nReceived: {received_dt}\n\n{body_text}".strip()

    return {
        "message_id": msg_id,
        "subject": subject,
        "sender": sender,
        "received_dt": received_dt,
        "weblink": weblink,
        "content": content,
    }


def _chunk_by_words(text: str, chunk_words: int, overlap_ratio: float) -> List[str]:
    """
    Split a text string into overlapping word-based chunks. Chunking is needed because embedding models have a maximum input length.
    Overlap between adjacent chunks means content near boundaries is still fully represented in at least one chunk.
    """
    if not text:
        return []
    words = text.split()
    if not words:
        return []

    # clamp parameters to sensible ranges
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


def _chunk_id(message_id: str, idx: int) -> str:
    """
    Build a unique ChromaDB document ID for a chunk: '<message_id>::c<index>'.
    The ::c separator lets the parent message_id be recovered from any chunk_id later.
    """
    return f"{message_id}::c{idx}"


def _message_id_from_chunk_id(chunk_id: str) -> str:
    """Extract the parent email message_id from a chunk_id by reversing the ::c encoding."""
    return chunk_id.split("::c", 1)[0]


def _bm25_search(query: str, internal_k: int) -> List[Tuple[str, str, int]]:
    """
    BM25 lexical retrieval over all indexed email chunks. Fetches all chunks from ChromaDB, tokenises by whitespace, and scores
    using BM25Okapi. Returns the top internal_k chunks as (chunk_id, chunk_text, rank) tuples where rank is 1-indexed.
    """
    client = get_client()
    collection = client.get_or_create_collection(name=COLLECTION_NAME)

    total = collection.count()
    if total == 0:
        return []

    all_results = collection.get(limit=total, include=["documents"])
    all_ids = all_results.get("ids") or []
    all_docs = all_results.get("documents") or []

    if not all_ids:
        return []

    tokenised_corpus = [doc.lower().split() for doc in all_docs]
    tokenised_query = query.lower().split()

    bm25 = BM25Okapi(tokenised_corpus)
    scores = bm25.get_scores(tokenised_query)

    scored = sorted(zip(all_ids, all_docs, scores), key=lambda x: x[2], reverse=True)
    return [(cid, text, rank + 1) for rank, (cid, text, _) in enumerate(scored[:internal_k])]


def _rrf_fuse(
    dense_candidates: List[Tuple[str, str, float]],
    bm25_candidates: List[Tuple[str, str, int]],
    internal_k: int,
) -> List[Tuple[str, str]]:
    """
    Fuse dense and BM25 results using Reciprocal Rank Fusion.

    Each chunk gets a score of 1/(RRF_K + rank) from each retrieval system. Chunks appearing in both lists accumulate scores from both, naturally
    promoting results that both systems agree on. Chunks only in one list receive a default rank penalty rather than being excluded entirely.

    Reference: Cormack, Clarke and Buettcher (2009).
    """
    dense_rank = {cid: (i + 1) for i, (cid, _, _) in enumerate(dense_candidates)}
    dense_text = {cid: text for cid, text, _ in dense_candidates}

    bm25_rank = {cid: rank for cid, _, rank in bm25_candidates}
    bm25_text = {cid: text for cid, text, _ in bm25_candidates}

    all_cids = set(dense_rank.keys()) | set(bm25_rank.keys())

    # chunks absent from one system get a default rank penalty
    default_rank = internal_k + 1
    rrf_scores: Dict[str, float] = {}
    chunk_texts: Dict[str, str] = {}

    for cid in all_cids:
        d_rank = dense_rank.get(cid, default_rank)
        b_rank = bm25_rank.get(cid, default_rank)
        rrf_scores[cid] = (1.0 / (RRF_K + d_rank)) + (1.0 / (RRF_K + b_rank))
        # prefer dense chunk text, fall back to BM25 text if not available
        chunk_texts[cid] = dense_text.get(cid) or bm25_text.get(cid) or ""

    fused = sorted(all_cids, key=lambda cid: rrf_scores[cid], reverse=True)
    return [(cid, chunk_texts[cid]) for cid in fused[:internal_k]]


def get_index_status() -> Dict[str, Any]:
    """
    Return the current state of the local email index.
    Used by the frontend to show index stats and decide whether chat is available.
    """
    conn = get_conn()
    init_db(conn)
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) AS c FROM emails")
    indexed_count = int(cur.fetchone()["c"])
    last_updated = get_meta(conn, "last_updated")

    return {
        "indexed_count": indexed_count,
        "last_updated": last_updated,
        "timestamp": _now_iso(),
    }


def list_ingestions(limit: int = 50) -> Dict[str, Any]:
    """Return recent ingestion runs for display in the index management screen."""
    conn = get_conn()
    init_db(conn)
    return {"ingestions": db_list_ingestions(conn, limit=limit), "timestamp": _now_iso()}


def ingest_messages(
    messages: List[Dict[str, Any]],
    folder_id: Optional[str] = None,
    ingestion_id: Optional[str] = None,
    ingestion_label: Optional[str] = None,
    ingest_mode: Optional[str] = None,
    log_timings: bool = False,
) -> Dict[str, Any]:
    """
    Index a batch of email messages into the local RAG pipeline.

    The full pipeline: normalise raw Graph API messages, upsert metadata
    into SQLite, split content into overlapping chunks, embed all chunks locally,
    then upsert embeddings into ChromaDB. SQLite and ChromaDB are kept in sync
    so every email in SQLite has its chunks in ChromaDB with matching IDs.
    """
    timings: Dict[str, Any] = {}
    conn = get_conn()
    init_db(conn)
    cur = conn.cursor()

    # normalise all messages, discard any that have no usable ID
    normalized: List[Dict[str, Any]] = []
    for m in messages:
        nm = _normalize_message(m)
        if nm is not None:
            normalized.append(nm)

    if not normalized:
        return {"ingested_count": 0, "timestamp": _now_iso()}

    now = _now_iso()
    ingestion_id = ingestion_id or f"ingest_{int(time.time())}"
    ingest_mode = ingest_mode or "UNKNOWN"
    ingestion_label = ingestion_label or f"{ingest_mode} {now}"

    # create the ingestion run record before processing starts
    upsert_ingestion(conn, ingestion_id=ingestion_id, created_at=now, label=ingestion_label, mode=ingest_mode)

    # INSERT OR REPLACE means re-indexing the same email updates it in place
    with timer(timings, "sqlite_upsert_ms"):
        for m in normalized:
            cur.execute(
                """
                INSERT OR REPLACE INTO emails
                (message_id, folder_id, subject, sender, received_dt, weblink, content, ingestion_id, ingested_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    m["message_id"],
                    folder_id,
                    m["subject"],
                    m["sender"],
                    m["received_dt"],
                    m["weblink"],
                    m["content"],
                    ingestion_id,
                    now,
                ),
            )
        conn.commit()

    # chunk IDs encode the parent message_id so they can be mapped back at query time.
    # metadata is not stored in ChromaDB, full content is retrieved from SQLite instead
    chunk_ids: List[str] = []
    chunk_texts: List[str] = []

    for m in normalized:
        chunks = _chunk_by_words(m["content"], EMAIL_CHUNK_WORDS, EMAIL_CHUNK_OVERLAP)
        if not chunks:
            continue
        for i, chunk in enumerate(chunks):
            chunk_ids.append(_chunk_id(m["message_id"], i))
            chunk_texts.append(chunk)

    # if no chunks were produced return early
    if not chunk_texts:
        cur.execute("SELECT COUNT(*) AS c FROM emails WHERE ingestion_id = ?", (ingestion_id,))
        set_ingestion_count(conn, ingestion_id, int(cur.fetchone()["c"]))
        set_meta(conn, "last_updated", now)
        timings.update({
            "ingested_count": len(normalized),
            "chunk_count": 0,
            "ingestion_id": ingestion_id,
            "timestamp": now,
        })
        return timings

    with timer(timings, "embedding_ms"):
        vectors = np.asarray(embed_texts(chunk_texts), dtype=np.float32)

    # delete existing chunks first to handle re-indexing cleanly.
    # document text is stored alongside embeddings so the reranker can
    # access chunk text at query time without a separate SQLite lookup
    client = get_client()
    collection = client.get_or_create_collection(name=COLLECTION_NAME)

    with timer(timings, "chroma_upsert_ms"):
        try:
            collection.delete(ids=chunk_ids)
        except Exception:
            pass
        collection.add(ids=chunk_ids, embeddings=vectors, documents=chunk_texts)

    cur.execute("SELECT COUNT(*) AS c FROM emails WHERE ingestion_id = ?", (ingestion_id,))
    set_ingestion_count(conn, ingestion_id, int(cur.fetchone()["c"]))
    set_meta(conn, "last_updated", now)

    timings["ingested_count"] = len(normalized)
    timings["chunk_count"] = len(chunk_ids)
    timings["ingestion_id"] = ingestion_id
    timings["timestamp"] = now

    return timings


def search_emails(
    query: str,
    n_results: int = 4,
    log_timings: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Retrieve the most relevant emails for a natural language query. In hybrid mode the pipeline is: embed query, ANN search in ChromaDB,
    BM25 lexical search, RRF fusion, cross-encoder reranking, aggregate to email level, SQLite metadata lookup.
    """
    timings: Dict[str, Any] = {}
    client = get_client()
    collection = client.get_or_create_collection(name=COLLECTION_NAME)

    # always retrieve at least RETRIEVAL_INTERNAL_K chunks to give the
    # reranker enough candidates before collapsing to email level
    return_k = max(1, int(os.getenv("RETRIEVAL_RETURN_K", str(n_results))))
    internal_k = max(return_k, RETRIEVAL_INTERNAL_K)

    with timer(timings, "embedding_query_ms"):
        qvec = np.asarray(embed_texts([query])[0], dtype=np.float32)

    with timer(timings, "vector_search_ms"):
        results = collection.query(
            query_embeddings=[qvec],
            n_results=internal_k,
            include=["distances", "documents"],
        )

    ids = (results.get("ids") or [[]])[0]
    dists = (results.get("distances") or [[]])[0]
    docs = (results.get("documents") or [[]])[0]

    # build dense candidate list sorted by ANN distance, closest first
    dense_candidates: List[Tuple[str, str, float]] = []
    for i, cid in enumerate(ids):
        if i >= len(dists):
            break
        text = docs[i] if (i < len(docs) and docs[i]) else ""
        dense_candidates.append((cid, text, float(dists[i])))

    if USE_HYBRID:
        with timer(timings, "bm25_ms"):
            bm25_candidates = _bm25_search(query, internal_k)
        fused = _rrf_fuse(dense_candidates, bm25_candidates, internal_k)
        candidates: List[Tuple[str, str, float]] = [(cid, text, 0.0) for cid, text in fused]
        timings["retrieval_mode"] = "hybrid_rrf"
        timings["bm25_candidates"] = len(bm25_candidates)
    else:
        candidates = dense_candidates
        timings["retrieval_mode"] = "dense"

    reranked_chunks: List[Tuple[str, str, float]] = []
    if rerank_enabled():
        topn = max(1, min(int(RERANK_TOP_CHUNKS), len(candidates)))
        to_rerank = [(cid, text) for cid, text, _ in candidates[:topn] if text]
        if to_rerank:
            with timer(timings, "rerank_ms"):
                reranked_chunks = cross_rerank(query, to_rerank)
        else:
            timings["rerank_ms"] = 0.0

    # aggregate chunk-level results to email level, keep only the best-scoring
    # chunk per email so the same email isn't returned twice
    best_by_email: Dict[str, Dict[str, Any]] = {}

    if reranked_chunks:
        # cross-encoder scores, higher is more relevant
        for cid, text, score in reranked_chunks:
            msg_id = _message_id_from_chunk_id(cid)
            prev = best_by_email.get(msg_id)
            if prev is None or score > float(prev["score"]):
                best_by_email[msg_id] = {"score": float(score), "chunk_id": cid, "chunk_text": text, "mode": "cross"}
        ranked_msg_ids = sorted(best_by_email, key=lambda mid: float(best_by_email[mid]["score"]), reverse=True)
    else:
        # embedding distance, lower is more relevant
        for cid, text, dist in candidates:
            msg_id = _message_id_from_chunk_id(cid)
            prev = best_by_email.get(msg_id)
            if prev is None or dist < float(prev["score"]):
                best_by_email[msg_id] = {"score": float(dist), "chunk_id": cid, "chunk_text": text, "mode": "embed"}
        ranked_msg_ids = sorted(best_by_email, key=lambda mid: float(best_by_email[mid]["score"]))

    ranked_msg_ids = ranked_msg_ids[:return_k]

    conn = get_conn()
    init_db(conn)
    cur = conn.cursor()

    out: List[Dict[str, Any]] = []
    for msg_id in ranked_msg_ids:
        cur.execute(
            "SELECT message_id, subject, sender, received_dt, weblink, content FROM emails WHERE message_id = ?",
            (msg_id,),
        )
        row = cur.fetchone()
        if not row:
            continue

        content = row["content"] or ""
        picked = best_by_email.get(msg_id) or {}
        chunk_text = (picked.get("chunk_text") or "").strip()

        # use the best matching chunk as the snippet shown in the UI,
        # fall back to the first 500 characters of full content if unavailable
        snippet = chunk_text[:500] if chunk_text else content[:500]

        out.append({
            "message_id": row["message_id"],
            "subject": row["subject"] or "",
            "sender": row["sender"] or "",
            "received_dt": row["received_dt"] or "",
            "weblink": row["weblink"] or "",
            "score": float(picked.get("score") or 0.0),
            "score_mode": picked.get("mode") or ("cross" if reranked_chunks else "embed"),
            "chunk_id": picked.get("chunk_id"),
            "content": content,
            "snippet": snippet,
        })

    timings["query"] = query
    timings["internal_k"] = internal_k
    timings["return_k"] = return_k
    timings["rerank_top_chunks"] = int(min(RERANK_TOP_CHUNKS, internal_k))
    timings["cross_encoder_enabled"] = int(1 if rerank_enabled() else 0)
    timings["hybrid_enabled"] = int(USE_HYBRID)
    timings["returned_emails"] = len(out)
    timings["timestamp"] = _now_iso()

    if log_timings:
        with open("latency_log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"event": "search", **timings}) + "\n")

    return out, timings


def clear_index() -> Dict[str, Any]:
    """
    Delete all indexed emails and ingestion records from both SQLite and ChromaDB.
    Used when the user chooses to reset their index entirely from the UI.
    """
    conn = get_conn()
    init_db(conn)
    cur = conn.cursor()

    cur.execute("DELETE FROM emails")
    cur.execute("DELETE FROM ingestions")
    conn.commit()

    # delete the ChromaDB collection, recreated automatically on next ingest
    client = get_client()
    try:
        client.delete_collection(COLLECTION_NAME)
    except Exception:
        pass

    set_meta(conn, "last_updated", _now_iso())
    return {"cleared": True, "timestamp": _now_iso()}


def clear_ingestion(ingestion_id: str) -> Dict[str, Any]:
    """
    Delete all emails associated with a specific ingestion run from SQLite.
    The corresponding ChromaDB chunks are not individually removed here,
    they will be overwritten on re-ingest or cleared entirely by clear_index().
    """
    conn = get_conn()
    init_db(conn)
    cur = conn.cursor()

    # fetch the message IDs before deleting for the count
    cur.execute("SELECT message_id FROM emails WHERE ingestion_id = ?", (ingestion_id,))
    msg_ids = [r["message_id"] for r in cur.fetchall()]

    cur.execute("DELETE FROM emails WHERE ingestion_id = ?", (ingestion_id,))
    cur.execute("DELETE FROM ingestions WHERE ingestion_id = ?", (ingestion_id,))
    conn.commit()

    set_meta(conn, "last_updated", _now_iso())
    return {"cleared_ingestion_id": ingestion_id, "deleted_ids": len(msg_ids), "timestamp": _now_iso()}