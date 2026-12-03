"""Re-listing relation (إعادة طرح): a new Master is the same tender re-published after an earlier Master.

Relation only: nothing is merged and no Master or source record changes. The new Master's detail shows
"سبق طرحها (الموعد السابق: ...)" for each earlier Master.

Apply is owner-approved and backup-gated: pairs come from an owner-reviewed file, each pair is validated against the
database, existing pairs are skipped (idempotent), and the apply writes only opportunity_relisting rows.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from .models import Opportunity, OpportunityRelisting
from .security import audit

ACTOR = "owner:relisting-review"


class RelistingRefused(RuntimeError):
    """The apply was refused; nothing was written."""


def relisted_from(db, master_id: int) -> list[dict]:
    """The earlier Masters this Master re-publishes, with the earlier deadline (read-only)."""
    rows = db.scalars(select(OpportunityRelisting).where(OpportunityRelisting.new_master_id == master_id)
                      .order_by(OpportunityRelisting.previous_master_id)).all()
    out = []
    for row in rows:
        previous = db.get(Opportunity, row.previous_master_id)
        out.append({"id": row.previous_master_id, "title": previous.title_ar if previous else "",
                    "deadline": row.previous_deadline or ""})
    return out


def plan(db, pairs: list[dict]) -> dict:
    """Validate each pair (read-only): both Masters exist, they differ, and the relation is not already stored."""
    entries, problems = [], []
    for pair in pairs:
        new_id, old_id = int(pair["new_master_id"]), int(pair["old_master_id"])
        new = db.get(Opportunity, new_id)
        old = db.get(Opportunity, old_id)
        if new is None or old is None or new_id == old_id:
            problems.append({"new_master_id": new_id, "old_master_id": old_id, "reason": "MASTER_MISSING_OR_SAME"})
            continue
        exists = db.scalar(select(OpportunityRelisting.id).where(OpportunityRelisting.new_master_id == new_id,
                                                                  OpportunityRelisting.previous_master_id == old_id))
        if exists is not None:
            problems.append({"new_master_id": new_id, "old_master_id": old_id, "reason": "ALREADY_LINKED"})
            continue
        entries.append({"new_master_id": new_id, "previous_master_id": old_id,
                        "previous_deadline": str(old.submission_deadline)[:10] if old.submission_deadline else None,
                        "evidence": pair.get("evidence", "owner review: re-listing, not a duplicate")})
    return {"entries": entries, "problems": problems, "counts": {"link": len(entries), "problems": len(problems)}}


def apply(db, planned: dict, *, backup_id: str, now: datetime | None = None) -> dict:
    """Store the planned relations. Refuses without a backup id. Writes only opportunity_relisting rows."""
    if not backup_id or not backup_id.strip():
        raise RelistingRefused("a backup id is required")
    now = now or datetime.now(timezone.utc)
    for entry in planned["entries"]:
        db.add(OpportunityRelisting(new_master_id=entry["new_master_id"], previous_master_id=entry["previous_master_id"],
                                    previous_deadline=entry["previous_deadline"], evidence=entry["evidence"],
                                    decided_by=ACTOR, decided_at=now))
        audit(db, "RELISTING_LINKED", None, "opportunity", str(entry["new_master_id"]), before=None,
              after={"previous_master_id": entry["previous_master_id"]},
              metadata={"actor": ACTOR, "backup_id": backup_id, "evidence": entry["evidence"]})
    db.commit()
    return {"linked": len(planned["entries"]), "backup_id": backup_id}


def main(argv=None) -> int:
    from .database import SessionLocal
    parser = argparse.ArgumentParser(prog="python -m app.relisting")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--pairs", required=True, help="JSON file with the owner-reviewed pairs")
    parser.add_argument("--out", required=True)
    parser.add_argument("--plan")
    parser.add_argument("--backup-id")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        if args.dry_run:
            pairs = json.loads(Path(args.pairs).read_text(encoding="utf-8"))["pairs"]
            planned = plan(db, pairs)
            db.rollback()
            (out / "plan.json").write_text(json.dumps(planned, ensure_ascii=False, indent=1), encoding="utf-8")
            print(json.dumps(planned["counts"], ensure_ascii=False))
            return 0
        if not (args.plan and args.backup_id):
            raise SystemExit("--apply needs --plan and --backup-id")
        planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        result = apply(db, planned, backup_id=args.backup_id)
        print(json.dumps(result, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
