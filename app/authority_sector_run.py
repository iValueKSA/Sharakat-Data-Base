"""Governed authority-sector run for a named set of Masters (owner S).

Uses only the approved classifier (app.authority_sector: rules R01-R13 and OWNER-1..5).

Policy (owner, 2026-12-03): a Master with a specific source sector that no authority rule covers KEEPS that sector.
Only the source value "أخرى" maps to "غير مصنف". So the run records, for every named Master, one governed
classification item (SECTOR_GOVERNED_CLASSIFICATION_APPLIED) with its evidence, engine version and timestamp:
- decision KEEP_SOURCE_SECTOR: no authority rule covers the source sector, so it is kept;
- decision AUTHORITY_RULE_RECORDED: an authority rule already assigns an authority sector (stored in
  opportunity_authority_sector); the item keeps the source sector and records that authority sector.

The Master's source sector is not changed and no authority row is written by this run. Dry run writes plan.json.
Apply refuses unless a backup id is given and the live classification equals the dry run, writes one event with the
new items (Masters already recorded are skipped), and writes revert.json, which names the event to delete for revert.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from .authority_sector import CLASSIFIER_VERSION, classify
from .models import AssetFacilityType, Opportunity, OpportunityAssetFacilityType, OpportunityAuthoritySector, SystemEvent
from .security import audit

ACTOR = "owner:authority-sector-s"
GOVERNED_EVENT = "SECTOR_GOVERNED_CLASSIFICATION_APPLIED"
KEEP_RULE_KEY = "SOURCE_SECTOR_KEEP"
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
    recorded = recorded_master_ids(db)
    assets = _assets(db, ids)
    entries, problems = [], []
    for mid in ids:
        master = masters.get(mid)
        if master is None or master.merged_into_id is not None:
            problems.append({"master_id": mid, "reason": "MASTER_MISSING_OR_MERGED"})
            continue
        result = classify(mid, master.title_ar or "", master.sector, assets.get(mid, []))
        row = existing.get(mid)
        rule_based = result["decided_by"] in WRITE_DECISIONS
        if rule_based:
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
                        "previous_sector": row.sector if row is not None else None,
                        "governed_recorded": mid in recorded})
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry["action"]] = counts.get(entry["action"], 0) + 1
    counts["GOVERNED_NOT_YET_RECORDED"] = sum(1 for e in entries if not e["governed_recorded"])
    return {"classifier_version": CLASSIFIER_VERSION, "entries": entries, "problems": problems, "counts": counts}


def recorded_master_ids(db) -> set[int]:
    """Masters that already have a governed classification item (any engine)."""
    out: set[int] = set()
    for event in db.scalars(select(SystemEvent).where(SystemEvent.event_type == GOVERNED_EVENT)).all():
        for item in (event.payload or {}).get("classifications") or []:
            if item.get("master_id") is not None:
                out.add(int(item["master_id"]))
    return out


def governed_items(entries: list[dict], now: datetime) -> list[dict]:
    """One governed classification item per Master: evidence, engine version and inference time, as the gate reads them."""
    stamp = now.isoformat()
    items = []
    for entry in entries:
        rule_id = entry["rule_id"]
        if entry["decided_by"] in WRITE_DECISIONS:
            decision, method = "AUTHORITY_RULE_RECORDED", "AUTHORITY_RULE"
            rule_key, evidence = rule_id, f"authority rule {rule_id} matched the title or asset types"
        elif rule_id == "SOURCE-OTHER":
            # Policy: only the source value "أخرى" maps to "غير مصنف".
            decision, method = "MAP_OTHER_TO_UNCLASSIFIED", "SOURCE_OTHER"
            rule_key, evidence = "SOURCE-OTHER", "source sector is أخرى and no single authority rule matches"
        else:
            # Policy: a specific source sector that no authority rule covers is kept.
            decision, method = "KEEP_SOURCE_SECTOR", "SOURCE_SECTOR_KEPT"
            rule_key, evidence = KEEP_RULE_KEY, f"source sector {entry['source_sector']!r} is specific; no authority rule covers it"
        authority = entry["sector"] if decision != "KEEP_SOURCE_SECTOR" else None
        items.append({
            "master_id": entry["master_id"],
            "sector": entry["source_sector"],
            "authority_sector": authority,
            "authority_rule_id": None if decision == "KEEP_SOURCE_SECTOR" else rule_id,
            "decision": decision,
            "classification_method": method,
            "reason": entry["reason"],
            "positive_evidence": [{"rule_key": rule_key, "weight": 1.0, "evidence": evidence}],
            "evidence_fields": ["sector", "title"],
            "rule_key": rule_key,
            "engine_version": CLASSIFIER_VERSION,
            "inference_timestamp": stamp,
        })
    return items


def _signature(entries: list[dict]) -> list[tuple]:
    return [(e["master_id"], e["sector"], e["rule_id"], e["action"], e["source_sector"]) for e in entries]


def apply(db, planned: dict, *, backup_id: str, now: datetime | None = None) -> dict:
    """Record the governed items of the dry-run plan. Refuses unless the live plan is identical."""
    if not backup_id or not backup_id.strip():
        raise AuthoritySectorRefused("a backup id is required")
    if planned.get("problems"):
        raise AuthoritySectorRefused("the dry-run plan has problems; nothing applied")
    fresh = plan(db, [e["master_id"] for e in planned["entries"]])
    if fresh["problems"] or _signature(fresh["entries"]) != _signature(planned["entries"]):
        db.rollback()
        raise AuthoritySectorRefused("the live classification differs from the dry run; re-run the dry run")
    now = now or datetime.now(timezone.utc)
    # Rule-based assignments are written as before (none is pending in the current plan).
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
    already = recorded_master_ids(db)
    pending = [e for e in planned["entries"] if e["master_id"] not in already]
    event_id = None
    items = governed_items(pending, now)
    if items:
        event = SystemEvent(event_type=GOVERNED_EVENT, created_at=now, payload={
            "engine_version": CLASSIFIER_VERSION, "actor": ACTOR, "backup_id": backup_id,
            "plan_counts": planned.get("counts", {}), "classifications": items})
        db.add(event)
        db.flush()
        event_id = event.id
        audit(db, "SECTOR_GOVERNED_CLASSIFICATION_RECORDED", None, "system_event", str(event.id), before=None,
              after={"classifications": len(items)},
              metadata={"actor": ACTOR, "backup_id": backup_id, "engine_version": CLASSIFIER_VERSION})
    db.flush()
    db.commit()
    return {"written": written, "governed_event_id": event_id, "governed_items": len(items),
            "skipped_already_recorded": len(planned["entries"]) - len(pending), "backup_id": backup_id}


def revert_file(result: dict) -> dict:
    """Revert: delete the governed event (and its audit row), and restore any authority row listed in `restore`."""
    return {"delete_system_event_id": result["governed_event_id"],
            "restore": [{"master_id": w["master_id"], "before": w["before"]} for w in result["written"]],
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
        print(json.dumps({k: result[k] for k in ("governed_event_id", "governed_items", "backup_id")}, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
