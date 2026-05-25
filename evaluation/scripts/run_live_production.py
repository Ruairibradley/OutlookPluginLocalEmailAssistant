"""
run_live_production.py

This runs the synthetic query set through the full production RAG pipeline and records the live behaviour of the system (hybrid set up).
Calls the same HTTPS /query endpoint used in the Outlook plugin, so this measure the deployed system rather than the isolated
evaluation indexes. Synthetic emails E001-E050 must already be ingestd via the plugin interface before running (relies on chromadb index).

Per query it records: generated answer, retrieved source subjects and EIDs, refusal detection result, backend timing fields,
wall-clock request time, and CPU / memory use for the backend and Ollama processes.

There is a short warm up stage run before measurement starts to avoid counting the start-up cost of model loading as part of the
first evaluated query.

Reads:
evaluation/core_data/synthetic_queries_w_gt.csv

Writes:
evaluation/runs/live/live_answers.csv
evaluation/runs/live/live_latency_summary.csv
evaluation/runs/live/live_log.jsonl

Usage:
python evaluation/scripts/run_live_production.py
python evaluation/scripts/run_live_production.py --dry-run
python evaluation/scripts/run_live_production.py --start-from Q020

Prerequisites:
Backend running on https://127.0.0.1:8443, Ollama running,
and synthetic emails E001-E050 ingested through the add-in.
"""

import argparse
import csv
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np


try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False
    print("psutil not installed, CPU and memory metrics will be recorded as 0")
    print("install with: pip install psutil")


SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
CORE_DATA = EVAL_DIR / "core_data"
RUNS_DIR = EVAL_DIR / "runs"
LIVE_DIR = RUNS_DIR / "live"
LOGS_DIR = EVAL_DIR / "logs"

QUERY_FILE = CORE_DATA / "synthetic_queries_w_gt.csv"
ANSWERS_CSV = LIVE_DIR / "live_answers.csv"
LATENCY_CSV = LIVE_DIR / "live_latency_summary.csv"
LIVE_LOG = LIVE_DIR / "live_log.jsonl"

BACKEND_URL = "https://127.0.0.1:8443"
QUERY_URL = f"{BACKEND_URL}/query"
HEALTH_URL = f"{BACKEND_URL}/health"

N_RESULTS = 4
DELAY_S = 0.5

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

EID_RE = re.compile(r"\bE\d{3}\b", flags=re.IGNORECASE)

# these are the common refusal patterns identified in evaluation / experimentation.
REFUSAL_PATTERNS = [
    re.compile(
        r"\b(i\s+(do\s+not|don'?t)\s+know|i\s+am\s+(not\s+)?(unable|not\s+able))\b", re.I,
    ),
    re.compile(
        r"\b(cannot|can'?t|unable\s+to|not\s+possible\s+to)\s+"
        r"(\w+\s+){0,3}"
        r"(infer|determine|answer|conclude|ascertain|establish|find|provide|verify|confirm)\b",
        re.I,
    ),
    re.compile(
        r"\b(sources?|emails?|documents?|context|provided\s+\w+)\s+"
        r"(do\s+not|don'?t|does\s+not|doesn'?t)\s+"
        r"(contain|provide|mention|specify|include|cover|address)\b",
        re.I,
    ),
    re.compile(
        r"\bno\s+(specific|sufficient|relevant|enough|explicit|direct|clear)\s+"
        r"(information|mention|details?|evidence|reference|data|indication)\b",
        re.I,
    ),
    re.compile(
        r"\b(insufficient|not\s+sufficient|inadequate)\s+"
        r"(information|context|details?|evidence|data)\b",
        re.I,
    ),
    re.compile(r"\bnot\s+enough\s+(information|context|details?|evidence|data)\b", re.I),
    re.compile(r"\bbased\s+on\s+the\s+indexed\s+emails\b", re.I),
    re.compile(
        r"\b(available|provided|given)\s+"
        r"(emails?|sources?|context|information)\s+"
        r"(do\s+not|does\s+not|don'?t|doesn'?t)\b",
        re.I,
    ),
    re.compile(r"\bnot\s+contained\b", re.I),
]

_PROC_CACHE: Dict[int, Any] = {}


def extract_eids_from_subjects(subjects: List[str]) -> List[str]:
    """
    Extract synthetic corpus email IDs from retrieved source subjects.

    The backend returns Graph message IDs which aren't useful for comparison
    against ground truth. The EID is embedded in the synthetic subject line by design for extracting and evaluation,
    e.g. "E001 - Fire alarm update".
    """
    eids: List[str] = []
    seen = set()
    for subject in subjects:
        match = EID_RE.search(subject or "")
        if match:
            eid = match.group(0).upper()
            if eid not in seen:
                seen.add(eid)
                eids.append(eid)
    return eids


def is_refusal(answer: str) -> bool:
    """Check whether an answer looks like a refusal. Empty answers count as refusals."""
    if not answer:
        return True
    return any(pattern.search(answer) for pattern in REFUSAL_PATTERNS)


def http_post(url: str, payload: Dict[str, Any], timeout: int = 120) -> Dict[str, Any]:
    """
    Send a JSON POST and return the parsed response. Uses urllib to avoid a requests dependency.
    """
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, context=SSL_CTX, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"connection error: {exc.reason}") from exc


def http_get(url: str, timeout: int = 10) -> Dict[str, Any]:
    """Send a JSON GET request and return the parsed response."""
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, context=SSL_CTX, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"GET failed: {exc}") from exc


def check_backend() -> bool:
    """Return True if the backend health endpoint is reachable."""
    try:
        return http_get(HEALTH_URL, timeout=5).get("status") == "ok"
    except Exception:
        return False


def load_queries() -> List[Dict[str, Any]]:
    """Load the synthetic queries and their ground-truth email IDs."""
    if not QUERY_FILE.exists():
        print(f"query file not found: {QUERY_FILE}")
        sys.exit(1)
    queries = []
    with open(QUERY_FILE, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            queries.append({
                "query_id": row["query_id"],
                "query_text": row["query_text"],
                "ground_truth_eids": row["ground_truth_eids"],
                "cardinality": int(row["cardinality"]),
            })
    return queries


def _find_target_processes() -> List[Any]:
    """
    Find backend and Ollama processes for resource monitoring. Handles are cached so psutil can compute CPU deltas between calls. Each
    new process is primed with a baseline cpu_percent call when first found since the first call always returns 0.
    """
    if not PSUTIL_AVAILABLE:
        return []

    targets = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (proc.info["name"] or "").lower()
            cmdline = " ".join(proc.info["cmdline"] or []).lower()

            is_backend = "uvicorn" in cmdline and ("backend.main" in cmdline or "main:app" in cmdline)
            is_ollama = "ollama" in name

            if is_backend or is_ollama:
                pid = proc.info["pid"]
                if pid not in _PROC_CACHE:
                    _PROC_CACHE[pid] = psutil.Process(pid)
                    try:
                        _PROC_CACHE[pid].cpu_percent(interval=None)  # baseline prime
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        _PROC_CACHE.pop(pid, None)
                        continue
                targets.append(_PROC_CACHE[pid])

        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    return targets


def get_process_stats() -> Dict[str, float]:
    """
    Measure CPU and RSS memory for the backend and Ollama processes. CPU follows psutil's per-core convention so two full cores reports ~200%.
    """
    zero = {
        "backend_cpu_percent": 0.0, "backend_memory_mb": 0.0,
        "ollama_cpu_percent": 0.0, "ollama_memory_mb": 0.0,
        "addin_cpu_percent": 0.0, "addin_memory_mb": 0.0,
    }
    if not PSUTIL_AVAILABLE:
        return zero

    targets = _find_target_processes()
    backend_cpu = backend_mem = ollama_cpu = ollama_mem = 0.0

    for proc in targets:
        try:
            name = proc.name().lower()
            cpu = proc.cpu_percent(interval=None)
            memory_mb = proc.memory_info().rss / (1024 * 1024)
            if "ollama" in name:
                ollama_cpu += cpu
                ollama_mem += memory_mb
            else:
                backend_cpu += cpu
                backend_mem += memory_mb
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            _PROC_CACHE.pop(proc.pid, None)
            continue

    return {
        "backend_cpu_percent": round(backend_cpu, 2),
        "backend_memory_mb": round(backend_mem, 2),
        "ollama_cpu_percent": round(ollama_cpu, 2),
        "ollama_memory_mb": round(ollama_mem, 2),
        "addin_cpu_percent": round(backend_cpu + ollama_cpu, 2),
        "addin_memory_mb": round(backend_mem + ollama_mem, 2),
    }


def run_live_production(dry_run: bool = False, start_from: Optional[str] = None) -> None:
    """
    Run the production backend over the synthetic query set and record results. Each query is sent to the live /query endpoint.
    Response, timings, retrieved sources, refusal status and process resource usage are written after each
    query so an interrupted run still leaves a usable partial record.
    """
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    print(f"backend: {BACKEND_URL}")
    print(f"queries: {QUERY_FILE.name}")
    print(f"output:  {LIVE_DIR}")
    if dry_run:
        print("mode: dry run, first 5 queries only")
    if start_from:
        print(f"resuming from {start_from}")
    print()

    print("checking backend...")
    if not check_backend():
        print("backend not reachable, start it first:")
        print("  python -m uvicorn backend.main:app --host 127.0.0.1 --port 8443 \\")
        print("    --ssl-keyfile backend/certs/localhost+2-key.pem \\")
        print("    --ssl-certfile backend/certs/localhost+2.pem")
        sys.exit(1)
    print("backend ok\n")

    queries = load_queries()
    print(f"loaded {len(queries)} queries")

    if start_from:
        start_idx = next((i for i, q in enumerate(queries) if q["query_id"] == start_from), 0)
        queries = queries[start_idx:]
        print(f"resuming from {start_from}, {len(queries)} queries remaining")

    if dry_run:
        queries = queries[:5]
        print(f"dry run: {len(queries)} queries")

    print()
    print("warming up (2 throwaway queries)...")
    for i in range(2):
        warm_start = time.perf_counter()
        try:
            http_post(QUERY_URL, {"query_id": None, "question": "warmup query", "n_results": N_RESULTS}, timeout=180)
            warm_ms = round((time.perf_counter() - warm_start) * 1000, 0)
            print(f"warmup {i + 1}: {warm_ms:.0f} ms")
        except RuntimeError as exc:
            print(f"warmup {i + 1} failed: {exc}")

    # prime psutil after Ollama has had time to spawn its worker process
    # so the first measured query gets a real CPU delta rather than 0
    get_process_stats()
    tracked = [proc.name() for proc in _PROC_CACHE.values()]
    print(f"tracking {len(_PROC_CACHE)} processes: {tracked}")
    if PSUTIL_AVAILABLE and not tracked:
        print("no backend or Ollama processes found, CPU/memory will be 0")

    time.sleep(0.5)

    print()
    print(f"running {len(queries)} queries\n")
    print(f"{'query':<6} {'ms':>6} {'llm ms':>7} {'refusal':>8}  {'eids':<22}  answer preview")

    results = []
    failed = []
    refusal_ids = []

    for q in queries:
        query_id = q["query_id"]
        query_text = q["query_text"]
        start_time = time.perf_counter()

        try:
            response = http_post(
                QUERY_URL,
                {"query_id": query_id, "question": query_text, "n_results": N_RESULTS},
                timeout=180,
            )
        except RuntimeError as exc:
            print(f"{query_id:<6} failed: {exc}")
            failed.append(query_id)
            time.sleep(DELAY_S)
            continue

        wall_ms = round((time.perf_counter() - start_time) * 1000, 2)

        # read CPU delta accumulated during the request that just completed
        proc_stats = get_process_stats()

        answer = response.get("answer") or ""
        sources = response.get("sources") or []
        timings = response.get("timings") or {}

        endpoint_ms = timings.get("endpoint_total_ms") or wall_ms
        embedding_ms = timings.get("embedding_query_ms") or 0
        vector_ms = timings.get("vector_search_ms") or 0
        rerank_ms = timings.get("rerank_ms") or 0
        llm_ms = timings.get("llm_inference_ms") or 0
        bm25_ms = timings.get("bm25_ms") or 0

        retrieved_subjects = [(source.get("subject") or "").strip() for source in sources]
        retrieved_eids = extract_eids_from_subjects(retrieved_subjects)
        refusal = is_refusal(answer)

        if refusal:
            refusal_ids.append(query_id)

        preview = answer.replace("\n", " ")[:50]
        refusal_text = "yes" if refusal else "no"
        eids_preview = ",".join(retrieved_eids) if retrieved_eids else "-"

        print(
            f"{query_id:<6} {endpoint_ms:>6.0f} {llm_ms:>7.0f} "
            f"{refusal_text:>8}  {eids_preview:<22}  {preview}"
        )

        result_row = {
            "query_id": query_id,
            "query_text": query_text,
            "ground_truth_eids": q["ground_truth_eids"],
            "cardinality": q["cardinality"],
            "answer": answer,
            "retrieved_eids": "|".join(retrieved_eids),
            "retrieved_subjects": "|".join(retrieved_subjects),
            "refusal": int(refusal),
            "endpoint_total_ms": endpoint_ms,
            "embedding_ms": embedding_ms,
            "vector_search_ms": vector_ms,
            "rerank_ms": rerank_ms,
            "llm_inference_ms": llm_ms,
            "bm25_ms": bm25_ms,
            "wall_ms": wall_ms,
            "backend_cpu_percent": proc_stats["backend_cpu_percent"],
            "backend_memory_mb": proc_stats["backend_memory_mb"],
            "ollama_cpu_percent": proc_stats["ollama_cpu_percent"],
            "ollama_memory_mb": proc_stats["ollama_memory_mb"],
            "addin_cpu_percent": proc_stats["addin_cpu_percent"],
            "addin_memory_mb": proc_stats["addin_memory_mb"],
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        results.append(result_row)

        log_entry = {
            "event": "live_query",
            "query_id": query_id,
            "query_text": query_text,
            "ground_truth_eids": q["ground_truth_eids"],
            "cardinality": q["cardinality"],
            "answer": answer,
            "retrieved_eids": retrieved_eids,
            "retrieved_subjects": retrieved_subjects,
            "refusal": int(refusal),
            "endpoint_total_ms": endpoint_ms,
            "embedding_ms": embedding_ms,
            "vector_search_ms": vector_ms,
            "rerank_ms": rerank_ms,
            "llm_inference_ms": llm_ms,
            "bm25_ms": bm25_ms,
            "wall_ms": wall_ms,
            **proc_stats,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }

        # write immediately so interrupted runs leave a usable partial record
        with open(LIVE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

        time.sleep(DELAY_S)

    answer_fields = [
        "query_id", "query_text", "ground_truth_eids", "cardinality",
        "answer", "retrieved_eids", "retrieved_subjects", "refusal",
        "endpoint_total_ms", "embedding_ms", "vector_search_ms", "rerank_ms",
        "llm_inference_ms", "bm25_ms", "wall_ms",
        "backend_cpu_percent", "backend_memory_mb",
        "ollama_cpu_percent", "ollama_memory_mb",
        "addin_cpu_percent", "addin_memory_mb", "timestamp",
    ]

    with open(ANSWERS_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=answer_fields)
        writer.writeheader()
        writer.writerows(results)

    if results:
        endpoints = [r["endpoint_total_ms"] for r in results]
        embeddings = [r["embedding_ms"] for r in results]
        vectors = [r["vector_search_ms"] for r in results]
        reranks = [r["rerank_ms"] for r in results]
        llms = [r["llm_inference_ms"] for r in results if r["llm_inference_ms"] > 0]
        backend_cpus = [r["backend_cpu_percent"] for r in results]
        backend_mems = [r["backend_memory_mb"] for r in results]
        ollama_cpus = [r["ollama_cpu_percent"] for r in results]
        ollama_mems = [r["ollama_memory_mb"] for r in results]
        addin_cpus = [r["addin_cpu_percent"] for r in results]
        addin_mems = [r["addin_memory_mb"] for r in results]
        refusals = sum(r["refusal"] for r in results)

        latency_summary = {
            "n_queries": len(results),
            "n_failed": len(failed),
            "refusal_count": refusals,
            "refusal_rate": round(refusals / len(results), 4) if results else 0,
            "endpoint_mean_ms": round(float(np.mean(endpoints)), 2),
            "endpoint_median_ms": round(float(np.median(endpoints)), 2),
            "endpoint_p95_ms": round(float(np.percentile(endpoints, 95)), 2),
            "embedding_mean_ms": round(float(np.mean(embeddings)), 2),
            "vector_mean_ms": round(float(np.mean(vectors)), 2),
            "rerank_mean_ms": round(float(np.mean(reranks)), 2),
            "llm_mean_ms": round(float(np.mean(llms)), 2) if llms else 0,
            "backend_cpu_mean": round(float(np.mean(backend_cpus)), 2),
            "backend_cpu_peak": round(float(np.max(backend_cpus)), 2),
            "backend_mem_mean": round(float(np.mean(backend_mems)), 2),
            "backend_mem_peak": round(float(np.max(backend_mems)), 2),
            "ollama_cpu_mean": round(float(np.mean(ollama_cpus)), 2),
            "ollama_cpu_peak": round(float(np.max(ollama_cpus)), 2),
            "ollama_mem_mean": round(float(np.mean(ollama_mems)), 2),
            "ollama_mem_peak": round(float(np.max(ollama_mems)), 2),
            "addin_cpu_mean": round(float(np.mean(addin_cpus)), 2),
            "addin_cpu_peak": round(float(np.max(addin_cpus)), 2),
            "addin_mem_mean": round(float(np.mean(addin_mems)), 2),
            "addin_mem_peak": round(float(np.max(addin_mems)), 2),
        }

        with open(LATENCY_CSV, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(latency_summary.keys()))
            writer.writeheader()
            writer.writerow(latency_summary)

        s = latency_summary
        print()
        print(f"done: {len(results)} queries, {len(failed)} failed, {refusals} refusals ({refusals / len(results) * 100:.1f}%)")
        if refusal_ids:
            print(f"refusal ids: {', '.join(refusal_ids)}")

        print()
        print("latency (mean ms per query)")
        print(f"embedding: {s['embedding_mean_ms']:.1f}")
        print(f"vector search: {s['vector_mean_ms']:.1f}")
        print(f"rerank: {s['rerank_mean_ms']:.1f}")
        print(f"llm: {s['llm_mean_ms']:.1f}")
        print(f"end-to-end: {s['endpoint_mean_ms']:.1f} (p95 {s['endpoint_p95_ms']:.0f})")

        print()
        print("resource usage (add-in processes only, cpu is per-core)")
        print(f"backend cpu: {s['backend_cpu_mean']:.1f}% mean  {s['backend_cpu_peak']:.1f}% peak")
        print(f"backend mem: {s['backend_mem_mean']:.1f} MB mean  {s['backend_mem_peak']:.1f} MB peak")
        print(f"ollama cpu: {s['ollama_cpu_mean']:.1f}% mean  {s['ollama_cpu_peak']:.1f}% peak")
        print(f"ollama mem: {s['ollama_mem_mean']:.1f} MB mean  {s['ollama_mem_peak']:.1f} MB peak")
        print(f"addin cpu: {s['addin_cpu_mean']:.1f}% mean  {s['addin_cpu_peak']:.1f}% peak")
        print(f"addin mem: {s['addin_mem_mean']:.1f} MB mean  {s['addin_mem_peak']:.1f} MB peak")

        print()
        print(f"answers -> {ANSWERS_CSV}")
        print(f"latency -> {LATENCY_CSV}")
        print(f"log -> {LIVE_LOG}")

        if failed:
            print(f"\nfailed: {', '.join(failed)}")
            print("use --start-from to retry from a specific query")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run live production evaluation against the backend.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
prerequisites:
  backend running on https://127.0.0.1:8443
  ollama running
  synthetic emails E001-E050 ingested via the add-in

examples:
  python evaluation/scripts/run_live_production.py
  python evaluation/scripts/run_live_production.py --dry-run
  python evaluation/scripts/run_live_production.py --start-from Q020

run from the project root.
        """,
    )
    parser.add_argument("--dry-run", action="store_true", help="run only the first 5 queries")
    parser.add_argument("--start-from", type=str, default=None, metavar="QUERY_ID", help="resume from a specific query id e.g. Q020")
    args = parser.parse_args()
    run_live_production(dry_run=args.dry_run, start_from=args.start_from)


if __name__ == "__main__":
    main()