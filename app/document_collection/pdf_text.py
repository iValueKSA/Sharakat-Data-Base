"""Bounded first-page phrase check for official PDFs.

The PDF is parsed in a short-lived child process (killed on timeout) from bytes passed
over stdin. Only the first two pages are extracted. Nothing is written to disk, and
only metadata (hash, size, page count, matched constant phrase, method, time) is kept.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timezone

MAX_PDF_BYTES = 15 * 1024 * 1024
MAX_PAGES = 2
PARSE_TIMEOUT_SECONDS = 20
MIN_EXTRACTED_CHARS = 40
METHOD = "pypdf-7.1.1-first-2-pages"

BOOKLET_PHRASES = ("كراسة الشروط والمواصفات",)
CONTRACT_PHRASES = ("مسودة العقد", "نموذج العقد", "مشروع العقد")

_STRIP = re.compile(r"[ـً-ٰٟۖ-ۭ​-‏‪-‮]")
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"})

_CHILD = r"""
import io, json, sys
from pypdf import PdfReader
data = sys.stdin.buffer.read()
try:
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        print(json.dumps({"error": "PDF_ENCRYPTED"}))
    else:
        parts = [(page.extract_text() or "") for page in reader.pages[:2]]
        print(json.dumps({"page_count": len(reader.pages), "text": "\n".join(parts)[:200000]}))
except Exception as exc:
    print(json.dumps({"error": "PDF_MALFORMED", "error_class": type(exc).__name__}))
"""


def normalize_arabic(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = _STRIP.sub("", text).translate(_ALEF)
    return re.sub(r"\s+", " ", text).strip()


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _match(text: str, phrases: tuple[str, ...]) -> tuple[str, str] | None:
    compact_text = _compact(text)
    for phrase in phrases:
        needle = _compact(normalize_arabic(phrase))
        if needle in compact_text:
            return phrase, "LOGICAL_ORDER"
        if needle[::-1] in compact_text:
            return phrase, "VISUAL_ORDER_REVERSED"
    return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def check_first_pages(data: bytes, *, phrases: tuple[str, ...],
                      timeout_seconds: int = PARSE_TIMEOUT_SECONDS) -> dict:
    """Return metadata only; the extracted text is discarded before returning."""
    base = {"method": METHOD, "checked_at": _now(), "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "max_pages": MAX_PAGES}
    if not data.startswith(b"%PDF-"):
        return {**base, "status": "PDF_MALFORMED"}
    if len(data) > MAX_PDF_BYTES:
        return {**base, "status": "PDF_TOO_LARGE"}
    try:
        proc = subprocess.run([sys.executable, "-I", "-c", _CHILD], input=data, capture_output=True,
                              timeout=timeout_seconds, check=False)
    except subprocess.TimeoutExpired:
        return {**base, "status": "PDF_PARSE_TIMEOUT"}
    except OSError:
        return {**base, "status": "PDF_PARSER_UNAVAILABLE"}
    try:
        out = json.loads(proc.stdout.decode("ascii"))
    except (ValueError, UnicodeDecodeError):
        return {**base, "status": "PDF_MALFORMED"}
    if "error" in out:
        return {**base, "status": out["error"]}
    text = normalize_arabic(out.get("text", ""))
    page_count = int(out.get("page_count") or 0)
    if len(_compact(text)) < MIN_EXTRACTED_CHARS:
        return {**base, "status": "PDF_TEXT_NOT_EXTRACTABLE", "page_count": page_count}
    hit = _match(text, phrases)
    if hit is None:
        return {**base, "status": "PDF_PHRASE_NOT_FOUND", "page_count": page_count,
                "pages_checked": min(MAX_PAGES, page_count)}
    phrase, order = hit
    return {**base, "status": "PHRASE_FOUND", "page_count": page_count,
            "pages_checked": min(MAX_PAGES, page_count), "matched_phrase": phrase, "text_order": order}
