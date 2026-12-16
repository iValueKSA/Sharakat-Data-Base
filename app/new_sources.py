"""New online sources (branch feature/new-sources): ZATCA Elan, Umm Al-Qura watchlist, and probe-only entries.

Access decisions, recorded from the read-only study (evidence outside the repository):

- ZATCA Elan list (https://zatca.gov.sa/ar/MediaCenter/Elan/Pages/default.aspx) is rendered by SharePoint script.
  1) RSS/Atom: no feed link in the page; the SharePoint list feed lives under /_layouts/, which robots.txt disallows. Not used.
  2) SharePoint REST items endpoint (/_api/...) for the Elan list: anonymous request answered HTTP 401. Not used.
  3) Headless Chrome render of the list page (CHROME_PATH, one call per sync, with a hard timeout). USED.
  Detail pages are static HTML and are fetched directly, one request at a time with a polite delay.
- Umm Al-Qura (https://www.uqn.gov.sa/advertisements): the first listing page only (robots.txt disallows ?page=).
  Each notice page is static HTML with a table of items. USED.
- Probe-only sources (health cluster, universities, National Guard, chambers, SAR, NCVC): they fetch their configured
  entry pages once per sync and record diagnostics. They never create records until a parser is configured.

Review before publish: records from REVIEW_SOURCE_KEYS are staged in source_review_items when a sync would create a
NEW master. Nothing is created publicly until an admin approves the item. Updates to existing Masters and links to them
go through the normal path. A per-source admin switch (SystemSetting source_auto_publish:<key> = "true") turns review off.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
import subprocess
from collections import Counter
from dataclasses import asdict
from urllib import robotparser

from typing import TYPE_CHECKING

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select

if TYPE_CHECKING:  # annotation only (the runtime import stays inside the function that builds the record)
    from .adapters import RawOpportunity


ZATCA_KEY = "zatca-elan"
UQN_KEY = "umm-al-qura-watchlist"
# 2026-12-08: the heuristic listing sources are review-gated too. Their extraction is by meaning, not by a
# documented schema, so a record that would create a new Master waits for an admin decision.
HEURISTIC_LISTING_KEYS = ("chamber-alahsa", "chamber-eastern", "sar-railways", "ncvc-alahsa", "nhc")
TBC_ESTITHMAR_KEY = "tbc-estithmar"   # 2026-12-16 (owner): review gate like ZATCA
REVIEW_SOURCE_KEYS = (ZATCA_KEY, UQN_KEY, TBC_ESTITHMAR_KEY) + HEURISTIC_LISTING_KEYS

ZATCA_BASE = "https://zatca.gov.sa"
ZATCA_LIST_PATH = "/ar/MediaCenter/Elan/Pages/default.aspx"
UQN_BASE = "https://www.uqn.gov.sa"
UQN_LIST_PATH = "/advertisements"
DETAIL_DELAY_SECONDS = 2.0
MAX_DETAIL_PAGES = 12
CHROME_TIMEOUT_SECONDS = 90
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"

# Al-Ahsa places from the owner's list, in the spellings used by the sources (with and without hamza, Latin forms).
AHSA_TERMS = ("الأحساء", "الاحساء", "الإحساء", "الهفوف", "المبرز", "العقير", "سلوى", "البطحاء",
              "Al-Ahsa", "Al Ahsa", "Al-Hofuf", "Hofuf", "Mubarraz", "Salwa", "Al-Batha", "Al Batha")
INVESTMENT_TERMS = ("مزايدة", "تأجير", "استثمار", "فرصة استثمارية", "منافسة")
UQN_WATCHLIST = ("تجمع الأحساء الصحي", "وزارة الحرس الوطني", "جامعة الملك سعود بن عبدالعزيز للعلوم الصحية",
                 "أمانة الأحساء", "أمانة الإحساء")
ZATCA_OWNER = "هيئة الزكاة والضريبة والجمارك"

_ARABIC_MONTHS = {"يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "مايو": 5, "يونيو": 6, "يوليو": 7,
                  "أغسطس": 8, "اغسطس": 8, "سبتمبر": 9, "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12}
_INVISIBLE = dict.fromkeys(map(ord, "\u200e\u200f\u200b\u200c\u200d\u0640\ufeff"), None)


# ---------------------------------------------------------------- pure parsing (tested on recorded fixtures)

def clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", str(text or "").translate(_INVISIBLE)).strip()


def ahsa_terms_in(text: str) -> list[str]:
    haystack = clean(text).casefold()
    return [term for term in AHSA_TERMS if term.casefold() in haystack]


def investment_terms_in(text: str) -> list[str]:
    haystack = clean(text)
    return [term for term in INVESTMENT_TERMS if term in haystack]


def parse_arabic_date(text: str) -> str | None:
    """'8 ديسمبر 2026م' -> '2026-12-08'; '28/10/2026م' -> '2026-10-28'. None when not recognised."""
    value = clean(text)
    match = re.search(r"(\d{1,2})\s+([^\s\d]+)\s+(\d{4})", value)
    if match and match.group(2) in _ARABIC_MONTHS:
        day, month, year = int(match.group(1)), _ARABIC_MONTHS[match.group(2)], int(match.group(3))
    else:
        numeric = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", value)
        if not numeric:
            return None
        day, month, year = int(numeric.group(1)), int(numeric.group(2)), int(numeric.group(3))
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_arabic_time(text: str) -> str | None:
    """'10:00 صباحًا' -> '10:00'; '01:00 مساءً' -> '13:00'; '(10:00) صباحًا' -> '10:00'."""
    value = clean(text)
    match = re.search(r"(\d{1,2}):(\d{2})", value)
    if not match:
        return None
    hour, minute = int(match.group(1)), match.group(2)
    if "مساء" in value and hour < 12:
        hour += 12
    if "صباح" in value and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute}"


RIYADH_TZ = dt.timezone(dt.timedelta(hours=3))


def deadline_expired(deadline: str | None, now: dt.datetime | None = None) -> bool:
    """True when the deadline has passed, in Riyadh time.

    'YYYY-MM-DD HH:MM' expires at that minute; 'YYYY-MM-DD' expires at the end of that day.
    An undated item (None) is never expired. A value that does not parse is kept, not dropped.
    """
    if not deadline:
        return False
    value = deadline.strip()
    try:
        if len(value) > 10:
            moment = dt.datetime.strptime(value[:16], "%Y-%m-%d %H:%M").replace(tzinfo=RIYADH_TZ)
        else:
            moment = dt.datetime.strptime(value, "%Y-%m-%d").replace(hour=23, minute=59, tzinfo=RIYADH_TZ)
    except ValueError:
        return False
    return moment < (now or dt.datetime.now(RIYADH_TZ))


def _lines(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["script", "style", "noscript"]):
        node.decompose()
    return [clean(line) for line in soup.get_text("\n").split("\n") if clean(line)]


def _value_after(lines: list[str], label: str, count: int = 1) -> str | None:
    """The value of a labelled field: the rest of the label line, else the next `count` value lines joined."""
    for index, line in enumerate(lines):
        if line.startswith(label):
            rest = clean(line[len(label):]).lstrip(":").strip()
            if rest:
                return rest
            values = []
            for follow in lines[index + 1:index + 6]:
                if follow and not follow.endswith(":"):
                    values.append(follow)
                    if len(values) == count:
                        break
            return " ".join(values) if values else None
    return None


def zatca_list_links(html: str) -> list[str]:
    """Unique announcement detail paths from the rendered Elan list (the list page itself is excluded)."""
    soup = BeautifulSoup(html, "html.parser")
    seen: list[str] = []
    for anchor in soup.find_all("a"):
        href = anchor.get("href") or ""
        if "/MediaCenter/Elan/Pages/" in href and href.endswith(".aspx") and "default.aspx" not in href:
            path = href.split("?")[0]
            if path not in seen:
                seen.append(path)
    return seen


def parse_zatca_detail(html: str, url: str) -> dict | None:
    """One ZATCA Elan announcement. None when the page has no competition reference and no title."""
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h1")
    title = clean(heading.get_text(" ")) if heading else ""
    lines = _lines(html)
    if not title:
        title = next((line for line in lines if line.startswith("فرصة") or line.startswith("Investment")), "")
    reference = _value_after(lines, "الرقم المرجعي للمنافسة")
    # The date and the time are on two consecutive lines in the page.
    deadline_raw = _value_after(lines, "آخر موعد للتقديم على المنافسة", count=2)
    opening_raw = _value_after(lines, "تاريخ فتح المظاريف", count=2)
    contact = _value_after(lines, "البريد الإلكتروني")
    if not title and not reference:
        return None
    body = next((line for line in lines if line.startswith("تعلن هيئة الزكاة")), "")
    site_match = re.search(r"\((منفذ [^)]+?)\s*\)", title) or re.search(r"\((منفذ [^)]+?)\)", body)
    deadline = parse_arabic_date(deadline_raw or "")
    deadline_time = parse_arabic_time(deadline_raw or "")
    deadline_iso = f"{deadline} {deadline_time}" if deadline and deadline_time else deadline
    return {"title": title, "reference": reference, "deadline": deadline_iso, "deadline_text": deadline_raw,
            "opening_text": opening_raw, "contact_email": contact, "site": site_match.group(1) if site_match else None,
            "description": body or title, "url": url}


def parse_uqn_listing(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    seen: dict[str, dict] = {}
    for anchor in soup.find_all("a"):
        href = anchor.get("href") or ""
        match = re.search(r"/advertisements/(\d+)$", href.split("?")[0])
        if match and match.group(1) not in seen:
            seen[match.group(1)] = {"ad_id": match.group(1), "title": clean(anchor.get_text(" ")), "href": href}
    return list(seen.values())


def parse_uqn_notice(html: str, ad_id: str) -> dict:
    """Entity, notice-level deadline and the item rows of one Umm Al-Qura notice (static table)."""
    soup = BeautifulSoup(html, "html.parser")
    lines = _lines(html)
    # "تعلن إدارة <entity> عن ..." : the word "إدارة" (management) is not part of the entity name.
    entity_match = re.search(r"تعلن\s+(?:إدارة\s+)?(.+?)\s+عن\s", " ".join(lines))
    entity = clean(entity_match.group(1)) if entity_match else None
    items: list[dict] = []
    notice_deadline = None
    notice_opening = None
    table = soup.find("table")
    if table is not None:
        for row in table.find_all("tr"):
            cells = [clean(cell.get_text(" ")) for cell in row.find_all(["td", "th"])]
            # Item rows start with the row number; the header row starts with the Arabic word for "No.".
            if len(cells) < 2 or not re.fullmatch(r"\d+", cells[0]):
                continue
            if len(cells) >= 4 and notice_deadline is None:
                notice_deadline = parse_arabic_date(cells[3])
                notice_opening = cells[4] if len(cells) >= 5 else None
            items.append({"no": cells[0], "title": cells[1], "fee": cells[2] if len(cells) >= 3 else None})
    notice_text = " ".join(lines)
    return {"ad_id": ad_id, "entity": entity, "deadline": notice_deadline, "opening_text": notice_opening,
            "items": items, "notice_text": notice_text}


def is_watchlist_entity(entity: str | None) -> bool:
    return bool(entity) and any(name in clean(entity) for name in UQN_WATCHLIST)


def ahsa_evidence(notice: dict) -> list[str]:
    """Al-Ahsa terms in the publishing entity's name or in the notice text (the entity name counts as evidence)."""
    return ahsa_terms_in(f"{notice.get('entity') or ''} {notice.get('notice_text') or ''}")


def uqn_accepts(notice: dict) -> tuple[bool, str]:
    """Investment term AND Al-Ahsa evidence. A watchlist entity needs the same Al-Ahsa evidence as any other entity.

    Returns (accepted, reason). Watchlist entities without Al-Ahsa evidence (for example a national ministry's
    facilities elsewhere) are refused, so their items never reach the Al-Ahsa scope.
    """
    if not investment_terms_in(notice.get("notice_text") or ""):
        return False, "NO_INVESTMENT_TERM"
    if not ahsa_evidence(notice):
        return False, ("WATCHLIST_NOT_AHSA" if is_watchlist_entity(notice.get("entity")) else "NOT_AHSA")
    return True, ("WATCHLIST_AHSA" if is_watchlist_entity(notice.get("entity")) else "AHSA_MENTION")


# ---------------------------------------------------------------- fetch helpers

def _robots_allows(robots_text: str | None, path: str) -> bool:
    parser = robotparser.RobotFileParser()
    parser.parse((robots_text or "").splitlines())
    return parser.can_fetch(USER_AGENT, path) or parser.can_fetch("*", path)


async def _robots_text(client: httpx.AsyncClient, base: str) -> str | None:
    response = await client.get(base + "/robots.txt", headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    return response.text if response.status_code == 200 else None


def chrome_dump_dom(url: str) -> str:
    """Headless Chrome render of one page (the Chrome server requirement). One process per call, hard timeout."""
    chrome = os.environ.get("CHROME_PATH") or "C:/Program Files/Google/Chrome/Application/chrome.exe"
    if not os.path.exists(chrome):
        raise RuntimeError("Chrome is not available (CHROME_PATH); the ZATCA list cannot be rendered")
    completed = subprocess.run(
        [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--virtual-time-budget=15000", "--dump-dom", url],
        capture_output=True, timeout=CHROME_TIMEOUT_SECONDS, check=False)
    if completed.returncode != 0 or not completed.stdout:
        raise RuntimeError(f"Headless Chrome render failed (exit {completed.returncode})")
    return completed.stdout.decode("utf-8", "replace")


# ---------------------------------------------------------------- review before publish

class _StageForReview(Exception):
    """Raised inside the savepoint when a record would create a new Master."""


CANDIDATE_SCORE = .75          # the sync's own duplicate-candidate threshold (service._safe_record)
CERTAIN_SCORE = .90            # the sync's own auto-merge threshold
_EVIDENCE_FIELDS = ("title_similarity", "location_similarity", "area_similarity", "owner_match", "plot_match",
                    "plan_match", "duration_match", "deadline_match", "same_normalized_reference")


def duplicate_evidence(db, source, record, *, exclude_master_ids=()) -> list[dict]:
    """Possible-duplicate matches for a record, as plain data that survives a savepoint rollback.

    Same gate as promote-furas: every record of another source linked to a live Master is compared with the
    platform's own comparison, and a master is reported when it reaches the candidate signal (score >= 0.75, a
    strong composite match, or the same identifier). Same-source fuzzy matching stays prohibited, as in the sync.
    Returns the best match per master, highest score first, each with the matched master, the score and the
    matching fields, so the reviewer sees why it may be a duplicate.
    """
    from .entity_resolution import compare_source_records
    from .models import Opportunity, SourceOpportunity
    excluded = {int(value) for value in exclude_master_ids if value}
    best: dict[int, dict] = {}
    priors = db.scalars(select(SourceOpportunity).join(Opportunity, Opportunity.id == SourceOpportunity.master_opportunity_id)
                        .where(SourceOpportunity.source_id != source.id, Opportunity.merged_into_id.is_(None))).all()
    for prior in priors:
        master_id = prior.master_opportunity_id
        if prior.source is None or master_id is None or master_id in excluded:
            continue
        features = compare_source_records(prior, record)
        score = features["current_duplicate_score"]
        if not (score >= CANDIDATE_SCORE or features["strong_composite_match"] or features["exact_identifier_match"]):
            continue
        if master_id in best and best[master_id]["score"] >= score:
            continue
        master = db.get(Opportunity, master_id)
        best[master_id] = {
            "master_id": master_id,
            "master_canonical_id": getattr(master, "canonical_id", None),
            "master_title": getattr(master, "title_ar", None),
            "matched_source_key": prior.source.source_key,
            "matched_source_record_id": prior.id,
            "matched_source_url": prior.source_url,
            "score": score,
            "certain_match": bool(features["auto_merge_safe"] and score >= CERTAIN_SCORE),
            "matching_fields": {field: features[field] for field in _EVIDENCE_FIELDS if features.get(field)},
            "positive_evidence": features["positive_evidence"],
            "contradicting_evidence": features["contradicting_evidence"],
        }
    return sorted(best.values(), key=lambda item: item["score"], reverse=True)


def base_counts() -> dict:
    keys = ("pages_scanned", "raw_count", "ahsa_count", "new_count", "duplicate_count", "update_count", "rejected_count",
            "unchanged_count", "duplicate_candidates_count", "merged_records_count", "standardization_records_processed",
            "standardization_fields_changed", "standardization_aliases_matched", "standardization_unmapped_values",
            "standardization_issues", "alias_resolved_count", "removed_records_count", "location_review_count")
    return {key: 0 for key in keys}


def auto_publish_enabled(db, source_key: str) -> bool:
    from .models import SystemSetting
    setting = db.scalar(select(SystemSetting).where(SystemSetting.key == f"source_auto_publish:{source_key}"))
    return bool(setting and setting.value.strip().casefold() == "true")


def set_auto_publish(db, source_key: str, enabled: bool) -> None:
    from .models import SystemSetting
    if source_key not in REVIEW_SOURCE_KEYS:
        raise ValueError("Auto-publish applies only to review-gated sources")
    setting = db.scalar(select(SystemSetting).where(SystemSetting.key == f"source_auto_publish:{source_key}"))
    if setting is None:
        db.add(SystemSetting(key=f"source_auto_publish:{source_key}", value="true" if enabled else "false"))
    else:
        setting.value = "true" if enabled else "false"
    db.commit()


def gate_review_record(db, source, raw: RawOpportunity, counts: dict, safe_record, owner_alias_registry=None) -> bool:
    """True when the record was staged (or skipped) and must not be stored now; False when the normal path applies.

    The normal path runs inside a savepoint. If it would create a new Master, the savepoint is rolled back and the
    raw record is staged instead, so nothing becomes public before approval.
    """
    from .models import SourceReviewItem
    from datetime import datetime, timezone
    existing = db.scalar(select(SourceReviewItem).where(SourceReviewItem.source_id == source.id,
                                                        SourceReviewItem.external_id == raw.external_id))
    now = datetime.now(timezone.utc)
    if existing is not None and existing.status == "REJECTED":
        counts["review_rejected_skipped"] = counts.get("review_rejected_skipped", 0) + 1
        return True
    if existing is not None and existing.status == "PENDING":
        existing.last_seen_at = now
        payload = asdict(raw)
        # The duplicate evidence was collected when the item was staged, inside the savepoint; a later sighting of
        # the same raw record must not erase it.
        kept = (existing.payload_json or {}).get("duplicate_evidence")
        if kept:
            payload["duplicate_evidence"] = kept
        existing.payload_json = payload
        counts["review_pending_seen"] = counts.get("review_pending_seen", 0) + 1
        return True
    before_new = counts.get("new_count", 0)
    snapshot = dict(counts)
    evidence: list[dict] = []
    try:
        with db.begin_nested():
            safe_record(db, source, raw, counts, owner_alias_registry=owner_alias_registry)
            if counts.get("new_count", 0) > before_new:
                # Collect the possible-duplicate match now, while the sync's own row exists: the savepoint is about
                # to be rolled back and anything written inside it (duplicate candidates, conflicts) goes with it.
                # Plain dicts survive the rollback and are stored with the staged item for the reviewer.
                from .models import SourceOpportunity
                staged_row = db.scalar(select(SourceOpportunity).where(
                    SourceOpportunity.source_id == source.id,
                    SourceOpportunity.source_opportunity_id == raw.external_id))
                if staged_row is not None:
                    evidence = duplicate_evidence(db, source, staged_row,
                                                  exclude_master_ids=(staged_row.master_opportunity_id,))
                raise _StageForReview()
    except _StageForReview:
        counts.clear()
        counts.update(snapshot)
        payload = asdict(raw)
        if evidence:
            payload["duplicate_evidence"] = evidence
        db.add(SourceReviewItem(source_id=source.id, source_key=source.source_key, external_id=raw.external_id,
                                status="PENDING",
                                reason_code="NEW_MASTER_PENDING_APPROVAL_POSSIBLE_DUPLICATE" if evidence
                                else "NEW_MASTER_PENDING_APPROVAL",
                                title=raw.title[:500],
                                payload_json=payload, first_seen_at=now, last_seen_at=now))
        db.flush()
        if evidence:
            counts["review_possible_duplicate_count"] = counts.get("review_possible_duplicate_count", 0) + 1
        counts["raw_count"] = counts.get("raw_count", 0) + 1
        counts["review_staged_count"] = counts.get("review_staged_count", 0) + 1
        return True
    return False


def _restore_raw(payload: dict):
    from .adapters import RawOpportunity
    names = set(RawOpportunity.__dataclass_fields__)
    return RawOpportunity(**{key: value for key, value in payload.items() if key in names})


def approve_review_item(db, item_id: int, *, actor_id, actor_role: str, reason: str | None = None) -> dict:
    from .models import Source, SourceOpportunity, SourceReviewItem
    from .service import _safe_record
    from datetime import datetime, timezone
    item = db.get(SourceReviewItem, item_id)
    if item is None:
        raise LookupError("Review item not found")
    if item.status != "PENDING":
        raise ValueError(f"Review item is {item.status}; only PENDING items can be approved")
    if deadline_expired((item.payload_json or {}).get("deadline")):
        raise ValueError("The deadline of this item has passed; an expired item cannot be published")
    source = db.get(Source, item.source_id)
    counts = base_counts()
    raw = _restore_raw(item.payload_json or {})
    _safe_record(db, source, raw, counts)
    record = db.scalar(select(SourceOpportunity).where(SourceOpportunity.source_id == source.id,
                                                       SourceOpportunity.source_opportunity_id == raw.external_id))
    item.status = "APPROVED"
    item.decided_at = datetime.now(timezone.utc)
    item.decided_by = f"{actor_role}:{actor_id}"
    item.decision_reason = reason
    item.master_id = record.master_opportunity_id if record else None
    db.commit()
    return {"id": item.id, "status": item.status, "master_id": item.master_id}


def reject_review_item(db, item_id: int, *, actor_id, actor_role: str, reason: str) -> dict:
    from .models import SourceReviewItem
    from datetime import datetime, timezone
    if not (reason or "").strip():
        raise ValueError("A reason is required to reject a review item")
    item = db.get(SourceReviewItem, item_id)
    if item is None:
        raise LookupError("Review item not found")
    if item.status != "PENDING":
        raise ValueError(f"Review item is {item.status}; only PENDING items can be rejected")
    item.status = "REJECTED"
    item.decided_at = datetime.now(timezone.utc)
    item.decided_by = f"{actor_role}:{actor_id}"
    item.decision_reason = reason.strip()
    db.commit()
    return {"id": item.id, "status": item.status}
