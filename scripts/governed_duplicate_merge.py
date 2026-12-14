"""Governed merge of duplicate pairs, through the reversible merge path. Dry run by default.

  python scripts/governed_duplicate_merge.py --confidence HIGH           # dry run: every HIGH pair found on this database
  python scripts/governed_duplicate_merge.py --confidence HIGH --apply   # merge them, one audit event per pair
  python scripts/governed_duplicate_merge.py 691:858 --apply             # explicit pair ids (same checks apply)

Survivor rule: the LOWER id stays visible and the higher id is merged into it; a pair given with the higher id first is
refused (SURVIVOR_MUST_BE_LOWER_ID). Every pair is re-checked on the database it runs on before any write: cross-source,
core titles match, areas within 1%, no lot or unit number conflict, both available and unmerged. A pair that fails is
refused, whether it was selected or typed. The whole batch is refused if any pair fails. Refuses while a sync is RUNNING
or RETRYING. Pairs already merged are skipped, so a re-run changes nothing. Each audit event records the survivor rule
and how the pair was selected (HIGH_CONFIDENCE_SELECTION or EXPLICIT_IDS).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _session import open_session  # noqa: E402  (sets DATABASE_URL before any app import)

from app.duplicate_candidate_finder import select_pairs  # noqa: E402
from app.governed_duplicate_merge import apply, parse_pairs, plan  # noqa: E402
from app.stale_review_rules import SyncRunning, ensure_no_sync_running  # noqa: E402


def _print_plan(preview: dict) -> None:
    for entry in preview["entries"]:
        if entry.get("already_merged"):
            print(f"- {entry['pair']}: already merged, skipped")
            continue
        print(f"- {entry['pair']}: survivor «{entry['survivor_title'][:60]}» ({entry['survivor_area']:g} m²) <- loser «{entry['loser_title'][:60]}» ({entry['loser_area']:g} m²)")
        print(f"    records that move to the survivor: {[(r['record_id'], r['source']) for r in entry['records_move']]}")
        print(f"    child rows that move: {entry['child_rows_move']}")
        print(f"    survivor fields that would change ({len(entry['field_changes'])}):")
        for change in entry["field_changes"]:
            print(f"      {change['field']}: {str(change['from'])[:45]!r} -> {str(change['to'])[:45]!r}")
        print(f"    conflicts queued for review: {entry['conflicts_queued'] or 'none'}; available change: {entry['available_change']}")
    for problem in preview["problems"]:
        print(f"PROBLEM {problem['pair']}: {problem['reason']}")
    print(f"available: {preview['available_before']} now -> {preview['available_after']} after these merges")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("pairs", nargs="*", help="explicit pairs as survivor:loser (lower id first)")
    parser.add_argument("--confidence", choices=["HIGH"], help="select every pair at this confidence on this database")
    parser.add_argument("--apply", action="store_true", help="write the merges (default: dry run)")
    args = parser.parse_args()
    if bool(args.pairs) == bool(args.confidence):
        parser.error("give either explicit pairs or --confidence HIGH, not both and not neither")
    db = open_session()
    try:
        ensure_no_sync_running(db)
    except SyncRunning as error:
        print(f"REFUSED: {error}")
        return 2
    if args.confidence:
        pairs, selection = select_pairs(db, args.confidence), "HIGH_CONFIDENCE_SELECTION"
        print(f"selected by condition ({args.confidence}): {len(pairs)} pair(s)")
    else:
        pairs, selection = parse_pairs(args.pairs), "EXPLICIT_IDS"
    preview = plan(db, pairs)
    print(f"mode: {'APPLY' if args.apply else 'DRY RUN (nothing written)'}")
    _print_plan(preview)
    if not args.apply:
        return 0 if not preview["problems"] else 1
    if preview["problems"]:
        print("REFUSED: fix the problems above; nothing was written.")
        return 1
    result = apply(db, pairs, selection=selection)
    print(f"merged: {result['merged']}; available after: {result['available_after']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
