"""
test_email_processor.py

The unit tests for the core RAG pipeline helper functions in email_processor.py. Tests cover HTML stripping, normalisation
of messages from Graph API format, word based chunking (with overlap), generating chunk ID's and round-trip parsing.

The helper functions are also re-implemented locally, to avoid triggering ChromaDB and embedding model loading during testing.
The implementations are exactly copied from email_processor.py

"""

import pytest
import re
from typing import Dict, Any, Optional, List


# The local copies of helper functions from email_processor.py:
def _strip_html(html: str) -> str:
    if not html:
        return ""
    html = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]*>", " ", html)
    text = (
        text.replace("&nbsp;", " ")
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
    )
    return re.sub(r"\s+", " ", text).strip()


def _normalize_message(m: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    msg_id = m.get("id")
    if not msg_id:
        return None
    try:
        sender = (m.get("from") or {}).get("emailAddress", {}).get("address", "") or ""
    except Exception:
        sender = ""
    subject     = m.get("subject") or ""
    received_dt = m.get("receivedDateTime") or ""
    weblink     = m.get("webLink") or ""
    body_preview = m.get("bodyPreview") or ""
    body_obj    = m.get("body") or {}
    body_type   = (body_obj.get("contentType") or "").lower()
    body_content = body_obj.get("content") or ""
    if body_content:
        body_text = _strip_html(body_content) if body_type == "html" else body_content.strip()
    else:
        body_text = body_preview.strip()
    content = f"Subject: {subject}\nFrom: {sender}\nReceived: {received_dt}\n\n{body_text}".strip()
    return {
        "message_id": msg_id,
        "subject":    subject,
        "sender":     sender,
        "received_dt": received_dt,
        "weblink":    weblink,
        "content":    content,
    }


def _chunk_by_words(text: str, chunk_words: int, overlap_ratio: float) -> List[str]:
    if not text:
        return []
    words = text.split()
    if not words:
        return []
    chunk_words   = max(50, int(chunk_words))
    overlap_ratio = max(0.0, min(float(overlap_ratio), 0.5))
    overlap       = int(chunk_words * overlap_ratio)
    step          = max(1, chunk_words - overlap)
    chunks: List[str] = []
    for start in range(0, len(words), step):
        end   = start + chunk_words
        chunk = " ".join(words[start:end]).strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(words):
            break
    return chunks


def _chunk_id(message_id: str, idx: int) -> str:
    return f"{message_id}::c{idx}"


def _message_id_from_chunk_id(chunk_id: str) -> str:
    return chunk_id.split("::c", 1)[0]


# The tests for HTML stripping:
class TestStripHtml:
    """Tests for the HTML-to-plaintext conversion function."""

    def test_empty_string(self):
        """Empty input should return empty output."""
        assert _strip_html("") == ""

    def test_none_input(self):
        """Falsy input should return empty string."""
        assert _strip_html(None) == ""

    def test_plain_text_passthrough(self):
        """Text with no HTML tags should pass through unchanged."""
        assert _strip_html("Hello world") == "Hello world"

    def test_simple_tags_removed(self):
        """Basic HTML tags like p and b should be stripped."""
        result = _strip_html("<p>Hello <b>world</b></p>")
        assert "Hello" in result
        assert "world" in result
        assert "<" not in result
        assert ">" not in result

    def test_script_blocks_removed(self):
        """script blocks and their content should be removed entirely."""
        html = "<p>Before</p><script>alert('xss')</script><p>After</p>"
        result = _strip_html(html)
        assert "alert" not in result
        assert "Before" in result
        assert "After" in result

    def test_style_blocks_removed(self):
        """style blocks and their content should be removed entirely."""
        html = "<style>.red { color: red; }</style><p>Visible text</p>"
        result = _strip_html(html)
        assert "color" not in result
        assert "Visible text" in result

    def test_html_entities_decoded(self):
        """Common HTML entities should be decoded to their characters."""
        result = _strip_html("Tom &amp; Jerry &lt;3 &gt; fun")
        assert result == "Tom & Jerry <3 > fun"

    def test_nbsp_decoded(self):
        """&nbsp; should be converted to a regular space."""
        assert _strip_html("Hello&nbsp;world") == "Hello world"

    def test_whitespace_collapsed(self):
        """Multiple whitespace characters should collapse to single spaces."""
        result = _strip_html("<p>Hello</p>     <p>world</p>")
        assert result == "Hello world"

    def test_nested_tags(self):
        """Deeply nested HTML should still be fully stripped."""
        result = _strip_html("<div><table><tr><td><span>Deep</span></td></tr></table></div>")
        assert result == "Deep"

    def test_multiline_html(self):
        """Multi-line HTML content should be handled correctly."""
        html = "<p>Line one</p>\n<p>Line two</p>\n<p>Line three</p>"
        result = _strip_html(html)
        assert "Line one" in result
        assert "Line two" in result
        assert "Line three" in result


# The message normalisation tests:
class TestNormalizeMessage:
    """Tests for Graph API message normalisation."""

    def test_valid_message(self):
        """A complete Graph API message should normalise to the expected fields."""
        msg = {
            "id": "ABC123",
            "subject": "Test Subject",
            "from": {"emailAddress": {"address": "alice@example.com"}},
            "receivedDateTime": "2026-01-15T10:30:00Z",
            "webLink": "https://outlook.office.com/mail/id/ABC123",
            "bodyPreview": "Short preview...",
            "body": {"contentType": "text", "content": "Full body text here."},
        }
        result = _normalize_message(msg)
        assert result is not None
        assert result["message_id"] == "ABC123"
        assert result["subject"]    == "Test Subject"
        assert result["sender"]     == "alice@example.com"
        assert result["received_dt"] == "2026-01-15T10:30:00Z"
        assert "Full body text here." in result["content"]

    def test_missing_id_returns_none(self):
        """A message without an id field should return None."""
        assert _normalize_message({"subject": "No ID", "body": {"content": "text"}}) is None

    def test_empty_id_returns_none(self):
        """A message with an empty string id should return None."""
        assert _normalize_message({"id": "", "subject": "Empty ID"}) is None

    def test_missing_sender_handled(self):
        """A message without sender info should not crash and sender defaults to empty string."""
        result = _normalize_message({"id": "X1", "subject": "No sender", "body": {"content": "text"}})
        assert result is not None
        assert result["sender"] == ""

    def test_html_body_stripped(self):
        """HTML body content should be converted to plain text."""
        msg = {
            "id": "H1",
            "subject": "HTML email",
            "body": {"contentType": "html", "content": "<p>Hello <b>world</b></p>"},
        }
        result = _normalize_message(msg)
        assert result is not None
        assert "<p>" not in result["content"]
        assert "Hello" in result["content"]
        assert "world" in result["content"]

    def test_falls_back_to_body_preview(self):
        """When body.content is empty, bodyPreview should be used instead."""
        msg = {
            "id": "P1",
            "subject": "Preview only",
            "bodyPreview": "This is the preview text",
            "body": {"contentType": "text", "content": ""},
        }
        result = _normalize_message(msg)
        assert result is not None
        assert "This is the preview text" in result["content"]

    def test_content_includes_metadata(self):
        """The content field should include subject, sender and date to improve retrieval."""
        msg = {
            "id": "M1",
            "subject": "Meeting Tomorrow",
            "from": {"emailAddress": {"address": "bob@example.com"}},
            "receivedDateTime": "2026-03-01T09:00:00Z",
            "body": {"contentType": "text", "content": "See you at 2pm."},
        }
        result = _normalize_message(msg)
        assert "Subject: Meeting Tomorrow" in result["content"]
        assert "From: bob@example.com" in result["content"]
        assert "Received: 2026-03-01T09:00:00Z" in result["content"]
        assert "See you at 2pm." in result["content"]

    def test_missing_all_optional_fields(self):
        """A message with only an ID should normalise without errors."""
        result = _normalize_message({"id": "BARE"})
        assert result is not None
        assert result["message_id"] == "BARE"
        assert result["subject"]    == ""
        assert result["sender"]     == ""


# Chunking tests:
class TestChunkByWords:
    """Tests for the word-based text chunking function."""

    def test_empty_string(self):
        """Empty input should return an empty list."""
        assert _chunk_by_words("", 100, 0.1) == []

    def test_none_input(self):
        """Falsy input should return an empty list."""
        assert _chunk_by_words(None, 100, 0.1) == []

    def test_short_text_single_chunk(self):
        """Text shorter than chunk_words should return a single chunk."""
        text = "one two three four five"
        chunks = _chunk_by_words(text, 100, 0.1)
        assert len(chunks) == 1
        assert chunks[0] == text

    def test_exact_chunk_size(self):
        """Text with exactly chunk_words words should return one chunk."""
        chunks = _chunk_by_words(" ".join(["word"] * 50), 50, 0.0)
        assert len(chunks) == 1

    def test_multiple_chunks_produced(self):
        """Long text should be split into multiple chunks."""
        chunks = _chunk_by_words(" ".join(["word"] * 200), 50, 0.0)
        assert len(chunks) == 4

    def test_overlap_produces_more_chunks(self):
        """Overlapping chunks should result in more chunks than non-overlapping."""
        text = " ".join(["word"] * 200)
        assert len(_chunk_by_words(text, 100, 0.2)) > len(_chunk_by_words(text, 100, 0.0))

    def test_chunk_words_clamped_minimum(self):
        """chunk_words below 50 should be clamped to 50."""
        chunks = _chunk_by_words(" ".join(["word"] * 100), 10, 0.0)
        assert len(chunks) == 2

    def test_overlap_ratio_clamped_maximum(self):
        """overlap_ratio above 0.5 should be clamped to 0.5."""
        chunks = _chunk_by_words(" ".join(["word"] * 100), 50, 0.9)
        assert len(chunks) >= 3

    def test_overlap_ratio_clamped_negative(self):
        """Negative overlap_ratio should be clamped to 0.0."""
        text = " ".join(["word"] * 100)
        assert len(_chunk_by_words(text, 50, -0.5)) == len(_chunk_by_words(text, 50, 0.0))

    def test_all_chunks_non_empty(self):
        """Every chunk produced should be a non-empty string."""
        chunks = _chunk_by_words(" ".join(["word"] * 150), 50, 0.1)
        for chunk in chunks:
            assert len(chunk.strip()) > 0

    def test_chunks_cover_all_content(self):
        """The first and last words of the input should appear somewhere in the chunks."""
        text = "FIRST " + " ".join(["middle"] * 100) + " LAST"
        all_text = " ".join(_chunk_by_words(text, 50, 0.1))
        assert "FIRST" in all_text
        assert "LAST" in all_text


# Chunk ID round-trip tests: 
class TestChunkIdRoundTrip:
    """Tests for chunk ID generation and message_id extraction."""

    def test_basic_round_trip(self):
        """Creating a chunk_id and extracting the message_id should return the original."""
        msg_id = "ABC123XYZ"
        assert _message_id_from_chunk_id(_chunk_id(msg_id, 0)) == msg_id

    def test_multiple_chunks_same_message(self):
        """Different chunk indices for the same message should all resolve to the same message_id."""
        msg_id = "MSG_001"
        for idx in range(10):
            assert _message_id_from_chunk_id(_chunk_id(msg_id, idx)) == msg_id

    def test_chunk_id_format(self):
        """chunk_id should follow the format message_id::c<index>."""
        assert _chunk_id("TEST", 5) == "TEST::c5"

    def test_message_id_with_special_characters(self):
        """Graph API message IDs with special characters should round-trip correctly."""
        msg_id = "AAMkADI2NDg0NmRiLTgxNTUtNDRhMi1iYjVmLWY0MzI="
        assert _message_id_from_chunk_id(_chunk_id(msg_id, 3)) == msg_id

    def test_chunk_index_preserved_in_id(self):
        """Different chunk indices should produce different chunk_ids."""
        ids = {_chunk_id("MSG", i) for i in range(5)}
        assert len(ids) == 5