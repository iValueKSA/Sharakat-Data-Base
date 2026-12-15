"""Clear contract durations above 99 years and send each one to review with a reason (2026-12-08).

Selection is by CONDITION, never by id: every master that is not merged and whose contract_duration_years is above
MAX_CONTRACT_YEARS (99, the same limit as app/standardization.py). For each one the command:
  * sets contract_duration_years to NULL (the value is not shown; the raw source text stays on the source record);
  * opens one OpportunityConflict (field contract_duration_years, status OPEN, conflict_type DURATION_OUT_OF_RANGE)
    so it appears in the review queue with the reason;
  * writes one ChangeHistory row and one AuditEvent (DURATION_OUT_OF_RANGE_CLEARED) per master.

Dry-run by default. Idempotent: a cleared master no longer matches; an existing OPEN conflict for the field is not
duplicated. Refuses while any sync job is RUNNING or RETRYING. Take a backup before --apply.

  python scripts/fix_duration_outliers.py            # dry-run (default)
  python scripts/fix_duration_outliers.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.models import AuditEvent, ChangeHistory, Opportunity, OpportunityConflict, SourceOpportunity, SyncJob  # noqa: E402
from app.standardization import MAX_CONTRACT_YEARS  # noqa: E402

RULE_VERSION = "duration-out-of-range-2026-12-08"
ACTOR = "SYSTEM:fix_duration_outliers"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
FIELD = "contract_duration_years"
REASON = "مدة العقد أكبر من 99 سنة: قيمة غير صالحة، لن تُعرض، وتحتاج مراجعة"


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def classify(db) -> list[dict]:
    plan = []
    masters = db.scalars(select(Opportunity).where(
        Opportunity.merged_into_id.is_(None), Opportunity.contract_duration_years > MAX_CONTRACT_YEARS
    ).order_by(Opportunity.id)).all()
    for master in masters:
        open_conflict = db.scalar(select(OpportunityConflict.id).where(
            OpportunityConflict.opportunity_id == master.id, OpportunityConflict.field_name == FIELD,
            OpportunityConflict.status == "OPEN"))
        record = db.scalars(select(SourceOpportunity).where(
            SourceOpportunity.master_opportunity_id == master.id).order_by(SourceOpportunity.id)).first()
        plan.append({"master_id": master.id, "value": float(master.contract_duration_years),
                     "source_record_id": record.id if record else None,
                     "source_id": record.source_id if record else None,
                     "source_key_hint": record.source_opportunity_id if record else None,
                     "existing_open_conflict": open_conflict is not None,
                     "title": (master.title_ar or "")[:80]})
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    written = 0
    for item in plan:
        master = db.get(Opportunity, item["master_id"])
        if master is None or master.contract_duration_years is None or float(master.contract_duration_years) <= MAX_CONTRACT_YEARS:
            continue                                            # idempotent: already cleared or changed
        before = float(master.contract_duration_years)
        master.contract_duration_years = None
        master.updated_at = master.last_updated_at = now
        if item["source_record_id"] is not None and not item["existing_open_conflict"]:
            db.add(OpportunityConflict(opportunity_id=master.id, field_name=FIELD, conflict_type="DURATION_OUT_OF_RANGE",
                                       selected_value="غير محدد", conflicting_value=f"{before:g} ({REASON})",
                                       source_id=item["source_id"], source_record_id=item["source_record_id"],
                                       detected_at=now, status="OPEN"))
        db.add(ChangeHistory(opportunity_id=master.id, changed_field=FIELD, previous_value=f"{before:g}",
                             new_value=None, source_id=item["source_id"], detected_at=now))
        db.add(AuditEvent(user_id=None, event_type="DURATION_OUT_OF_RANGE_CLEARED", entity_type="opportunity",
                          entity_id=str(master.id), before_json={FIELD: before}, after_json={FIELD: None},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "RULE_BASED",
                                            "rule_version": RULE_VERSION, "reason": REASON,
                                            "source_record_id": item["source_record_id"]},
                          created_at=now))
        written += 1
    db.flush()
    return written


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        plan = classify(db)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "max_years": MAX_CONTRACT_YEARS,
                  "selected": len(plan), "items": plan}
        if apply and plan:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
        else:
            db.rollback()
            result["applied"] = 0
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
    print(f"mode={result['mode']} selected={result['selected']} applied={result['applied']}")
    for item in result["items"][:20]:
        print(f"  master={item['master_id']} value={item['value']:g} record={item['source_record_id']} "
              f"source_id={item['source_id']} existing_open_conflict={item['existing_open_conflict']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
