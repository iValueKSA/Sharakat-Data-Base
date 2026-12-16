"""tbc-estithmar: شركة تطوير للمباني – فرص الاستثمار

Import app.adapters before this module (app/adapters.py registers this adapter at its bottom; same as new_source_adapters). (https://tbc.sa/Estithmar/buy.aspx).

Investment competitions for Ministry of Education assets (vacant education land, vacated and unfinished buildings,
parts of sports facilities). The listing is one ASP.NET page of repeated cards; each card's fields carry IDs of the form
ContentPlaceHolder1_repeaterCards_<Field>_<n>. Decisions (owner, 2026-12-16):

- Scope: a card is kept only when its city tag names an Al-Ahsa place (AHSA_TERMS). Asset-code prefixes are not used:
  the Al-Ahsa prefix is not in any sample, and a guessed prefix would be an invented rule.
- Identity: the asset code is the external id, as printed.
- Owner: never set from this page. The Ministry of Education logo is decoration, and the owner phrase lives in the
  booklet, which is not read here. Owner stays unset until a booklet is read.
- Booklet: the download control is an ASP.NET postback, not a URL. The postback target is kept in raw data only.
  It is not a link and is never shown as one.
- Price: the minimum bid is only in the booklet, so no price is stored from this page.
- Deadline: the competition closing date (DD-MM-YYYY), as ISO. The opening date is kept in raw data only.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup

from .adapters import BaseSourceAdapter, RawOpportunity, SourceBlocked
from .new_sources import USER_AGENT, _robots_allows, _robots_text, ahsa_terms_in
from .tbc_booklet import extract_fields, fingerprint, hidden_form_fields, read_pdf_text

BOOKLET_DELAY_SECONDS = 2.0
# Link-only rule (owner, 2026-12-16): Rasd never stores or serves the booklet file. The note points users to the source.
BOOKLET_NOTE = "الكراسة متاحة على موقع المصدر"
MAX_BOOKLETS_PER_RUN = 40
BOOKLET_CACHE_SUBDIR = "tbc_booklets"

TBC_KEY = "tbc-estithmar"
TBC_BASE = "https://tbc.sa"
TBC_LIST_PATH = "/Estithmar/buy.aspx"
TBC_LIST_URL = TBC_BASE + TBC_LIST_PATH

_CARD_FIELD = re.compile(r"^ContentPlaceHolder1_repeaterCards_([A-Za-z0-9]+)_(\d+)$")
_DATE = re.compile(r"^\s*(\d{1,2})-(\d{1,2})-(\d{4})\s*$")
_POSTBACK = re.compile(r"__doPostBack\('([^']+)'")
# Saudi Arabia's bounding box, so a swapped or malformed coordinate is refused rather than mapped.
_LAT_RANGE = (16.0, 33.5)
_LON_RANGE = (34.0, 56.0)


def _clean(value) -> str:
    return " ".join(str(value or "").split())


def parse_date(value) -> str | None:
    """'31-12-2026' -> '2026-12-31'. Anything else is None (not guessed)."""
    match = _DATE.match(str(value or ""))
    if not match:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_area(value) -> int | None:
    digits = re.sub(r"[^\d]", "", str(value or ""))
    return int(digits) if digits else None


def parse_coordinate(value, axis: str) -> float | None:
    try:
        number = float(str(value or "").strip())
    except ValueError:
        return None
    low, high = _LAT_RANGE if axis == "lat" else _LON_RANGE
    return number if low <= number <= high else None


def _field_value(node) -> str:
    if node is None:
        return ""
    if node.name == "input":
        return node.get("value") or ""
    return node.get_text(" ", strip=True)


def _card(fields: dict, index: int) -> dict:
    def value(name: str) -> str:
        return _field_value(fields.get(name))

    booklet = fields.get("lnkDownload")
    postback = None
    if booklet is not None:
        match = _POSTBACK.search(booklet.get("href") or "")
        postback = match.group(1) if match else None
    return {
        "index": index,
        "asset_code": _clean(value("Label1")),
        "city": _clean(value("Label2")),
        "category": _clean(value("LabelAs")),
        "asset_type": _clean(value("Label3")),
        "district": _clean(value("lblnbrhood")),
        "usage": _clean(value("lblAssetDesc")),
        "area_m2": parse_area(value("lblLandarea")),
        "open_date": parse_date(value("lblOpenDate")),
        "close_date": parse_date(value("lblCloseDate")),
        "duration_text": _clean(value("lblDurationtime")),
        "source_asset_id": _clean(value("hdnAssetid")),
        "latitude": parse_coordinate(value("hdncoordn"), "lat"),
        "longitude": parse_coordinate(value("hdncoorde"), "lon"),
        "booklet_postback": postback,
    }


def parse_listing(html: str) -> list[dict]:
    """Every card of the listing page, in page order. Cards are grouped by their repeater index."""
    soup = BeautifulSoup(html or "", "html.parser")
    cards: dict[int, dict] = {}
    for node in soup.find_all(id=_CARD_FIELD):
        match = _CARD_FIELD.match(node.get("id", ""))
        cards.setdefault(int(match.group(2)), {})[match.group(1)] = node
    return [_card(cards[index], index) for index in sorted(cards)]


def in_scope(card: dict) -> tuple[bool, str]:
    """Al-Ahsa by city tag only. Returns (kept, reason)."""
    if not card["asset_code"]:
        return False, "missing_asset_code"
    if ahsa_terms_in(card["city"]):
        return True, "ahsa_city"
    return False, "outside_scope" if card["city"] else "city_missing"


def title_for(card: dict) -> str:
    """Built only from the card's own words: category, asset type and district."""
    parts = [card["category"], card["asset_type"]]
    if card["district"]:
        parts.append(card["district"])
    return " - ".join(part for part in parts if part)


class BookletUnavailable(RuntimeError):
    pass


def booklet_cache_dir() -> Path | None:
    """Where booklets are cached. Without a configured folder nothing is downloaded (no cache, no download)."""
    base = os.getenv("TBC_BOOKLET_CACHE_DIR") or os.getenv("ATTACHMENT_DIR")
    return Path(base) / BOOKLET_CACHE_SUBDIR if base else None


def card_fingerprint(card: dict) -> str:
    """Changes only when the card changes (the position index is not part of the card)."""
    body = {key: value for key, value in card.items() if key != "index"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _cache_names(asset_code: str) -> tuple[str, str]:
    stem = hashlib.sha1(asset_code.encode("utf-8")).hexdigest()
    return stem + ".json", stem + ".pdf"


def load_cached(cache_dir: Path, card: dict) -> dict | None:
    meta_name, _pdf = _cache_names(card["asset_code"])
    path = cache_dir / meta_name
    if not path.exists():
        return None
    meta = json.loads(path.read_text(encoding="utf-8"))
    return meta if meta.get("card_fingerprint") == card_fingerprint(card) else None


def save_cache(cache_dir: Path, card: dict, pdf: bytes, fields: dict) -> dict:
    cache_dir.mkdir(parents=True, exist_ok=True)
    meta_name, pdf_name = _cache_names(card["asset_code"])
    (cache_dir / pdf_name).write_bytes(pdf)
    meta = {"asset_code": card["asset_code"], "card_fingerprint": card_fingerprint(card),
            "pdf_sha256": fingerprint(pdf), "fetched_at": datetime.now(timezone.utc).isoformat(), "fields": fields}
    (cache_dir / meta_name).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta


async def download_booklet(client, card: dict, hidden: dict) -> bytes:
    """The same postback a browser sends when the card's booklet control is clicked (ASP.NET state from the listing)."""
    target = card.get("booklet_postback")
    if not target:
        raise BookletUnavailable("no booklet control on the card")
    data = {**hidden, "__EVENTTARGET": target, "__EVENTARGUMENT": ""}
    response = await client.post(TBC_LIST_URL, data=data, headers={"User-Agent": USER_AGENT, "Accept-Language": "ar"})
    content = response.content or b""
    if response.status_code != 200 or not content.startswith(b"%PDF"):
        raise BookletUnavailable(f"booklet postback returned HTTP {response.status_code} without a PDF")
    return content


def _same(a, b) -> bool:
    return a is None or b is None or abs(float(a) - float(b)) < 1e-6


def to_raw(card: dict, booklet: dict | None = None) -> RawOpportunity:
    """Card fields, plus the booklet's explicit fields when the booklet was read. Nothing is inferred."""
    fields = booklet or {}
    area = card["area_m2"] or fields.get("area_m2")
    booklet_deadline = fields.get("deadline")
    lat = card["latitude"] if card["latitude"] is not None else fields.get("latitude")
    lon = card["longitude"] if card["longitude"] is not None else fields.get("longitude")
    return RawOpportunity(
        external_id=card["asset_code"],
        title=title_for(card),
        url=TBC_LIST_URL,
        owner=fields.get("owner"),                       # only the explicit booklet phrase; never the publisher or a logo
        location=card["city"],
        area_text=f"{int(area)} م2" if area else None,
        contract_text=fields.get("duration_text"),
        deadline=card["close_date"] or booklet_deadline,
        status=None,
        reference=card["asset_code"],
        description=None,       # the card shows a countdown ("ends in 15 days"), which goes stale: not stored as text
        latitude=lat,
        longitude=lon,
        raw={
            "opportunity_type": None,
            "asset_code": card["asset_code"],
            "asset_type": card["asset_type"],
            "category": card["category"],
            "usage": card["usage"],
            "district": card["district"],
            "city": card["city"],
            "area_m2": area,
            "open_date": card["open_date"],
            "close_date": card["close_date"],
            "duration_text": card["duration_text"],
            "source_asset_id": card["source_asset_id"],
            "booklet_postback": card["booklet_postback"],
            "booklet_read": booklet is not None,
            "booklet_note": BOOKLET_NOTE if booklet is not None else None,
            "owner_evidence": fields.get("owner_evidence"),
            "owner_source": "explicit booklet phrase" if fields.get("owner") else "not stated in the booklet",
            "grace_text": fields.get("grace_text"),
            "min_bid_sar": fields.get("min_bid_sar"),
            "booklet_deadline": booklet_deadline,
            "deadline_mismatch": bool(card["close_date"] and booklet_deadline and card["close_date"] != booklet_deadline),
            "coordinate_mismatch": not (_same(card["latitude"], fields.get("latitude"))
                                        and _same(card["longitude"], fields.get("longitude"))),
            "booklet_pdf_sha256": booklet.get("pdf_sha256") if booklet else None,
        },
        location_source_filtered=True,
    )


class TbcEstithmarAdapter(BaseSourceAdapter):
    """Reads the listing, keeps Al-Ahsa cards only, and reads each in-scope card's booklet once (cached)."""
    key = TBC_KEY
    url = TBC_LIST_URL

    def __init__(self):
        self.metrics = {}
        self.diagnostics = []
        self.raw_candidates = []

    async def fetch(self, client):
        if not _robots_allows(await _robots_text(client, TBC_BASE), TBC_LIST_PATH):
            raise SourceBlocked("tbc.sa robots.txt disallows the Estithmar listing")
        response = await client.get(self.url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ar"})
        if response.status_code in (401, 403, 429):
            raise SourceBlocked(f"tbc.sa refused the listing (HTTP {response.status_code})")
        if response.status_code != 200:
            raise RuntimeError(f"tbc.sa listing returned HTTP {response.status_code}")
        cards = parse_listing(response.text)
        hidden = hidden_form_fields(BeautifulSoup(response.text, "html.parser"))
        cache_dir = booklet_cache_dir()
        records, counts = [], Counter({"cards_read": len(cards)})
        downloads = 0
        for card in cards:
            kept, reason = in_scope(card)
            counts[reason] += 1
            if not kept:
                continue
            booklet = None
            if cache_dir is None:
                counts["booklet_cache_not_configured"] += 1
            else:
                booklet = load_cached(cache_dir, card)
                if booklet is not None:
                    counts["booklet_cached"] += 1
                elif not card.get("booklet_postback"):
                    counts["booklet_no_control"] += 1
                elif downloads >= MAX_BOOKLETS_PER_RUN:
                    counts["booklet_deferred_run_cap"] += 1
                else:
                    if downloads:
                        await asyncio.sleep(BOOKLET_DELAY_SECONDS)
                    downloads += 1
                    try:
                        pdf = await download_booklet(client, card, hidden)
                        booklet = save_cache(cache_dir, card, pdf, extract_fields(read_pdf_text(pdf)))
                        counts["booklet_downloaded"] += 1
                    except Exception as error:  # noqa: BLE001 - one booklet never fails the whole sync
                        counts["booklet_failed"] += 1
                        self.diagnostics.append({"asset_code": card["asset_code"], "error": type(error).__name__})
            if booklet is not None and booklet.get("fields", {}).get("owner"):
                counts["owner_from_booklet"] += 1
            records.append(to_raw(card, booklet["fields"] if booklet else None))
        self.metrics = {**dict(counts), "in_scope": len(records), "records": len(records)}
        return records, 1
