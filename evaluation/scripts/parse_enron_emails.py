"""
parse_enron_emails.py

Parses selected raw Enron email files into the same format used by the synthetic email corpus. It takes raw files
from the Dasovich Enron subset, assigns stable EN001-EN050 identifiers, writes cleaned text files, and records the mapping
between the new IDs and original filenames for traceability. This makes the Enron corpus usable by the same
evaluation and ingestion scripts as the synthetic corpus.

Input:
evaluation/email_source_files/enron_emails/original_enron_emails/

Outputs:
evaluation/email_source_files/enron_emails/parsed_emails/EN001.txt ... EN050.txt
evaluation/core_data/enron_mapping.csv

Output format per file:
EN001

Subject: <subject>
From: <sender>
Date: <date>

<cleaned body text>

Usage:
python evaluation/scripts/parse_enron_emails.py
"""

import csv
import os
import quopri
import re
from email import message_from_file
from email.header import decode_header


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
EVAL_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))

INPUT_DIR = os.path.join(
    EVAL_DIR, "email_source_files", "enron_emails", "original_enron_emails",
)
OUTPUT_DIR = os.path.join(
    EVAL_DIR, "email_source_files", "enron_emails", "parsed_emails",
)
MAPPING_CSV = os.path.join(EVAL_DIR, "core_data", "enron_mapping.csv")


def _decode_str(value: str) -> str:
    """
    Decode an email header value into a readable string. Some Enron headers use RFC 2047 encoding, handles both encoded and plain
    headers without breaking on either.
    """
    if not value:
        return ""

    parts = decode_header(value)
    decoded = []

    for part, encoding in parts:
        if isinstance(part, bytes):
            try:
                decoded.append(part.decode(encoding or "utf-8", errors="replace"))
            except Exception:
                decoded.append(part.decode("latin-1", errors="replace"))
        else:
            decoded.append(part)

    return " ".join(decoded).strip()


def _clean_body(raw: str) -> str:
    """
    Clean body text from a raw Enron email. Removes quoted-printable artefacts, strips Enron internal X-headers that
    sometimes bleed into the body, and collapses excessive blank lines.
    """
    if not raw:
        return ""

    try:
        decoded = quopri.decodestring(raw.encode("latin-1")).decode("utf-8", errors="replace")
    except Exception:
        decoded = raw

    lines = decoded.splitlines()
    skip_prefixes = (
        "X-From:", "X-To:", "X-cc:", "X-bcc:",
        "X-Folder:", "X-Origin:", "X-FileName:",
    )

    cleaned_lines = [
        line for line in lines
        if not any(line.startswith(prefix) for prefix in skip_prefixes)
    ]

    text = "\n".join(cleaned_lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_sender_display(raw_from: str) -> str:
    """
    Extract a readable sender name from the X-From field. The Enron X-From often includes a long LDAP path after the display name,
    so strip everything after the angle bracket and clean up any quotes.
    """
    if not raw_from:
        return ""

    clean = re.sub(r"\s*<[^>]*>", "", raw_from).strip()
    clean = clean.strip('"').strip("'").strip()
    return clean if clean else raw_from.strip()


def parse_enron_file(filepath: str) -> dict:
    """
    Parse a single raw Enron email file into a dict of fields.

    Uses Python's email parser first since most files follow the expected RFC
    header format. Falls back to a manual parse if that fails so one malformed
    file doesn't stop the whole run.
    """
    filename = os.path.basename(filepath)
    result = {"filename": filename, "subject": "", "sender": "", "date": "", "body": ""}

    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except Exception as exc:
        print(f"couldn't read {filename}: {exc}")
        return result

    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            msg = message_from_file(f)

        subject = _decode_str(msg.get("Subject", ""))
        result["subject"] = subject if subject else "(no subject)"

        x_from = msg.get("X-From", "")
        from_addr = msg.get("From", "")
        result["sender"] = _extract_sender_display(x_from) if x_from else _decode_str(from_addr)
        result["date"] = _decode_str(msg.get("Date", ""))

        body_raw = ""
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    payload = part.get_payload(decode=False)
                    if payload:
                        body_raw += str(payload)
        else:
            payload = msg.get_payload(decode=False)
            if payload:
                body_raw = str(payload)

        result["body"] = _clean_body(body_raw)

    except Exception as exc:
        print(f"email parser failed on {filename}, using fallback: {exc}")

        lines = content.splitlines()
        in_body = False
        body_lines = []

        for line in lines:
            if in_body:
                body_lines.append(line)
            elif line.strip() == "":
                in_body = True
            elif line.startswith("Subject:"):
                result["subject"] = line[len("Subject:"):].strip() or "(no subject)"
            elif line.startswith("X-From:"):
                result["sender"] = _extract_sender_display(line[len("X-From:"):].strip())
            elif line.startswith("From:") and not result["sender"]:
                result["sender"] = line[len("From:"):].strip()
            elif line.startswith("Date:"):
                result["date"] = line[len("Date:"):].strip()

        result["body"] = _clean_body("\n".join(body_lines))

    return result


def format_en_file(en_id: str, parsed: dict) -> str:
    """
    Format a parsed email into the EN001-style plain-text format. Keeping this aligned with the synthetic E001-E050 format means both
    corpora work with the same ingestion and evaluation scripts.
    """
    lines = [
        en_id, "",
        f"Subject: {parsed['subject']}",
        f"From: {parsed['sender']}",
        f"Date: {parsed['date']}",
        "",
        parsed["body"],
    ]
    return "\n".join(lines)


def main() -> None:
    """Parse the raw Enron files and write the cleaned corpus and mapping CSV."""
    print(f"input:   {INPUT_DIR}")
    print(f"output:  {OUTPUT_DIR}")
    print(f"mapping: {MAPPING_CSV}\n")

    if not os.path.isdir(INPUT_DIR):
        print(f"input directory not found: {INPUT_DIR}")
        return

    raw_files = sorted([
        filename for filename in os.listdir(INPUT_DIR)
        if not filename.startswith(".")
        and os.path.isfile(os.path.join(INPUT_DIR, filename))
    ])

    if not raw_files:
        print(f"no raw files found in {INPUT_DIR}")
        return

    print(f"found {len(raw_files)} source files")

    if len(raw_files) > 50:
        print("more than 50 files found, using first 50 in sorted order")
        raw_files = raw_files[:50]
    elif len(raw_files) < 50:
        print(f"only {len(raw_files)} files found, continuing with what's available")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(MAPPING_CSV), exist_ok=True)

    mapping_rows = []
    success_count = 0
    warn_count = 0

    print()

    for idx, filename in enumerate(raw_files, start=1):
        en_id = f"EN{idx:03d}"
        filepath = os.path.join(INPUT_DIR, filename)

        print(f"{filename:30s} -> {en_id}", end="")

        parsed = parse_enron_file(filepath)
        body_len = len(parsed["body"])

        if body_len < 20:
            print(f"  warning: body only {body_len} chars")
            warn_count += 1
        else:
            print(f"  ok ({body_len} chars)")
            success_count += 1

        out_path = os.path.join(OUTPUT_DIR, f"{en_id}.txt")
        formatted = format_en_file(en_id, parsed)

        with open(out_path, "w", encoding="utf-8") as f:
            f.write(formatted)

        mapping_rows.append({
            "enron_id": en_id,
            "original_filename": filename,
            "sender": parsed["sender"],
            "subject": parsed["subject"],
            "date": parsed["date"],
        })

    with open(MAPPING_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=["enron_id", "original_filename", "sender", "subject", "date"],
        )
        writer.writeheader()
        writer.writerows(mapping_rows)

    print(f"\ndone")
    print(f"files written: {len(mapping_rows)}")
    print(f"ok: {success_count}")
    print(f"warnings: {warn_count}")

    if warn_count > 0:
        print("\nsome emails had very short or empty bodies")
        print("check the matching EN*.txt files against the original source files")


if __name__ == "__main__":
    main()