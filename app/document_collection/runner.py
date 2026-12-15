"""Controlled, in-process document collection runner (no Celery worker needed).

    python -m app.document_collection.runner --source furas --limit 50 [--offset 0]
    python -m app.document_collection.runner --source furas --ids 3188,3190 --dry-run
    python -m app.document_collection.runner --resume <session-id>

Bounded on Windows without Celery time limits: per-request timeout, per-host rate
gate, and a total run deadline checked before every record. Resumable (session
checkpoint in system_events), idempotent and safe to re-run; one source lock per
chunk (PostgreSQL advisory lock) keeps it concurrency-safe with other collectors.
Only existing SourceOpportunity IDs are processed: there is no enumeration path.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from ..database import SessionLocal
from ..models import (DocumentCandidate, Opportunity, OpportunityDocument, Source, SourceOpportunity,
                      SystemEvent)

# The one document type the booklet pipeline publishes (app/document_collection/adapters/*).
BOOKLET_DOCUMENT_TYPE = "TERMS_AND_SPECIFICATIONS_BOOKLET"
from .booklet_scope import record_not_found, scoped_targets, time_budget_seconds
from .config import AUTO_PUBLISH_ABSOLUTE_MAX_PER_RUN, AutoPublishPolicy, auto_publish_policy, feature_flags
from .engine import MAX_ALLOWLIST_SIZE, collect_allowlisted
from .engine import finalize_not_found_for_runs, rolled_back_session_factory
from .not_found import RunGuard
from .publication import RunBudget, process_candidate
from .registry import adapter_for, ssl_context_for
from .verifier import SafeURLVerifier

SESSION_EVENT = "DOCUMENT_COLLECTION_RUNNER_SESSION"
TEMPORARY_STATUSES = {"TEMPORARY_FAILURE", "CIRCUIT_OPEN"}
CSV_FIELDS = ["source_opportunity_id", "master_id", "provider_ref", "outcome", "access_level", "reason_codes",
              "price_status", "candidate_ids", "document_id"]


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def missing_booklet_targets(db, source_key: str, observed_404: list | None = None) -> list[int]:
    """The shared booklet scope (booklet_scope.scoped_targets): available Master, RFPPRICE present, not a rental,
    no approved booklet, no candidate, no recorded 404, at most DOCUMENT_BOOKLET_RUN_CAP records (2026-12-10).

    Previously every eligible record of the source was taken (525 on 2026-12-10). That scope was too wide and is
    replaced here; the manual command and the post-sync run both call this function.

    Earlier note (2026-12-09): a Master carries its booklet price from its source record, but the booklet link
    is produced by this engine, which was never enqueued after ingestion.

    A Master can carry a booklet price from its source record and still show no booklet, because the price comes
    from the record's own attributes while the booklet link is produced by this engine. Collection has never been
    enqueued after ingestion, so every record ingested after the one-off 2026-11-23 run was left without a
    candidate. This selector states that condition instead of a hand-written id list, and the strict publication
    gate is unchanged: these records go through exactly the same engine, gates and link-only policy.
    """
    return scoped_targets(db, source_key, observed_404=observed_404)


def _eligible_query(db, source_key: str):
    source = db.scalar(select(Source).where(Source.source_key == source_key))
    if source is None or adapter_for(source_key) is None:
        raise SystemExit(f"Source {source_key!r} has no configured document adapter")
    return (select(SourceOpportunity.id).join(Opportunity, Opportunity.id == SourceOpportunity.master_opportunity_id)
            .where(SourceOpportunity.source_id == source.id, SourceOpportunity.master_opportunity_id.is_not(None),
                   Opportunity.merged_into_id.is_(None), SourceOpportunity.source_url.is_not(None),
                   SourceOpportunity.source_opportunity_id.is_not(None)))


def select_targets(db, source_key: str, *, limit: int | None, offset: int, ids: list[int] | None) -> list[int]:
    source = db.scalar(select(Source).where(Source.source_key == source_key))
    if source is None or adapter_for(source_key) is None:
        raise SystemExit(f"Source {source_key!r} has no configured document adapter")
    query = (select(SourceOpportunity.id).join(Opportunity, Opportunity.id == SourceOpportunity.master_opportunity_id)
             .where(SourceOpportunity.source_id == source.id, SourceOpportunity.master_opportunity_id.is_not(None),
                    Opportunity.merged_into_id.is_(None), SourceOpportunity.source_url.is_not(None),
                    SourceOpportunity.source_opportunity_id.is_not(None)))
    if ids:
        query = query.where(SourceOpportunity.id.in_(ids))
        found = set(db.scalars(query).all())
        missing = [value for value in ids if value not in found]
        if missing:
            raise SystemExit(f"IDs not eligible for {source_key} (missing, other source, or no current Master): {missing}")
        return list(dict.fromkeys(ids))
    query = query.order_by(SourceOpportunity.id).offset(max(0, offset))
    if limit is not None:
        query = query.limit(limit)
    return list(db.scalars(query).all())


class Session:
    """Runner checkpoint persisted as one system_events row (updated in place)."""

    def __init__(self, session_factory, event_id: int, payload: dict):
        self.session_factory, self.event_id, self.payload = session_factory, event_id, payload

    @classmethod
    def create(cls, session_factory, payload: dict) -> "Session":
        with session_factory() as db, db.begin():
            event = SystemEvent(event_type=SESSION_EVENT, payload=payload, created_at=datetime.now(timezone.utc))
            db.add(event); db.flush()
            return cls(session_factory, event.id, payload)

    @classmethod
    def load(cls, session_factory, session_id: str) -> "Session":
        with session_factory() as db:
            for event in db.scalars(select(SystemEvent).where(SystemEvent.event_type == SESSION_EVENT)
                                    .order_by(SystemEvent.id.desc())).all():
                if (event.payload or {}).get("session_id") == session_id:
                    return cls(session_factory, event.id, dict(event.payload))
        raise SystemExit(f"Runner session {session_id} not found")

    def save(self) -> None:
        with self.session_factory() as db, db.begin():
            event = db.get(SystemEvent, self.event_id)
            event.payload = json.loads(json.dumps(self.payload, default=str))


def run(*, source_key: str, targets: list[int], dry_run: bool, deadline_seconds: float, request_timeout: float,
        rate_interval: float, session_factory=SessionLocal, verifier=None, session: Session | None = None,
        progress=None) -> dict:
    options = dict(source_key=source_key, targets=targets, dry_run=dry_run, deadline_seconds=deadline_seconds,
                   request_timeout=request_timeout, rate_interval=rate_interval, session_factory=session_factory,
                   verifier=verifier, session=session, progress=progress)
    if not dry_run:
        return _run(**options, business_factory=session_factory)
    # A dry run writes nothing to business or verification tables: every collection and
    # gate write lands in one transaction that is rolled back. The runner's own log stays.
    with rolled_back_session_factory(session_factory) as business:
        return _run(**options, business_factory=business)


def _run(*, source_key: str, targets: list[int], dry_run: bool, deadline_seconds: float, request_timeout: float,
         rate_interval: float, session_factory=SessionLocal, business_factory=None, verifier=None,
         session: Session | None = None, progress=None) -> dict:
    business_factory = business_factory or session_factory
    flags = feature_flags()
    if not flags.manual_tasks_allowed():
        return {"status": "DISABLED",
                "reason": "DOCUMENT_COLLECTION_ENGINE_ENABLED, _MANUAL_ENABLED and _STAGING_ENABLED must all be true"}
    started = time.monotonic()
    deadline = started + max(1.0, float(deadline_seconds))
    verifier = verifier or SafeURLVerifier(timeout_seconds=request_timeout, request_interval_seconds=rate_interval,
                                           ssl_context=ssl_context_for(source_key))
    budget = RunBudget()
    guard = RunGuard()
    # Dry-run evaluates every gate as if auto-publication were enabled for this one
    # source (configured cap, else the hard ceiling) and NEVER publishes, so the
    # report shows what a real run would do before anyone flips the flag.
    configured = auto_publish_policy()
    simulated_policy = AutoPublishPolicy(enabled=True, sources=frozenset({source_key.casefold()}),
                                         max_per_run=configured.max_per_run or AUTO_PUBLISH_ABSOLUTE_MAX_PER_RUN)
    if session is None:
        session = Session.create(session_factory, {
            "session_id": uuid.uuid4().hex, "source_key": source_key, "dry_run": dry_run, "targets": targets,
            "completed_ids": [], "rows": {}, "chunk_runs": [], "status": "RUNNING", "started_at": _utcnow(),
            "params": {"deadline_seconds": deadline_seconds, "request_timeout": request_timeout,
                       "rate_interval": rate_interval}})
    payload = session.payload
    budget.published = int(payload.get("published_total", 0))
    rows: dict[str, dict] = payload.setdefault("rows", {})
    counters = Counter(payload.get("counters") or {})
    review_reasons = Counter(payload.get("review_reasons") or {})
    completed = set(payload.get("completed_ids") or [])
    remaining = [item for item in payload["targets"] if item not in completed]
    attempts_before = getattr(verifier, "http_attempts", 0)
    transient_before = getattr(verifier, "transient_404_count", 0)
    persistent_before = getattr(verifier, "persistent_404_count", 0)

    def on_record(record_id: int, record: dict) -> None:
        status = record.get("status")
        counters["opportunities_processed"] += 1
        counters["document_references_found"] += int(record.get("discovered") or 0)
        row = {"source_opportunity_id": record_id, "provider_ref": record.get("provider_opportunity_id"),
               "outcome": status, "access_level": None, "reason_codes": [], "price_status": None,
               "candidate_ids": [], "document_id": None}
        with business_factory() as db:
            source_record = db.get(SourceOpportunity, record_id)
            row["master_id"] = source_record.master_opportunity_id if source_record else None
            row["provider_ref"] = row["provider_ref"] or (source_record.source_opportunity_id if source_record else None)
        if record.get("identity_retry") == "TRANSIENT":
            counters["transient_identity_mismatch"] += 1
        elif record.get("identity_retry") == "PERSISTENT":
            counters["persistent_identity_mismatch"] += 1
        if status in TEMPORARY_STATUSES or (status == "PROCESSING_ERROR" and record.get("error_class") in {"TimeoutError", "OSError"}):
            counters["temporary_failures"] += 1
        elif status != "COMPLETED":
            counters["permanent_failures"] += 1
        for item in record.get("results") or []:
            outcome = item.get("outcome")
            if outcome == "CREATED":
                counters["candidates_staged"] += 1
            elif outcome in {"METADATA_CHANGED_PENDING_REVIEW", "PUBLISHED_CHANGE_STAGED_FOR_REVIEW"}:
                counters["candidates_updated"] += 1
            elif outcome in {"UNCHANGED", "UNCHANGED_REJECTED"}:
                counters["candidates_unchanged"] += 1
            elif outcome == "DUPLICATE_PREVENTED_PUBLISHED_RECORD":
                counters["duplicates_prevented"] += 1
                row["outcome"] = "ALREADY_PUBLISHED_PRESERVED"
            if outcome == "PUBLISHED_CHANGE_STAGED_FOR_REVIEW":
                review_reasons["PUBLISHED_DOCUMENT_CHANGED"] += 1
        booklet_decisions = []
        for candidate_id in record.get("candidate_ids") or []:
            with business_factory() as db:
                candidate = db.get(DocumentCandidate, candidate_id)
                is_booklet = candidate is not None and candidate.document_category == "TERMS_AND_CONDITIONS_BOOKLET"
            row["candidate_ids"].append(candidate_id)
            if not is_booklet:
                continue
            if guard.suspicious:
                booklet_decisions.append({"outcome": "SKIPPED_RUN_SUSPICIOUS", "reasons": [], "level": None,
                                          "price_status": None})
                continue
            decision = process_candidate(candidate_id, session_factory=business_factory, budget=budget, dry_run=dry_run,
                                         policy=simulated_policy if dry_run else None)
            booklet_decisions.append(decision)
        if booklet_decisions:
            decision = booklet_decisions[0]
            row["access_level"] = decision.get("level")
            row["price_status"] = decision.get("price_status")
            row["reason_codes"] = decision.get("reasons") or []
            row["document_id"] = decision.get("document_id")
            outcome = decision["outcome"]
            row["outcome"] = {"PUBLISHED": "AUTO_PUBLISHED", "WOULD_PUBLISH": "WOULD_AUTO_PUBLISH_DRY_RUN",
                              "HELD_FOR_REVIEW": "SENT_TO_REVIEW", "ALREADY_PUBLISHED": "ALREADY_PUBLISHED"}.get(outcome, outcome)
            if outcome == "PUBLISHED":
                counters["auto_published"] += 1
            elif outcome == "WOULD_PUBLISH":
                counters["would_auto_publish_dry_run"] += 1
            elif outcome == "HELD_FOR_REVIEW":
                counters["sent_to_review"] += 1
                for code in decision.get("reasons") or []:
                    review_reasons[code] += 1
                if "ALREADY_PUBLISHED_FOR_SOURCE_RECORD" in (decision.get("reasons") or []) or \
                        "DEDUPE_KEY_EXISTS" in (decision.get("reasons") or []) or \
                        "DUPLICATE_BOOKLET_CANDIDATE" in (decision.get("reasons") or []):
                    counters["duplicates_prevented"] += 1
        elif status == "COMPLETED" and row["outcome"] == "COMPLETED":
            row["outcome"] = "NO_BOOKLET_REFERENCE_FOUND"
        rows[str(record_id)] = row
        completed.add(record_id)
        payload.update(completed_ids=sorted(completed), counters=dict(counters), review_reasons=dict(review_reasons),
                       published_total=budget.published, rows=rows)
        session.save()
        if progress:
            progress(record_id, row)

    deadline_hit = False
    lock_conflict = None
    for start in range(0, len(remaining), MAX_ALLOWLIST_SIZE):
        if time.monotonic() >= deadline:
            deadline_hit = True
            break
        chunk = remaining[start:start + MAX_ALLOWLIST_SIZE]
        try:
            result = collect_allowlisted(chunk, session_factory=business_factory, verifier=verifier,
                                         deadline=deadline, on_record=on_record, guard=guard,
                                         finalize_not_found=False)
        except RuntimeError as exc:
            if "COLLECTION_ALREADY_RUNNING_FOR_SOURCE" in str(exc):
                lock_conflict = str(exc)
                break
            raise
        payload.setdefault("chunk_runs", []).append(result["run_id"])
        if result.get("deadline_reached"):
            deadline_hit = True
            break
    finalize_not_found_for_runs(business_factory, list(payload.get("chunk_runs") or []), suspicious=guard.suspicious)
    transient_404 = getattr(verifier, "transient_404_count", 0) - transient_before
    persistent_404 = getattr(verifier, "persistent_404_count", 0) - persistent_before
    counters["transient_404"] += transient_404
    counters["persistent_404"] += persistent_404
    http_attempts = getattr(verifier, "http_attempts", 0) - attempts_before
    counters["http_attempts"] += http_attempts
    left = [item for item in payload["targets"] if item not in completed]
    payload["status"] = ("LOCK_CONFLICT" if lock_conflict else "PARTIAL_DEADLINE" if (deadline_hit and left)
                         else "PARTIAL" if left else "COMPLETED")
    payload.update(finished_at=_utcnow(), counters=dict(counters), review_reasons=dict(review_reasons),
                   remaining_ids=left, elapsed_seconds=round(time.monotonic() - started, 1))
    session.save()
    if not dry_run:
        not_found = [int(row["source_opportunity_id"]) for row in rows.values() if row.get("outcome") == "NOT_FOUND"]
        if not_found:
            with SessionLocal() as recording_db:
                record_not_found(recording_db, not_found, run_id=str(payload["session_id"]))
                recording_db.commit()
    policy = auto_publish_policy()
    ordered = ["opportunities_processed", "document_references_found", "candidates_staged", "candidates_updated",
               "candidates_unchanged", "auto_published", "would_auto_publish_dry_run", "sent_to_review",
               "duplicates_prevented", "temporary_failures", "permanent_failures", "http_attempts",
               "transient_404", "persistent_404", "transient_identity_mismatch", "persistent_identity_mismatch"]
    return {"session_id": payload["session_id"], "status": payload["status"], "source_key": source_key,
            "dry_run": dry_run, "targets": len(payload["targets"]), "remaining_ids": left,
            "counters": {key: counters.get(key, 0) for key in ordered},
            "sent_to_review_by_reason": dict(sorted(review_reasons.items(), key=lambda kv: (-kv[1], kv[0]))),
            "auto_publish_policy": {"enabled": policy.enabled, "sources": sorted(policy.sources),
                                    "max_per_run": policy.max_per_run,
                                    "dry_run_simulated": {"enabled": True, "sources": [source_key],
                                                          "max_per_run": simulated_policy.max_per_run} if dry_run else None},
            "chunk_runs": payload.get("chunk_runs", []), "elapsed_seconds": payload["elapsed_seconds"],
            "lock_conflict": lock_conflict, "rows": [rows[str(key)] for key in payload["targets"] if str(key) in rows],
            "suspicious": guard.suspicious, "transient_404_count": transient_404, "persistent_404_count": persistent_404,
            "persistent_404_rate": round(guard.rate, 4), "guard_processed": guard.processed}


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({**{key: row.get(key) for key in CSV_FIELDS},
                             "reason_codes": ";".join(row.get("reason_codes") or []),
                             "candidate_ids": ";".join(str(value) for value in row.get("candidate_ids") or [])})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="document-collection-runner", description=__doc__.splitlines()[0])
    parser.add_argument("--source", help="Source key, e.g. furas")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--ids", help="Comma-separated SourceOpportunity IDs")
    target.add_argument("--limit", type=int, help="Number of eligible SourceOpportunity records (ordered by id)")
    target.add_argument("--missing-booklet", action="store_true",
                        help="Every eligible record whose Master has no approved booklet and no candidate yet")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--resume", help="Resume an earlier runner session by id")
    parser.add_argument("--dry-run", action="store_true", help="Stage and evaluate gates only; never publish")
    parser.add_argument("--deadline-seconds", type=float, default=None,
                        help="Total run deadline (default: DOCUMENT_BOOKLET_TIME_BUDGET_SECONDS, 600)")
    parser.add_argument("--request-timeout", type=float, default=30.0, help="Per-request timeout seconds (1..60)")
    parser.add_argument("--rate-interval", type=float, default=2.0, help="Minimum seconds between requests per host")
    parser.add_argument("--csv", help="Write a per-opportunity CSV to this path")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    progress = None if args.quiet else (lambda record_id, row: print(
        f"  {record_id}: {row['outcome']} level={row['access_level'] or '-'} "
        f"reasons={','.join(row['reason_codes']) or '-'}", file=sys.stderr, flush=True))
    if args.resume:
        session = Session.load(SessionLocal, args.resume)
        payload = session.payload
        result = run(source_key=payload["source_key"], targets=payload["targets"], dry_run=payload["dry_run"],
                     deadline_seconds=args.deadline_seconds or time_budget_seconds(), request_timeout=args.request_timeout,
                     rate_interval=args.rate_interval, session=session, progress=progress)
    else:
        if not args.source or not (args.ids or args.limit or args.missing_booklet):
            parser.error("--source and one of --ids/--limit/--missing-booklet are required (or --resume)")
        ids = [int(value) for value in args.ids.split(",") if value.strip()] if args.ids else None
        with SessionLocal() as db:
            if args.missing_booklet:
                observed = []
                targets = missing_booklet_targets(db, args.source, observed_404=observed)
                print(f"selected by condition (no approved booklet, no candidate): {len(targets)} record(s)",
                      file=sys.stderr)
                print(f"live check found a 404 on {len(observed)} sibling record(s): {sorted(set(observed))}",
                      file=sys.stderr)
                if observed and not args.dry_run:
                    # Apply only: a page that answered 404 is recorded, so its link is withheld from the public page.
                    with SessionLocal() as recording_db:
                        record_not_found(recording_db, sorted(set(observed)), run_id="LIVE_CHECK_SIBLING_404")
                        recording_db.commit()
            else:
                targets = select_targets(db, args.source, limit=args.limit, offset=args.offset, ids=ids)
        result = run(source_key=args.source, targets=targets, dry_run=args.dry_run,
                     deadline_seconds=args.deadline_seconds or time_budget_seconds(), request_timeout=args.request_timeout,
                     rate_interval=args.rate_interval, progress=progress)
    rows = result.pop("rows", [])
    if args.csv:
        write_csv(Path(args.csv), rows)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result.get("status") in {"COMPLETED", "PARTIAL_DEADLINE", "PARTIAL"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
