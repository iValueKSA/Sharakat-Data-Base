"""Set the owner of Masters whose owner is empty, only when a source record's own text states it explicitly (2026-12-16).

Rule (app/explicit_owner.py): the owner is set ONLY from an explicit statement in the opportunity's own text
("تُعلن/تعلن <entity> عن طرح", "تطرح <entity>", "مقدمة من <entity>", "لصالح <entity>", "الجهة المالكة: <entity>"),
and only when the entity contains an organisation word. A structured owner on any source record always wins; a Master
whose owner is already set is never changed. Source records are never changed.

Each change writes one ChangeHistory row and one AuditEvent (OWNER_SET_FROM_EXPLICIT_TEXT) that records the exact source
phrase as evidence. Dry-run by default; idempotent (a Master that already has an owner is not selected, and each apply
re-checks the Master); condition-based (no ids are hard-coded); refuses while any sync job is RUNNING or RETRYING.

  python scripts/backfill_explicit_owners.py            # dry-run (default)
  python scripts/backfill_explicit_owners.py --apply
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

from app.explicit_owner import RULE, RULE_VERSION, explicit_owner_from_texts  # noqa: E402
from app.models import AuditEvent, ChangeHistory, Opportunity, SourceOpportunity, SyncJob  # noqa: E402
from app.owner_entities import canonical_owner_name  # noqa: E402

ACTOR = "SYSTEM:backfill_explicit_owners"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
FIELD = "opportunity_owner"
EVENT = "OWNER_SET_FROM_EXPLICIT_TEXT"


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def _empty(value) -> bool:
    return not str(value or "").strip()


def classify(db) -> list[dict]:
    """Unmerged Masters with an empty owner, where a linked source record states an owner explicitly in its own text
    and that record carries no structured owner."""
    masters = db.scalars(select(Opportunity).where(
        Opportunity.merged_into_id.is_(None)).order_by(Opportunity.id)).all()
    plan = []
    for master in masters:
        if not _empty(master.opportunity_owner):
            continue                                            # idempotent: an owner is already set
        for record in db.scalars(select(SourceOpportunity).where(
                SourceOpportunity.master_opportunity_id == master.id).order_by(SourceOpportunity.id)):
            if not _empty(record.source_owner):
                continue                                        # a structured owner on the record always wins
            raw = record.raw_data_json if isinstance(record.raw_data_json, dict) else {}
            found = explicit_owner_from_texts([record.source_title, raw.get("title"), raw.get("description"),
                                               raw.get("raw_text"), raw.get("extracted_description")])
            if found:
                owner, phrase = found
                plan.append({"master_id": master.id, "owner": canonical_owner_name(owner), "evidence_phrase": phrase,
                             "source_record_id": record.id, "source_id": record.source_id,
                             "title": (master.title_ar or "")[:80]})
                break
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    written = 0
    for item in plan:
        master = db.get(Opportunity, item["master_id"])
        if master is None or not _empty(master.opportunity_owner) or master.merged_into_id is not None:
            continue                                            # idempotent: changed since the plan was made
        master.opportunity_owner = item["owner"]
        master.updated_at = master.last_updated_at = now
        db.add(ChangeHistory(opportunity_id=master.id, changed_field=FIELD, previous_value=None,
                             new_value=item["owner"], source_id=item["source_id"], detected_at=now))
        db.add(AuditEvent(user_id=None, event_type=EVENT, entity_type="opportunity", entity_id=str(master.id),
                          before_json={FIELD: None},
                          after_json={FIELD: item["owner"], "evidence_phrase": item["evidence_phrase"],
                                      "source_record_id": item["source_record_id"]},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "OWNER_DECISION",
                                            "rule_version": RULE_VERSION, "rule": RULE},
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
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "selected": len(plan),
                  "items": plan}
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
    for item in result["items"]:
        print(f"  master {item['master_id']}: owner={item['owner']!r} evidence={item['evidence_phrase']!r}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
