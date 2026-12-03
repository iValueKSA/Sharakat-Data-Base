"""Governed authority-sector run for a named set of Masters (owner S).

Uses only the approved classifier (app.authority_sector: rules R01-R13 and OWNER-1..5). The dry run classifies the
named Masters and writes a plan. Apply writes only rule-based or owner-decided assignments (decided_by "rule" or
"owner"), refuses unless a backup id is given and the live classification equals the dry run, and rolls back if
anything differs. Masters that no rule covers get no row: they keep their source sector and are listed in the plan.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from .authority_sector import CLASSIFIER_VERSION, classify
from .models import AssetFacilityType, Opportunity, OpportunityAssetFacilityType, OpportunityAuthoritySector
from .security import audit

ACTOR = "owner:authority-sector-s"
WRITE_DECISIONS = ("rule", "owner")


class AuthoritySectorRefused(RuntimeError):
    """The apply was refused; nothing was written."""


def _assets(db, ids: list[int]) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    rows = db.execute(select(OpportunityAssetFacilityType.opportunity_id, AssetFacilityType.label_ar).join(
        AssetFacilityType, AssetFacilityType.canonical_id == OpportunityAssetFacilityType.canonical_id).where(
        OpportunityAssetFacilityType.opportunity_id.in_(ids))).all()
    for oid, label in rows:
        out.setdefault(oid, []).append(label)
    return out


def plan(db, master_ids: list[int]) -> dict:
    """Read-only classification of the named Masters."""
    ids = sorted({int(i) for i in master_ids})
    masters = {m.id: m for m in db.scalars(select(Opportunity).where(Opportunity.id.in_(ids))).all()}
    existing = {r.opportunity_id: r for r in db.scalars(select(OpportunityAuthoritySector).where(
        OpportunityAuthoritySector.opportunity_id.in_(ids))).all()}
    assets = _assets(db, ids)
    entries, problems = [], []
    for mid in ids:
        master = masters.get(mid)
        if master is None or master.merged_into_id is not None:
            problems.append({"master_id": mid, "reason": "MASTER_MISSING_OR_MERGED"})
            continue
        result = classify(mid, master.title_ar or "", master.sector, assets.get(mid, []))
        row = existing.get(mid)
        if result["decided_by"] in WRITE_DECISIONS:
            if row is None:
                action = "CREATE"
            elif (row.sector, row.rule_id) != (result["sector"], result["rule_id"]):
                action = "UPDATE"
            else:
                action = "KEEP"
        else:
            action = "UNCOVERED_LIST"
        entries.append({"master_id": mid, "title": master.title_ar or "", "source_sector": master.sector,
                        "sector": result["sector"], "rule_id": result["rule_id"], "decided_by": result["decided_by"],
                        "reason": result["reason"], "action": action,
                        "previous_sector": row.sector if row is not None else None})
    counts = {}
    for entry in entries:
        counts[entry["action"]] = counts.get(entry["action"], 0) + 1
    return {"classifier_version": CLASSIFIER_VERSION, "entries": entries, "problems": problems, "counts": counts}


def _signature(entries: list[dict]) -> list[tuple]:
    return [(e["master_id"], e["sector"], e["rule_id"], e["action"]) for e in entries]


def apply(db, planned: dict, *, backup_id: str, now: datetime | None = None) -> dict:
    """Write the rule-based and owner assignments of the dry-run plan. Refuses unless the live plan is identical."""
    if not backup_id or not backup_id.strip():
        raise AuthoritySectorRefused("a backup id is required")
    if planned.get("problems"):
        raise AuthoritySectorRefused("the dry-run plan has problems; nothing applied")
    fresh = plan(db, [e["master_id"] for e in planned["entries"]])
    if fresh["problems"] or _signature(fresh["entries"]) != _signature(planned["entries"]):
        db.rollback()
        raise AuthoritySectorRefused("the live classification differs from the dry run; re-run the dry run")
    now = now or datetime.now(timezone.utc)
    written = []
    for entry in planned["entries"]:
        if entry["action"] not in ("CREATE", "UPDATE"):
            continue
        row = db.scalar(select(OpportunityAuthoritySector).where(
            OpportunityAuthoritySector.opportunity_id == entry["master_id"]))
        before = None if row is None else {"sector": row.sector, "rule_id": row.rule_id}
        if row is None:
            db.add(OpportunityAuthoritySector(opportunity_id=entry["master_id"], sector=entry["sector"],
                                              rule_id=entry["rule_id"], decided_by=entry["decided_by"],
                                              reason=entry["reason"], classifier_version=CLASSIFIER_VERSION,
                                              decided_at=now))
        else:
            row.sector, row.rule_id = entry["sector"], entry["rule_id"]
            row.decided_by, row.reason = entry["decided_by"], entry["reason"]
            row.classifier_version, row.decided_at = CLASSIFIER_VERSION, now
        audit(db, "AUTHORITY_SECTOR_SET", None, "opportunity", str(entry["master_id"]), before=before,
              after={"sector": entry["sector"], "rule_id": entry["rule_id"]},
              metadata={"actor": ACTOR, "classifier_version": CLASSIFIER_VERSION, "reason": entry["reason"],
                        "backup_id": backup_id})
        written.append({"master_id": entry["master_id"], "before": before,
                        "after": {"sector": entry["sector"], "rule_id": entry["rule_id"]}})
    db.flush()
    db.commit()
    return {"written": written, "backup_id": backup_id}


def revert_file(result: dict) -> dict:
    return {"restore": [{"master_id": w["master_id"], "before": w["before"]} for w in result["written"]],
            "backup_id": result["backup_id"]}


def main(argv=None) -> int:
    from .database import SessionLocal
    parser = argparse.ArgumentParser(prog="python -m app.authority_sector_run")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--ids", help="JSON file: {\"master_ids\": [...]}")
    parser.add_argument("--out", required=True)
    parser.add_argument("--plan")
    parser.add_argument("--backup-id")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        if args.dry_run:
            if not args.ids:
                raise SystemExit("--dry-run needs --ids")
            result = plan(db, json.loads(Path(args.ids).read_text(encoding="utf-8"))["master_ids"])
            db.rollback()
            (out / "plan.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
            print(json.dumps(result["counts"], ensure_ascii=False))
            return 0
        if not (args.plan and args.backup_id):
            raise SystemExit("--apply needs --plan and --backup-id")
        planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        result = apply(db, planned, backup_id=args.backup_id)
        (out / "revert.json").write_text(json.dumps(revert_file(result), ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"written": len(result["written"]), "backup_id": result["backup_id"]}, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
