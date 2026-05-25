"""
chroma_service.py

The ChromaDB client and collection management. It provides two simpler helpers for getting a ChromaDB client and collection. The
vector store lives on-device at the path set by CHROMA_DIR in the .env file, so no email data leaves machine.
"""

import os
import chromadb


def get_client():
    """
    Return a persistent ChromaDB client pointed at the local vector store. The storage path comes from CHROMA_DIR in the environment,
    falling back to ./data/chroma if not set. The directory is created if it doesn't exist.
    """
    path = os.getenv("CHROMA_DIR", "./data/chroma")
    os.makedirs(path, exist_ok=True)
    return chromadb.PersistentClient(path=path)


def get_collection(name: str = "emails"):
    """
    Return the named ChromaDB collection, creating it if it doesn't exist yet. All email chunks are stored in the "emails"
    collection by default, this is the collection queried during every search request.
    """
    client = get_client()
    return client.get_or_create_collection(name=name)