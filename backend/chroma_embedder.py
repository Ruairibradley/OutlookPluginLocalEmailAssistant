"""
chroma_embedder.py
This file is a custom embedding function wrapper for ChromaDB integration. ChromaDB requires callable embedding function
that accepts a list of strings and returns a list of float vectors, this modules wraps the local embedding service to satisfy
that interface without relying on any remote APIs, maintaining local processing.
"""

from typing import List
from .embedding_service import embed_texts


class LocalEmbeddingFunction:
    """
    A callable embedding function compatible with ChromaDB interface. ChromaDB expects an object that can be called
    with a list of strings and returns corresponding list of float vectors, this class wraps the local sentence-transformer
    embedding service to meet this requirement.

    Why: Some versions of ChromaDB require embeddings to be supplied via an embedding_function object rather than passing raw embeddings
    directly into .add() or .upsert(). Using a wrapper ensures compatibility across ChromaDB versions.

    Note: All embedding is performed locally on CPU via the embedding_service module, ensuring no data leaves the device
    during indexing or querying.

    Example:
        fn = LocalEmbeddingFunction()
        vectors = fn(["Hello world", "Another email"])
        len(vectors[0])  # embedding dimensionality 384
    """

    def __call__(self, texts: List[str]) -> List[List[float]]:
        """
        Embed a list of text strings and return one float vector per input. Dimensionality is fixed by the configured embedding model
        (384 for BGE-small).
        """
        return embed_texts(texts)