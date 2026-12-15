"""Close review items that are already settled by the platform's own rules. Dry-run by default.

Selects OPEN opportunity conflicts BY CONDITION (never by id), so it runs on any dataset:

  Group A -> SUPERSEDED
    A1  status conflict on a master that is already closed (closed status, not available) and no current
        source record of that master reports an open status;
    A2  any conflict on an unlisted master: not available, not merged, and no current source record;
    A3  contract_duration_years standardization review where the master already holds a valid
        standardized value (a positive number of years).
  Group B -> SUPERSEDED
        full_description conflict whose value equals the master's current description under the Furas
        taxonomy-suffix normalizer (app.entity_resolution.description_comparison_key).
  Group C -> RESOLVED_KEEP
        status conflict on an available master where every CURRENT source record agrees with the master's
        status and the disagreeing value comes only from records the source-currency rule already ignores.

Never changes a master field, visibility, availability or a booklet link: it only sets the conflict's status
and writes one AuditEvent per item. Idempotent: a closed item is no longer OPEN, so a second run selects nothing.
Refuses to run while any sync job is RUNNING or RETRYING.

  python scripts/resolve_stale_reviews.py              # dry-run (default): plan, counts, per-item log
  python scripts/resolve_stale_reviews.py --apply      # apply the same plan in one transaction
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

from app.database import SessionLocal  # noqa: E402
from app.stale_review_rules import (ACTOR, BLOCKING_SYNC_STATES, RULE_VERSION, SyncRunning,  # noqa: E402,F401
                                    apply_plan, build_plan, classify, ensure_no_sync_running, review_counts)


def run(*, apply: bool, session_factory=None, now: datetime | None = None) -> dict:
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        before = review_counts(db)
        plan = build_plan(db, now)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "before": before,
                  "selected": len(plan), "by_group": dict(sorted(Counter(i["group"] for i in plan).items())),
                  "by_rule": dict(sorted(Counter(i["rule"] for i in plan).items())), "items": plan}
        if apply:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
            result["after"] = review_counts(db)
        else:
            db.rollback()
            result["after_expected"] = {**before,
                "open_conflicts": before["open_conflicts"] - len(plan),
                "pending_review_total": before["pending_review_total"] - len(plan)}
    return result


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="plan only (default)")
    mode.add_argument("--apply", action="store_true", help="close the planned items in one transaction")
    parser.add_argument("--output", help="also write the full result as JSON to this path")
    args = parser.parse_args(argv)
    try:
        result = run(apply=args.apply)
    except SyncRunning as exc:
        raise SystemExit(str(exc))
    print(f"mode={result['mode']} selected={result['selected']} by_group={result['by_group']}")
    print("before:", json.dumps(result["before"], ensure_ascii=False))
    for item in result["items"]:
        print(f"  {item['group']} {item['rule']} conflict={item['conflict_id']} field={item['field']} "
              f"master={item['evidence']['master_id']} -> {item['status']}")
    print("after:" if args.apply else "after (expected):",
          json.dumps(result.get("after") or result.get("after_expected"), ensure_ascii=False))
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
