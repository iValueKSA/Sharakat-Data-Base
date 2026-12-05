"""Governed correction of the 10 expired masters that the 2026-12-04 11:00 UTC status reconcile made available again.

The hourly reconcile (service.reconcile_status_lifecycle) re-derived stale source records from their raw status alone.
63 expired masters went back to "متاحة"; 10 of them became visible because a stale record with no deadline and an open
status matched the old source exception (app/source_currency.py). The fix stops the re-derivation and the exception for
stale records; this module returns exactly these 10 masters to منتهية, with their source records, after a backup.

    python -m sharakat_runtime correct-stale-reopen --dry-run --out DIR
    python -m sharakat_runtime correct-stale-reopen --apply --plan DIR/plan.json --backup-id ID

The dry run writes plan.json and revert.json and changes nothing. The apply accepts only a plan that matches the dry run
exactly, refuses if anything differs, and checks that the displayed count does not change.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select

from .availability import available_condition
from .models import ChangeHistory, Opportunity, Source, SourceOpportunity
from .security import audit
from .status_lifecycle import aggregate_master_status, local_today

ACTOR = "system:stale-reopen-correction"
EXPIRED = "منتهية"
AVAILABLE = "متاحة"
REASON = "Reconcile of 2026-12-04 11:00 UTC re-derived stale source records and re-opened expired masters"
WINDOW_START = datetime(2026, 12, 4, 10, 55, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 12, 4, 11, 5, tzinfo=timezone.utc)
EXPECTED_MASTER_IDS = (163, 164, 192, 193, 195, 242, 246, 248, 251, 258)


class StaleReopenRefused(RuntimeError):
    """The plan does not match the expected 10 masters, or a master is not in the expected state. Nothing is written."""


def _digest(entries: list[dict]) -> str:
    return hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _displayed_ids(db, today: date) -> set[int]:
    return set(db.scalars(select(Opportunity.id).where(Opportunity.merged_into_id.is_(None),
                                                       available_condition(today))).all())


def build_plan(db, expected_ids=None, today: date | None = None) -> dict:
    """Read-only. Raises StaleReopenRefused unless every expected master is in the reconcile-reopened state."""
    today = today or local_today()
    expected_ids = EXPECTED_MASTER_IDS if expected_ids is None else expected_ids
    if tuple(sorted(expected_ids)) != tuple(sorted(EXPECTED_MASTER_IDS)):
        raise StaleReopenRefused("the expected list is not the 10 masters of the 2026-12-04 reconcile")
    displayed = _displayed_ids(db, today)
    entries = []
    for master_id in sorted(EXPECTED_MASTER_IDS):
        master = db.get(Opportunity, master_id)
        if master is None or master.merged_into_id is not None:
            raise StaleReopenRefused(f"master {master_id} is missing or merged")
        if master.status != AVAILABLE:
            raise StaleReopenRefused(f"master {master_id} is {master.status!r}, expected {AVAILABLE!r}")
        if master.submission_deadline is None or str(master.submission_deadline)[:10] >= today.isoformat():
            raise StaleReopenRefused(f"master {master_id} has no passed deadline")
        if master_id in displayed:
            raise StaleReopenRefused(f"master {master_id} is displayed; it is not the stale-reopen case")
        batch = db.scalar(select(ChangeHistory).where(
            ChangeHistory.opportunity_id == master_id, ChangeHistory.changed_field == "status",
            ChangeHistory.detected_at >= WINDOW_START, ChangeHistory.detected_at < WINDOW_END,
            ChangeHistory.previous_value == EXPIRED, ChangeHistory.new_value == AVAILABLE))
        if batch is None:
            raise StaleReopenRefused(f"master {master_id} has no 11:00 UTC change from {EXPIRED!r} to {AVAILABLE!r}")
        records = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master_id)
                             .order_by(SourceOpportunity.id)).all()
        if not records:
            raise StaleReopenRefused(f"master {master_id} has no source records")
        entries.append({
            "master_id": master_id, "reference": master.reference_number or master.canonical_id,
            "submission_deadline": str(master.submission_deadline)[:10],
            "status_now": master.status, "target_status": EXPIRED,
            "evidence_change_id": batch.id, "evidence_detected_at": batch.detected_at.isoformat(),
            "records": [{"source_record_id": r.id, "source_id": r.source_id, "canonical_now": r.canonical_status,
                         "target": EXPIRED, "raw_status": r.raw_status,
                         "raw_deadline": (r.raw_dates or {}).get("deadline") if isinstance(r.raw_dates, dict) else None,
                         "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else None,
                         "missing_successful_checks": r.missing_successful_checks or 0} for r in records],
        })
    displayed_now = len(displayed)
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "today": today.isoformat(),
            "displayed_before": displayed_now, "expected_count": len(EXPECTED_MASTER_IDS),
            "entries": entries, "digest": _digest(entries)}


def revert_file(plan: dict) -> dict:
    """The state to return to if the correction must be undone: every value the apply changes, before the apply."""
    return {"masters": [{"master_id": e["master_id"], "status": e["status_now"]} for e in plan["entries"]],
            "source_records": [{"source_record_id": r["source_record_id"], "canonical_status": r["canonical_now"]}
                               for e in plan["entries"] for r in e["records"]]}


def apply(db, plan: dict, *, backup_id: str, now: datetime | None = None) -> dict:
    """Apply only the plan the dry run produced. Refuses (and rolls back) if anything differs."""
    if not backup_id or not backup_id.strip():
        raise StaleReopenRefused("a backup id is required")
    today = date.fromisoformat(plan["today"])
    fresh = build_plan(db, [e["master_id"] for e in plan["entries"]], today)
    if fresh["digest"] != plan.get("digest"):
        db.rollback()
        raise StaleReopenRefused("the database changed since the dry run; re-run the dry run")
    displayed_before = len(_displayed_ids(db, today))
    now = now or datetime.now(timezone.utc)
    for entry in plan["entries"]:
        master = db.get(Opportunity, entry["master_id"])
        db.add(ChangeHistory(opportunity_id=master.id, changed_field="status", previous_value=AVAILABLE,
                             new_value=EXPIRED, source_id=None, detected_at=now))
        master.status = EXPIRED
        master.last_updated_at = now
        for record in entry["records"]:
            row = db.get(SourceOpportunity, record["source_record_id"])
            db.add(ChangeHistory(opportunity_id=master.id, changed_field="source_status", previous_value=row.canonical_status,
                                 new_value=EXPIRED, source_id=row.source_id, detected_at=now))
            row.canonical_status = EXPIRED
        audit(db, "STALE_REOPEN_CORRECTION", None, "opportunity", str(master.id), before={"status": AVAILABLE},
              after={"status": EXPIRED}, metadata={"actor": ACTOR, "reason": REASON, "backup_id": backup_id})
    db.flush()
    displayed_after = len(_displayed_ids(db, today))
    if displayed_after != displayed_before:
        db.rollback()
        raise StaleReopenRefused(f"displayed count changed ({displayed_before} -> {displayed_after}); rolled back")
    for entry in plan["entries"]:
        states = db.scalars(select(SourceOpportunity.canonical_status).where(
            SourceOpportunity.master_opportunity_id == entry["master_id"])).all()
        projected, _flags = aggregate_master_status(states)
        if projected != EXPIRED:
            db.rollback()
            raise StaleReopenRefused(f"projection disagrees for master {entry['master_id']}; rolled back")
    db.commit()
    return {"expired": len(plan["entries"]), "displayed_before": displayed_before, "displayed_after": displayed_after,
            "backup_id": backup_id}


MISSING_TARGET = "أزيلت من المصدر"


def build_align_plan(db, today: date | None = None) -> dict:
    """Read-only. The portal records of the ten masters that the reconcile marks missing (threshold reached) must hold
    the reconcile's own state, أزيلت من المصدر. The first apply set them to منتهية, which the reconcile would overwrite
    on every run. Raises StaleReopenRefused unless the plan holds exactly those records."""
    today = today or local_today()
    displayed = _displayed_ids(db, today)
    targets = []
    for master_id in sorted(EXPECTED_MASTER_IDS):
        master = db.get(Opportunity, master_id)
        if master is None or master.status != EXPIRED:
            raise StaleReopenRefused(f"master {master_id} is not {EXPIRED!r} now")
        if master_id in displayed:
            raise StaleReopenRefused(f"master {master_id} is displayed")
        for row in db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master_id)).all():
            source = db.get(Source, row.source_id)
            threshold = max(1, int((source.missing_confirmation_threshold if source else 3) or 3))
            if (row.missing_successful_checks or 0) < threshold:
                continue
            if row.canonical_status != EXPIRED:
                raise StaleReopenRefused(f"record {row.id} is {row.canonical_status!r}, expected {EXPIRED!r}")
            targets.append({"source_record_id": row.id, "master_id": master_id, "source_id": row.source_id,
                            "source_key": source.source_key if source else None,
                            "canonical_now": row.canonical_status, "target": MISSING_TARGET,
                            "missing_successful_checks": row.missing_successful_checks or 0,
                            "threshold": threshold})
    if len(targets) != len(EXPECTED_MASTER_IDS) or {t["master_id"] for t in targets} != set(EXPECTED_MASTER_IDS):
        raise StaleReopenRefused(f"{len(targets)} records; expected exactly one missing record for each of the 10 masters")
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "today": today.isoformat(),
            "displayed_before": len(displayed), "entries": targets, "digest": _digest(targets)}


def align_revert_file(plan: dict) -> dict:
    return {"source_records": [{"source_record_id": t["source_record_id"], "canonical_status": t["canonical_now"]}
                               for t in plan["entries"]]}


def apply_align(db, plan: dict, *, backup_id: str, now: datetime | None = None) -> dict:
    """Apply only the align plan the dry run produced, after a backup. Refuses and rolls back on any difference."""
    if not backup_id or not backup_id.strip():
        raise StaleReopenRefused("a backup id is required")
    today = date.fromisoformat(plan["today"])
    fresh = build_align_plan(db, today)
    if fresh["digest"] != plan.get("digest"):
        db.rollback()
        raise StaleReopenRefused("the database changed since the dry run; re-run the dry run")
    displayed_before = len(_displayed_ids(db, today))
    now = now or datetime.now(timezone.utc)
    for t in plan["entries"]:
        row = db.get(SourceOpportunity, t["source_record_id"])
        db.add(ChangeHistory(opportunity_id=row.master_opportunity_id, changed_field="source_status", previous_value=EXPIRED,
                             new_value=MISSING_TARGET, source_id=row.source_id, detected_at=now))
        row.canonical_status = MISSING_TARGET
        audit(db, "STALE_REOPEN_ALIGN_MISSING", None, "source_opportunity", str(row.id), before={"canonical_status": EXPIRED},
              after={"canonical_status": MISSING_TARGET}, metadata={"actor": ACTOR, "reason": REASON, "backup_id": backup_id})
    db.flush()
    displayed_after = len(_displayed_ids(db, today))
    if displayed_after != displayed_before:
        db.rollback()
        raise StaleReopenRefused(f"displayed count changed ({displayed_before} -> {displayed_after}); rolled back")
    for master_id in EXPECTED_MASTER_IDS:
        states = db.scalars(select(SourceOpportunity.canonical_status).where(
            SourceOpportunity.master_opportunity_id == master_id)).all()
        projected, _flags = aggregate_master_status(states)
        if projected != EXPIRED:
            db.rollback()
            raise StaleReopenRefused(f"projection for master {master_id} is {projected!r}; rolled back")
    db.commit()
    return {"aligned_records": len(plan["entries"]), "displayed_before": displayed_before,
            "displayed_after": displayed_after, "backup_id": backup_id}


def main(argv=None) -> int:
    from .database import SessionLocal
    parser = argparse.ArgumentParser(prog="python -m app.stale_reopen_correction")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--plan")
    parser.add_argument("--backup-id")
    parser.add_argument("--align", action="store_true", help="the second step: align the ten portal records (see build_align_plan)")
    args = parser.parse_args(argv)
    with SessionLocal() as db:
        if args.align:
            if args.dry_run:
                if not args.out:
                    raise SystemExit("--dry-run needs --out")
                plan = build_align_plan(db)
                out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
                (out / "align-plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
                (out / "align-revert.json").write_text(json.dumps(align_revert_file(plan), ensure_ascii=False, indent=1), encoding="utf-8")
                print(json.dumps({"records": len(plan["entries"]), "displayed_before": plan["displayed_before"],
                                  "digest": plan["digest"], "out": str(out)}, ensure_ascii=False))
                return 0
            if not (args.plan and args.backup_id):
                raise SystemExit("--apply needs --plan and --backup-id")
            plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
            print(json.dumps(apply_align(db, plan, backup_id=args.backup_id), ensure_ascii=False))
            return 0
        if args.dry_run:
            if not args.out:
                raise SystemExit("--dry-run needs --out")
            plan = build_plan(db)
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
            (out / "revert.json").write_text(json.dumps(revert_file(plan), ensure_ascii=False, indent=1), encoding="utf-8")
            print(json.dumps({"masters": len(plan["entries"]), "displayed_before": plan["displayed_before"],
                              "digest": plan["digest"], "out": str(out)}, ensure_ascii=False))
            return 0
        if not (args.plan and args.backup_id):
            raise SystemExit("--apply needs --plan and --backup-id")
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        print(json.dumps(apply(db, plan, backup_id=args.backup_id), ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
