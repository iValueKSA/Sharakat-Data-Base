"""Scope of booklet collection, shared by the manual command and the post-sync run (2026-12-10).

A record is selected only when ALL of these hold:
  * its Master is currently AVAILABLE (availability.available_condition, one clock);
  * its Furas source record states RFPPRICE (present, including exactly 0; an absent or empty value is not);
  * it is not a temporary rental (per-square-metre rents never have a booklet);
  * its Master has no approved booklet and the record has no candidate yet;
  * no persistent 404 has been recorded for it (a 404 is recorded once, never retried on every sync).

A run takes at most `DOCUMENT_BOOKLET_RUN_CAP` records (default 25, never more than the engine's allowlist of 25).
The manual run's deadline is `DOCUMENT_BOOKLET_TIME_BUDGET_SECONDS` (default 600). Nothing here relaxes a gate:
the engine, the publication gates and the link-only policy are unchanged.
"""
from __future__ import annotations

import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from ..availability import available_condition
from ..booklet_price import _field_amounts, _is_temp_rental
from ..models import AuditEvent, DocumentCandidate, Opportunity, OpportunityDocument, Source, SourceOpportunity
from ..status_lifecycle import local_today
from .registry import adapter_for

RUN_CAP_ENV = "DOCUMENT_BOOKLET_RUN_CAP"
TIME_BUDGET_ENV = "DOCUMENT_BOOKLET_TIME_BUDGET_SECONDS"
RECHECK_DAYS_ENV = "DOCUMENT_BOOKLET_404_RECHECK_DAYS"
DEFAULT_RECHECK_DAYS = 30
MAX_RECHECK_DAYS = 365
DEFAULT_RUN_CAP = 25
MAX_RUN_CAP = 25                      # the engine's allowlist size; a larger cap is refused in code
DEFAULT_TIME_BUDGET_SECONDS = 600.0
MIN_TIME_BUDGET_SECONDS = 60.0
MAX_TIME_BUDGET_SECONDS = 3600.0
NOT_FOUND_EVENT = "DOCUMENT_SOURCE_PAGE_NOT_FOUND"
BOOKLET_DOCUMENT_TYPE = "TERMS_AND_SPECIFICATIONS_BOOKLET"


def _int_setting(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.environ.get(name, "") or default)
    except ValueError:
        value = default
    return min(max(value, low), high)


def _float_setting(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.environ.get(name, "") or default)
    except ValueError:
        value = default
    return min(max(value, low), high)


def run_cap() -> int:
    return _int_setting(RUN_CAP_ENV, DEFAULT_RUN_CAP, 1, MAX_RUN_CAP)


def time_budget_seconds() -> float:
    return _float_setting(TIME_BUDGET_ENV, DEFAULT_TIME_BUDGET_SECONDS, MIN_TIME_BUDGET_SECONDS, MAX_TIME_BUDGET_SECONDS)


def recheck_days() -> int:
    """A recorded 404 expires after this many days; the record is then eligible again (never permanently excluded)."""
    return _int_setting(RECHECK_DAYS_ENV, DEFAULT_RECHECK_DAYS, 1, MAX_RECHECK_DAYS)


def has_rfpprice(raw) -> bool:
    """RFPPRICE present on the record: a number, including exactly 0. Missing or empty is not present."""
    return bool(_field_amounts([raw])) if isinstance(raw, (dict, list)) else False


def active_not_found_ids(db, now: datetime | None = None) -> set[int]:
    """Records with a 404 recorded within the last `recheck_days()` days. Older 404s have expired: the record is
    eligible again and a new 404 is recorded only if the page is still missing."""
    moment = now or datetime.now(timezone.utc)
    cutoff = moment - timedelta(days=recheck_days())
    rows = db.execute(select(AuditEvent.entity_id, AuditEvent.created_at).where(
        AuditEvent.event_type == NOT_FOUND_EVENT, AuditEvent.entity_type == "source_opportunity")).all()
    latest: dict[int, datetime] = {}
    for entity_id, created in rows:
        if not str(entity_id).isdigit() or created is None:
            continue
        stamp = created if created.tzinfo else created.replace(tzinfo=timezone.utc)
        key = int(entity_id)
        if key not in latest or stamp > latest[key]:
            latest[key] = stamp
    return {key for key, stamp in latest.items() if stamp >= cutoff}


def scoped_targets(db, source_key: str, *, cap: int | None = None, today=None, now: datetime | None = None,
                   observed_404: list | None = None) -> list[int]:
    """SourceOpportunity ids that the booklet collection may take now, lowest id first, at most `cap`.

    One record per Master: a Master can have two Furas records for the same OBJECTID (2026-12-10: masters 693 and
    695). Records with an unexpired recorded 404 are skipped; of the rest, the most recently seen record is used.
    The selector cannot tell a live page from a dead one before a check, so the first 404 is recorded by the run
    and the sibling record is used on a later run."""
    source = db.scalar(select(Source).where(Source.source_key == source_key))
    if source is None or adapter_for(source_key) is None:
        return []
    published = select(OpportunityDocument.opportunity_id).where(
        OpportunityDocument.document_type == BOOKLET_DOCUMENT_TYPE,
        OpportunityDocument.publication_status == "APPROVED",
        OpportunityDocument.revoked_at.is_(None))
    staged = select(DocumentCandidate.source_opportunity_id)
    available = select(Opportunity.id).where(available_condition(today or local_today()))
    rows = db.execute(
        select(SourceOpportunity.id, SourceOpportunity.raw_data_json, SourceOpportunity.source_url,
               SourceOpportunity.master_opportunity_id, SourceOpportunity.last_seen_at)
        .join(Opportunity, Opportunity.id == SourceOpportunity.master_opportunity_id)
        .where(SourceOpportunity.source_id == source.id,
               SourceOpportunity.master_opportunity_id.is_not(None),
               Opportunity.merged_into_id.is_(None),
               SourceOpportunity.source_url.is_not(None),
               SourceOpportunity.source_opportunity_id.is_not(None),
               SourceOpportunity.master_opportunity_id.in_(available),
               SourceOpportunity.master_opportunity_id.not_in(published),
               SourceOpportunity.id.not_in(staged))
        .order_by(SourceOpportunity.id)).all()
    blocked = active_not_found_ids(db, now)
    limit = run_cap() if cap is None else min(max(int(cap), 1), MAX_RUN_CAP)
    per_master: dict[int, list[tuple[tuple, int, str | None]]] = {}
    for record_id, raw, url, master_id, last_seen in rows:
        if record_id in blocked or _is_temp_rental(raw or {}, url) or not has_rfpprice(raw):
            continue
        rank = (last_seen or datetime.min.replace(tzinfo=timezone.utc), -record_id)
        per_master.setdefault(master_id, []).append((rank, record_id, url))
    picked: list[int] = []
    for candidates in per_master.values():
        candidates.sort(reverse=True)                      # newest first
        if len(candidates) == 1:
            picked.append(candidates[0][1])                # no network call for single-record Masters
            continue
        # Multi-record Master: check each page live and use the first that answers 200. If none does, the
        # Master is skipped this run; the checks do not add to the persistent 404 count.
        live = pick_live_record([(rid, url) for _rank, rid, url in candidates], status_of=None,
                                observed_404=observed_404)
        if live is not None:
            picked.append(live)
    return sorted(picked)[:limit]


LIVE_CHECK_TIMEOUT_SECONDS = 15.0
LIVE_CHECK_USER_AGENT = "Mozilla/5.0 (Sharakat booklet selector; read-only)"


def page_status(url: str):
    """Read-only GET of one official page: HTTP status, or the exception name if it could not be read."""
    try:
        request = urllib.request.Request(url, headers={"User-Agent": LIVE_CHECK_USER_AGENT})
        with urllib.request.urlopen(request, timeout=LIVE_CHECK_TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except Exception as error:  # timeouts and DNS failures are not 404s; they are simply not verified
        return type(error).__name__


def pick_live_record(ranked: list[tuple[int, str | None]], status_of=None, observed_404: list | None = None) -> int | None:
    """Of a Master's records (newest first, as (id, url)), the first whose page answers 200, else None.
    Records whose page answered 404 on the way are appended to `observed_404` (the apply path records them)."""
    check = status_of or page_status
    for record_id, url in ranked:
        if not url:
            continue
        status = check(url)
        if status == 200:
            return record_id
        if status == 404 and observed_404 is not None:
            observed_404.append(record_id)
    return None


def sibling_404_plan(db, source_key: str, *, status_of=None, now: datetime | None = None) -> list[dict]:
    """Records of multi-record Masters whose page answers 404 while a sibling of the same source answers 200.

    Unlike scoped_targets this covers Masters that are already published (a published Master is not a booklet
    target, yet its withdrawn link must not be shown). Only records without an active recorded 404 are listed.
    Read-only: the apply step is scripts/record_sibling_404s.py."""
    check = status_of or page_status
    source = db.scalar(select(Source).where(Source.source_key == source_key))
    if source is None:
        return []
    rows = db.execute(
        select(SourceOpportunity.id, SourceOpportunity.source_url, SourceOpportunity.master_opportunity_id,
               SourceOpportunity.last_seen_at)
        .where(SourceOpportunity.source_id == source.id,
               SourceOpportunity.master_opportunity_id.is_not(None),
               SourceOpportunity.source_url.is_not(None))).all()
    groups: dict[int, list] = {}
    for record_id, url, master_id, last_seen in rows:
        groups.setdefault(master_id, []).append((last_seen or datetime.min.replace(tzinfo=timezone.utc), record_id, url))
    already = active_not_found_ids(db, now)
    plan: list[dict] = []
    for master_id, members in groups.items():
        if len(members) < 2:
            continue
        results = {record_id: check(url) for _seen, record_id, url in members}
        working = [record_id for record_id, status in results.items() if status == 200]
        if not working:
            continue                                   # no working sibling: nothing is withheld
        for _seen, record_id, url in members:
            if results[record_id] == 404 and record_id not in already:
                plan.append({"source_opportunity_id": record_id, "master_id": master_id, "url": url,
                             "working_sibling_ids": sorted(working)})
    return sorted(plan, key=lambda item: item["source_opportunity_id"])


def record_not_found(db, record_ids: list[int], *, run_id: str, now: datetime | None = None) -> int:
    """Record one persistent 404 per record. A record with an unexpired 404 is not recorded again."""
    moment = now or datetime.now(timezone.utc)
    already = active_not_found_ids(db, moment)
    added = 0
    for record_id in record_ids:
        if int(record_id) in already:
            continue
        db.add(AuditEvent(user_id=None, event_type=NOT_FOUND_EVENT, entity_type="source_opportunity",
                          entity_id=str(record_id), before_json={}, after_json={"outcome": "NOT_FOUND", "run_id": run_id},
                          request_metadata={"actor": "SYSTEM:document_collection_runner", "human_decision": False,
                                            "rule": "BOOKLET_SOURCE_PAGE_404_NOT_RETRIED"}, created_at=moment))
        already.add(int(record_id))
        added += 1
    db.flush()
    return added
