"""Create PENDING duplicate candidates for medium-confidence pairs, so a person decides them. Dry run by default.

  python scripts/create_pending_duplicate_candidates.py           # dry run: lists the pairs that would be created
  python scripts/create_pending_duplicate_candidates.py --apply   # creates them, one audit event each

Nothing is merged here. A pair that already has any candidate row (pending, rejected or merged) is skipped, so a
person's decision is never overwritten and a re-run creates nothing new. Refuses while a sync is RUNNING or RETRYING.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _session import open_session  # noqa: E402  (sets DATABASE_URL before any app import)

from app.duplicate_candidate_finder import find_pairs  # noqa: E402
from app.duplicate_review_admin import apply_pending, pending_plan  # noqa: E402
from app.stale_review_rules import SyncRunning, ensure_no_sync_running  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    db = open_session()
    try:
        ensure_no_sync_running(db)
    except SyncRunning as error:
        print(f"REFUSED: {error}")
        return 2
    found = find_pairs(db)
    medium = [pair for pair in found["pairs"] if pair.confidence == "MEDIUM"]
    plan = pending_plan(db, medium)
    print(f"mode: {'APPLY' if args.apply else 'DRY RUN (nothing written)'}; date {found['today']}")
    print(f"medium pairs found: {len(medium)}; would create: {len(plan['entries'])}; skipped: {len(plan['skipped'])}")
    for entry in plan["entries"]:
        print(f"  + pending {entry['survivor']} <-> {entry['loser']} (similarity {entry['similarity']}, area gap {entry['area_gap_pct']}%): {entry['reason']}")
    for pair_ids, reason in plan["skipped"]:
        print(f"  = skipped {pair_ids[0]} <-> {pair_ids[1]}: {reason}")
    if args.apply:
        print(f"created: {apply_pending(db, plan)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
