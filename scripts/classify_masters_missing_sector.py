"""Classify Masters whose sector is unspecified, and restore the provenance of an officially corrected sector (2026-12-08).

Why: the data-quality gates NEW_MASTER_WITH_UNSPECIFIED_SECTOR and SECTOR_PIPELINE_NOT_EXECUTED count a Master as
classified only when a classification event of an approved engine explains its CURRENT sector and carries that
event's own provenance (engine version, rule key, positive evidence, evidence fields, timestamp). Two conditions
break that, and this command fixes each in place:

  UNSPECIFIED      the Master has no sector: the governed classifier (app/service.py
                   apply_sector_phase2_after_ingestion) is run against its newest source record, which writes the
                   sector, its ChangeHistory row and its governed classification event.
  OFFICIAL_SOURCE  the Master's sector is the value its own official source record publishes, but no event records
                   that with provenance (its event predates the 2026-12-08 provenance fix, or the sector was taken
                   straight from the source at ingestion). The sector is NOT changed: only the evidence for it is
                   recorded, as a SECTOR_SOURCE_VALUE_RECORDED event naming the source, the field and the value.

Selection is by CONDITION, never by id. Both conditions are evaluated over unmerged Masters; OFFICIAL_SOURCE is
further limited to the Masters the two gates count — those created after the last sector pipeline event — so the
command never rewrites the history of Masters no gate asks about (their count is reported, not changed). Each
change writes one AuditEvent (SECTOR_CLASSIFICATION_BACKFILLED). Dry-run by default, idempotent (a Master already
covered by a fully-provenanced event is not selected), and refused while any sync job is RUNNING or RETRYING.

  python scripts/classify_masters_missing_sector.py            # dry-run (default)
  python scripts/classify_masters_missing_sector.py --apply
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

from app.data_quality import APPROVED_SECTOR_ENGINE_VERSIONS  # noqa: E402
from app.models import AuditEvent, Opportunity, Source, SourceOpportunity, SyncJob, SystemEvent  # noqa: E402
from app.standardization import canonical_id as sector_canonical_id  # noqa: E402

RULE_VERSION = "sector-classification-coverage-2026-12-08"
ACTOR = "SYSTEM:classify_masters_missing_sector"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
EVENT_TYPE = "SECTOR_CLASSIFICATION_BACKFILLED"
OVERRIDE_EVENT = "SECTOR_INFERENCE_PHASE2_OFFICIAL_OVERRIDE"
# What this command records is not an override of an inference: it is the official source value that the Master's
# sector already holds, written down with its evidence. Its own event type says exactly that.
SOURCE_VALUE_EVENT = "SECTOR_SOURCE_VALUE_RECORDED"
SOURCE_VALUE_RULE_KEY = "SOURCE_SECTOR_KEPT_FROM_OFFICIAL_VALUE"
COVERING_EVENTS = ("SECTOR_GOVERNED_CLASSIFICATION_APPLIED", "SECTOR_GOVERNED_RECLASSIFIED", OVERRIDE_EVENT,
                   SOURCE_VALUE_EVENT)
PIPELINE_EVENT = "SECTOR_CLASSIFICATION_PIPELINE_COMPLETED"
UNSPECIFIED = "sector:unspecified"


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def _covered_master_ids(db, masters: dict[int, Opportunity]) -> set[int]:
    """Masters whose CURRENT sector is explained by a fully-provenanced classification of an approved engine."""
    covered: set[int] = set()
    events = db.scalars(select(SystemEvent).where(SystemEvent.event_type.in_(COVERING_EVENTS))
                        .order_by(SystemEvent.id)).all()
    for event in events:
        for item in (event.payload or {}).get("classifications") or []:
            master = masters.get(item.get("master_id"))
            if master is None or master.sector != item.get("sector"):
                continue
            if item.get("engine_version") in APPROVED_SECTOR_ENGINE_VERSIONS and item.get("positive_evidence") \
                    and item.get("evidence_fields") and item.get("rule_key") and item.get("inference_timestamp"):
                covered.add(master.id)
    return covered


def _official_sector_evidence(db, master: Opportunity) -> list[dict]:
    """The official source values that state this Master's current sector, as evidence entries."""
    from app.adapters import normalize_sector
    from app.sector_inference import GENERIC_OR_WRONG_DIMENSION
    from app.standardization import comparison_key
    current = sector_canonical_id("sector", master.sector)
    evidence = []
    rows = db.execute(select(SourceOpportunity.id, SourceOpportunity.source_sector, Source.source_key)
                      .join(Source, Source.id == SourceOpportunity.source_id)
                      .where(SourceOpportunity.master_opportunity_id == master.id)
                      .order_by(SourceOpportunity.id)).all()
    for record_id, raw_sector, source_key in rows:
        if not raw_sector or comparison_key(raw_sector) in GENERIC_OR_WRONG_DIMENSION:
            continue
        mapped = normalize_sector(raw_sector)
        if mapped and sector_canonical_id("sector", mapped) == current != UNSPECIFIED:
            evidence.append({"source_key": source_key, "source_record_id": record_id, "raw_value": raw_sector})
    return evidence


def _pipeline_cutoff(db) -> datetime | None:
    """The last sector pipeline event: the two gates count only Masters created after it."""
    event = db.scalar(select(SystemEvent).where(SystemEvent.event_type == PIPELINE_EVENT)
                      .order_by(SystemEvent.id.desc()).limit(1))
    if event is None or event.created_at is None:
        return None
    moment = event.created_at
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def classify(db) -> list[dict]:
    masters = {row.id: row for row in db.scalars(select(Opportunity).where(
        Opportunity.merged_into_id.is_(None)).order_by(Opportunity.id)).all()}
    covered = _covered_master_ids(db, masters)
    cutoff = _pipeline_cutoff(db)
    plan = []
    for master in masters.values():
        if sector_canonical_id("sector", master.sector) == UNSPECIFIED:
            plan.append({"master_id": master.id, "condition": "UNSPECIFIED", "sector": None,
                         "title": (master.title_ar or "")[:80], "evidence": []})
            continue
        if master.id in covered:
            continue
        created = master.created_at
        created = created if created is None or created.tzinfo else created.replace(tzinfo=timezone.utc)
        if cutoff is not None and (created is None or created <= cutoff):
            continue                       # before the pipeline: no gate counts it, so nothing is rewritten
        evidence = _official_sector_evidence(db, master)
        if evidence:
            plan.append({"master_id": master.id, "condition": "OFFICIAL_SOURCE", "sector": master.sector,
                         "title": (master.title_ar or "")[:80], "evidence": evidence})
    return plan


def _record_official_source_value(db, master: Opportunity, evidence: list[dict], now: datetime) -> None:
    """Record the official source value the CURRENT sector holds, with full provenance. No sector change."""
    from app.service import GOVERNED_SECTOR_ENGINE_VERSION
    sector_id = sector_canonical_id("sector", master.sector)
    db.add(SystemEvent(event_type=SOURCE_VALUE_EVENT, created_at=now, payload={
        "engine_version": GOVERNED_SECTOR_ENGINE_VERSION,
        "recorded_by": RULE_VERSION,
        "classifications": [{
            "master_id": master.id, "sector": master.sector, "classification_origin": "SOURCE_EXPLICIT",
            "classification_method": "SOURCE_SECTOR_KEPT", "decision": "KEEP_SOURCE_SECTOR",
            "engine_version": GOVERNED_SECTOR_ENGINE_VERSION, "rule_key": SOURCE_VALUE_RULE_KEY,
            "positive_evidence": [{"sector_id": sector_id, "field": f"{item['source_key']}:source_sector",
                                   "signal": item["raw_value"], "rule_key": SOURCE_VALUE_RULE_KEY, "weight": 10.0,
                                   "duplicate_representation": False} for item in evidence],
            "evidence_fields": evidence, "sector_changed": False,
            "inference_timestamp": now.isoformat()}]}))


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> dict:
    from app.service import apply_sector_phase2_after_ingestion
    now = now or datetime.now(timezone.utc)
    applied = {"UNSPECIFIED": 0, "OFFICIAL_SOURCE": 0, "unchanged": 0}
    for item in plan:
        master = db.get(Opportunity, item["master_id"])
        if master is None or master.merged_into_id is not None:
            continue
        before = {"sector": master.sector}
        if item["condition"] == "UNSPECIFIED":
            if sector_canonical_id("sector", master.sector) != UNSPECIFIED:
                applied["unchanged"] += 1                      # idempotent: classified since the dry run
                continue
            record = db.scalars(select(SourceOpportunity).where(
                SourceOpportunity.master_opportunity_id == master.id).order_by(SourceOpportunity.id.desc())).first()
            if record is None:
                applied["unchanged"] += 1
                continue
            source = db.get(Source, record.source_id)
            apply_sector_phase2_after_ingestion(db, master, source=source, source_record=record, detected_at=now)
            db.flush()
            if sector_canonical_id("sector", master.sector) == UNSPECIFIED:
                applied["unchanged"] += 1                      # the classifier declined: nothing is invented here
                continue
            applied["UNSPECIFIED"] += 1
        else:
            evidence = _official_sector_evidence(db, master)
            if not evidence:
                applied["unchanged"] += 1                      # the source value changed since the dry run
                continue
            _record_official_source_value(db, master, evidence, now)
            applied["OFFICIAL_SOURCE"] += 1
        db.add(AuditEvent(user_id=None, event_type=EVENT_TYPE, entity_type="opportunity", entity_id=str(master.id),
                          before_json=before, after_json={"sector": master.sector, "condition": item["condition"]},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "DATA_QUALITY",
                                            "rule_version": RULE_VERSION, "rule": item["condition"]},
                          created_at=now))
    db.flush()
    return applied


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        plan = classify(db)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "selected": len(plan),
                  "by_condition": dict(Counter(item["condition"] for item in plan)), "items": plan,
                  "coverage_before": coverage(db)}
        if apply and plan:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
            result["coverage_after"] = coverage(db)
        else:
            db.rollback()
            result["applied"] = {"UNSPECIFIED": 0, "OFFICIAL_SOURCE": 0, "unchanged": 0}
    return result


def coverage(db) -> dict:
    """Sector coverage over unmerged Masters: specified, unspecified, and covered by a provenanced event."""
    masters = {row.id: row for row in db.scalars(select(Opportunity).where(Opportunity.merged_into_id.is_(None))).all()}
    unspecified = [mid for mid, row in masters.items() if sector_canonical_id("sector", row.sector) == UNSPECIFIED]
    covered = _covered_master_ids(db, masters)
    return {"masters": len(masters), "with_sector": len(masters) - len(unspecified), "without_sector": len(unspecified),
            "covered_by_classification_event": len(covered), "not_covered": len(masters) - len(covered)}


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
    print(f"mode={result['mode']} selected={result['selected']} by_condition={result['by_condition']} "
          f"applied={result['applied']}")
    print(f"coverage_before={result['coverage_before']}")
    if "coverage_after" in result:
        print(f"coverage_after={result['coverage_after']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
