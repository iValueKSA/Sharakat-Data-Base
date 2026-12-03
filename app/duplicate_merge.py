"""Governed merge of exact-OBJECTID Furas duplicates (owner decision D3).

Every merge goes through app.merge.merge_candidate (the platform's governed, reversible merge). This runner only:
- plans from the live database (read-only): each pair must share one Furas OBJECTID, both Masters must be current,
  and no duplicate candidate may already exist for the pair;
- refuses to apply unless a backup id is given and the live plan equals the dry-run plan exactly;
- creates one PENDING duplicate candidate per pair and merges it;
- rolls back unless the displayed count moves by exactly the planned amount.

Dry run writes plan.json only. Apply writes revert.json (the merge audit ids, for undo_candidate).
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select

from .availability import available_condition
from .merge import _furas_objectid, merge_candidate
from .models import DuplicateCandidate, Opportunity, SourceOpportunity
from .status_lifecycle import local_today

ACTOR = "owner:duplicate-merge-d3"
RULE = "SAME_FURAS_OBJECTID"


class DuplicateMergeRefused(RuntimeError):
    """The apply was refused; nothing was written."""


def _displayed_ids(db, today: date) -> set[int]:
    return set(db.scalars(select(Opportunity.id).where(
        Opportunity.merged_into_id.is_(None), available_condition(today))).all())


def _objectids(db, master_id: int) -> set[str]:
    records = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master_id)).all()
    return {oid for oid in (_furas_objectid(r) for r in records) if oid}


def plan(db, pairs: list[dict], today: date | None = None) -> dict:
    """Read-only plan for (survivor, loser) pairs."""
    today = today or local_today()
    displayed = _displayed_ids(db, today)
    entries, problems = [], []
    for pair in pairs:
        survivor, loser = int(pair["survivor"]), int(pair["loser"])
        left, right = db.get(Opportunity, survivor), db.get(Opportunity, loser)
        if left is None or right is None or survivor == loser or left.merged_into_id or right.merged_into_id:
            problems.append({"survivor": survivor, "loser": loser, "reason": "MASTER_MISSING_MERGED_OR_SAME"})
            continue
        shared = _objectids(db, survivor) & _objectids(db, loser)
        if len(shared) != 1:
            problems.append({"survivor": survivor, "loser": loser, "reason": "NO_SINGLE_SHARED_FURAS_OBJECTID"})
            continue
        existing = db.scalar(select(DuplicateCandidate.id).where(
            DuplicateCandidate.left_opportunity_id.in_([survivor, loser]),
            DuplicateCandidate.right_opportunity_id.in_([survivor, loser])))
        if existing is not None:
            problems.append({"survivor": survivor, "loser": loser, "reason": "CANDIDATE_ALREADY_EXISTS"})
            continue
        both_displayed = survivor in displayed and loser in displayed
        entries.append({"survivor": survivor, "loser": loser, "objectid": shared.pop(),
                        "survivor_title": left.title_ar or "", "loser_title": right.title_ar or "",
                        "displayed_change": -1 if both_displayed else 0})
    return {"today": today.isoformat(), "entries": entries, "problems": problems,
            "counts": {"merge": len(entries), "problems": len(problems)}}


def revert_file(result: dict) -> dict:
    return {"undo": [{"candidate_id": m["candidate_id"], "merge_audit_id": m["merge_audit_id"],
                      "survivor": m["survivor"], "loser": m["loser"]} for m in result["merged"]],
            "backup_id": result["backup_id"]}


def apply(db, planned: dict, *, backup_id: str, now: datetime | None = None) -> dict:
    """Merge the pairs of the dry-run plan. Refuses (and rolls back) if the live plan differs or the count is wrong."""
    if not backup_id or not backup_id.strip():
        raise DuplicateMergeRefused("a backup id is required")
    if planned.get("problems"):
        raise DuplicateMergeRefused("the dry-run plan has problems; nothing applied")
    today = date.fromisoformat(planned["today"])
    fresh = plan(db, [{"survivor": e["survivor"], "loser": e["loser"]} for e in planned["entries"]], today)
    if fresh["problems"] or [(e["survivor"], e["loser"], e["objectid"]) for e in fresh["entries"]] != \
            [(e["survivor"], e["loser"], e["objectid"]) for e in planned["entries"]]:
        db.rollback()
        raise DuplicateMergeRefused("the live plan differs from the dry run; re-run the dry run")
    now = now or datetime.now(timezone.utc)
    displayed_before = len(_displayed_ids(db, today))
    merged = []
    for entry in planned["entries"]:
        candidate = DuplicateCandidate(
            left_opportunity_id=entry["survivor"], right_opportunity_id=entry["loser"], confidence_score=1.0,
            status="PENDING", created_at=now,
            explanation_json={"rule": RULE, "objectid": entry["objectid"], "decision": "owner D3 2026-12-03"})
        db.add(candidate)
        db.flush()
        audit = merge_candidate(db, candidate, performed_by=ACTOR,
                                identity_proof={"rule": RULE, "objectid": entry["objectid"]})
        merged.append({"candidate_id": candidate.id, "merge_audit_id": audit.id,
                       "survivor": entry["survivor"], "loser": entry["loser"]})
    db.flush()
    displayed_after = len(_displayed_ids(db, today))
    expected = displayed_before + sum(e["displayed_change"] for e in planned["entries"])
    if displayed_after != expected:
        db.rollback()
        raise DuplicateMergeRefused(f"displayed count {displayed_before} -> {displayed_after}, expected {expected}; rolled back")
    db.commit()
    return {"merged": merged, "displayed_before": displayed_before, "displayed_after": displayed_after,
            "backup_id": backup_id}


def main(argv=None) -> int:
    from .database import SessionLocal
    parser = argparse.ArgumentParser(prog="python -m app.duplicate_merge")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--pairs", help="JSON file: {\"pairs\": [{\"survivor\": id, \"loser\": id}]}")
    parser.add_argument("--out", required=True)
    parser.add_argument("--plan")
    parser.add_argument("--backup-id")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        if args.dry_run:
            if not args.pairs:
                raise SystemExit("--dry-run needs --pairs")
            pairs = json.loads(Path(args.pairs).read_text(encoding="utf-8"))["pairs"]
            result = plan(db, pairs)
            db.rollback()
            (out / "plan.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
            print(json.dumps(result["counts"], ensure_ascii=False))
            return 0
        if not (args.plan and args.backup_id):
            raise SystemExit("--apply needs --plan and --backup-id")
        planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        result = apply(db, planned, backup_id=args.backup_id)
        (out / "revert.json").write_text(json.dumps(revert_file(result), ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: result[k] for k in ("displayed_before", "displayed_after", "backup_id")}, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
