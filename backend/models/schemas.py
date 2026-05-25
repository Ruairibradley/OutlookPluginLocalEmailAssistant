"""
schemas.py

The pydantic repsonse models. Defines the structure of data returned by the backend, used to validate and serialise
API responses consistently.
"""

from pydantic import BaseModel
from typing import List, Optional


class Source(BaseModel):
    """
    Represents a single email retrieved and returned alongside a query answer. Each source corresponds to an email matched to the user's
    question during the RAG retrieval step, returned so the user can verify claims and open
    the original email directly in Outlook.
    """
    message_id: str           # unique Microsoft Graph message ID
    weblink: str              # OWA URL to open the email in Outlook
    subject: str
    sender: str
    received_dt: str          # ISO 8601 datetime string
    snippet: str              # relevant excerpt from the email body
    score: Optional[float] = None  # relevance score


class Answer(BaseModel):
    """
    The full response returned by the /query endpoint. Combines the LLM-generated answer with the source emails used as context.
    Sources is empty if no relevant emails were found or the query was refused.
    """
    answer: str
    sources: List[Source] = []