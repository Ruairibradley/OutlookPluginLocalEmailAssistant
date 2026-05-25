"""
cross_encoder_reranker.py

Cross-encoder reranking module. After the initial vector similarity search retrieves a set of candidate email chunks, this module reranks
them using a cross-encoder model. The cross-encoder jointly processes the query and candidate chunks together, producing more accurate relevance
score at cost of higher compute, scales linearly more candidates selected equals higher latency.

This two-stage retrieval approach (ANN search then cross-encoder rerank) is
implemented to improve retrieval accuracy.

Configuration (via environment variables):
USE_CROSS_ENCODER: set to "0" to disable reranking entirely.
CROSS_ENCODER_MODEL: HuggingFace model name, defaults to ms-marco-MiniLM-L-6-v2.
CROSS_ENCODER_MAX_PAIRS: max chunks to rerank per query, caps compute cost.
"""

import os
from typing import List, Tuple, Optional

from sentence_transformers import CrossEncoder


_USE_CROSS = os.getenv("USE_CROSS_ENCODER", "1").strip() not in ("0", "false", "False")
_MODEL_NAME = os.getenv("CROSS_ENCODER_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")
_MAX_PAIRS = int(os.getenv("CROSS_ENCODER_MAX_PAIRS", "64"))

_model: Optional[CrossEncoder] = None  # loaded lazily, avoids slow startup on first request


def enabled() -> bool:
    """
    Return whether cross-encoder reranking is enabled.Controlled by USE_CROSS_ENCODER in the environment, set to 0 to skip reranking
    and fall back to raw embedding distance ordering instead.
    """
    return _USE_CROSS


def get_reranker() -> CrossEncoder:
    """
    Return the cross-encoder model, loading it on first call. Cached after first load so subsequent queries don't pay the init cost.
    Runs on CPU to keep everything local.
    """
    global _model
    if _model is None:
        _model = CrossEncoder(_MODEL_NAME, device="cpu")
    return _model


def rerank(query: str, candidates: List[Tuple[str, str]]) -> List[Tuple[str, str, float]]:
    """
    Rerank candidate chunks against the query using the cross-encoder. Scores each (query, chunk) pair jointly, more accurate than embedding
    distance alone because the model sees both texts together. Results are sorted highest score first, capped at _MAX_PAIRS to
    keep latency bounded.

    Returns a list of (chunk_id, chunk_text, score) tuples, or empty if no candidates were provided.
    """
    if not candidates:
        return []

    candidates = candidates[:max(1, _MAX_PAIRS)]
    ce = get_reranker()
    pairs = [(query, text) for _, text in candidates]
    scores = ce.predict(pairs)
    out = [(cid, text, float(s)) for (cid, text), s in zip(candidates, scores)]
    out.sort(key=lambda x: x[2], reverse=True)
    return out