"""
main.py

FastAPI backend entry point. Defines the REST API that sits between the React/Typescript frontend (running as Outlook plugin) and
the local RAG pipeline. The frontend calls these endpoints using the user's delegated Microsoft Graph access token, which is
forwarded directly to the Graph API, the backend never stores tokens or credentials.

Architecture overview:
Frontend (Outlook add-in) talks to this FastAPI backend over HTTPS.
The backend makes delegated Graph API calls using the user's token.
Retrieved email content is processed locally through the RAG pipeline.
SQLite stores metadata, ChromaDB stores embeddings, Ollama runs the LLM.

CORS is configured to accept requests from the Azure-hosted frontend and from localhost for development.
Private Network Access headers are added to all responses so modern browsers allow the hosted frontend to reach
the local 127.0.0.1 backend without restricting access.

All ingestion and query events are logged to JSONL files for
evaluation analysis. This runs alongside normal operation and has no effect
on response behaviour.

To run:
    python -m uvicorn backend.main:app --host 127.0.0.1 --port 8443
        --ssl-keyfile backend/certs/localhost+2-key.pem
        --ssl-certfile backend/certs/localhost+2.pem
"""

import os
import time
import uuid
import json
import re
from typing import Optional, List, Dict, Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .graph_client import (
    list_folders,
    list_messages,
    get_messages_by_ids,
    list_messages_page,
    get_message_weblink,
)
from .email_processor import (
    ingest_messages,
    search_emails,
    clear_index,
    get_index_status,
    list_ingestions,
    clear_ingestion,
)
from .ollama_client import generate


# allowed CORS origins, localhost for development and the hosted Azure Static Web App
origins = [
    "https://127.0.0.1:8443",
    "https://localhost:8443",
    "https://white-wave-0bb318510.2.azurestaticapps.net",
]

app = FastAPI(title="AGP Mail Assistant Local RAG Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


@app.middleware("http")
async def add_private_network_header(request, call_next):
    """
    Add Private Network Access headers to every response.

    Chrome and Edge were blocking requests from public origins to loopback addresses
    unless the server explicitly opts in via Access-Control-Allow-Private-Network.
    This middleware adds that header universally so the Azure-hosted frontend
    can reach the local backend in both browsers.
    """
    response = await call_next(request)
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    response.headers["Access-Control-Allow-Origin"] = request.headers.get("origin", "*")
    response.headers["Access-Control-Allow-Credentials"] = "true"
    return response


def _default_eval_log_dir() -> str:
    """
    Return the evaluation log directory path, preferring ./evaluation/logs.
    Falls back to the EVAL_LOG_DIR environment variable if the preferred
    path can't be created.
    """
    preferred = os.path.join(".", "evaluation", "logs")
    try:
        os.makedirs(preferred, exist_ok=True)
        return preferred
    except Exception:
        return os.getenv("EVAL_LOG_DIR", "./eval_logs")


EVAL_LOG_DIR = os.getenv("EVAL_LOG_DIR", _default_eval_log_dir())
EVAL_LOG_QUERIES = os.path.join(EVAL_LOG_DIR, "eval_queries.jsonl")
EVAL_LOG_INGEST = os.path.join(EVAL_LOG_DIR, "eval_ingest.jsonl")

# matches dataset email IDs like E001, E042 in subject lines,
# used during evaluation to check retrieved emails against ground truth
EID_RE = re.compile(r"\bE\d{3}\b", flags=re.IGNORECASE)


def _now_iso() -> str:
    """Return the current local time as an ISO 8601 string."""
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _ensure_eval_dir() -> None:
    """Create the evaluation log directory if it doesn't exist yet."""
    os.makedirs(EVAL_LOG_DIR, exist_ok=True)


def _append_jsonl(path: str, obj: Dict[str, Any]) -> None:
    """Append a dict as a single JSON line to a JSONL log file."""
    _ensure_eval_dir()
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _require_token(authorization: Optional[str]) -> str:
    """
    Extract a Bearer token from an Authorization header.
    Raises HTTP 401 if the header is missing or not in Bearer format.
    The token is passed through to the Graph API, no local validation is done.
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    return authorization.split(" ", 1)[1].strip()


def _extract_eids_from_subjects(subjects: List[str]) -> List[str]:
    """
    Extract dataset email IDs (e.g. E001, E042) from a list of subject strings.
    Used during evaluation to identify which ground-truth emails were retrieved.
    Preserves order of first occurrence and removes duplicates.
    """
    found = []
    for s in subjects:
        m = EID_RE.search(s or "")
        if m:
            found.append(m.group(0).upper())

    out = []
    seen = set()
    for eid in found:
        if eid not in seen:
            seen.add(eid)
            out.append(eid)
    return out


def _looks_like_refusal(answer: str) -> bool:
    """
    Heuristically detect whether the LLM's answer is a refusal.
    Used in evaluation logging to compute refusal rate as a separate
    metric from retrieval failure.
    """
    a = (answer or "").lower()
    return ("i don't know" in a) or ("not contained" in a) or ("based on the indexed emails" in a)


class IngestRequest(BaseModel):
    """Request body for the /ingest endpoint."""
    folder_id: Optional[str] = None        # source folder ID (display only)
    message_ids: List[str]                  # Graph API message IDs to index
    ingestion_id: Optional[str] = None      # optional stable ID for this run
    ingestion_label: Optional[str] = None   # optional human-readable label
    ingest_mode: Optional[str] = None       # ALL, RECENT, or SPECIFIC


class QueryRequest(BaseModel):
    """Request body for the /query endpoint."""
    query_id: Optional[str] = None  # optional stable ID for evaluation e.g. Q001
    question: str                   # the user's natural language question
    n_results: int = 6              # number of emails to retrieve as context


class ClearRequest(BaseModel):
    """Request body for the /clear endpoint, no parameters required."""
    pass


class ClearIngestionRequest(BaseModel):
    """Request body for the /index/clear_ingestion endpoint."""
    ingestion_id: str  # ID of the ingestion run to remove


@app.get("/health")
def health():
    """
    Simple health check so the frontend can confirm the backend is running
    before attempting any indexing or query operations.
    """
    return {"status": "ok"}


@app.get("/index/status")
def index_status():
    """
    Return the total number of indexed emails and the last indexing timestamp.
    Used by the frontend to decide whether to enable the chat feature.
    """
    return get_index_status()


@app.get("/index/ingestions")
def index_ingestions(limit: int = 50):
    """Return recent ingestion runs for the index management history screen."""
    return list_ingestions(limit=limit)


@app.post("/index/clear_ingestion")
def index_clear_ingestion(req: ClearIngestionRequest):
    """
    Remove all emails from a specific ingestion run without clearing the whole index.
    Lets the user selectively undo a batch of indexed emails.
    """
    if not req.ingestion_id:
        raise HTTPException(status_code=400, detail="ingestion_id is required")
    return clear_ingestion(req.ingestion_id)


@app.get("/graph/folders")
def graph_folders(Authorization: Optional[str] = Header(default=None)):
    """
    Fetch the signed-in user's mail folders from the Graph API.
    Used to populate the folder picker in the email selection screen.
    """
    token = _require_token(Authorization)
    return {"folders": list_folders(token)}


@app.get("/graph/messages")
def graph_messages(folder_id: str, top: int = 25, Authorization: Optional[str] = Header(default=None)):
    """Fetch a page of messages from a specific mail folder, ordered newest first."""
    token = _require_token(Authorization)
    return list_messages(token, folder_id=folder_id, top=top)


@app.get("/graph/messages_page")
def graph_messages_page(
    folder_id: Optional[str] = None,
    top: int = 25,
    next_link: Optional[str] = None,
    Authorization: Optional[str] = Header(default=None),
):
    """
    Fetch a paginated page of messages with cursor-based pagination support.
    Accepts either a folder_id to start fresh or a next_link from a previous
    response. The next_link is validated against graph.microsoft.com to
    prevent SSRF attacks.
    """
    token = _require_token(Authorization)
    try:
        return list_messages_page(token, folder_id=folder_id, top=top, next_link=next_link)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/graph/message_link")
def graph_message_link(message_id: str, Authorization: Optional[str] = Header(default=None)):
    """
    Fetch a fresh webLink for a specific message.
    Called when the user clicks open on a source email in the chat UI, stored
    links can go stale after emails are moved so a current one is fetched each time.
    """
    token = _require_token(Authorization)
    if not message_id:
        raise HTTPException(status_code=400, detail="message_id is required")
    try:
        link = get_message_weblink(token, message_id)
        return {"message_id": message_id, "weblink": link}
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/ingest")
def ingest(req: IngestRequest, Authorization: Optional[str] = Header(default=None)):
    """
    Fetch emails from the Graph API and index them into the local RAG pipeline.

    Fetches full email content for the requested message IDs, runs the
    ingestion pipeline (chunking, embedding, storing), then logs timing
    stats for dissertation evaluation analysis.
    """
    token = _require_token(Authorization)
    if not req.message_ids:
        raise HTTPException(status_code=400, detail="message_ids is required")

    t0 = time.perf_counter()

    # fetch full email content from the Graph API
    messages = get_messages_by_ids(token, req.message_ids)

    # run the local ingestion pipeline
    timings = ingest_messages(
        messages,
        folder_id=req.folder_id,
        ingestion_id=req.ingestion_id,
        ingestion_label=req.ingestion_label,
        ingest_mode=req.ingest_mode,
        log_timings=False,
    )

    total_ms = (time.perf_counter() - t0) * 1000.0
    timings["endpoint_total_ms"] = round(total_ms, 2)

    ingested_count = int(timings.get("ingested_count") or 0)
    throughput_eps = 0.0
    if total_ms > 0 and ingested_count > 0:
        throughput_eps = ingested_count / (total_ms / 1000.0)
    timings["throughput_eps"] = round(throughput_eps, 4)

    with open("latency_log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "event": "ingest",
            "timestamp": _now_iso(),
            "ingestion_id": timings.get("ingestion_id"),
            "label": req.ingestion_label,
            "mode": req.ingest_mode,
            "email_count": ingested_count,
            "endpoint_total_ms": timings.get("endpoint_total_ms"),
            "throughput_eps": timings.get("throughput_eps"),
            "sqlite_upsert_ms": timings.get("sqlite_upsert_ms"),
            "embedding_ms": timings.get("embedding_ms"),
            "chroma_upsert_ms": timings.get("chroma_upsert_ms"),
            "chunk_count": timings.get("chunk_count"),
        }, ensure_ascii=False) + "\n")

    # also write to the evaluation-specific ingestion log
    _append_jsonl(EVAL_LOG_INGEST, {
        "event": "ingest",
        "timestamp": _now_iso(),
        "ingestion_id": timings.get("ingestion_id"),
        "label": req.ingestion_label,
        "mode": req.ingest_mode,
        "email_count": ingested_count,
        "endpoint_total_ms": timings.get("endpoint_total_ms"),
        "throughput_eps": timings.get("throughput_eps"),
        "sqlite_upsert_ms": timings.get("sqlite_upsert_ms"),
        "embedding_ms": timings.get("embedding_ms"),
        "chroma_upsert_ms": timings.get("chroma_upsert_ms"),
    })

    return {"ok": True, "timings": timings}


def build_prompt(question: str, results: List[Dict[str, Any]]) -> str:
    """
    Build a RAG prompt for the LLM from the user's question and retrieved emails.

    Instructs the model to answer using only the provided sources and to cite
    them inline using [1], [2] notation. The explicit instruction to say
    "I don't know" when the answer can't be inferred from the sources is
    intended to reduce hallucination.
    """
    sources = []
    for i, r in enumerate(results, start=1):
        sources.append(
            f"[{i}] Subject: {r['subject']}\nFrom: {r['sender']}\n"
            f"Received: {r['received_dt']}\nLink: {r['weblink']}\n\n{r['content']}"
        )

    return (
        "You are an email assistant. Answer the question using ONLY the SOURCES below.\n"
        "Rules:\n"
        "- Base your answer strictly on the provided sources. Do not use outside knowledge.\n"
        "- Cite sources inline using [1], [2], etc. Every claim must have a citation.\n"
        "- If sources contain conflicting information, note the conflict and cite both sources.\n"
        "- If the answer cannot be reasonably inferred from the sources, state that the available emails do not contain sufficient information to answer the question.\n"
        "- Answer concisely in 2-5 sentences unless the question requires more detail.\n\n"
        "SOURCES:\n" + "\n\n".join(sources) + "\n\n"
        "QUESTION:\n" + question + "\n\n"
        "ANSWER:\n")


@app.post("/query")
def query(req: QueryRequest):
    """
    Answer a natural language question using the local RAG pipeline.

    Retrieves the most relevant emails, builds a prompt, generates an answer
    with the local Ollama LLM, and returns the answer with source citations.
    The full query event is logged for dissertation evaluation analysis.
    """
    run_id = f"q_{uuid.uuid4().hex}"
    t0 = time.perf_counter()
    ok = True

    try:
        results, t_retr = search_emails(req.question, n_results=req.n_results, log_timings=True)
    except Exception:
        ok = False
        results, t_retr = [], {"error": "search_failed", "timestamp": _now_iso()}

    # if nothing was retrieved, return a deterministic refusal rather than
    # passing an empty context to the LLM limit hallucination
    if not results:
        answer = "I don't know based on the indexed emails."
        total_ms = (time.perf_counter() - t0) * 1000.0
        timings = {**t_retr, "endpoint_total_ms": round(total_ms, 2)}

        _append_jsonl(EVAL_LOG_QUERIES, {
            "event": "query",
            "run_id": run_id,
            "timestamp": _now_iso(),
            "query_id": (req.query_id.strip() if isinstance(req.query_id, str) else None),
            "query_text": req.question,
            "k": int(req.n_results or 6),
            "internal_k": t_retr.get("internal_k"),
            "return_k": t_retr.get("return_k"),
            "retrieved_eids": [],
            "retrieved_subjects": [],
            "ok": int(ok),
            "refusal": int(_looks_like_refusal(answer)),
            "endpoint_total_ms": timings.get("endpoint_total_ms"),
            "embedding_query_ms": timings.get("embedding_query_ms"),
            "vector_search_ms": timings.get("vector_search_ms"),
            "rerank_ms": timings.get("rerank_ms"),
            "cross_encoder_enabled": timings.get("cross_encoder_enabled"),
            "rerank_top_chunks": timings.get("rerank_top_chunks"),
            "llm_inference_ms": None,
        })

        return {"query_id": req.query_id, "answer": answer, "sources": [], "timings": timings}

    prompt = build_prompt(req.question, results)
    answer, t_llm = generate(prompt, max_tokens=220, log_timings=True)

    # build source list with only the fields the frontend needs for display
    sources = [{
        "message_id": r["message_id"],
        "weblink": r["weblink"],
        "subject": r["subject"],
        "sender": r["sender"],
        "received_dt": r["received_dt"],
        "snippet": r["snippet"],
        "score": r.get("score"),
    } for r in results]

    total_ms = (time.perf_counter() - t0) * 1000.0
    timings = {**t_retr, **t_llm, "endpoint_total_ms": round(total_ms, 2)}

    retrieved_subjects = [(s.get("subject") or "").strip() for s in sources if (s.get("subject") or "").strip()]
    retrieved_eids = _extract_eids_from_subjects(retrieved_subjects)

    # log the full query event for dissertation evaluation analysis
    _append_jsonl(EVAL_LOG_QUERIES, {
        "event": "query",
        "run_id": run_id,
        "timestamp": _now_iso(),
        "query_id": (req.query_id.strip() if isinstance(req.query_id, str) else None),
        "query_text": req.question,
        "k": int(req.n_results or 6),
        "internal_k": t_retr.get("internal_k"),
        "return_k": t_retr.get("return_k"),
        "retrieved_eids": retrieved_eids,
        "retrieved_subjects": retrieved_subjects,
        "ok": int(ok),
        "refusal": int(_looks_like_refusal(answer)),
        "endpoint_total_ms": timings.get("endpoint_total_ms"),
        "embedding_query_ms": timings.get("embedding_query_ms"),
        "vector_search_ms": timings.get("vector_search_ms"),
        "rerank_ms": timings.get("rerank_ms"),
        "cross_encoder_enabled": timings.get("cross_encoder_enabled"),
        "rerank_top_chunks": timings.get("rerank_top_chunks"),
        "llm_inference_ms": timings.get("llm_inference_ms"),
    })

    return {"query_id": req.query_id, "answer": answer, "sources": sources, "timings": timings}


@app.post("/clear")
def clear(req: ClearRequest):
    """Delete all indexed emails and reset the index entirely from the UI."""
    return clear_index()


@app.post("/eval_logs/clear")
def clear_eval_logs():
    """
    Delete the evaluation JSONL log files between experiment runs.
    Only removes the logs, the email index itself is unaffected.
    """
    _ensure_eval_dir()
    for p in [EVAL_LOG_QUERIES, EVAL_LOG_INGEST]:
        try:
            if os.path.exists(p):
                os.remove(p)
        except Exception:
            pass
    return {"cleared": True, "timestamp": _now_iso(), "dir": os.path.abspath(EVAL_LOG_DIR)}


# serve the built frontend from backend/web if it exists, mounted last so
# API routes take priority
WEB_DIR = os.path.join(os.path.dirname(__file__), "web")
if os.path.isdir(WEB_DIR):
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")