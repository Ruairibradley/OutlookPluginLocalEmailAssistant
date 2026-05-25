"""
compute_metrics.py

This file computes the retrieval evaluation metrics from the CSV files produced by run_retrieval.py, and writes summary files of results.
Evaluates each retrieval system on each corpus and reports results overall, broken down by number of ground-truth emails per query
(cardinality.

Metrics calculated:
Recall@1: proportion of relevant emails retrieved at rank 1
Recall@4: proportion of relevant emails retrieved in the top 4
MRR: mean reciprocal rank of the first relevant result
Hit@1: whether any relevant email appears at rank 1
Hit@4: whether any relevant email appears in the top 4
Precision@4: proportion of the top 4 results that are relevant

Reads:
evaluation/runs/<system>/<corpus>_results.csv

Writes:
evaluation/derived_metrics/metrics_summary.csv
evaluation/derived_metrics/metrics_by_cardinality.csv
evaluation/derived_metrics/per_query_metrics.csv
evaluation/derived_metrics/latency_summary.csv

Usage:
python evaluation/scripts/compute_metrics.py
python evaluation/scripts/compute_metrics.py --corpus synthetic
python evaluation/scripts/compute_metrics.py --corpus enron
python evaluation/scripts/compute_metrics.py --system dense
"""

import argparse
import csv
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np


SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
RUNS_DIR = EVAL_DIR / "runs"
DERIVED_DIR = EVAL_DIR / "derived_metrics"

SYSTEMS = ["bm25", "dense", "hybrid"]
CORPORA = ["synthetic", "enron"]


def parse_ground_truth(gt_str: str) -> List[str]:
    """Split stored ground-truth email IDs into a normalised list."""
    return [eid.strip().upper() for eid in gt_str.split(";") if eid.strip()]


def parse_retrieved(row: Dict[str, Any]) -> List[str]:
    """Extract retrieved email IDs from the fixed retrieved_1 to retrieved_4 columns."""
    retrieved = []
    for col in ["retrieved_1", "retrieved_2", "retrieved_3", "retrieved_4"]:
        value = (row.get(col) or "").strip().upper()
        if value:
            retrieved.append(value)
    return retrieved


def reciprocal_rank(ground_truth: List[str], retrieved: List[str]) -> float:
    """Return the reciprocal rank of the first relevant result, or 0 if none found."""
    for rank, item in enumerate(retrieved, start=1):
        if item in ground_truth:
            return 1.0 / rank
    return 0.0


def recall_at_k(ground_truth: List[str], retrieved: List[str], k: int) -> float:
    """
    Calculate Recall@k for one query.
    For single-source queries this is equivalent to a hit score. For multi-sourc equeries it gives partial credit when only some
    required emails are retrieved.
    """
    if not ground_truth:
        return 0.0
    top_k = retrieved[:k]
    hits = sum(1 for gt in ground_truth if gt in top_k)
    return min(1.0, hits / len(ground_truth))


def hit_at_k(ground_truth: List[str], retrieved: List[str], k: int) -> float:
    """Return 1.0 if any ground-truth email appears in the top-k results, else 0."""
    return 1.0 if any(gt in retrieved[:k] for gt in ground_truth) else 0.0


def precision_at_k(ground_truth: List[str], retrieved: List[str], k: int) -> float:
    """Return the fraction of top-k retrieved emails that are relevant."""
    top_k = retrieved[:k]
    if not top_k:
        return 0.0
    return sum(1 for item in top_k if item in ground_truth) / len(top_k)


def compute_query_metrics(row: Dict[str, Any]) -> Dict[str, Any]:
    """
    Compute all query-level metrics for one result row. Keeps original query metadata alongside the metrics so the output is useful
    for both aggregate reporting and manual error inspection.
    """
    ground_truth = parse_ground_truth(row["ground_truth_eids"])
    retrieved = parse_retrieved(row)
    cardinality = int(row["cardinality"])

    rr = reciprocal_rank(ground_truth, retrieved)
    r1 = recall_at_k(ground_truth, retrieved, 1)
    r4 = recall_at_k(ground_truth, retrieved, 4)
    h1 = hit_at_k(ground_truth, retrieved, 1)
    h4 = hit_at_k(ground_truth, retrieved, 4)
    p4 = precision_at_k(ground_truth, retrieved, 4)

    first_hit_rank = next(
        (i + 1 for i, item in enumerate(retrieved) if item in ground_truth), 0,
    )

    return {
        "query_id": row["query_id"],
        "query_text": row["query_text"],
        "ground_truth_eids": row["ground_truth_eids"],
        "cardinality": cardinality,
        "retrieved": "|".join(retrieved),
        "system": row["system"],
        "corpus": row["corpus"],
        "timestamp_ms": float(row.get("timestamp_ms") or 0),
        "rr": round(rr, 4),
        "recall_at_1": round(r1, 4),
        "recall_at_4": round(r4, 4),
        "hit_at_1": round(h1, 4),
        "hit_at_4": round(h4, 4),
        "precision_at_4": round(p4, 4),
        "first_hit_rank": first_hit_rank,
    }


def aggregate_metrics(query_metrics: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Average query-level metrics into a single summary row. Latency is computed from positive timestamp values so missing
    timings don't distort the results.
    """
    if not query_metrics:
        return {}

    n = len(query_metrics)
    mrr = sum(q["rr"] for q in query_metrics) / n
    recall1 = sum(q["recall_at_1"] for q in query_metrics) / n
    recall4 = sum(q["recall_at_4"] for q in query_metrics) / n
    hit1 = sum(q["hit_at_1"] for q in query_metrics) / n
    hit4 = sum(q["hit_at_4"] for q in query_metrics) / n
    precision4 = sum(q["precision_at_4"] for q in query_metrics) / n

    latencies = [q["timestamp_ms"] for q in query_metrics if q["timestamp_ms"] > 0]
    mean_ms = float(np.mean(latencies)) if latencies else 0.0
    median_ms = float(np.median(latencies)) if latencies else 0.0
    p95_ms = float(np.percentile(latencies, 95)) if latencies else 0.0

    return {
        "n_queries": n,
        "mrr": round(mrr, 4),
        "recall_at_1": round(recall1, 4),
        "recall_at_4": round(recall4, 4),
        "hit_at_1": round(hit1, 4),
        "hit_at_4": round(hit4, 4),
        "precision_at_4": round(precision4, 4),
        "mean_ms": round(mean_ms, 2),
        "median_ms": round(median_ms, 2),
        "p95_ms": round(p95_ms, 2),
    }


def load_results(system: str, corpus: str) -> List[Dict[str, Any]]:
    """Load retrieval results for one system and corpus, returning empty list if missing."""
    path = RUNS_DIR / system / f"{corpus}_results.csv"
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def run_metrics(
    filter_corpus: Optional[str] = None,
    filter_system: Optional[str] = None,
) -> None:
    """
    Compute retrieval metrics and write the derived CSV outputs.
    Without filters all systems and corpora are processed.
    """
    DERIVED_DIR.mkdir(parents=True, exist_ok=True)

    corpora = [filter_corpus] if filter_corpus else CORPORA
    systems = [filter_system] if filter_system else SYSTEMS

    all_query_metrics: List[Dict[str, Any]] = []
    summary_rows: List[Dict[str, Any]] = []
    cardinality_rows: List[Dict[str, Any]] = []
    latency_rows: List[Dict[str, Any]] = []

    for corpus in corpora:
        for system in systems:
            rows = load_results(system, corpus)

            if not rows:
                print(f"no results found for {system}/{corpus}, skipping")
                continue

            q_metrics = [compute_query_metrics(row) for row in rows]
            all_query_metrics.extend(q_metrics)

            agg = aggregate_metrics(q_metrics)
            summary_rows.append({"corpus": corpus, "system": system, **agg})
            latency_rows.append({
                "corpus": corpus,
                "system": system,
                "n_queries": agg["n_queries"],
                "mean_ms": agg["mean_ms"],
                "median_ms": agg["median_ms"],
                "p95_ms": agg["p95_ms"],
            })

            # break down by cardinality to show how performance changes
            # when a query requires more than one email to answer
            for card in [1, 2, 3]:
                card_qs = [q for q in q_metrics if q["cardinality"] == card]
                if not card_qs:
                    continue
                card_agg = aggregate_metrics(card_qs)
                cardinality_rows.append({
                    "corpus": corpus,
                    "system": system,
                    "cardinality": card,
                    **card_agg,
                })

            print(f"\n{corpus} | {system}")
            print(f"queries: {agg['n_queries']}")
            print(f"mrr: {agg['mrr']:.4f}")
            print(f"recall@1: {agg['recall_at_1']:.4f} ({agg['recall_at_1'] * 100:.1f}%)")
            print(f"recall@4: {agg['recall_at_4']:.4f} ({agg['recall_at_4'] * 100:.1f}%)")
            print(f"hit@1: {agg['hit_at_1']:.4f} ({agg['hit_at_1'] * 100:.1f}%)")
            print(f"hit@4: {agg['hit_at_4']:.4f} ({agg['hit_at_4'] * 100:.1f}%)")
            print(f"prec@4: {agg['precision_at_4']:.4f}")
            print(f"latency: mean={agg['mean_ms']:.1f}ms median={agg['median_ms']:.1f}ms p95={agg['p95_ms']:.1f}ms")

            print("\nby cardinality:")
            print(f"{'card':>4} {'n':>5} {'recall@1':>10} {'recall@4':>10} {'mrr':>8} {'hit@1':>8}")
            print("-" * 50)
            for card in [1, 2, 3]:
                card_qs = [q for q in q_metrics if q["cardinality"] == card]
                if not card_qs:
                    continue
                ca = aggregate_metrics(card_qs)
                print(
                    f"{card:>4} {ca['n_queries']:>5} "
                    f"{ca['recall_at_1']:>10.4f} "
                    f"{ca['recall_at_4']:>10.4f} "
                    f"{ca['mrr']:>8.4f} "
                    f"{ca['hit_at_1']:>8.4f}"
                )

    summary_fields = [
        "corpus", "system", "n_queries",
        "recall_at_1", "recall_at_4", "hit_at_1", "hit_at_4",
        "mrr", "precision_at_4", "mean_ms", "median_ms", "p95_ms",
    ]
    with open(DERIVED_DIR / "metrics_summary.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=summary_fields)
        writer.writeheader()
        writer.writerows(summary_rows)

    card_fields = [
        "corpus", "system", "cardinality", "n_queries",
        "recall_at_1", "recall_at_4", "hit_at_1", "hit_at_4",
        "mrr", "precision_at_4", "mean_ms", "median_ms", "p95_ms",
    ]
    with open(DERIVED_DIR / "metrics_by_cardinality.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=card_fields)
        writer.writeheader()
        writer.writerows(cardinality_rows)

    query_fields = [
        "query_id", "query_text", "ground_truth_eids", "cardinality",
        "retrieved", "system", "corpus",
        "recall_at_1", "recall_at_4", "hit_at_1", "hit_at_4",
        "mrr", "rr", "precision_at_4", "first_hit_rank", "timestamp_ms",
    ]
    with open(DERIVED_DIR / "per_query_metrics.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=query_fields)
        writer.writeheader()
        writer.writerows(all_query_metrics)

    latency_fields = ["corpus", "system", "n_queries", "mean_ms", "median_ms", "p95_ms"]
    with open(DERIVED_DIR / "latency_summary.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=latency_fields)
        writer.writeheader()
        writer.writerows(latency_rows)

    print(f"\nwritten to {DERIVED_DIR}")
    print("metrics_summary.csv: overall metrics by system and corpus")
    print("metrics_by_cardinality.csv: metrics split by ground-truth cardinality")
    print("per_query_metrics.csv: query-level results for manual checking")
    print("latency_summary.csv: latency by system and corpus")

    if len(summary_rows) > 1:
        print("\ncomparison table")
        print(f"{'system':<8} {'corpus':<12} {'recall@1':>10} {'recall@4':>10} {'mrr':>8} {'hit@1':>8} {'avg ms':>10}")
        print("-" * 65)
        for row in summary_rows:
            print(
                f"{row['system']:<8} {row['corpus']:<12} "
                f"{row['recall_at_1']:>10.4f} "
                f"{row['recall_at_4']:>10.4f} "
                f"{row['mrr']:>8.4f} "
                f"{row['hit_at_1']:>8.4f} "
                f"{row['mean_ms']:>10.1f}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compute retrieval metrics from run_retrieval.py outputs.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python evaluation/scripts/compute_metrics.py
  python evaluation/scripts/compute_metrics.py --corpus synthetic
  python evaluation/scripts/compute_metrics.py --corpus enron --system dense

run from the project root, results CSVs must exist in evaluation/runs/
        """,
    )
    parser.add_argument(
        "--corpus",
        choices=["synthetic", "enron"],
        default=None,
        help="only evaluate one corpus, both evaluated by default",
    )
    parser.add_argument(
        "--system",
        choices=["bm25", "dense", "hybrid"],
        default=None,
        help="only evaluate one retrieval system, all three evaluated by default",
    )
    args = parser.parse_args()
    run_metrics(filter_corpus=args.corpus, filter_system=args.system)


if __name__ == "__main__":
    main()