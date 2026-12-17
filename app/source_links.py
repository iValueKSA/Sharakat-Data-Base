"""Technical source-link handling, separate from opportunity lifecycle semantics."""

from __future__ import annotations

import re
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlencode


UNAVAILABLE_CONFIRMED = "UNAVAILABLE_CONFIRMED"
TEMPORARILY_UNVERIFIABLE = "TEMPORARILY_UNVERIFIABLE"
VALID = "VALID"
REDIRECTED_VALID = "REDIRECTED_VALID"
MISSING = "MISSING"
INVALID = "INVALID"

SOURCE_PAGE_LABEL = "صفحة المصدر"   # fallback label: the publisher's page, never shown as the opportunity link
TEMPORARILY_UNVERIFIABLE_SHOWN = TEMPORARILY_UNVERIFIABLE
_RANK = {VALID: 0, REDIRECTED_VALID: 1, "UNVERIFIED": 2, TEMPORARILY_UNVERIFIABLE: 2, "SEARCH_LINK": 3}   # a search link never beats a direct link   # lower is preferred
_FURAS_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{2,199}$")
_TEMP_RENTAL_ALIASES = {"TemporaryRental": "TempRental", "TempRental": "TempRental"}


def furas_detail_url(reference: str | None, opportunity_type: str | None) -> str | None:
    """Build Furas's current public detail route using its source identifiers.

    The ArcGIS data layer calls this type ``TemporaryRental``; the public detail
    route expects the shorter ``TempRental`` value. Investment retains its value.
    """
    ref = str(reference or "").strip()
    if not ref or not _FURAS_REFERENCE.fullmatch(ref):
        return None
    source_type = str(opportunity_type or "").strip()
    if not source_type:
        return None
    route_type = _TEMP_RENTAL_ALIASES.get(source_type, source_type)
    return f"https://furas.momah.gov.sa/index.php/ar/opportunity/{quote(ref, safe='')}?{urlencode({'type': route_type})}"


INVEST_SAUDI_SEARCH_BASE = "https://investsaudi.sa/investment-opportunities"
# API ids of opportunity records whose search was checked in the browser (2026-12-17) and does NOT return the target
# first (or at all). For these the search link is not shown; the rule falls back to the best other link. Re-check when
# the site's search changes. 32289: "Al Ahsaa Independent Strategic Water Reservoir (ISWR)" → "No Opportunities found".
INVEST_SAUDI_SEARCH_NOT_FOUND = frozenset({32289})


def invest_saudi_search_url(title) -> str | None:
    """The public way to open one Invest Saudi opportunity (owner, 2026-12-17): the listing page filtered by the
    opportunity's title exactly as the API gives it, encoded with quote_plus (spaces become +). There is no per-
    opportunity public page. None when the title is missing."""
    from urllib.parse import quote_plus
    if not isinstance(title, str) or not title.strip():
        return None
    return f"{INVEST_SAUDI_SEARCH_BASE}?opportunities-search={quote_plus(title.strip())}"


@lru_cache(maxsize=1)
def _link_health_index() -> dict:
    path = Path(__file__).with_name("source_link_health.json")
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    return {int(row["source_record_id"]): row for row in rows
            if isinstance(row, dict) and row.get("source_record_id") is not None}


# Internal CMS and API addresses are never shown to anyone (owner rule, 2026-12-17): the CMS back end and the JSON
# API of a publisher are not public pages. Any URL that contains one of these markers is internal.
INTERNAL_URL_MARKERS = ("/backend/", "/wp-json/", "wp-admin", "/sectors-opportunities/")
INTERNAL_SOURCE_URL = "INTERNAL_SOURCE_URL"


def is_internal_url(url) -> bool:
    """True for a CMS/API address (see INTERNAL_URL_MARKERS). Non-strings and empty values are not internal."""
    if not isinstance(url, str) or not url:
        return False
    lowered = url.casefold()
    return any(marker in lowered for marker in INTERNAL_URL_MARKERS)


def public_safe_url(url):
    """The URL unchanged when it is public; None when it is an internal CMS/API address."""
    return None if is_internal_url(url) else url


_URL_KEYS = ("url", "historical_url", "checked_url", "stored_url")
_INTERNAL_IN_TEXT = re.compile(r"https?://[^\s\"'<>]*(?:/backend/|/wp-json/|wp-admin|/sectors-opportunities/)[^\s\"'<>]*", re.IGNORECASE)


def scrub_internal_text(value: str) -> str:
    """The text without any internal CMS/API address (a URL-only value becomes an empty string)."""
    return _INTERNAL_IN_TEXT.sub("", value).strip() if is_internal_url(value) else value


def scrub_internal_urls(value):
    """Backstop for every JSON response: a string that is an internal address becomes None; an internal address
    inside free text is removed from the text. Structure is kept, so no record is dropped."""
    if isinstance(value, dict):
        return {key: scrub_internal_urls(item) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub_internal_urls(item) for item in value]
    if isinstance(value, str) and is_internal_url(value):
        return None if value.strip().casefold().startswith(("http://", "https://")) else scrub_internal_text(value)
    return value


def resolve_source_link(record, source=None, audited_health: str | None = None) -> dict:
    """The one link rule for every output (list, detail, map, investor pages, dashboards, exports).

    An internal CMS/API address is never returned in any URL field: the link is marked INTERNAL_SOURCE_URL with no URL,
    so the shared fallback shows the publisher's listing page with the label "صفحة المصدر" instead."""
    link = _resolve_source_link(record, source, audited_health)
    if any(is_internal_url(link.get(key)) for key in _URL_KEYS):
        link = {**link, **{key: public_safe_url(link.get(key)) for key in _URL_KEYS}}
        if link.get("url") is None:
            link["link_health"] = INTERNAL_SOURCE_URL
    return link


def _resolve_source_link(record, source=None, audited_health: str | None = None) -> dict:
    """Resolve the display/export URL without altering raw or historical values."""
    if source is None:
        source = record.source
    stored_url = (getattr(record, "source_url", None) or "").strip() or None
    raw = getattr(record, "raw_data_json", None) or {}
    attributes = raw.get("attributes") if isinstance(raw, dict) else None
    attributes = attributes if isinstance(attributes, dict) else {}
    canonical_url = None
    if getattr(source, "source_key", None) == "furas":
        reference = (getattr(record, "source_reference_number", None)
                    or attributes.get("OPPORTUNITYID")
                    or getattr(record, "official_source_id_original", None)
                    or getattr(record, "source_opportunity_id", None))
        source_type = attributes.get("OPPORTUNITYTYPE")
        canonical_url = furas_detail_url(reference, source_type)

    if getattr(source, "source_key", None) == "invest-saudi":
        # The search link is built from the API title; the stored backend address is never used (see INTERNAL_URL_MARKERS).
        # Only the opportunity family is covered by the public opportunities search (project, PIF and regional records are not).
        family = raw.get("source_record_family") if isinstance(raw, dict) else None
        api_id = raw.get("id") if isinstance(raw, dict) else None
        search_url = invest_saudi_search_url(raw.get("title") if isinstance(raw, dict) else None) \
            if family == "opportunity" and api_id not in INVEST_SAUDI_SEARCH_NOT_FOUND else None
        if search_url is None:
            return {"url": None, "historical_url": stored_url, "checked_url": None, "checked_at": None,
                    "stored_url": stored_url, "link_health": MISSING, "url_repaired": False}
        return {"url": search_url, "historical_url": stored_url, "checked_url": search_url, "checked_at": None,
                "stored_url": stored_url, "link_health": "SEARCH_LINK", "url_repaired": True}

    current_url = canonical_url or stored_url
    # Stored status from the link check (app/link_status.py), used only when it was judged for this URL.
    from .link_status import BLOCKED_HERE, DEAD, GENERIC, OK, REDIRECTED, UNCHECKED, stored_status
    status = stored_status(record) if current_url else UNCHECKED
    if status != UNCHECKED:
        checked_at = getattr(record, "link_checked_at", None)
        base = {"historical_url": stored_url if current_url != stored_url else None, "checked_url": current_url,
                "checked_at": checked_at, "stored_url": stored_url, "url_repaired": bool(current_url != stored_url)}
        if status == DEAD:
            return {**base, "url": None, "link_health": UNAVAILABLE_CONFIRMED}
        if status == GENERIC:
            return {**base, "url": None, "link_health": "GENERIC_SOURCE_PAGE"}
        if status == REDIRECTED:
            return {**base, "url": getattr(record, "link_final_url", None) or current_url, "link_health": REDIRECTED_VALID}
        if status == OK:
            return {**base, "url": current_url, "link_health": VALID}
        if status == BLOCKED_HERE:
            return {**base, "url": current_url, "link_health": TEMPORARILY_UNVERIFIABLE}
    if current_url and getattr(source, "source_key", None) == "invest-saudi":
        generic_urls = {str(getattr(source, "base_url", "") or "").rstrip("/").casefold(),
                        str(getattr(source, "opportunities_url", "") or "").rstrip("/").casefold()}
        if current_url.rstrip("/").casefold() in generic_urls:
            return {"url": None, "historical_url": current_url,
                    "checked_url": current_url, "checked_at": None,
                    "stored_url": stored_url, "link_health": "GENERIC_SOURCE_PAGE",
                    "url_repaired": False}
    if not current_url:
        health = MISSING
    elif not current_url.startswith(("https://", "http://")):
        health = INVALID
    else:
        health = "UNVERIFIED"
    checked_at = None
    if audited_health is None and current_url:
        audit = _link_health_index().get(int(getattr(record, "id", 0) or 0))
        if audit and audit.get("url_sha256") == hashlib.sha256(current_url.encode("utf-8")).hexdigest():
            audited_health = audit.get("link_health")
            checked_at = audit.get("checked_at")
    health = audited_health or health
    if health not in {VALID, REDIRECTED_VALID, "UNVERIFIED"}:
        return {"url": None, "historical_url": stored_url or current_url,
                "checked_url": current_url,
                "checked_at": checked_at, "stored_url": stored_url, "link_health": health,
                "url_repaired": bool(current_url and current_url != stored_url)}
    return {"url": current_url, "historical_url": stored_url if current_url != stored_url else None,
            "checked_url": current_url,
            "checked_at": checked_at, "stored_url": stored_url, "link_health": health,
            "url_repaired": bool(current_url and current_url != stored_url)}


def public_source_links(records, not_found_ids=frozenset()) -> list:
    """(record, link) pairs for one Master, as the public page shows them (2026-12-10). THE shared rule.

    A record with an active recorded 404 (`not_found_ids`) is never shown as working:
      * if a working sibling of the same source exists, its link is withheld (url None);
      * if no sibling works, its link is kept but marked UNAVAILABLE_CONFIRMED, so it is not silently dropped.
    Within each source the most recently seen record comes first."""
    dead = set(not_found_ids or ())
    def recency(record):
        seen = getattr(record, "last_seen_at", None)
        return seen.timestamp() if seen else float("-inf")
    ordered = sorted(list(records or []), key=lambda r: (getattr(r, "id", 0) in dead, -recency(r), -(getattr(r, "id", 0) or 0)))
    working_sources = {getattr(r, "source_id", None) for r in ordered if getattr(r, "id", 0) not in dead}
    pairs = []
    for record in ordered:
        link = resolve_source_link(record, getattr(record, "source", None))
        if getattr(record, "id", 0) in dead:
            if getattr(record, "source_id", None) in working_sources:
                link = {**link, "url": None, "historical_url": link.get("historical_url") or link.get("checked_url"),
                        "link_health": UNAVAILABLE_CONFIRMED, "url_repaired": False}
            else:
                link = {**link, "link_health": UNAVAILABLE_CONFIRMED}
        pairs.append((record, link))
    return pairs


def publisher_page_url(source) -> str | None:
    """The publisher's own listing page for a source (used only for the labelled fallback)."""
    for value in (getattr(source, "opportunities_url", None), getattr(source, "base_url", None)):
        value = (value or "").strip()
        if value.startswith(("https://", "http://")):
            return value
    return None


def preferred_official_record(records, not_found_ids=frozenset()):
    """(record, link) for the opportunity link of a Master (owner decision, 2026-12-16). THE shared rule for the list,
    the detail page, the dashboard and the exports.

    Order: OK, then REDIRECTED (final URL), then BLOCKED_HERE / UNCHECKED (still shown). DEAD and GENERIC are never
    chosen. Ties keep the Furas-first order of public_source_links. When no record has a usable link, the publisher's
    own page is returned with the label "صفحة المصدر" (never as an opportunity link). Returns (None, missing) when the
    Master has no record."""
    pairs = public_source_links(records, not_found_ids)
    if not pairs:
        return None, {"url": None, "link_health": MISSING}
    ordered = sorted(enumerate(pairs), key=lambda item: (
        _RANK.get(item[1][1].get("link_health"), 9) if item[1][1].get("url") else 9,
        getattr(getattr(item[1][0], "source", None), "source_key", "") != "furas", item[0]))
    best = ordered[0][1]
    if best[1].get("url") and _RANK.get(best[1].get("link_health")) is not None:
        return best
    for record, _link in pairs:
        page = publisher_page_url(getattr(record, "source", None))
        if page:
            return record, {"url": page, "historical_url": None, "checked_url": page, "checked_at": None,
                            "stored_url": None, "link_health": "SOURCE_PAGE", "url_repaired": False,
                            "label": SOURCE_PAGE_LABEL}
    return pairs[0][0], {"url": None, "link_health": UNAVAILABLE_CONFIRMED}


def preferred_official_link(records, not_found_ids=frozenset()) -> dict:
    return preferred_official_record(records, not_found_ids)[1]


def opportunity_link(records, not_found_ids=frozenset()) -> dict:
    """The "رابط الفرصة" of a Master: url and label ("صفحة المصدر" or None). Same for list, detail, export."""
    record, link = preferred_official_record(records, not_found_ids)
    # Public-safe: only the link and its label. Source keys and health stay internal (see INTERNAL_KEYS tests).
    return {"url": link.get("url"), "label": link.get("label")}


def resolve_preferred_source_link(records, not_found_ids=frozenset()) -> dict:
    """Legacy name kept for the XLSX/CSV export call sites: delegates to preferred_official_link."""
    return preferred_official_link(records, not_found_ids)


def link_target(value) -> str | None:
    """The clickable address of a link cell: the URL itself, or the URL after the «صفحة المصدر:» label. None for an
    unavailable link («[غير متاح]») and for any internal address, so those cells are never hyperlinks."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.startswith(SOURCE_PAGE_LABEL + ": "):
        text = text[len(SOURCE_PAGE_LABEL) + 2:].strip()
    if not text.startswith(("https://", "http://")) or is_internal_url(text):
        return None
    return text


def source_entry_link(record, link: dict) -> tuple[str | None, str | None]:
    """(url, label) shown for one source of a Master (owner rule, 2026-12-17): the record's own link as «رابط الفرصة»;
    when it has none, the publisher's page as «صفحة المصدر»; nothing when the link is confirmed unavailable."""
    if link.get("url"):
        return link["url"], "رابط الفرصة"
    if link.get("link_health") == UNAVAILABLE_CONFIRMED:
        return None, None
    page = publisher_page_url(getattr(record, "source", None))
    return (page, SOURCE_PAGE_LABEL) if page else (None, None)


def best_first(pairs) -> list:
    """Order (record, link) pairs as every output shows them (owner rule, 2026-12-17): a direct deep link first, then the
    Invest Saudi search link, then the labelled publisher page. The same order in the list, detail, exports and dashboards."""
    def tier(pair):
        url, label = source_entry_link(*pair)
        if label == SOURCE_PAGE_LABEL or not url:
            return 2
        return 1 if url.startswith(INVEST_SAUDI_SEARCH_BASE + "?opportunities-search=") else 0
    return sorted(pairs, key=tier)


def export_link_text(link: dict) -> str | None:
    """Cell text for an export: the URL; a link recorded as unavailable is printed with its marker, never dropped.
    The publisher-page fallback is always labelled, so it is never read as the opportunity's own link."""
    url = link.get("url")
    if not url:
        return None
    if link.get("label") == SOURCE_PAGE_LABEL:
        return f"{SOURCE_PAGE_LABEL}: {url}"
    return f"[غير متاح] {url}" if link.get("link_health") == UNAVAILABLE_CONFIRMED else url


def classify_http_result(*, status: int | None, identity_match: bool = False,
                         redirected: bool = False, login_required: bool = False,
                         error_page: bool = False, network_error: bool = False) -> str:
    """Classify technical link health; never maps any state to business status."""
    if network_error:
        return TEMPORARILY_UNVERIFIABLE
    if status is None:
        return MISSING
    if status == 404 or status == 410:
        return UNAVAILABLE_CONFIRMED
    if status in (401, 403) or login_required or status >= 500:
        return TEMPORARILY_UNVERIFIABLE
    if status == 200 and (error_page or not identity_match):
        return TEMPORARILY_UNVERIFIABLE
    if status == 200 and identity_match:
        return REDIRECTED_VALID if redirected else VALID
    if redirected and identity_match:
        return REDIRECTED_VALID
    return TEMPORARILY_UNVERIFIABLE


def source_url_history_observation(record, replacement_url: str, observed_at):
    """Build an immutable provenance observation before ingestion replaces a URL."""
    previous_url = (getattr(record, "source_url", None) or "").strip()
    replacement_url = (replacement_url or "").strip()
    if not previous_url or previous_url == replacement_url:
        return None
    payload = {
        "change_type": "CANONICAL_SOURCE_URL_REPLACED",
        "previous_url": previous_url,
        "replacement_url": replacement_url or None,
        "source_opportunity_id": getattr(record, "source_opportunity_id", None),
        "source_reference_number": getattr(record, "source_reference_number", None),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return {
        "source_opportunity_id": int(record.id),
        "dataset_name": "source-url-history",
        "endpoint": previous_url[:600],
        "official_source_id_original": str(
            getattr(record, "official_source_id_original", None)
            or getattr(record, "source_opportunity_id", "unknown")
        )[:200],
        "official_source_id_normalized": str(
            getattr(record, "official_source_id_normalized", None)
            or getattr(record, "source_opportunity_id", "unknown")
        )[:200],
        "raw_data_json": payload,
        "source_updated_at": observed_at.isoformat() if observed_at else None,
        "content_hash": digest,
        "first_seen_at": observed_at,
        "last_seen_at": observed_at,
    }
