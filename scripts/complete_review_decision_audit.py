"""Make the audit trail of already settled reviews legible, without inventing a human decision (2026-12-09).

Gate HUMAN_DECISION_WITHOUT_AUDIT counts a settled review as unaudited unless an AuditEvent of it carries
after_json["decision"]. Two different things were caught by that one count, and they are treated differently:

  CASE A - INCOMPLETE_AUDIT_SHAPE: the closure IS audited. An AuditEvent records the actor, the rule, the
      resulting status and the evidence, but omits the "decision" field (app/stale_review_rules.py and
      scripts/restandardize_furas_durations.py, both fixed in code on 2026-12-09 so future runs are complete).
      This command writes a REVIEW_DECISION_AUDIT_COMPLETED event whose decision is READ FROM the recorded
      status of that original event, and which names the original event's id, type, actor and timestamp. Nothing
      is inferred about who acted: the original actor is copied as recorded.

  CASE B - NO_ORIGINAL_AUDIT: no audit event of the closure exists at all, and the schema kept no resolution
      timestamp, so neither the actor nor the moment can be established. **No decision is invented and no event
      pretends a human acted.** This command writes a LEGACY_DECISION_NO_ORIGINAL_AUDIT marker: actor SYSTEM,
      human_decision false, actor_of_original_decision "UNKNOWN_NOT_INVENTED", and the row's own timestamps in
      the payload. The gate then reads those rows as acknowledged legacy instead of silently tolerated.

Selection is by CONDITION (settled review rows with no decision audit event), never by id. Nothing is deleted,
no review status is changed, and a row that already carries its marker is skipped, so the command is idempotent.

  python scripts/complete_review_decision_audit.py            # dry-run (default)
  python scripts/complete_review_decision_audit.py --apply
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

from app.models import (AuditEvent, DuplicateCandidate, LocationReview, MergeAudit,  # noqa: E402
                        OpportunityConflict, QualificationReview, SyncJob)

RULE_VERSION = "complete-review-decision-audit-2026-12-09"
ACTOR = "SYSTEM:complete_review_decision_audit"
COMPLETED_EVENT = "REVIEW_DECISION_AUDIT_COMPLETED"
LEGACY_EVENT = "LEGACY_DECISION_NO_ORIGINAL_AUDIT"
UNKNOWN_ACTOR = "UNKNOWN_NOT_INVENTED"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
SETTLED_EXCLUDED = ("OPEN", "PENDING")
REVIEW_MODELS = ((DuplicateCandidate, "duplicate_candidate"), (LocationReview, "location_review"),
                 (QualificationReview, "qualification_review"), (OpportunityConflict, "opportunity_conflict"))


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def _stamp(value) -> str | None:
    if not isinstance(value, datetime):
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def classify(db) -> list[dict]:
    """Settled reviews with no decision audit event, split into the two cases above."""
    events_by_row: dict[tuple[str, str], list[AuditEvent]] = {}
    for event in db.scalars(select(AuditEvent).where(AuditEvent.entity_type.in_(
            [name for _, name in REVIEW_MODELS])).order_by(AuditEvent.id)).all():
        events_by_row.setdefault((event.entity_type, str(event.entity_id)), []).append(event)

    # A merged duplicate's canonical, reversible audit record is its MergeAudit row, not a review event; the
    # gate reads it that way, and claiming "no audit exists" for one would be false.
    merge_pairs = {frozenset((row.merged_opportunity_id, row.target_opportunity_id))
                   for row in db.scalars(select(MergeAudit).where(MergeAudit.undone_at.is_(None))).all()}

    plan = []
    for model, entity_type in REVIEW_MODELS:
        status_column = model.status
        for row in db.scalars(select(model).where(status_column.not_in(SETTLED_EXCLUDED))
                              .order_by(model.id)).all():
            key = (entity_type, str(row.id))
            events = events_by_row.get(key, [])
            if any((event.after_json or {}).get("decision") for event in events
                   if isinstance(event.after_json, dict)):
                continue                                          # already a complete decision audit
            if any(event.event_type in (COMPLETED_EVENT, LEGACY_EVENT) for event in events):
                continue                                          # already carries its marker: idempotent
            if (entity_type == "duplicate_candidate" and row.status == "MERGED"
                    and frozenset((row.left_opportunity_id, row.right_opportunity_id)) in merge_pairs):
                continue                                          # audited by its MergeAudit row
            original = next((event for event in reversed(events)
                             if (event.event_type or "").startswith("REVIEW_")
                             and isinstance(event.after_json, dict)
                             and (event.after_json.get("status") or event.after_json.get("rule"))), None)
            item = {"entity_type": entity_type, "review_id": row.id, "status": row.status,
                    "created_at": _stamp(getattr(row, "created_at", None) or getattr(row, "detected_at", None)),
                    "resolved_at": _stamp(getattr(row, "resolved_at", None) or getattr(row, "updated_at", None))}
            if original is not None:
                metadata = original.request_metadata if isinstance(original.request_metadata, dict) else {}
                item.update({"case": "INCOMPLETE_AUDIT_SHAPE", "event_type": COMPLETED_EVENT,
                             "original_event_id": original.id, "original_event_type": original.event_type,
                             "original_actor": metadata.get("actor"),
                             "original_actor_role": metadata.get("actor_role"),
                             "original_rule": (original.after_json or {}).get("rule")
                                              or metadata.get("rule") or metadata.get("rule_version"),
                             "original_recorded_at": _stamp(original.created_at),
                             "recorded_status": (original.after_json or {}).get("status") or row.status})
            else:
                item.update({"case": "NO_ORIGINAL_AUDIT", "event_type": LEGACY_EVENT,
                             "original_event_id": None, "original_event_type": None,
                             "original_actor": UNKNOWN_ACTOR, "original_actor_role": UNKNOWN_ACTOR,
                             "original_rule": None, "original_recorded_at": None,
                             "recorded_status": row.status})
            plan.append(item)
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> dict:
    moment = now or datetime.now(timezone.utc)
    applied = Counter()
    for item in plan:
        if item["case"] == "INCOMPLETE_AUDIT_SHAPE":
            after = {"status": item["status"],
                     # read from the original event, not inferred
                     "decision": f"RECORDED_{item['recorded_status']}",
                     "decision_source": "ORIGINAL_AUDIT_EVENT",
                     "original_event_id": item["original_event_id"],
                     "original_event_type": item["original_event_type"],
                     "original_actor": item["original_actor"],
                     "original_rule": item["original_rule"],
                     "original_recorded_at": item["original_recorded_at"],
                     "reason": "The closure was audited with actor, rule and status but without the decision "
                               "field; this event completes the shape and invents nothing."}
            metadata = {"actor": ACTOR, "actor_role": "system", "decision_kind": "AUDIT_COMPLETION",
                        "backfilled": True, "human_decision": False, "review_audit_version": "1",
                        "rule_version": RULE_VERSION, "original_actor": item["original_actor"],
                        "original_actor_role": item["original_actor_role"],
                        "original_recorded_at": item["original_recorded_at"]}
        else:
            after = {"status": item["status"],
                     # deliberately NOT a decision: no original audit exists to read one from
                     "decision_source": "NO_ORIGINAL_AUDIT",
                     "actor_of_original_decision": UNKNOWN_ACTOR,
                     "original_decision_timestamp": "NOT_STORED",
                     "review_created_at": item["created_at"], "review_resolved_at": item["resolved_at"],
                     "reason": "This review was closed before versioned review auditing and the schema kept no "
                               "resolution timestamp. No audit event of the original decision exists; this "
                               "marker records that absence and does not claim a human action was captured."}
            metadata = {"actor": ACTOR, "actor_role": "system", "decision_kind": "LEGACY_ACKNOWLEDGEMENT",
                        "backfilled": True, "human_decision": False, "fabricated_decision": False,
                        "rule_version": RULE_VERSION, "actor_of_original_decision": UNKNOWN_ACTOR}
        db.add(AuditEvent(user_id=None, event_type=item["event_type"], entity_type=item["entity_type"],
                          entity_id=str(item["review_id"]),
                          before_json={"status": item["status"], "audit_state": item["case"]},
                          after_json=after, request_metadata=metadata, created_at=moment))
        applied[item["case"]] += 1
    db.flush()
    return dict(applied)


def counts(db) -> dict:
    return {"completion_events": int(db.scalar(select(func.count()).select_from(AuditEvent)
                                               .where(AuditEvent.event_type == COMPLETED_EVENT)) or 0),
            "legacy_markers": int(db.scalar(select(func.count()).select_from(AuditEvent)
                                            .where(AuditEvent.event_type == LEGACY_EVENT)) or 0)}


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        plan = classify(db)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "selected": len(plan),
                  "by_case": dict(sorted(Counter(item["case"] for item in plan).items())),
                  "by_entity": dict(sorted(Counter(f"{i['entity_type']}:{i['case']}" for i in plan).items())),
                  "items": plan, "counts_before": counts(db)}
        if apply and plan:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
            result["counts_after"] = counts(db)
        else:
            db.rollback()
            result["applied"] = {}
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
    print(f"mode={result['mode']} selected={result['selected']} by_case={result['by_case']} "
          f"applied={result['applied']}")
    for key, value in result["by_entity"].items():
        print(f"  {key}: {value}")
    for item in result["items"][:10]:
        print(f"    {item['entity_type']}:{item['review_id']} status={item['status']} case={item['case']} "
              f"original={item['original_event_type']} actor={item['original_actor']}")
    print(f"counts_before={result['counts_before']}")
    if "counts_after" in result:
        print(f"counts_after={result['counts_after']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
