"""Populate the NULL opportunity_type of Al-Ahsa investment masters from Furas' own OPPORTUNITYTYPE (2026-12-08).

Selection is by CONDITION, never by id: an available-or-not master (not merged) whose opportunity_type is NULL and
that has a linked Furas source record with OPPORTUNITYTYPE = "Investment". The value written is the approved
canonical label from app/standardization.py (استثمار, rule approved_furas_investment_type_v1), the same one a future
sync stores. Dry-run by default; --apply writes one ChangeHistory row and one AuditEvent per master; idempotent
(a master that now has a type is not selected again); refuses while any sync job is RUNNING or RETRYING.

  python scripts/backfill_opportunity_type.py            # dry-run (default)
  python scripts/backfill_opportunity_type.py --apply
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

from sqlalchemy import select  # noqa: E402

from app.models import AuditEvent, ChangeHistory, Opportunity, Source, SourceOpportunity, SyncJob  # noqa: E402
from app.standardization import standardize_field  # noqa: E402

RULE_VERSION = "backfill-opportunity-type-2026-12-08"
ACTOR = "SYSTEM:backfill_opportunity_type"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def classify(db) -> list[dict]:
    """Masters that qualify, with the canonical type their Furas record maps to."""
    furas = db.scalar(select(Source.id).where(Source.source_key == "furas"))
    if furas is None:
        return []
    plan = []
    rows = db.scalars(select(SourceOpportunity).where(
        SourceOpportunity.source_id == furas, SourceOpportunity.master_opportunity_id.is_not(None)).order_by(SourceOpportunity.id)).all()
    seen = set()
    for record in rows:
        master = db.get(Opportunity, record.master_opportunity_id)
        if master is None or master.merged_into_id is not None or master.opportunity_type or master.id in seen:
            continue
        attributes = (record.raw_data_json or {}).get("attributes") or {}
        raw_type = attributes.get("OPPORTUNITYTYPE")
        if raw_type != "Investment":
            continue
        mapped = standardize_field("opportunity_type", raw_type, source_key="furas")
        if mapped.get("mapping_status") != "MAPPED" or not mapped.get("canonical_label"):
            continue
        seen.add(master.id)
        plan.append({"master_id": master.id, "source_record_id": record.id, "raw_type": raw_type,
                     "new_type": mapped["canonical_label"], "rule": mapped["rule"], "title": (master.title_ar or "")[:80]})
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    written = 0
    for item in plan:
        master = db.get(Opportunity, item["master_id"])
        if master is None or master.opportunity_type:
            continue                                            # idempotent: already typed
        master.opportunity_type = item["new_type"]
        master.updated_at = master.last_updated_at = now
        db.add(ChangeHistory(opportunity_id=master.id, changed_field="opportunity_type", previous_value=None,
                             new_value=item["new_type"], source_id=None, detected_at=now))
        db.add(AuditEvent(user_id=None, event_type="OPPORTUNITY_TYPE_BACKFILLED", entity_type="opportunity",
                          entity_id=str(master.id), before_json={"opportunity_type": None},
                          after_json={"opportunity_type": item["new_type"]},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "RULE_BASED",
                                            "rule_version": RULE_VERSION, "rule": item["rule"],
                                            "source_record_id": item["source_record_id"], "raw_type": item["raw_type"]},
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
                  "by_type": dict(Counter(item["new_type"] for item in plan)), "items": plan}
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
    print(f"mode={result['mode']} selected={result['selected']} by_type={result['by_type']} applied={result['applied']}")
    for item in result["items"][:10]:
        print(f"  master={item['master_id']} record={item['source_record_id']} raw={item['raw_type']} -> {item['new_type']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
