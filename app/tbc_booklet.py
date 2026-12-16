"""tbc-estithmar booklets (كراسة بيانات الأصل): read the explicit fields, never guess.

PDF text from pypdf puts stray spaces inside Arabic words ("الساع ة"), so matching runs on a compact copy of the text:
whitespace and tatweel removed. Numbers and Latin labels survive that. Every pattern below quotes the booklet's own words.
"""
from __future__ import annotations

import hashlib
import re
from io import BytesIO

OWNER_PHRASE = "وزارة التعليم"          # the explicit owner phrase in the contract text: "وزارة التعليم (المالك)"
_OWNER = re.compile(r"وزارةالتعليم\(المالك\)")
_DURATION = re.compile(r"(\d{1,3})\(سنة[^)]*\)مدةالاستثمار")
_GRACE = re.compile(r"([؀-ۿ]+)فترةالسماح")
_MIN_BID = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)الحدالأدنىللعرضالمالي")
_COORD = re.compile(r"N(\d{1,2}\.\d+)E(\d{1,2}\.\d+)")
_DEADLINE = re.compile(r"الموافق(\d{4})-(\d{2})-(\d{2})")
_AREA = re.compile(r"([\d,]+(?:\.\d+)?)\(م2")
_LAT_RANGE = (16.0, 33.5)
_LON_RANGE = (34.0, 56.0)


def compact(text: str) -> str:
    return re.sub(r"[\sـ]+", "", text or "")


def read_pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_fields(text: str) -> dict:
    """Every field the booklet states explicitly. A field that is not found is None, never a default."""
    c = compact(text)
    owner = OWNER_PHRASE if _OWNER.search(c) else None
    duration = _DURATION.search(c)
    grace = _GRACE.search(c)
    min_bid = _MIN_BID.search(c)
    coord = _COORD.search(c)
    deadline = _DEADLINE.search(c)
    area = _AREA.search(c)
    lat = lon = None
    if coord:
        lat, lon = float(coord.group(1)), float(coord.group(2))
        if not (_LAT_RANGE[0] <= lat <= _LAT_RANGE[1] and _LON_RANGE[0] <= lon <= _LON_RANGE[1]):
            lat = lon = None
    return {
        "owner": owner,
        "owner_evidence": "وزارة التعليم (المالك)" if owner else None,
        "duration_text": f"{int(duration.group(1))} سنة" if duration else None,
        "grace_text": grace.group(1) if grace else None,
        "min_bid_sar": int(min_bid.group(1).replace(",", "")) if min_bid else None,
        "latitude": lat,
        "longitude": lon,
        "deadline": f"{deadline.group(1)}-{deadline.group(2)}-{deadline.group(3)}" if deadline else None,
        "area_m2": float(area.group(1).replace(",", "")) if area else None,
    }


def hidden_form_fields(soup) -> dict:
    """ASP.NET state from the listing page: every hidden input outside the repeater, as a browser would post it."""
    fields = {}
    for node in soup.find_all("input", attrs={"type": "hidden"}):
        name = node.get("name") or ""
        if name and "repeaterCards" not in name:
            fields[name] = node.get("value") or ""
    return fields
