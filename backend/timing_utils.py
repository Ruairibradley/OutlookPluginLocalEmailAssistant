"""
timing_utils.py

Lightweight timing utility for the backend, provides a context manager for measuring the wall-clock duration of code blocks in milliseconds,
used throughout the RAG pipeline to record per-component latency (embedding, vector search, reranking, LLM inference) for performance
analysis. 

Example:
timings = {}
with timer(timings, "embedding_ms"):
    vectors = embed_texts(chunks)
# timings["embedding_ms"] is now the duration in milliseconds
"""

import time
from contextlib import contextmanager
from typing import Dict, Any


@contextmanager
def timer(record: Dict[str, Any], key: str):
    """
    Context manager that measures the wall-clock duration of a code block
    and writes the result in milliseconds into the provided dict under key.

    Uses time.perf_counter() for high-resolution measurement. The timing
    is recorded in a finally block so it's always written even if the
    wrapped code raises an exception.
    """
    start = time.perf_counter()
    try:
        yield
    finally:
        record[key] = (time.perf_counter() - start) * 1000.0