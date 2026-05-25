"""
compute_gt_alignment.py

This file computes the inter-annotator agreement between the primary ground-truth labels and a second annotator's labels, using
Gwet AC2. Cohen's Kappa gave misleading results due to class imbalance.

Reads:
evaluation/core_data/inter_rater_gt_annotations.csv : second annotator labels
evaluation/core_data/primary_gt_annotations.csv : primary researcher labels

Writes:
evaluation/derived_metrics/gt_alignment_summary.csv : AC2 per corpus and overall
evaluation/derived_metrics/gt_alignemnt_disagreements.csv : per-pair disagreements

Usage:
python evaluation/scripts/compute_gt_alignment.py
"""

import csv
import math
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
CORE_DATA = EVAL_DIR / "core_data"
DERIVED_DIR = EVAL_DIR / "derived_metrics"

ANNOTATOR_SHEET = CORE_DATA / "inter_rater_gt_annotations.csv"
PRIMARY_GT = CORE_DATA / "primary_gt_annotations.csv"
SUMMARY_CSV = DERIVED_DIR / "gt_alignment_summary.csv"
DISAGREE_CSV = DERIVED_DIR / "gt_alignemnt_disagreements.csv"


def gwet_ac2(labels_a, labels_b):
    """
    Compute Gwet's AC2 inter-rater agreement between two label lists. Returns (ac2, se, ci_lower, ci_upper, p_o, p_e)
    where ac2 is the agreement coefficient, se is standard error, and the CI is 95%. p_o is observed
    agreement, p_e is expected chance agreement under AC2.

    Reference: Gwet, K.L. (2008). Computing inter-rater reliability and its
    variance in the presence of high agreement. British Journal of Mathematical
    and Statistical Psychology, 61(1), 29-48.
    """
    n = len(labels_a)
    assert n == len(labels_b), "label lists must be the same length"
    assert n > 1, "need at least 2 observations"

    agree = sum(1 for a, b in zip(labels_a, labels_b) if a == b)
    p_o = agree / n

    categories = sorted(set(labels_a) | set(labels_b))
    q = len(categories)
    p_e = 0.0
    for cat in categories:
        pi_a = labels_a.count(cat) / n
        pi_b = labels_b.count(cat) / n
        p_e += ((pi_a + pi_b) / 2) * (1 - (pi_a + pi_b) / 2)
    p_e = p_e / (q - 1) if q > 1 else 0.0

    if (1 - p_e) == 0:
        ac2 = 1.0
        se = 0.0
    else:
        ac2 = (p_o - p_e) / (1 - p_e)
        var_sum = 0.0
        for a, b in zip(labels_a, labels_b):
            d_i = (1 if a == b else 0) - p_e
            var_sum += d_i ** 2
        var_ac2 = (1 / (n * (n - 1))) * (var_sum - n * ((p_o - 2 * p_e + ac2) ** 2))
        var_ac2 = max(var_ac2, 0)
        se = math.sqrt(var_ac2)

    ci_lower = max(-1.0, ac2 - 1.96 * se)
    ci_upper = min(1.0, ac2 + 1.96 * se)

    return (
        round(ac2, 4),
        round(se, 4),
        round(ci_lower, 3),
        round(ci_upper, 3),
        round(p_o, 4),
        round(p_e, 4),
    )


def load_annotator(path):
    """Load the second annotator's labels, skipping rows with missing values."""
    data = {}
    skipped = 0
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            al = row["annotator_label"].strip()
            if al == "":
                skipped += 1
                continue
            key = (row["unique_id"], row["email_id"])
            data[key] = {
                "annotator_label": int(al),
                "corpus": row["corpus"],
                "query_text": row["query_text"],
            }
    if skipped:
        print(f"{skipped} rows missing annotator_label, skipped")
    return data


def load_primary(path):
    """Load the primary researcher's ground truth labels."""
    data = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            key = (row["unique_id"], row["email_id"])
            data[key] = int(row["your_label"])
    return data


def main():
    DERIVED_DIR.mkdir(parents=True, exist_ok=True)

    print("loading labels...")
    annotator = load_annotator(ANNOTATOR_SHEET)
    primary = load_primary(PRIMARY_GT)

    common_keys = sorted(set(annotator.keys()) & set(primary.keys()))
    only_annotator = set(annotator.keys()) - set(primary.keys())
    only_primary = set(primary.keys()) - set(annotator.keys())

    if only_annotator:
        print(f"{len(only_annotator)} keys in annotator sheet not in primary gt")
    if only_primary:
        print(f"{len(only_primary)} keys in primary gt not in annotator sheet")

    print(f"{len(common_keys)} matched pairs\n")

    if not common_keys:
        print("no matching keys, check unique_id and email_id columns match")
        return

    all_primary, all_annotator, all_corpus = [], [], []
    disagreements = []

    for key in common_keys:
        p = primary[key]
        a = annotator[key]["annotator_label"]
        c = annotator[key]["corpus"]
        all_primary.append(p)
        all_annotator.append(a)
        all_corpus.append(c)
        if p != a:
            disagreements.append({
                "unique_id": key[0],
                "email_id": key[1],
                "corpus": c,
                "query_text": annotator[key]["query_text"],
                "your_label": p,
                "annotator_label": a,
            })

    summary_rows = []

    for corpus_filter in ["synthetic", "enron", "both"]:
        if corpus_filter == "both":
            mask = list(range(len(common_keys)))
            label = "overall"
        else:
            mask = [i for i, c in enumerate(all_corpus) if c == corpus_filter]
            label = corpus_filter

        if not mask:
            continue

        p_sub = [all_primary[i] for i in mask]
        a_sub = [all_annotator[i] for i in mask]

        agree = sum(1 for p, a in zip(p_sub, a_sub) if p == a)
        pct = agree / len(mask) * 100
        ac2, se, ci_lo, ci_hi, p_o, p_e = gwet_ac2(p_sub, a_sub)

        print(f"{label}")
        print(f"n pairs: {len(mask)}")
        print(f"agreement: {agree}/{len(mask)} ({pct:.1f}%)")
        print(f"gwet ac2: {ac2}")
        print(f"se: {se}")
        print(f"95% ci: [{ci_lo}, {ci_hi}]")
        print(f"p_o: {p_o}")
        print(f"p_e: {p_e}\n")

        summary_rows.append({
            "corpus": label,
            "n_pairs": len(mask),
            "agree_count": agree,
            "agree_pct": round(pct, 1),
            "gwet_ac2": ac2,
            "ac2_se": se,
            "ac2_ci_lower": ci_lo,
            "ac2_ci_upper": ci_hi,
            "p_o": p_o,
            "p_e": p_e,
        })

    print(f"disagreements: {len(disagreements)}")
    if not disagreements:
        print("none, perfect agreement on all pairs")
    else:
        for d in disagreements:
            print(f"{d['unique_id']} | {d['email_id']} | {d['corpus']}")
            print(f"query: {d['query_text']}")
            print(f"your label: {d['your_label']}  annotator label: {d['annotator_label']}\n")

    summary_fields = [
        "corpus", "n_pairs", "agree_count", "agree_pct",
        "gwet_ac2", "ac2_se", "ac2_ci_lower", "ac2_ci_upper", "p_o", "p_e",
    ]
    with open(SUMMARY_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=summary_fields)
        writer.writeheader()
        writer.writerows(summary_rows)

    disagree_fields = [
        "unique_id", "email_id", "corpus", "query_text",
        "your_label", "annotator_label",
    ]
    with open(DISAGREE_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=disagree_fields)
        writer.writeheader()
        writer.writerows(disagreements)

    print(f"written to {SUMMARY_CSV}")
    print(f"written to {DISAGREE_CSV}")


if __name__ == "__main__":
    main()