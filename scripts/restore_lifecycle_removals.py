"""Restore source records the hourly lifecycle task removed while removal reconciliation was off. Dry-run by default.

Before the 2026-12-08 fix, reconcile_status_lifecycle marked records "أزيلت من المصدر" from the miss counter even
with SYNC_REMOVAL_RECONCILIATION_ENABLED=false. This command restores ONLY records (class 1) that:

  - are currently "أزيلت من المصدر";
  - got that status from the lifecycle task: the removal history row is outside every sync job of the source and
    no audited command wrote at that moment;
  - were PRESENT in a later successful complete sync of their source (miss counter back to 0 after it).

Records absent from later complete syncs (class 2) or whose source has had no successful complete sync since
(class 3) are never touched. Runs only while removal reconciliation is off (when it is on, such a removal is the
platform's normal rule). The previous status comes from the removal history row and is re-evaluated with the
normal lifecycle rule (raw status and deadline); the Master status is re-projected from its linked records.
One AuditEvent per restored record. Idempotent; refuses while any sync job is RUNNING or RETRYING.

  python scripts/restore_lifecycle_removals.py            # dry-run (default)
  python scripts/restore_lifecycle_removals.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402

from app.availability import available_condition  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import AuditEvent, ChangeHistory, Opportunity, Source, SourceOpportunity, SyncJob  # noqa: E402
from app.service import removal_reconciliation_enabled, store_canonical_status_observation  # noqa: E402
from app.status_lifecycle import aggregate_master_status, resolve_source_state  # noqa: E402

RULE_VERSION = "restore-lifecycle-removals-2026-12-08"
ACTOR = "SYSTEM:restore_lifecycle_removals"
REMOVED = "أزيلت من المصدر"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _available_count(db) -> int:
    return db.scalar(select(func.count(Opportunity.id)).where(available_condition())) or 0


def classify_removals(db) -> list[dict]:
    """Every currently-removed record whose removal the lifecycle task made, with its class (1, 2 or 3)."""
    now = datetime.now(timezone.utc)
    jobs = db.scalars(select(SyncJob)).all()
    audit_seconds = {_utc(a.created_at).replace(microsecond=0) for a in db.scalars(select(AuditEvent)).all()}
    found = []
    for record in db.scalars(select(SourceOpportunity).where(SourceOpportunity.canonical_status == REMOVED,
                                                             SourceOpportunity.master_opportunity_id.is_not(None))
                             .order_by(SourceOpportunity.id)).all():
        removal = db.scalars(select(ChangeHistory).where(
            ChangeHistory.opportunity_id == record.master_opportunity_id, ChangeHistory.source_id == record.source_id,
            ChangeHistory.changed_field == "source_status", ChangeHistory.new_value == REMOVED)
            .order_by(ChangeHistory.detected_at.desc(), ChangeHistory.id.desc()).limit(1)).first()
        if removal is None:
            continue
        at = _utc(removal.detected_at)
        source_jobs = [j for j in jobs if j.source_id == record.source_id]
        inside_sync = any(_utc(j.started_at) <= at <= (_utc(j.finished_at) or now) for j in source_jobs)
        if inside_sync or at.replace(microsecond=0) in audit_seconds:
            continue                     # a sync's own reconciliation or an audited command: not the lifecycle task
        later_full = [j for j in source_jobs if j.status == "SUCCESS" and j.pagination_complete
                      and _utc(j.started_at) > at]
        if not later_full:
            klass = 3
        elif (record.missing_successful_checks or 0) == 0:
            klass = 1
        else:
            klass = 2
        found.append({"source_record_id": record.id, "source_opportunity_id": record.source_opportunity_id,
                      "master_id": record.master_opportunity_id, "removed_at": at.isoformat(),
                      "previous_status": removal.previous_value, "class": klass,
                      "missing_successful_checks": record.missing_successful_checks,
                      "latest_full_sync_job": max(later_full, key=lambda j: _utc(j.started_at)).id if later_full else None})
    return found


def apply_plan(db, plan: list[dict]) -> int:
    now = datetime.now(timezone.utc)
    restored = 0
    masters = set()
    for item in plan:
        record = db.get(SourceOpportunity, item["source_record_id"])
        if record is None or record.canonical_status != REMOVED or (record.missing_successful_checks or 0) != 0:
            continue
        source = db.get(Source, record.source_id)
        deadline = (record.raw_dates or {}).get("deadline") if isinstance(record.raw_dates, dict) else None
        projected, _flags = resolve_source_state(source.source_key, item["previous_status"], record.raw_status, deadline,
                                                 now=now, positive_listing_evidence=True)
        record.canonical_status = projected
        store_canonical_status_observation(db, record, now)
        db.add(ChangeHistory(opportunity_id=record.master_opportunity_id, changed_field="source_status",
                             previous_value=REMOVED, new_value=projected, source_id=record.source_id, detected_at=now))
        db.add(AuditEvent(user_id=None, event_type="LIFECYCLE_REMOVAL_RESTORED", entity_type="source_opportunity",
                          entity_id=str(record.id), before_json={"canonical_status": REMOVED,
                                                                 "removed_at": item["removed_at"]},
                          after_json={"canonical_status": projected, "previous_status": item["previous_status"],
                                      "evidence": {"latest_full_sync_job": item["latest_full_sync_job"],
                                                   "missing_successful_checks": 0}},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "RULE_BASED",
                                            "rule_version": RULE_VERSION}, created_at=now))
        masters.add(record.master_opportunity_id)
        restored += 1
    db.flush()
    for master_id in masters:
        master = db.get(Opportunity, master_id)
        states = db.scalars(select(SourceOpportunity.canonical_status)
                            .where(SourceOpportunity.master_opportunity_id == master_id)).all()
        projected, _ = aggregate_master_status(states)
        if master and master.status != projected:
            db.add(ChangeHistory(opportunity_id=master.id, changed_field="status", previous_value=master.status,
                                 new_value=projected, source_id=None, detected_at=now))
            master.status = projected
            master.updated_at = master.last_updated_at = now
    return restored


def run(*, apply: bool, session_factory=None) -> dict:
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        if removal_reconciliation_enabled():
            return {"mode": "apply" if apply else "dry-run", "selected": 0, "items": [],
                    "note": "SYNC_REMOVAL_RECONCILIATION_ENABLED is on: lifecycle removals follow the normal rule; nothing to restore."}
        classified = classify_removals(db)
        plan = [item for item in classified if item["class"] == 1]
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION,
                  "lifecycle_removals_by_class": dict(sorted(Counter(i["class"] for i in classified).items())),
                  "selected": len(plan), "items": plan, "available_before": _available_count(db)}
        if apply and plan:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
            result["available_after"] = _available_count(db)
        else:
            db.rollback()
            if apply:
                result["applied"] = 0
                result["available_after"] = result["available_before"]
    return result


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="plan only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--output", help="also write the full result as JSON to this path")
    args = parser.parse_args(argv)
    try:
        result = run(apply=args.apply)
    except SyncRunning as exc:
        raise SystemExit(str(exc))
    if "note" in result:
        print(result["note"])
    else:
        print(f"mode={result['mode']} lifecycle_removals_by_class={result['lifecycle_removals_by_class']} "
              f"selected(class 1)={result['selected']} available_before={result['available_before']}")
        for item in result["items"]:
            print(f"  restore record={item['source_record_id']} master={item['master_id']} "
                  f"previous={item['previous_status']} removed_at={item['removed_at']}")
        if args.apply:
            print(f"applied={result['applied']} available_after={result['available_after']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
