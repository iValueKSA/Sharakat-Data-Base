"""Reopen duplicate candidates that the post-sync resolver closed (not a person). Dry run by default.

  python scripts/reopen_system_rejected_duplicates.py           # dry run: the plan, selected by condition
  python scripts/reopen_system_rejected_duplicates.py --apply   # writes, one audit event each

Selection is by condition on the database this runs on, never by a fixed id list: a REJECTED candidate is reopened only
when its last decision audit has no user and comes from the system (AUTONOMOUS_REVIEW_RESOLUTION_V1), and the pair passes
the merge checks (cross-source, core titles match, areas within 1%, no lot or unit conflict). Failing closures stay rejected and are listed. A human decision
(a user on the audit row) is never reopened. Refuses while a sync is RUNNING or RETRYING. A re-run reopens nothing new.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _session import open_session  # noqa: E402  (sets DATABASE_URL before any app import)

from app.duplicate_review_admin import apply_reopen, condition_reopen_plan  # noqa: E402
from app.stale_review_rules import SyncRunning, ensure_no_sync_running  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the reopen (default: dry run)")
    args = parser.parse_args()
    db = open_session()
    try:
        ensure_no_sync_running(db)
    except SyncRunning as error:
        print(f"REFUSED: {error}")
        return 2
    plan = condition_reopen_plan(db)
    print(f"mode: {'APPLY' if args.apply else 'DRY RUN (nothing written)'}")
    print(f"would reopen: {len(plan['entries'])}")
    for entry in plan["entries"]:
        print(f"  candidate {entry['candidate_id']}: pair {entry['left']}/{entry['right']}; closed by {entry['origin_actor']} at {entry['origin_at']} (audit {entry['origin_audit_id']})")
    print(f"skipped: {len(plan['skipped'])}")
    reasons = {}
    for candidate_id, reason in plan["skipped"]:
        reasons[reason] = reasons.get(reason, 0) + 1
    for reason, count in sorted(reasons.items()):
        print(f"  {reason}: {count}")
    if plan.get("failed_checks"):
        print("stay rejected (system closure that fails the merge checks):")
        for cid, pair, reasons in plan["failed_checks"]:
            print(f"  candidate {cid} pair {pair}: {', '.join(reasons)}")
    if args.apply:
        print(f"reopened: {apply_reopen(db, plan)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
