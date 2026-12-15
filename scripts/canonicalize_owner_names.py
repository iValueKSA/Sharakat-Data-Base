"""Rewrite Master owner names that are a known spelling of an entity to that entity's canonical name (2026-12-08).

Owner decision: the municipality's canonical name is "أمانة الأحساء" (app/owner_entities.py). Selection is by
CONDITION, never by id: every unmerged Master whose opportunity_owner is a registered alias of a canonical name but
is not that canonical name. Source records are not touched: their raw owner stays exactly as published.

Each change writes one ChangeHistory row and one AuditEvent (OWNER_NAME_CANONICALIZED). Dry-run by default,
idempotent (a Master already on the canonical name is not selected), refuses while any sync job is RUNNING or
RETRYING.

  python scripts/canonicalize_owner_names.py            # dry-run (default)
  python scripts/canonicalize_owner_names.py --apply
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

from app.models import AuditEvent, ChangeHistory, Opportunity  # noqa: E402
from app.models import SyncJob  # noqa: E402
from app.owner_entities import CANONICAL_OWNER_ALIASES, canonical_owner_name  # noqa: E402

RULE_VERSION = "canonical-owner-name-2026-12-08"
ACTOR = "SYSTEM:canonicalize_owner_names"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
FIELD = "opportunity_owner"


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def classify(db) -> list[dict]:
    """Masters whose stored owner is an alias of a canonical name (and is not already that name)."""
    variants = [raw for raw, canonical in CANONICAL_OWNER_ALIASES.items() if raw != canonical]
    if not variants:
        return []
    masters = db.scalars(select(Opportunity).where(
        Opportunity.merged_into_id.is_(None), Opportunity.opportunity_owner.in_(variants)
    ).order_by(Opportunity.id)).all()
    plan = []
    for master in masters:
        canonical = canonical_owner_name(master.opportunity_owner)
        if canonical == master.opportunity_owner:
            continue
        plan.append({"master_id": master.id, "previous": master.opportunity_owner, "canonical": canonical,
                     "title": (master.title_ar or "")[:80]})
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    written = 0
    for item in plan:
        master = db.get(Opportunity, item["master_id"])
        if master is None or master.opportunity_owner != item["previous"]:
            continue                                            # idempotent: already canonical or changed since
        master.opportunity_owner = item["canonical"]
        master.updated_at = master.last_updated_at = now
        db.add(ChangeHistory(opportunity_id=master.id, changed_field=FIELD, previous_value=item["previous"],
                             new_value=item["canonical"], source_id=None, detected_at=now))
        db.add(AuditEvent(user_id=None, event_type="OWNER_NAME_CANONICALIZED", entity_type="opportunity",
                          entity_id=str(master.id), before_json={FIELD: item["previous"]},
                          after_json={FIELD: item["canonical"]},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "OWNER_DECISION",
                                            "rule_version": RULE_VERSION,
                                            "rule": "canonical_owner_alias_registry_v1"},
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
                  "by_previous": dict(Counter(item["previous"] for item in plan)),
                  "canonical": dict(Counter(item["canonical"] for item in plan)), "items": plan}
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
    for previous, count in result["by_previous"].items():
        print(f"  {previous} -> {canonical_owner_name(previous)}: {count}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
