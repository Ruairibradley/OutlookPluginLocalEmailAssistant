"""
embedding_service.py

The local sentence-transformer embedding service. It provides a single function for generating text embeddings used throughout
the RAG pipeline. At ingestion time when encoding email chunks, and at query time when encoding the user's question
for similarity search. The model runs entirely on CPU via the sentence-transformers library, no data leaves the device.

Model selection:
The default model is BAAI/bge-small-en-v1.5, a retrieval-optimised
bi-encoder from the Beijing Academy of AI. It was chosen because it
performs strongly on retrieval benchmarks, is small enough for CPU
inference (~33M parameters), and produces compact 384-dimensional
embeddings that work well with ChromaDB's similarity search.

The model can be swapped via the EMBED_MODEL environment variable.
"""

import os
from typing import List
from sentence_transformers import SentenceTransformer


# model name read from environment at import time, falls back to BGE-small
_MODEL_NAME = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")

# module-level singleton, only loaded once per process
_model = None


def get_embedder() -> SentenceTransformer:
    """
    Return the embedding model, loading it from disk on first call only. Subsequent calls return the cached instance to avoid reloading on every
    request. First call will download from HuggingFace if the model isnt already cached locally.
    """
    global _model
    if _model is None:
        _model = SentenceTransformer(_MODEL_NAME, device="cpu")
    return _model


def embed_texts(texts: List[str]) -> List[List[float]]:
    """
    Encode a list of strings into L2-normalised embedding vectors.

    Normalised embeddings mean cosine similarity can be computed as a dot product, which is the format ChromaDB expects for similarity search.
    Returns one 384-dimensional vector per input string for the default model.
    """
    model = get_embedder()
    vecs = model.encode(texts, normalize_embeddings=True)
    return vecs.tolist()