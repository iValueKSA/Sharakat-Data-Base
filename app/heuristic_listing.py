"""Heuristic opportunity extraction for official pages that publish no structured listing (2026-12-08).

Owner decision: these sources stay opportunity sources. Their pages are ordinary announcement pages, so items are
found by meaning, not by a documented schema: an anchor or a card whose text carries an opportunity term, or — when
the page is itself one announcement — the page's own heading.

Because the extraction is heuristic, nothing it produces is published automatically: every record that would create
a new Master is staged in the review-before-publish queue (app/new_sources.py, REVIEW_SOURCE_KEYS), and every record
runs the normal duplicate gate first, so a repeat of something already known is linked, never created again.

A page with no opportunity-like item yields no record. That is a successful sync with 0 records, not an error.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .new_sources import AHSA_TERMS, ahsa_terms_in, clean, parse_arabic_date

# The terms that mark a block of text as an opportunity announcement.
OPPORTUNITY_TERMS = ("فرصة استثمارية", "فرص استثمارية", "منافسة", "منافسات", "طرح", "تأجير", "استثمار",
                     "مزايدة", "مزاد")
# Navigation and boilerplate that carry an opportunity term but are not an announcement.
NAVIGATION_TEXT = ("الفرص الاستثمارية", "فرص استثمارية", "الاستثمار", "استثمر", "تسجيل الدخول", "الرئيسية",
                   "تواصل معنا", "من نحن", "الخدمات", "جميع الحقوق")
REFERENCE_PATTERN = re.compile(r"\b(?:رقم|الرقم المرجعي|مرجع)\s*[:：]?\s*([A-Za-z0-9\-/_]{3,40})")
DATE_PATTERN = re.compile(r"\d{1,2}\s*[/\-]\s*\d{1,2}\s*[/\-]\s*\d{4}|\d{4}-\d{2}-\d{2}|"
                          r"\d{1,2}\s+[؀-ۿ]{3,10}\s+\d{4}")
MIN_TITLE_CHARS = 12
MAX_ITEMS_PER_PAGE = 40

# Per-source configuration. `entry` are the official pages read on every sync; `owner` is the publishing entity.
LISTING_SOURCES: dict[str, dict] = {
    "chamber-alahsa": {"owner": "غرفة الأحساء",
                       "entry": ["https://portal.hcci.org.sa/investment"]},
    "chamber-eastern": {"owner": "غرفة الشرقية",
                        "entry": ["https://www.chamber.org.sa/sites/Arabic/Pages/HomePage.aspx"]},
    "sar-railways": {"owner": "الخطوط الحديدية السعودية (سار)",
                     "entry": ["https://www.sar.com.sa/"]},
    "ncvc-alahsa": {"owner": "المركز الوطني لتنمية الغطاء النباتي ومكافحة التصحر",
                    "entry": ["https://ncvc.gov.sa/"]},
}


def opportunity_terms_in(text: str) -> list[str]:
    haystack = clean(text)
    return [term for term in OPPORTUNITY_TERMS if term in haystack]


def _is_navigation(text: str) -> bool:
    stripped = clean(text)
    return len(stripped) < MIN_TITLE_CHARS or stripped in NAVIGATION_TEXT


def _date_near(text: str) -> tuple[str | None, str | None]:
    match = DATE_PATTERN.search(clean(text))
    if not match:
        return None, None
    raw = match.group(0)
    return parse_arabic_date(raw), raw


def _reference_in(text: str) -> str | None:
    match = REFERENCE_PATTERN.search(clean(text))
    return match.group(1) if match else None


def _location_in(text: str) -> str | None:
    found = ahsa_terms_in(text)
    return found[0] if found else None


def _item(title: str, url: str, context: str) -> dict:
    date_iso, date_text = _date_near(context)
    return {"title": clean(title)[:300], "url": url, "date": date_iso, "date_text": date_text,
            "location_text": _location_in(context), "reference": _reference_in(context),
            "terms": opportunity_terms_in(title) or opportunity_terms_in(context),
            "context": clean(context)[:1500]}


def extract_items(html: str, page_url: str) -> list[dict]:
    """Opportunity-like items on one page. Empty when the page announces nothing (a normal, valid result)."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    items, seen = [], set()
    for anchor in soup.select("a[href]"):
        text = anchor.get_text(" ", strip=True)
        if _is_navigation(text) or not opportunity_terms_in(text):
            continue
        href = urljoin(page_url, anchor.get("href", ""))
        if not href.startswith(("http://", "https://")) or href in seen:
            continue
        block = anchor.find_parent(["article", "li", "div", "section"]) or anchor
        seen.add(href)
        items.append(_item(text, href, block.get_text(" ", strip=True)))
        if len(items) >= MAX_ITEMS_PER_PAGE:
            return items
    if items:
        return items
    # No announcement links: the page may itself be one announcement (observed on the Al-Ahsa chamber page, whose
    # h1 is the bare words "فرصة استثمارية" and whose next heading names the asset).
    headings = soup.select("h1, h2, h3")
    body_text = soup.get_text(" ", strip=True)
    for index, heading in enumerate(headings):
        heading_text = clean(heading.get_text(" ", strip=True))
        if not opportunity_terms_in(heading_text):
            continue
        title = heading_text
        if len(title) < MIN_TITLE_CHARS * 2:
            subtitle = next((clean(h.get_text(" ", strip=True)) for h in headings[index + 1:index + 3]
                             if len(clean(h.get_text(" ", strip=True))) >= MIN_TITLE_CHARS), "")
            title = f"{title} — {subtitle}" if subtitle else title
        if _is_navigation(title):
            continue
        return [_item(title, page_url, f"{title} {body_text}")]
    return []


def in_ahsa_scope(item: dict) -> bool:
    """Al-Ahsa scope filter: an Al-Ahsa term in the item's own title or in the text around it."""
    return bool(ahsa_terms_in(f"{item.get('title') or ''} {item.get('context') or ''}"))


def records_from_page(source_key: str, html: str, page_url: str, *, owner: str | None = None) -> tuple[list, dict]:
    """(RawOpportunity records in Al-Ahsa scope, counters). Importing here keeps app.adapters the entry point."""
    from .adapters import RawOpportunity
    owner = owner or (LISTING_SOURCES.get(source_key) or {}).get("owner")
    counts = {"items_found": 0, "not_ahsa": 0, "records": 0}
    records = []
    for item in extract_items(html, page_url):
        counts["items_found"] += 1
        if not in_ahsa_scope(item):
            counts["not_ahsa"] += 1
            continue
        external = item["reference"] or item["url"].rsplit("/", 1)[-1] or page_url
        records.append(RawOpportunity(
            external_id=f"{source_key}:{external}"[:300], title=item["title"], url=item["url"], owner=owner,
            location=item["location_text"] or AHSA_TERMS[0], deadline=item["date"], status=None,
            reference=item["reference"], description=item["context"][:1000],
            raw={"extraction": "heuristic_listing_v1", "page_url": page_url, "terms": item["terms"],
                 "date_text": item["date_text"], "location_text": item["location_text"],
                 "ahsa_terms": ahsa_terms_in(f"{item['title']} {item['context']}")},
            location_source_filtered=True))
        counts["records"] += 1
    return records, counts
