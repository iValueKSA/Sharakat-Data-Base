"""Link status for opportunity links (owner decision, 2026-12-16). THE one place that decides a link's status.

Statuses stored on each SourceOpportunity (link_status):
  OK            opens and is the opportunity's own page
  REDIRECTED    opens after a redirect; link_final_url holds the final address
  BLOCKED_HERE  could not be judged (403/401/429/5xx, timeout, network). Still shown: blocked is not dead.
  GENERIC       opens, but is the publisher's home or listing page. Never shown as the opportunity link.
  DEAD          404 or 410 on two separate checks at least 24 hours apart. Hidden.
  UNCHECKED     not checked yet, or the URL changed since the last check. Shown.

Two-strike rule: a single 404/410 is only the first strike (link_strike_at). The link becomes DEAD on a later check
that is at least 24 hours after the first strike. Any other result clears the strike. A temporary error therefore
never hides a link.

Writes happen only through apply_results(), which refuses while a sync is RUNNING or RETRYING and writes one audit
summary per run that changes something. Source values (source_url, raw data) are never changed.
"""
from __future__ import annotations

import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import select

RULE_VERSION = "link-status-2026-12-16"
RULE = "two_strike_dead_v1"
EVENT = "LINK_STATUS_CHECKED"
BLOCKED_SYNC_STATES = ("RUNNING", "RETRYING")

OK, REDIRECTED, BLOCKED_HERE, GENERIC, DEAD, UNCHECKED = "OK", "REDIRECTED", "BLOCKED_HERE", "GENERIC", "DEAD", "UNCHECKED"
STATUSES = (OK, REDIRECTED, BLOCKED_HERE, GENERIC, DEAD, UNCHECKED)
MISSING = "MISSING"                 # a record without a URL: nothing to check, nothing to store
STRIKE_GAP = timedelta(hours=24)

USER_AGENT = "SharakatLinkCheck/1.0 (read-only link check)"
TIMEOUT_SECONDS = 15
DELAY_SECONDS = 2.0                 # polite pause between requests to the same host
GENERIC_PATHS = {"", "/ar", "/en", "/investment-opportunities", "/list-opportunities", "/opportunities"}


class SyncRunning(RuntimeError):
    pass


def _aware(value):
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _norm(url):
    return (url or "").strip().rstrip("/")


def stored_status(record) -> str:
    """The status to show for a record: the stored status when it was checked for the URL the record has now,
    else UNCHECKED (a changed URL is never judged with an old result)."""
    status = getattr(record, "link_status", None)
    if not status or _norm(getattr(record, "link_checked_url", None)) != _norm(getattr(record, "source_url", None)):
        return UNCHECKED
    return status


def is_dead(record) -> bool:
    return stored_status(record) == DEAD


def classify_response(status, requested, final, error) -> tuple[str, str | None]:
    """Classify one response. Returns (status, final_url when the link moved)."""
    if error or status is None:
        return BLOCKED_HERE, None
    if status in (404, 410):
        return DEAD, None
    if status in (401, 403, 429) or status >= 500:
        return BLOCKED_HERE, None
    if status >= 400:
        return BLOCKED_HERE, None
    final = final or requested
    if urlparse(final).path.rstrip("/") in GENERIC_PATHS:
        return GENERIC, None
    if _norm(final) != _norm(requested):
        return REDIRECTED, final
    return OK, None


def fetch(url):
    """One GET with the standard library. The body is not read. Returns (status, final_url, error)."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.geturl(), None
    except urllib.error.HTTPError as exc:
        return exc.code, url, None
    except Exception as exc:                                  # DNS, TLS, timeout, connection reset
        return None, None, type(exc).__name__


def apply_check(record, status: str, final_url: str | None, now: datetime) -> bool:
    """Apply one check result to a record. Returns True when the stored values changed. Idempotent."""
    url = record.source_url or ""
    changed = False
    if _norm(record.link_checked_url) != _norm(url):
        record.link_strike_at = None                          # a strike belongs to one URL only
        record.link_checked_url = url
        changed = True
    previous = record.link_status
    if status == DEAD:
        strike = _aware(record.link_strike_at)
        if strike is None:
            record.link_strike_at = now                       # first strike: visible until the second check
            record.link_status = previous if previous in (OK, REDIRECTED, GENERIC, BLOCKED_HERE, UNCHECKED) else UNCHECKED
            record.link_final_url = None
            record.link_checked_at = now
            return True
        if now - strike >= STRIKE_GAP:
            if previous != DEAD or record.link_final_url is not None:
                record.link_status, record.link_final_url, record.link_checked_at = DEAD, None, now
                return True
        return changed
    record.link_strike_at = None                              # any other answer clears the strike
    new_final = final_url if status == REDIRECTED else None
    if previous != status or record.link_final_url != new_final:
        record.link_status, record.link_final_url, record.link_checked_at = status, new_final, now
        changed = True
    elif record.link_checked_at is None:
        record.link_checked_at = now
        changed = True
    return changed


def ensure_no_sync_running(db) -> None:
    from .models import SyncJob
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKED_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def dead_record_ids(db) -> set[int]:
    """Source record ids whose stored status is DEAD (two strikes passed). The only set that hides a link."""
    from .models import SourceOpportunity
    rows = db.execute(select(SourceOpportunity.id, SourceOpportunity.source_url, SourceOpportunity.link_checked_url)
                      .where(SourceOpportunity.link_status == DEAD)).all()
    return {rid for rid, url, checked in rows if _norm(checked) == _norm(url)}


def collect_targets(db, *, source_key: str | None = None, limit: int | None = None) -> list[dict]:
    """Every linked source record of every available Master, with the URL and its source's generic listing URLs."""
    from sqlalchemy.orm import selectinload
    from .availability import available_condition
    from .models import Opportunity, SourceOpportunity
    masters = db.scalars(select(Opportunity).where(available_condition()).order_by(Opportunity.id)).all()
    titles = {m.id: m.title_ar for m in masters}
    records = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id.in_(list(titles)))
                         .options(selectinload(SourceOpportunity.source)).order_by(SourceOpportunity.id)).all()
    from .source_links import is_internal_url
    items = []
    for record in records:
        if source_key and record.source.source_key != source_key:
            continue
        # A CMS/API address is INTERNAL: never requested and never shown (owner rule, 2026-12-17).
        if is_internal_url(record.source_url):
            continue
        items.append({"master_id": record.master_opportunity_id, "title": (titles.get(record.master_opportunity_id) or "")[:120],
                      "source_key": record.source.source_key, "source_record_id": record.id,
                      "url": (record.source_url or "").strip(),
                      "generic": {_norm(record.source.base_url), _norm(record.source.opportunities_url)}})
    return items[:limit] if limit else items


def run_checks(items, *, delay: float = DELAY_SECONDS, progress=None) -> list[dict]:
    """Read-only HTTP checks, one request at a time, polite per host. No database writes."""
    results, last_seen = [], {}
    for item in items:
        if not item["url"]:
            results.append({**item, "status": MISSING, "final_url": None, "http_status": None, "error": None})
            continue
        host = urlparse(item["url"]).netloc
        wait = delay - (time.monotonic() - last_seen.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        code, final, error = fetch(item["url"])
        last_seen[host] = time.monotonic()
        status, moved_to = classify_response(code, item["url"], final, error)
        if status in (OK, REDIRECTED, GENERIC) and urlparse(final or item["url"]).path.rstrip("/") in \
                {urlparse(g).path.rstrip("/") for g in item["generic"] if g}:
            status = GENERIC
        results.append({**item, "status": status, "final_url": moved_to, "http_status": code, "error": error})
        if progress:
            progress(results[-1])
    return results


def apply_results(db, results, *, now: datetime | None = None, run_mode: str = "scheduled") -> dict:
    """Write the results to the records and write one audit summary when something changed. Refuses during a sync."""
    from .models import AuditEvent, SourceOpportunity
    now = now or datetime.now(timezone.utc)
    ensure_no_sync_running(db)
    counts = {status: 0 for status in (*STATUSES, MISSING)}
    changed = 0
    for item in results:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
        if item["status"] == MISSING:
            continue
        record = db.get(SourceOpportunity, item["source_record_id"])
        if record is None:
            continue
        if apply_check(record, item["status"], item.get("final_url"), now):
            changed += 1
    if changed:
        db.add(AuditEvent(user_id=None, event_type=EVENT, entity_type="link_check", entity_id=now.strftime("%Y%m%dT%H%M%SZ"),
                          before_json=None,
                          after_json={"checked": len(results), "changed_records": changed, "by_status": counts},
                          request_metadata={"actor": "SYSTEM:check_opportunity_links", "actor_role": "system",
                                            "decision_kind": "LINK_CHECK", "rule_version": RULE_VERSION, "rule": RULE,
                                            "run_mode": run_mode},
                          created_at=now))
    db.flush()
    return {"checked": len(results), "changed_records": changed, "by_status": counts}


def display_links(db, master_ids) -> dict:
    """The displayed opportunity link ("رابط الفرصة") of each Master, computed with the same rule the list uses."""
    from sqlalchemy.orm import selectinload
    from .models import SourceOpportunity
    from .source_links import opportunity_link
    ids = list(master_ids)
    if not ids:
        return {}
    records = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id.in_(ids))
                         .options(selectinload(SourceOpportunity.source)).order_by(SourceOpportunity.id)).all()
    by_master: dict = {}
    for record in records:
        by_master.setdefault(record.master_opportunity_id, []).append(record)
    dead = dead_record_ids(db)
    return {master: opportunity_link(by_master.get(master, []), dead) for master in ids}
