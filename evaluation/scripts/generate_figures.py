"""
generate_figures.py

Generate the evaluation figures used in report. Reads the dervied metrics CSVs from comute_metrics.py and the live latency summary,
and writes three PNG figures.

Figures produced:
fig01_hit4.png: Hit@4 for BM25, dense and hybrid across both corpora
fig02_mrr.png: MRR for the same systems and corpora
fig03_latency_breakdown.png: end-to-end live query latency with component breakdown (hybrid full production system)

Reads:
evaluation/derived_metrics/metrics_summary.csv
evaluation/runs/live/live_latency_summary.csv

Writes:
evaluation/figures/fig01_hit4.png
evaluation/figures/fig02_mrr.png
evaluation/figures/fig03_latency_breakdown.png

Usage:
python evaluation/scripts/generate_figures.py

Run after compute_metrics.py and the live latency evaluation have completed.
"""

import csv
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import seaborn as sns
from matplotlib.patches import Patch


ROOT = Path(__file__).resolve().parents[1]
DERIVED = ROOT / "derived_metrics"
LIVE = ROOT / "runs" / "live"
FIGS = ROOT / "figures"
FIGS.mkdir(parents=True, exist_ok=True)

# consistent colour
BM25_COL = "#4E79A7"
DENSE_COL = "#A0A0A0"
HYBRID_COL = "#76B7B2"

SYS_COL = {"bm25": BM25_COL, "dense": DENSE_COL, "hybrid": HYBRID_COL}
SYS_LABEL = {"bm25": "BM25", "dense": "Dense", "hybrid": "Hybrid"}
SYSTEMS = ["bm25", "dense", "hybrid"]

COMP_COL = {
    "LLM inference": "#4E79A7",
    "Reranking": "#B07AA1",
    "Embedding": "#76B7B2",
    "Vector search": "#9C755F",
    "Other": "#CFCFCF",
}

sns.set_theme(style="whitegrid", context="notebook")

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.titlesize": 14,
    "axes.titleweight": "semibold",
    "axes.labelsize": 12,
    "xtick.labelsize": 10,
    "ytick.labelsize": 10,
    "legend.fontsize": 10,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "axes.edgecolor": "#888888",
    "axes.linewidth": 0.8,
    "grid.color": "#D9D9D9",
    "grid.linewidth": 0.8,
    "grid.alpha": 0.7,
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
})


def load_csv(path: Path):
    """Load a CSV and return a list of row dicts."""
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def fv(row, key, default=0.0):
    """Safely read a float from a CSV row."""
    try:
        return float(row[key])
    except (KeyError, ValueError, TypeError):
        return default


def save(fig, name: str) -> None:
    """Save a figure to the figures directory and close it."""
    fig.savefig(FIGS / name)
    plt.close(fig)
    print(f"saved {name}")


def style_axis(ax) -> None:
    """Remove top and right spines and push gridlines behind bars."""
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_axisbelow(True)


def add_bar_labels(ax, bars, fmt="{:.3f}", dy=0.004, fontsize=10) -> None:
    """Add value labels above each vertical bar."""
    for bar in bars:
        height = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            height + dy,
            fmt.format(height),
            ha="center", va="bottom",
            fontsize=fontsize, fontweight="semibold",
            color="#2F2F2F",
        )


def add_hbar_labels(ax, bars, values, fmt="{:.1f} ms", dx_frac=0.012, fontsize=10) -> None:
    """Add value labels to the right of each horizontal bar."""
    xmax = ax.get_xlim()[1]
    for bar, value in zip(bars, values):
        ax.text(
            value + xmax * dx_frac,
            bar.get_y() + bar.get_height() / 2,
            fmt.format(value),
            ha="left", va="center",
            fontsize=fontsize, color="#2F2F2F",
        )


def fig01() -> None:
    """Hit@4 comparison bar chart across systems and corpora."""
    rows = load_csv(DERIVED / "metrics_summary.csv")
    row_map = {(r["corpus"], r["system"]): r for r in rows}

    corpora = ["synthetic", "enron"]
    corpus_labels = ["Synthetic", "Enron"]
    x = np.arange(len(corpora))
    width = 0.22

    fig, ax = plt.subplots(figsize=(7.4, 5.2), constrained_layout=True)

    for i, system in enumerate(SYSTEMS):
        values = [fv(row_map.get((corpus, system), {}), "hit_at_4") for corpus in corpora]
        offset = (i - 1) * width
        bars = ax.bar(
            x + offset, values, width=width,
            color=SYS_COL[system], edgecolor="white", linewidth=0.8,
            label=SYS_LABEL[system], zorder=3,
        )
        add_bar_labels(ax, bars, fmt="{:.3f}", dy=0.004)

    ax.set_xticks(x)
    ax.set_xticklabels(corpus_labels)
    ax.set_ylabel("Hit@4")
    ax.set_xlabel("Corpus")
    ax.set_ylim(0.75, 1.04)
    ax.set_title("Hit@4 by Retrieval System and Corpus", pad=18)
    ax.legend(frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, 1.01), borderaxespad=0.0)
    style_axis(ax)
    save(fig, "fig01_hit4.png")


def fig02() -> None:
    """MRR comparison bar chart across systems and corpora."""
    rows = load_csv(DERIVED / "metrics_summary.csv")
    row_map = {(r["corpus"], r["system"]): r for r in rows}

    corpora = ["synthetic", "enron"]
    corpus_labels = ["Synthetic", "Enron"]
    x = np.arange(len(corpora))
    width = 0.22

    fig, ax = plt.subplots(figsize=(7.4, 5.2), constrained_layout=True)

    for i, system in enumerate(SYSTEMS):
        values = [fv(row_map.get((corpus, system), {}), "mrr") for corpus in corpora]
        offset = (i - 1) * width
        bars = ax.bar(
            x + offset, values, width=width,
            color=SYS_COL[system], edgecolor="white", linewidth=0.8,
            label=SYS_LABEL[system], zorder=3,
        )
        add_bar_labels(ax, bars, fmt="{:.3f}", dy=0.004)

    ax.set_xticks(x)
    ax.set_xticklabels(corpus_labels)
    ax.set_ylabel("MRR")
    ax.set_xlabel("Corpus")
    ax.set_ylim(0.75, 1.04)
    ax.set_title("Mean Reciprocal Rank by Retrieval System and Corpus", pad=18)
    ax.legend(frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, 1.01), borderaxespad=0.0)
    style_axis(ax)
    save(fig, "fig02_mrr.png")


def fig03() -> None:
    """Stacked latency breakdown showing end-to-end and per-component times."""
    rows = load_csv(LIVE / "live_latency_summary.csv")
    row = rows[0]

    total_ms = fv(row, "endpoint_mean_ms")
    embed_ms = fv(row, "embedding_mean_ms")
    vec_ms = fv(row, "vector_mean_ms")
    rerank_ms = fv(row, "rerank_mean_ms")
    llm_ms = fv(row, "llm_mean_ms")

    # anything not captured by the named timers goes into other category
    other_ms = max(0.0, total_ms - embed_ms - vec_ms - rerank_ms - llm_ms)

    component_values_ms = {
        "LLM inference": llm_ms,
        "Reranking": rerank_ms,
        "Embedding": embed_ms,
        "Vector search": vec_ms,
        "Other": other_ms,
    }

    full_order = ["LLM inference", "Reranking", "Embedding", "Vector search", "Other"]
    retrieval_order = ["Reranking", "Embedding", "Vector search", "Other"]

    fig, (ax_top, ax_bot) = plt.subplots(
        2, 1,
        figsize=(9.0, 7.6),
        gridspec_kw={"height_ratios": [1.0, 1.4], "hspace": 0.45},
        constrained_layout=True,
    )

    # top panel: stacked horizontal bar for the full end-to-end breakdown
    left = 0.0
    total_s = total_ms / 1000.0

    for label in full_order:
        value_s = component_values_ms[label] / 1000.0
        ax_top.barh(
            ["Pipeline"], [value_s], left=left, height=0.5,
            color=COMP_COL[label], edgecolor="white", linewidth=0.9,
            label=label, zorder=3,
        )
        pct = (value_s / total_s * 100.0) if total_s > 0 else 0.0

        # only label sections wide enough to fit text without overlapping
        if value_s >= 1.2:
            ax_top.text(
                left + value_s / 2, 0,
                f"{value_s:.1f}s\n({pct:.0f}%)",
                ha="center", va="center",
                fontsize=9, fontweight="semibold", color="white",
            )
        left += value_s

    ax_top.axvline(30.0, color="#C77C6A", linestyle="--", linewidth=1.2, zorder=4)
    ax_top.text(30.0, 0.42, "30 s target", ha="center", va="bottom", fontsize=10, color="#C77C6A")
    ax_top.set_xlim(0, max(total_s * 1.08, 32.0))
    ax_top.set_xlabel("Time (seconds)")
    ax_top.set_title("End-to-End Query Latency", pad=10)
    ax_top.grid(axis="x")
    ax_top.grid(axis="y", visible=False)
    style_axis(ax_top)

    # bottom panel: individual retrieval components, LLM excluded
    retrieval_values = [component_values_ms[label] for label in retrieval_order]
    retrieval_colours = [COMP_COL[label] for label in retrieval_order]
    y = np.arange(len(retrieval_order))

    bars = ax_bot.barh(
        y, retrieval_values,
        color=retrieval_colours, edgecolor="white", linewidth=0.8,
        height=0.6, zorder=3,
    )
    ax_bot.set_yticks(y)
    ax_bot.set_yticklabels(retrieval_order)
    ax_bot.invert_yaxis()
    ax_bot.set_xlabel("Time (ms)")
    ax_bot.set_title("Retrieval Component Latencies (LLM Excluded)", pad=8)

    xmax = max(retrieval_values) * 1.22 if retrieval_values else 1.0
    ax_bot.set_xlim(0, xmax)
    add_hbar_labels(ax_bot, bars, retrieval_values, fmt="{:.1f} ms", dx_frac=0.012)
    ax_bot.grid(axis="x")
    ax_bot.grid(axis="y", visible=False)
    style_axis(ax_bot)

    handles = [Patch(facecolor=COMP_COL[label], label=label) for label in full_order]
    fig.legend(
        handles, full_order,
        loc="center", ncol=3, frameon=False,
        bbox_to_anchor=(0.5, 0.50),
        columnspacing=1.2, handlelength=1.4,
    )
    save(fig, "fig03_latency_breakdown.png")


if __name__ == "__main__":
    print(f"generating figures: {FIGS}")
    fig01()
    fig02()
    fig03()
    print("done")