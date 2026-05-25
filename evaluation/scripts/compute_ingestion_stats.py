"""
compute_ingestion_stats.py

The file reads latency_log.jsonl and computes ingestion timing statistics across multiple 50-email ingestion runs.
Aggregates per-batch log entries into per-run totals, then computes mean and standard deviation across runs for total time,
embedding time, SQLite upsert time, ChromaDB upsert time, throughput and chunk count.

Reads:
latency_log.jsonl (project root)

Writes:
evaluation/derived_metrics/ingestion_summary.csv

Usage:
python evaluation/scripts/compute_ingestion_stats.py

The log file should contain exactly 5 full ingestion runs of 50 emails each.
To get clean data: delete latency_log.jsonl, clear the index via the add-in,
ingest all 50 synthetic emails, then repeat the clear and ingest cycle 5 times
before running this script.
"""

import csv
import json
import sys
from pathlib import Path
from collections import defaultdict
from typing import List, Dict, Any

import numpy as np


SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
REPO_ROOT = EVAL_DIR.parent
DERIVED_DIR = EVAL_DIR / "derived_metrics"

LOG_PATH = REPO_ROOT / "latency_log.jsonl"
OUTPUT_CSV = DERIVED_DIR / "ingestion_summary.csv"

EXPECTED_EMAILS_PER_RUN = 50


def load_ingestion_entries(log_path: Path) -> List[Dict[str, Any]]:
    """Load all ingest event entries from latency_log.jsonl."""
    if not log_path.exists():
        print(f"log file not found: {log_path}")
        sys.exit(1)

    entries = []
    with open(log_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if obj.get("event") == "ingest":
                    entries.append(obj)
            except json.JSONDecodeError:
                continue

    return entries


def aggregate_runs(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Aggregate per-batch log entries into per-run totals. Groups by ingestion_id, each unique ID is one full run. Timing fields
    are summed across all batches to get the total for the full 50-email run.
    """
    runs: Dict[str, Dict[str, Any]] = defaultdict(lambda: {
        "ingestion_id": "",
        "timestamp": "",
        "email_count": 0,
        "chunk_count": 0,
        "endpoint_total_ms": 0.0,
        "embedding_ms": 0.0,
        "sqlite_upsert_ms": 0.0,
        "chroma_upsert_ms": 0.0,
        "batch_count": 0,
    })

    for entry in entries:
        iid = entry.get("ingestion_id", "unknown")
        r = runs[iid]

        r["ingestion_id"] = iid
        r["email_count"] += int(entry.get("email_count") or 0)
        r["chunk_count"] += int(entry.get("chunk_count") or 0)
        r["endpoint_total_ms"] += float(entry.get("endpoint_total_ms") or 0)
        r["embedding_ms"] += float(entry.get("embedding_ms") or 0)
        r["sqlite_upsert_ms"] += float(entry.get("sqlite_upsert_ms") or 0)
        r["chroma_upsert_ms"] += float(entry.get("chroma_upsert_ms") or 0)
        r["batch_count"] += 1

        # keep earliest timestamp for ordering
        ts = entry.get("timestamp", "")
        if not r["timestamp"] or ts < r["timestamp"]:
            r["timestamp"] = ts

    run_list = sorted(runs.values(), key=lambda x: x["timestamp"])
    for r in run_list:
        total_s = r["endpoint_total_ms"] / 1000.0
        r["throughput_eps"] = round(r["email_count"] / total_s if total_s > 0 else 0, 3)
        for field in ["endpoint_total_ms", "embedding_ms", "sqlite_upsert_ms", "chroma_upsert_ms"]:
            r[field] = round(r[field], 2)

    return run_list


def main():
    DERIVED_DIR.mkdir(parents=True, exist_ok=True)

    print(f"loading log: {LOG_PATH}")
    entries = load_ingestion_entries(LOG_PATH)
    print(f"{len(entries)} ingestion batch entries found")

    if not entries:
        print("no ingestion entries found in log, check latency_log.jsonl contains ingest events")
        sys.exit(1)

    runs = aggregate_runs(entries)
    print(f"{len(runs)} ingestion runs aggregated\n")

    for i, r in enumerate(runs, 1):
        if r["email_count"] != EXPECTED_EMAILS_PER_RUN:
            print(f"run {i} has {r['email_count']} emails, expected {EXPECTED_EMAILS_PER_RUN}")

    full_runs = [r for r in runs if r["email_count"] == EXPECTED_EMAILS_PER_RUN]

    if not full_runs:
        print(f"no complete runs of {EXPECTED_EMAILS_PER_RUN} emails found, showing all runs\n")
        full_runs = runs

    print(f"{'run':<5} {'emails':>7} {'chunks':>7} {'total ms':>10} {'embed ms':>10} {'sqlite ms':>10} {'chroma ms':>10} {'eps':>8}")
    print("-" * 72)
    for i, r in enumerate(full_runs, 1):
        print(
            f"{i:<5} {r['email_count']:>7} {r['chunk_count']:>7} "
            f"{r['endpoint_total_ms']:>10.1f} {r['embedding_ms']:>10.1f} "
            f"{r['sqlite_upsert_ms']:>10.1f} {r['chroma_upsert_ms']:>10.1f} "
            f"{r['throughput_eps']:>8.3f}"
        )

    n = len(full_runs)
    fields = ["endpoint_total_ms", "embedding_ms", "sqlite_upsert_ms",
              "chroma_upsert_ms", "throughput_eps", "chunk_count"]

    stats = {}
    for field in fields:
        vals = [r[field] for r in full_runs]
        stats[field] = {
            "mean": round(float(np.mean(vals)), 2),
            "std": round(float(np.std(vals)), 2),
            "min": round(float(np.min(vals)), 2),
            "max": round(float(np.max(vals)), 2),
        }

    print(f"\nsummary across {n} runs")
    print("-" * 65)
    print(f"{'metric':<25} {'mean':>10} {'std':>10} {'min':>8} {'max':>8}")
    print("-" * 65)
    print(f"{'total time (ms)':<25} {stats['endpoint_total_ms']['mean']:>10.1f} {stats['endpoint_total_ms']['std']:>10.1f} {stats['endpoint_total_ms']['min']:>8.1f} {stats['endpoint_total_ms']['max']:>8.1f}")
    print(f"{'embedding (ms)':<25} {stats['embedding_ms']['mean']:>10.1f} {stats['embedding_ms']['std']:>10.1f} {stats['embedding_ms']['min']:>8.1f} {stats['embedding_ms']['max']:>8.1f}")
    print(f"{'sqlite upsert (ms)':<25} {stats['sqlite_upsert_ms']['mean']:>10.1f} {stats['sqlite_upsert_ms']['std']:>10.1f} {stats['sqlite_upsert_ms']['min']:>8.1f} {stats['sqlite_upsert_ms']['max']:>8.1f}")
    print(f"{'chromadb upsert (ms)':<25} {stats['chroma_upsert_ms']['mean']:>10.1f} {stats['chroma_upsert_ms']['std']:>10.1f} {stats['chroma_upsert_ms']['min']:>8.1f} {stats['chroma_upsert_ms']['max']:>8.1f}")
    print(f"{'throughput (emails/s)':<25} {stats['throughput_eps']['mean']:>10.3f} {stats['throughput_eps']['std']:>10.3f} {stats['throughput_eps']['min']:>8.3f} {stats['throughput_eps']['max']:>8.3f}")
    print(f"{'chunks created':<25} {stats['chunk_count']['mean']:>10.1f} {stats['chunk_count']['std']:>10.1f} {stats['chunk_count']['min']:>8.1f} {stats['chunk_count']['max']:>8.1f}")

    csv_rows = []
    for i, r in enumerate(full_runs, 1):
        csv_rows.append({
            "run": i,
            "ingestion_id": r["ingestion_id"],
            "timestamp": r["timestamp"],
            "email_count": r["email_count"],
            "chunk_count": r["chunk_count"],
            "endpoint_total_ms": r["endpoint_total_ms"],
            "embedding_ms": r["embedding_ms"],
            "sqlite_upsert_ms": r["sqlite_upsert_ms"],
            "chroma_upsert_ms": r["chroma_upsert_ms"],
            "throughput_eps": r["throughput_eps"],
        })

    csv_rows.append({
        "run": "MEAN", "ingestion_id": "", "timestamp": "",
        "email_count": EXPECTED_EMAILS_PER_RUN,
        "chunk_count": stats["chunk_count"]["mean"],
        "endpoint_total_ms": stats["endpoint_total_ms"]["mean"],
        "embedding_ms": stats["embedding_ms"]["mean"],
        "sqlite_upsert_ms": stats["sqlite_upsert_ms"]["mean"],
        "chroma_upsert_ms": stats["chroma_upsert_ms"]["mean"],
        "throughput_eps": stats["throughput_eps"]["mean"],
    })
    csv_rows.append({
        "run": "STD", "ingestion_id": "", "timestamp": "", "email_count": "",
        "chunk_count": stats["chunk_count"]["std"],
        "endpoint_total_ms": stats["endpoint_total_ms"]["std"],
        "embedding_ms": stats["embedding_ms"]["std"],
        "sqlite_upsert_ms": stats["sqlite_upsert_ms"]["std"],
        "chroma_upsert_ms": stats["chroma_upsert_ms"]["std"],
        "throughput_eps": stats["throughput_eps"]["std"],
    })

    fields_csv = [
        "run", "ingestion_id", "timestamp", "email_count", "chunk_count",
        "endpoint_total_ms", "embedding_ms", "sqlite_upsert_ms",
        "chroma_upsert_ms", "throughput_eps",
    ]
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields_csv)
        writer.writeheader()
        writer.writerows(csv_rows)

    print(f"\nwritten to {OUTPUT_CSV}")


if __name__ == "__main__":
    main()