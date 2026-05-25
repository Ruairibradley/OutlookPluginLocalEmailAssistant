"""
test_main_helpers.py

The unit tests for the helper functions in main.py. Tests cover build_prompt which is the RAG prompt assembly,
extract_eids_from_subjects which is the email ID regrex extraction for evaluation, _looks_like_refusal which is heuristic
refusal detection, and _require_token which is the authorisation header parsing.

Again, functions are re-implemented locally to avoid importing full FastAPI app, model loading avoided for testing.

"""

import pytest
import re
from typing import List, Dict, Any, Optional
from fastapi import HTTPException


# Local copies of the pure helper functions from main.py:
EID_RE = re.compile(r"\bE\d{3}\b", flags=re.IGNORECASE)


def _extract_eids_from_subjects(subjects: List[str]) -> List[str]:
    found = []
    for s in subjects:
        m = EID_RE.search(s or "")
        if m:
            found.append(m.group(0).upper())
    out = []
    seen = set()
    for eid in found:
        if eid not in seen:
            seen.add(eid)
            out.append(eid)
    return out


def _looks_like_refusal(answer: str) -> bool:
    a = (answer or "").lower()
    return ("i don't know" in a) or ("not contained" in a) or ("based on the indexed emails" in a)


def _require_token(authorization: Optional[str]) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    return authorization.split(" ", 1)[1].strip()


def build_prompt(question: str, results: List[Dict[str, Any]]) -> str:
    sources = []
    for i, r in enumerate(results, start=1):
        sources.append(
            f"[{i}] Subject: {r['subject']}\nFrom: {r['sender']}\n"
            f"Received: {r['received_dt']}\nLink: {r['weblink']}\n\n{r['content']}"
        )
    return (
        "Answer the question using ONLY the SOURCES below.\n"
        "If the answer cannot be reasonably inferred from the sources, say you don't know.\n"
        "Cite sources using [1], [2], etc.\n\n"
        "SOURCES:\n" + "\n\n".join(sources) + "\n\n"
        "QUESTION:\n" + question + "\n\n"
        "ANSWER:\n"
    )


# EID extraction tests (extracting E001-E050 for GT analysis from subject of emails)
class TestExtractEids:
    """Tests for extracting dataset email IDs from subject strings."""

    def test_single_eid(self):
        """Should extract a single E-ID from a subject."""
        assert _extract_eids_from_subjects(["E001 - Fire alarm testing"]) == ["E001"]

    def test_multiple_subjects(self):
        """Should extract one E-ID from each subject in order."""
        subjects = [
            "E001 - Fire alarm testing",
            "E042 - Library hours update",
            "E003 - Assessment brief",
        ]
        assert _extract_eids_from_subjects(subjects) == ["E001", "E042", "E003"]

    def test_deduplication(self):
        """Duplicate E-IDs across subjects should be de-duplicated."""
        assert _extract_eids_from_subjects(["E001 - First", "E001 - Duplicate"]) == ["E001"]

    def test_case_insensitive(self):
        """E-IDs should be found regardless of case and normalised to uppercase."""
        assert _extract_eids_from_subjects(["e005 - lowercase subject"]) == ["E005"]

    def test_no_eids_found(self):
        """Subjects without E-IDs should return an empty list."""
        assert _extract_eids_from_subjects(["Regular email subject", "No IDs here"]) == []

    def test_empty_subjects_list(self):
        """Empty subject list should return empty result."""
        assert _extract_eids_from_subjects([]) == []

    def test_none_in_subjects(self):
        """None values in the subjects list should be handled safely."""
        assert _extract_eids_from_subjects([None, "E010 - Valid"]) == ["E010"]

    def test_preserves_order(self):
        """E-IDs should be returned in order of first appearance."""
        subjects = ["E050 - Last", "E001 - First", "E025 - Middle"]
        assert _extract_eids_from_subjects(subjects) == ["E050", "E001", "E025"]

    def test_eid_must_be_three_digits(self):
        """E followed by fewer or more than 3 digits should not match."""
        assert _extract_eids_from_subjects(["E01 short", "E0001 too long", "E12 nope"]) == []


# Refusal detection tests:
class TestLooksLikeRefusal:
    """Tests for the heuristic refusal detection function."""

    def test_i_dont_know(self):
        """Standard 'I don't know' phrasing should be detected."""
        assert _looks_like_refusal("I don't know based on the provided sources.") is True

    def test_not_contained(self):
        """'not contained' phrasing should be detected."""
        assert _looks_like_refusal("The information is not contained in the sources.") is True

    def test_based_on_indexed_emails(self):
        """Reference to 'indexed emails' should be detected."""
        assert _looks_like_refusal("I don't know based on the indexed emails.") is True

    def test_normal_answer_not_refusal(self):
        """A substantive answer should not be flagged as a refusal."""
        assert _looks_like_refusal("The fire alarm test is on Wednesday at 3pm.") is False

    def test_empty_string(self):
        """An empty answer should not be flagged as a refusal."""
        assert _looks_like_refusal("") is False

    def test_none_input(self):
        """None input should not crash and should return False."""
        assert _looks_like_refusal(None) is False

    def test_case_insensitive(self):
        """Refusal detection should be case-insensitive."""
        assert _looks_like_refusal("I DON'T KNOW about that.") is True


# Token extraction tests:
class TestRequireToken:
    """Tests for Bearer token extraction from Authorization headers."""

    def test_valid_bearer_token(self):
        """A valid Bearer header should return the token."""
        assert _require_token("Bearer abc123xyz") == "abc123xyz"

    def test_bearer_case_insensitive(self):
        """The bearer prefix should be matched case-insensitively."""
        assert _require_token("bearer mytoken") == "mytoken"

    def test_missing_header_raises_401(self):
        """None Authorization header should raise HTTP 401."""
        with pytest.raises(HTTPException) as exc_info:
            _require_token(None)
        assert exc_info.value.status_code == 401

    def test_empty_header_raises_401(self):
        """Empty Authorization header should raise HTTP 401."""
        with pytest.raises(HTTPException) as exc_info:
            _require_token("")
        assert exc_info.value.status_code == 401

    def test_non_bearer_scheme_raises_401(self):
        """Non-Bearer auth scheme should raise HTTP 401."""
        with pytest.raises(HTTPException) as exc_info:
            _require_token("Basic dXNlcjpwYXNz")
        assert exc_info.value.status_code == 401

    def test_token_preserved_correctly(self):
        """The token value should be returned exactly as provided after the Bearer prefix."""
        token = _require_token("Bearer eyJ0eXAiOiJKV1Q.payload.signature")
        assert token == "eyJ0eXAiOiJKV1Q.payload.signature"


# Prompt building tests: 
class TestBuildPrompt:
    """Tests for RAG prompt assembly."""

    def _make_source(self, **kwargs):
        """Create a minimal source dict with sensible defaults."""
        defaults = {
            "subject":     "Test Subject",
            "sender":      "test@example.com",
            "received_dt": "2026-01-01T00:00:00Z",
            "weblink":     "https://outlook.office.com/mail/id/123",
            "content":     "Email body content here.",
        }
        defaults.update(kwargs)
        return defaults

    def test_prompt_includes_question(self):
        """The user's question should appear in the prompt."""
        prompt = build_prompt("When is the deadline?", [self._make_source()])
        assert "When is the deadline?" in prompt

    def test_prompt_includes_source_content(self):
        """Source email content should appear in the prompt."""
        prompt = build_prompt("test", [self._make_source(content="The deadline is Friday.")])
        assert "The deadline is Friday." in prompt

    def test_sources_numbered_sequentially(self):
        """Sources should be numbered [1], [2], [3] etc."""
        sources = [self._make_source(subject=f"Email {i}") for i in range(3)]
        prompt = build_prompt("test", sources)
        assert "[1]" in prompt
        assert "[2]" in prompt
        assert "[3]" in prompt

    def test_prompt_includes_citation_instruction(self):
        """The prompt should instruct the LLM to cite sources."""
        prompt = build_prompt("test", [self._make_source()])
        assert "Cite sources" in prompt

    def test_prompt_includes_refusal_instruction(self):
        """The prompt should instruct the LLM to say it doesn't know when appropriate."""
        prompt = build_prompt("test", [self._make_source()])
        assert "don't know" in prompt.lower()

    def test_source_metadata_included(self):
        """Source subject, sender, date and link should all appear in the prompt."""
        source = self._make_source(
            subject="Meeting Notes",
            sender="alice@example.com",
            received_dt="2026-03-15T14:00:00Z",
            weblink="https://outlook.office.com/mail/id/abc",
        )
        prompt = build_prompt("test", [source])
        assert "Meeting Notes" in prompt
        assert "alice@example.com" in prompt
        assert "2026-03-15T14:00:00Z" in prompt

    def test_empty_sources_still_produces_prompt(self):
        """Even with no sources the prompt should still contain the question."""
        prompt = build_prompt("What is this?", [])
        assert "What is this?" in prompt