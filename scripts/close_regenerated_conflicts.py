"""Close the OPEN reviews that were regenerated from an already settled decision (2026-12-09).

Until 2026-12-09 the status-projection path in app/service.py looked only for an OPEN conflict with the same
values, so a case a reviewer had already settled was opened again on the next sync although nothing material had
changed. That path now goes through queue_conflict_idempotently; this command settles the rows the old path left
behind, by CONDITION: an OPEN conflict whose logical fingerprint (app/service._review_logical_fingerprint — the
same normalizers the gate uses) equals that of an earlier settled conflict for the same master, field, source and
source record.

The earlier human decision is carried forward: the OPEN row takes the prior row's status, every closure writes an
AuditEvent naming the prior review and its decision, and the audit records that no human decided this closure.
**No row is deleted and no new decision is invented** — a case with no settled twin is left alone for a reviewer.

  python scripts/close_regenerated_conflicts.py            # dry-run (default)
  python scripts/close_regenerated_conflicts.py --apply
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

from app.models import AuditEvent, Opportunity, OpportunityConflict, SyncJob  # noqa: E402
from app.service import _review_logical_fingerprint  # noqa: E402

RULE_VERSION = "close-regenerated-conflicts-2026-12-09"
RULE_KEY = "RESOLVED_CONFLICT_MATERIALITY_V1"
ACTOR = "SYSTEM:close_regenerated_conflicts"
EVENT_TYPE = "REVIEW_REGENERATION_CLOSED_AS_PRIOR_DECISION"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
SETTLED_EXCLUDED = ("OPEN", "PENDING")


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def _fingerprint(db, row: OpportunityConflict) -> str:
    return _review_logical_fingerprint(db, opportunity_id=row.opportunity_id, field_name=row.field_name,
                                       conflict_type=row.conflict_type, selected_value=row.selected_value,
                                       conflicting_value=row.conflicting_value, source_id=row.source_id,
                                       source_record_id=row.source_record_id)[0]


def classify(db) -> list[dict]:
    """OPEN conflicts that repeat a settled decision, with the prior row that settled it."""
    plan = []
    for row in db.scalars(select(OpportunityConflict).where(OpportunityConflict.status == "OPEN")
                          .order_by(OpportunityConflict.id)).all():
        fingerprint = _fingerprint(db, row)
        priors = db.scalars(select(OpportunityConflict).where(
            OpportunityConflict.opportunity_id == row.opportunity_id,
            OpportunityConflict.field_name == row.field_name,
            OpportunityConflict.source_id == row.source_id,
            OpportunityConflict.source_record_id == row.source_record_id,
            OpportunityConflict.status.not_in(SETTLED_EXCLUDED)).order_by(OpportunityConflict.id.desc())
            .limit(100)).all()
        prior = next((candidate for candidate in priors if _fingerprint(db, candidate) == fingerprint), None)
        if prior is None:
            continue
        canonical = db.scalar(select(Opportunity.canonical_id).where(Opportunity.id == row.opportunity_id))
        decision = db.scalar(select(AuditEvent).where(AuditEvent.entity_type == "opportunity_conflict",
                                                      AuditEvent.entity_id == str(prior.id))
                             .order_by(AuditEvent.id.desc()).limit(1))
        plan.append({"conflict_id": row.id, "master_id": row.opportunity_id, "canonical_id": canonical,
                     "field_name": row.field_name, "conflict_type": row.conflict_type,
                     "selected_value": row.selected_value, "conflicting_value": row.conflicting_value,
                     "detected_at": row.detected_at.isoformat() if row.detected_at else None,
                     "fingerprint": fingerprint, "prior_conflict_id": prior.id, "prior_status": prior.status,
                     "prior_decision_event": decision.event_type if decision else None,
                     "prior_decision_actor": (decision.request_metadata or {}).get("actor") if decision else None,
                     "prior_decision_at": decision.created_at.isoformat() if decision and decision.created_at else None})
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> dict:
    moment = now or datetime.now(timezone.utc)
    applied = {"closed": 0, "skipped": 0}
    for item in plan:
        row = db.get(OpportunityConflict, item["conflict_id"])
        if row is None or row.status != "OPEN":
            applied["skipped"] += 1                    # idempotent: already settled since the dry run
            continue
        before = {"status": row.status, "field": row.field_name, "selected_value": row.selected_value,
                  "conflicting_value": row.conflicting_value}
        row.status = item["prior_status"]              # the earlier decision, carried forward, not a new one
        db.add(AuditEvent(user_id=None, event_type=EVENT_TYPE, entity_type="opportunity_conflict",
                          entity_id=str(row.id), before_json=before,
                          after_json={"status": row.status, "decision": "PRIOR_DECISION_CARRIED_FORWARD",
                                      "reason": "Regenerated by the pre-2026-12-09 status path with no material "
                                                "change; the earlier decision still applies.",
                                      "prior_conflict_id": item["prior_conflict_id"],
                                      "prior_decision_event": item["prior_decision_event"],
                                      "prior_decision_actor": item["prior_decision_actor"],
                                      "prior_decision_at": item["prior_decision_at"]},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "human_decision": False,
                                            "decision_kind": "REVIEW_GOVERNANCE", "rule": RULE_KEY,
                                            "rule_version": RULE_VERSION, "review_audit_version": "1",
                                            "fingerprint": item["fingerprint"], "resolved_at": moment.isoformat()},
                          created_at=moment))
        applied["closed"] += 1
    db.flush()
    return applied


def counts(db) -> dict:
    from sqlalchemy import func
    return {"open_conflicts": int(db.scalar(select(func.count()).select_from(OpportunityConflict)
                                            .where(OpportunityConflict.status == "OPEN")) or 0),
            "conflict_rows_total": int(db.scalar(select(func.count()).select_from(OpportunityConflict)) or 0)}


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        plan = classify(db)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "selected": len(plan),
                  "items": plan, "counts_before": counts(db)}
        if apply and plan:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
            result["counts_after"] = counts(db)
        else:
            db.rollback()
            result["applied"] = {"closed": 0, "skipped": 0}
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
    for item in result["items"]:
        print(f"  conflict={item['conflict_id']} {item['canonical_id']} field={item['field_name']} "
              f"prior={item['prior_conflict_id']}/{item['prior_status']} "
              f"decision={item['prior_decision_event']} by={item['prior_decision_actor']}")
    print(f"counts_before={result['counts_before']}")
    if "counts_after" in result:
        print(f"counts_after={result['counts_after']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
