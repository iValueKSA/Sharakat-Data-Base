"""Governed deadline reconcile: Masters whose submission deadline has passed but whose status still says available.

A Master moves to منتهية (expired) only when all of these hold (dry run classifies, apply re-checks):
- its status is an active status and its submission deadline is a valid date that has passed;
- it is not displayed (not in the current view, and not available);
- no linked source record still gives a deadline on or after today (no displayed source says otherwise).

The linked source records move to منتهية with it, so a later sync cannot re-derive the old status. Apply writes the
master and its source records in one transaction, checks the displayed count did not change and that the projection
agrees, and otherwise rolls back. Dry run writes plan.json and revert.json only.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import func, select

from .archive_rule import _rule_now, archive_condition
from .availability import available_condition
from .source_currency import record_is_current
from .deadline_distribution import ACTIVE_OPPORTUNITY_STATUSES
from .models import ChangeHistory, Opportunity, SourceOpportunity
from .security import audit
from .status_lifecycle import aggregate_master_status, local_today

ACTOR = "system:deadline-reconcile"
EXPIRED = "منتهية"
REASON = "DEADLINE_PASSED_NO_SOURCE_EVIDENCE_OF_AVAILABILITY"


class ReconcileRefused(RuntimeError):
    """The apply was refused; nothing was written."""


def _valid_deadline(value) -> bool:
    return bool(value) and len(str(value)) >= 10 and str(value)[4] == "-" and str(value)[7] == "-"


def _source_deadline_still_open(record, today: date) -> bool:
    raw = record.raw_dates if isinstance(record.raw_dates, dict) else {}
    deadline = raw.get("deadline")
    if not deadline or not _valid_deadline(deadline):
        return False
    return str(deadline)[:10] >= today.isoformat()


def classify(db, today: date | None = None) -> dict:
    """Read-only plan: entries to expire, and the masters excluded with the reason."""
    today = today or local_today()
    rule_now = _rule_now(today)
    candidates = db.scalars(select(Opportunity).where(
        Opportunity.merged_into_id.is_(None), Opportunity.status.in_(ACTIVE_OPPORTUNITY_STATUSES),
        Opportunity.submission_deadline.is_not(None))).all()
    displayed_ids = set(db.scalars(select(Opportunity.id).where(
        Opportunity.merged_into_id.is_(None), available_condition(today))).all())
    entries, excluded = [], []
    for master in candidates:
        if not _valid_deadline(master.submission_deadline) or str(master.submission_deadline)[:10] >= today.isoformat():
            continue
        if master.id in displayed_ids:
            excluded.append({"master_id": master.id, "reason": "DISPLAYED"})
            continue
        records = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master.id)).all()
        # Only a CURRENT source record can keep a passed deadline open (app/source_currency.py).
        if any(_source_deadline_still_open(r, today) and record_is_current(r, r.source, rule_now) for r in records):
            excluded.append({"master_id": master.id, "reason": "SOURCE_DEADLINE_STILL_OPEN"})
            continue
        entries.append({"master_id": master.id, "title": master.title_ar or "", "status_before": master.status,
                        "status_after": EXPIRED, "submission_deadline": str(master.submission_deadline)[:10],
                        "source_record_ids": [r.id for r in records], "reason": REASON})
    return {"today": today.isoformat(), "entries": sorted(entries, key=lambda e: e["master_id"]),
            "excluded": excluded, "counts": {"expire": len(entries), "excluded": len(excluded)}}


def revert_file(plan: dict) -> dict:
    return {"masters": [{"master_id": e["master_id"], "status": e["status_before"],
                         "source_record_ids": e["source_record_ids"]} for e in plan["entries"]]}


def _displayed_count(db, today: date) -> int:
    return db.scalar(select(func.count(Opportunity.id)).where(
        Opportunity.merged_into_id.is_(None), available_condition(today))) or 0


def apply(db, plan: dict, *, backup_id: str, now: datetime | None = None) -> dict:
    """Apply only the plan that the dry run produced. Refuses (and rolls back) if anything differs."""
    if not backup_id or not backup_id.strip():
        raise ReconcileRefused("a backup id is required")
    today = date.fromisoformat(plan["today"])
    fresh = classify(db, today)
    if [e["master_id"] for e in fresh["entries"]] != [e["master_id"] for e in plan["entries"]]:
        db.rollback()
        raise ReconcileRefused("the masters to expire differ from the dry run; re-run the dry run")
    displayed_before = _displayed_count(db, today)
    now = now or datetime.now(timezone.utc)
    for entry in plan["entries"]:
        master = db.get(Opportunity, entry["master_id"])
        db.add(ChangeHistory(opportunity_id=master.id, changed_field="status", previous_value=master.status,
                             new_value=EXPIRED, source_id=None, detected_at=now))
        master.status = EXPIRED
        master.last_updated_at = now
        for record_id in entry["source_record_ids"]:
            record = db.get(SourceOpportunity, record_id)
            db.add(ChangeHistory(opportunity_id=master.id, changed_field="source_status", previous_value=record.canonical_status,
                                 new_value=EXPIRED, source_id=record.source_id, detected_at=now))
            record.canonical_status = EXPIRED
        audit(db, "DEADLINE_RECONCILE_EXPIRED", None, "opportunity", str(master.id), before={"status": entry["status_before"]},
              after={"status": EXPIRED}, metadata={"actor": ACTOR, "reason": REASON, "backup_id": backup_id})
    db.flush()
    displayed_after = _displayed_count(db, today)
    if displayed_after != displayed_before:
        db.rollback()
        raise ReconcileRefused(f"displayed count changed ({displayed_before} -> {displayed_after}); rolled back")
    for entry in plan["entries"]:
        states = db.scalars(select(SourceOpportunity.canonical_status).where(
            SourceOpportunity.master_opportunity_id == entry["master_id"])).all()
        projected, _flags = aggregate_master_status(states)
        if projected != EXPIRED:
            db.rollback()
            raise ReconcileRefused(f"projection disagrees for master {entry['master_id']}; rolled back")
    db.commit()
    return {"expired": len(plan["entries"]), "displayed_before": displayed_before, "displayed_after": displayed_after,
            "backup_id": backup_id}


def main(argv=None) -> int:
    from .database import SessionLocal
    parser = argparse.ArgumentParser(prog="python -m app.deadline_reconcile")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--out", required=True)
    parser.add_argument("--plan")
    parser.add_argument("--backup-id")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        if args.dry_run:
            plan = classify(db)
            db.rollback()
            (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
            (out / "revert.json").write_text(json.dumps(revert_file(plan), ensure_ascii=False, indent=1), encoding="utf-8")
            print(json.dumps(plan["counts"], ensure_ascii=False))
            return 0
        if not (args.plan and args.backup_id):
            raise SystemExit("--apply needs --plan and --backup-id")
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        result = apply(db, plan, backup_id=args.backup_id)
        (out / "revert.json").write_text(json.dumps(revert_file(plan), ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
