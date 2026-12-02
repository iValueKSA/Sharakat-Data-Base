"""Governed correction of the masters the 2 Dec 09:52 reconcile made public by mistake.

The reconcile (service.reconcile_status_lifecycle) re-derived Furas source states from the raw status alone. That
turned 65 NOT_LISTED_AT_SOURCE masters and 3 DELETED masters back into "متاحة" (available) at 09:52 local.
This module restores exactly those 68, to the status each had immediately before that reconcile, and writes a
plan and a revert file first. Like the Furas promotion step it has a dry run that writes files and changes nothing,
and an apply that only runs on the exact plan from the dry run, after a backup.

    python -m sharakat_runtime correct-listing-status --dry-run --out DIR --expected IDS.json
    python -m sharakat_runtime correct-listing-status --apply --plan DIR/plan.json --backup-id ID
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from .models import ChangeHistory, Opportunity, Source, SourceOpportunity
from .security import audit
from .status_lifecycle import AVAILABLE, DELETED, LISTING_STICKY_STATES, NOT_LISTED, aggregate_master_status

ACTOR = "system:status-reconcile-correction"
REASON = "Reconcile of 2 Dec 2026 06:52 UTC made Furas records public without listing evidence; restored to the prior state"
# The window of the 09:52 local (06:52 UTC) reconcile that made the change. Only changes inside it are candidates.
WINDOW_START = datetime(2026, 12, 2, 6, 50, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 12, 2, 6, 56, tzinfo=timezone.utc)
EXPECTED_COUNT = 68
EXPECTED_BY_TARGET = {NOT_LISTED: 65, DELETED: 3}


class CorrectionRefused(RuntimeError):
    """The plan does not match the expected 68 or a target is not the prior state. Nothing is changed."""


def _candidates(db):
    rows = db.scalars(select(ChangeHistory).where(
        ChangeHistory.changed_field == "status", ChangeHistory.detected_at >= WINDOW_START,
        ChangeHistory.detected_at < WINDOW_END, ChangeHistory.new_value == AVAILABLE,
        ChangeHistory.previous_value.in_(sorted(LISTING_STICKY_STATES)))).all()
    return {row.opportunity_id: row for row in rows}


def build_plan(db, expected_master_ids: list[int]) -> dict:
    """Read-only. Returns the plan; raises CorrectionRefused unless it is exactly the expected 68 with the prior states."""
    candidates = _candidates(db)
    if set(candidates) != set(expected_master_ids) or len(candidates) != EXPECTED_COUNT:
        raise CorrectionRefused(f"plan has {len(candidates)} masters; expected exactly the {EXPECTED_COUNT} listed")
    entries = []
    for master_id in sorted(candidates):
        change = candidates[master_id]
        master = db.get(Opportunity, master_id)
        target = change.previous_value
        if master is None or master.status != AVAILABLE:
            raise CorrectionRefused(f"master {master_id} is not available now: {getattr(master, 'status', None)!r}")
        records = db.scalars(select(SourceOpportunity).join(Source, Source.id == SourceOpportunity.source_id).where(
            Source.source_key == "furas", SourceOpportunity.master_opportunity_id == master_id).order_by(SourceOpportunity.id)).all()
        source_change = db.scalar(select(ChangeHistory).where(
            ChangeHistory.opportunity_id == master_id, ChangeHistory.changed_field == "source_status",
            ChangeHistory.detected_at >= WINDOW_START, ChangeHistory.detected_at < WINDOW_END).order_by(ChangeHistory.id))
        entries.append({
            "master_id": master_id, "reference": master.reference_number or master.canonical_id,
            "status_before_reconcile": target, "status_now": master.status, "target_status": target,
            "records": [{"source_record_id": r.id, "source_opportunity_id": r.source_opportunity_id,
                         "canonical_now": r.canonical_status, "target": target,
                         "raw_status": r.raw_status} for r in records],
            "source_status_change_found": source_change is not None,
        })
    counts = {}
    for entry in entries:
        counts[entry["target_status"]] = counts.get(entry["target_status"], 0) + 1
    if counts != EXPECTED_BY_TARGET:
        raise CorrectionRefused(f"targets are {counts}; expected {EXPECTED_BY_TARGET}")
    if any(not entry["records"] for entry in entries):
        raise CorrectionRefused("a master has no Furas record to restore")
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "expected_count": EXPECTED_COUNT,
            "entries": entries, "digest": _digest(entries)}


def _digest(entries: list[dict]) -> str:
    return hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def revert_file(plan: dict) -> dict:
    """The state to return to if the correction must be undone: every value the apply changes, before the apply."""
    return {"masters": [{"master_id": e["master_id"], "status": e["status_now"]} for e in plan["entries"]],
            "source_records": [{"source_record_id": r["source_record_id"], "canonical_status": r["canonical_now"]}
                               for e in plan["entries"] for r in e["records"]]}


def apply(db, plan: dict, *, backup_id: str, now=None) -> dict:
    """Apply only the plan that the dry run produced. Refuses if anything differs from it."""
    if not backup_id or not backup_id.strip():
        raise CorrectionRefused("a backup id is required")
    fresh = build_plan(db, [e["master_id"] for e in plan["entries"]])
    if fresh["digest"] != plan.get("digest"):
        raise CorrectionRefused("the database changed since the dry run; re-run the dry run")
    now = now or datetime.now(timezone.utc)
    changed = []
    for entry in plan["entries"]:
        master = db.get(Opportunity, entry["master_id"])
        db.add(ChangeHistory(opportunity_id=master.id, changed_field="status", previous_value=AVAILABLE,
                             new_value=entry["target_status"], source_id=None, detected_at=now))
        master.status = entry["target_status"]
        master.last_updated_at = now
        for record in entry["records"]:
            row = db.get(SourceOpportunity, record["source_record_id"])
            db.add(ChangeHistory(opportunity_id=master.id, changed_field="source_status", previous_value=row.canonical_status,
                                 new_value=record["target"], source_id=row.source_id, detected_at=now))
            row.canonical_status = record["target"]
        audit(db, "STATUS_RECONCILE_CORRECTION", None, "opportunity", str(master.id),
              before={"status": AVAILABLE}, after={"status": entry["target_status"]},
              metadata={"actor": ACTOR, "reason": REASON, "backup_id": backup_id})
        changed.append(master.id)
    db.flush()
    # The projection must now agree with the restored records.
    mismatched = []
    for entry in plan["entries"]:
        states = db.scalars(select(SourceOpportunity.canonical_status).where(
            SourceOpportunity.master_opportunity_id == entry["master_id"])).all()
        projected, _flags = aggregate_master_status(states)
        if projected != entry["target_status"]:
            mismatched.append(entry["master_id"])
    if mismatched:
        db.rollback()
        raise CorrectionRefused(f"projection disagrees for masters {mismatched}; rolled back")
    db.commit()
    return {"changed_masters": len(changed), "by_target": EXPECTED_BY_TARGET, "backup_id": backup_id}


def main(argv=None) -> int:
    from .database import SessionLocal
    parser = argparse.ArgumentParser(prog="python -m app.status_correction")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--expected")
    parser.add_argument("--plan")
    parser.add_argument("--backup-id")
    args = parser.parse_args(argv)
    with SessionLocal() as db:
        if args.dry_run:
            expected = json.loads(Path(args.expected).read_text(encoding="utf-8"))
            ids = [int(value) for value in expected["status_master_ids"]]
            plan = build_plan(db, ids)
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
            (out / "revert.json").write_text(json.dumps(revert_file(plan), ensure_ascii=False, indent=1), encoding="utf-8")
            print(json.dumps({"masters": len(plan["entries"]), "digest": plan["digest"], "out": str(out)}, ensure_ascii=False))
            return 0
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        result = apply(db, plan, backup_id=args.backup_id or "")
        print(json.dumps(result, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
