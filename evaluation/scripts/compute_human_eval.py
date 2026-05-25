"""
compute_human_eval.py

This computes human evaluation metrics from the primary and inter-rater scoring CSVs collected during human scored evaluation.
Covers answer quality, AQ 0-2 scale, citation fidelity, CF 0-1, refusal rate, exact agreement between raters, and Gwet's AC2 with 95% CI.

Reads:
evaluation/core_data/primary_rater_scores.csv
evaluation/core_data/inter_rater_scores.csv

Writes:
evaluation/derived_metrics/human_eval_summary.csv

Usage:
python evaluation/scripts/compute_human_eval.py
"""

import csv
import math
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
CORE_DATA = EVAL_DIR / "core_data"
METRICS_DIR = EVAL_DIR / "derived_metrics"

PRIMARY_CSV = CORE_DATA / "primary_rater_scores.csv"
INTERRATER_CSV = CORE_DATA / "inter_rater_scores.csv"
SUMMARY_CSV = METRICS_DIR / "human_eval_summary.csv"


def load_scores(path: Path) -> list[dict]:
    """
    Load a rater CSV and return a list of dicts with query_id, AQ and CF. Accepts lowercase or uppercase column headers.
    """
    if not path.exists():
        print(f"file not found: {path}")
        sys.exit(1)

    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                aq_val = row.get("aq", row.get("AQ"))
                cf_val = row.get("cf", row.get("CF"))
                rows.append({
                    "query_id": row["query_id"].strip(),
                    "AQ": int(aq_val),
                    "CF": int(cf_val),
                })
            except (KeyError, ValueError) as e:
                print(f"bad row in {path.name}: {row}: {e}")
                sys.exit(1)
    return rows


def gwets_ac2(ratings1: list[int], ratings2: list[int], categories: list[int]) -> dict:
    """
    Compute Gwet's AC2 with a 95% confidence interval. Unweighted (nominal) variant with variance via the per-subject jackknife
    formulation, appropriate for n=100.

    Reference: Gwet, K.L. (2008). Computing inter-rater reliability and its
    variance in the presence of high agreement. British Journal of Mathematical
    and Statistical Psychology, 61(1), 29-48.
    """
    n = len(ratings1)
    assert n == len(ratings2), "rating lists must be the same length"
    assert n > 1, "need at least 2 ratings"

    q = len(categories)

    agree = sum(1 for r1, r2 in zip(ratings1, ratings2) if r1 == r2)
    p_o = agree / n

    category_counts = {k: 0 for k in categories}
    for r in ratings1 + ratings2:
        if r in category_counts:
            category_counts[r] += 1

    total_ratings = 2 * n
    p_e_components = []
    for k in categories:
        p_k = category_counts[k] / total_ratings
        p_e_components.append(p_k * (1 - p_k))

    p_e = 0.0 if q == 1 else sum(p_e_components) / (q - 1)
    ac2 = 1.0 if (1 - p_e) == 0 else (p_o - p_e) / (1 - p_e)

    if (1 - p_e) == 0:
        variance = 0.0
    else:
        agree_i = [1 if r1 == r2 else 0 for r1, r2 in zip(ratings1, ratings2)]
        v_i = [(1 / (1 - p_e)) * (a - p_e) - ac2 for a in agree_i]
        mean_v = sum(v_i) / n
        variance = sum((v - mean_v) ** 2 for v in v_i) / (n * (n - 1))

    se = math.sqrt(variance)
    ci_lower = max(-1.0, ac2 - 1.96 * se)
    ci_upper = min(1.0, ac2 + 1.96 * se)

    return {
        "ac2": round(ac2, 4),
        "ci_lower": round(ci_lower, 4),
        "ci_upper": round(ci_upper, 4),
    }


def compute_summary(primary: list[dict], interrater: list[dict]) -> dict:
    """Compute all summary metrics from both rater sets."""
    p_map = {r["query_id"]: r for r in primary}
    ir_map = {r["query_id"]: r for r in interrater}

    p_ids = set(p_map.keys())
    ir_ids = set(ir_map.keys())

    if p_ids - ir_ids:
        print(f"in primary but not inter-rater: {sorted(p_ids - ir_ids)}")
    if ir_ids - p_ids:
        print(f"in inter-rater but not primary: {sorted(ir_ids - p_ids)}")

    shared_ids = sorted(p_ids & ir_ids)
    n = len(shared_ids)

    p_aq = [p_map[qid]["AQ"] for qid in shared_ids]
    p_cf = [p_map[qid]["CF"] for qid in shared_ids]
    ir_aq = [ir_map[qid]["AQ"] for qid in shared_ids]
    ir_cf = [ir_map[qid]["CF"] for qid in shared_ids]

    p_mean_aq = sum(p_aq) / n
    p_mean_cf = sum(p_cf) / n
    p_aq0, p_aq1, p_aq2 = p_aq.count(0), p_aq.count(1), p_aq.count(2)
    p_cf1 = p_cf.count(1)

    ir_mean_aq = sum(ir_aq) / n
    ir_mean_cf = sum(ir_cf) / n

    aq_agree = sum(1 for a, b in zip(p_aq, ir_aq) if a == b)
    cf_agree = sum(1 for a, b in zip(p_cf, ir_cf) if a == b)

    aq_ac2 = gwets_ac2(p_aq, ir_aq, categories=[0, 1, 2])
    cf_ac2 = gwets_ac2(p_cf, ir_cf, categories=[0, 1])

    return {
        "n_queries": n,
        "primary_mean_aq": round(p_mean_aq, 4),
        "primary_aq0_count": p_aq0,
        "primary_aq1_count": p_aq1,
        "primary_aq2_count": p_aq2,
        "primary_aq0_pct": round(p_aq0 / n * 100, 2),
        "primary_aq1_pct": round(p_aq1 / n * 100, 2),
        "primary_aq2_pct": round(p_aq2 / n * 100, 2),
        "primary_mean_cf": round(p_mean_cf, 4),
        "primary_cf_grounded_count": p_cf1,
        "primary_cf_grounded_pct": round(p_cf1 / n * 100, 2),
        "primary_refusal_count": p_aq0,
        "primary_refusal_rate": round(p_aq0 / n, 4),
        "interrater_mean_aq": round(ir_mean_aq, 4),
        "interrater_mean_cf": round(ir_mean_cf, 4),
        "aq_exact_agree_count": aq_agree,
        "aq_exact_agree_pct": round(aq_agree / n * 100, 2),
        "cf_exact_agree_count": cf_agree,
        "cf_exact_agree_pct": round(cf_agree / n * 100, 2),
        "aq_ac2": aq_ac2["ac2"],
        "aq_ac2_ci_lower": aq_ac2["ci_lower"],
        "aq_ac2_ci_upper": aq_ac2["ci_upper"],
        "cf_ac2": cf_ac2["ac2"],
        "cf_ac2_ci_lower": cf_ac2["ci_lower"],
        "cf_ac2_ci_upper": cf_ac2["ci_upper"],
    }


def write_summary(summary: dict, path: Path) -> None:
    """Write the summary dict as a single-row CSV."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary.keys()))
        writer.writeheader()
        writer.writerow(summary)


def print_report(s: dict) -> None:
    """Print a summary of the human eval results."""
    print(f"\nhuman evaluation summary (n={s['n_queries']})\n")

    print("answer quality (0=wrong, 1=partial, 2=correct)")
    print(f"primary mean aq: {s['primary_mean_aq']:.4f}")
    print(f"inter-rater mean aq: {s['interrater_mean_aq']:.4f}")
    print(f"aq=2 correct: {s['primary_aq2_count']} ({s['primary_aq2_pct']:.1f}%)")
    print(f"aq=1 partial: {s['primary_aq1_count']} ({s['primary_aq1_pct']:.1f}%)")
    print(f"aq=0 wrong/refusal: {s['primary_aq0_count']} ({s['primary_aq0_pct']:.1f}%)")
    print(f"refusal rate: {s['primary_refusal_rate']*100:.1f}%\n")

    print("citation fidelity (0=hallucinated, 1=grounded)")
    print(f"primary mean cf: {s['primary_mean_cf']:.4f}")
    print(f"inter-rater mean cf: {s['interrater_mean_cf']:.4f}")
    print(f"cf=1 grounded: {s['primary_cf_grounded_count']} ({s['primary_cf_grounded_pct']:.1f}%)\n")

    print("inter-rater agreement")
    print(f"aq exact agreement: {s['aq_exact_agree_count']} ({s['aq_exact_agree_pct']:.1f}%)")
    print(f"cf exact agreement: {s['cf_exact_agree_count']} ({s['cf_exact_agree_pct']:.1f}%)")
    print(f"aq gwet ac2: {s['aq_ac2']:.4f} [{s['aq_ac2_ci_lower']:.4f}, {s['aq_ac2_ci_upper']:.4f}]")
    print(f"cf gwet ac2: {s['cf_ac2']:.4f} [{s['cf_ac2_ci_lower']:.4f}, {s['cf_ac2_ci_upper']:.4f}]\n")


def main() -> None:
    METRICS_DIR.mkdir(parents=True, exist_ok=True)

    print("loading scores...")
    primary = load_scores(PRIMARY_CSV)
    interrater = load_scores(INTERRATER_CSV)
    print(f"{len(primary)} primary, {len(interrater)} inter-rater scores loaded\n")

    summary = compute_summary(primary, interrater)
    write_summary(summary, SUMMARY_CSV)
    print_report(summary)
    print(f"written to {SUMMARY_CSV}")


if __name__ == "__main__":
    main()