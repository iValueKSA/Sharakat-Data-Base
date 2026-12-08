"""Disable the sources listed in app/source_scope.py REPO_DISABLED_SOURCES (owner decision, 2026-12-08).

Only `enabled` and `sync_status` change, and only for a source that is enabled now. Rows and records are kept. Each
change writes one AuditEvent (SOURCE_DISABLED, the same event the admin toggle writes). Dry-run by default; the
report also counts the source's records and masters and any master that is currently available, so a reviewer can
check that none of them counts as an Al-Ahsa opportunity. Idempotent. Refuses while any sync job is RUNNING or
RETRYING.

  python scripts/disable_out_of_scope_sources.py            # dry-run (default)
  python scripts/disable_out_of_scope_sources.py --apply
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

from sqlalchemy import func, select  # noqa: E402

from app.availability import available_condition  # noqa: E402
from app.models import AuditEvent, Opportunity, Source, SourceOpportunity, SyncJob  # noqa: E402
from app.source_scope import REPO_DISABLED_SOURCES  # noqa: E402

RULE_VERSION = "disable-out-of-scope-sources-2026-12-08"
ACTOR = "SYSTEM:disable_out_of_scope_sources"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def classify(db) -> list[dict]:
    plan = []
    for source in db.scalars(select(Source).where(Source.source_key.in_(REPO_DISABLED_SOURCES)).order_by(Source.id)).all():
        master_ids = set(db.scalars(select(SourceOpportunity.master_opportunity_id).where(
            SourceOpportunity.source_id == source.id, SourceOpportunity.master_opportunity_id.is_not(None))).all())
        available_ids = set(db.scalars(select(Opportunity.id).where(
            Opportunity.id.in_(master_ids), available_condition())).all()) if master_ids else set()
        record_count = db.scalar(select(func.count(SourceOpportunity.id)).where(SourceOpportunity.source_id == source.id)) or 0
        plan.append({"source_id": source.id, "source_key": source.source_key, "enabled_now": bool(source.enabled),
                     "records": int(record_count), "masters": len(master_ids), "available_masters": len(available_ids),
                     "available_master_ids": sorted(available_ids)[:50]})
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    changed = 0
    for item in plan:
        if not item["enabled_now"]:
            continue                                            # idempotent: already disabled
        source = db.get(Source, item["source_id"])
        if source is None or not source.enabled:
            continue
        source.enabled = False
        source.sync_status = "DISABLED"
        db.add(AuditEvent(user_id=None, event_type="SOURCE_DISABLED", entity_type="source", entity_id=source.source_key,
                          before_json={"enabled": True}, after_json={"enabled": False},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "OWNER_DECISION",
                                            "rule_version": RULE_VERSION, "reason": "Al-Ahsa scope: not related to Al-Ahsa"},
                          created_at=now))
        changed += 1
    db.flush()
    return changed


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        plan = classify(db)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "selected": sum(1 for p in plan if p["enabled_now"]),
                  "sources": plan}
        if apply and result["selected"]:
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
    mode.add_argument("--dry-run", action="store_true", help="report only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--output", help="also write the full result as JSON to this path")
    args = parser.parse_args(argv)
    try:
        result = run(apply=args.apply)
    except SyncRunning as exc:
        raise SystemExit(str(exc))
    print(f"mode={result['mode']} selected={result['selected']} applied={result['applied']}")
    for item in result["sources"]:
        print(f"  {item['source_key']}: enabled_now={item['enabled_now']} records={item['records']} "
              f"masters={item['masters']} available_masters={item['available_masters']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
