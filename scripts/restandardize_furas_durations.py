"""Apply user decision D1 (app/furas_duration.py) to stored Furas records. Dry-run by default.

Selects BY CONDITION (never by id): Furas source records whose raw DURATION is a bare positive integer and whose
OPPORTUNITYTYPE is Investment or TemporaryRental.

  Investment       -> the record's standardized duration becomes "<n> شهر" (source_confirmed months); the
                      linked Master gets contract_duration_years = n / 12 for internal use when it has no
                      duration yet (a different existing value is never overwritten: that review stays open).
  TemporaryRental  -> the record's standardized duration becomes "غير واضح المدة"; no number is derived and
                      the raw DURATION stays untouched in raw_data_json.

Then it closes only the OPEN STANDARDIZATION_REVIEW items on contract_duration_years that the rule resolves:
investments as RESOLVED_SOURCE (source-confirmed months), rentals as RESOLVED_KEEP (unknown duration per D1).
One AuditEvent per closed item and per Master value set. Items outside the rule stay OPEN and are listed with
the reason. Idempotent; refuses to run while any sync job is RUNNING or RETRYING.

  python scripts/restandardize_furas_durations.py             # dry-run (default)
  python scripts/restandardize_furas_durations.py --apply
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.furas_duration import MONTHS, RULE, UNKNOWN, decide, standardized_field  # noqa: E402
from app.models import (AuditEvent, ChangeHistory, DuplicateCandidate, FieldProvenance, LocationReview,  # noqa: E402
                        Opportunity, OpportunityConflict, QualificationReview, Source, SourceOpportunity, SyncJob)

RULE_VERSION = "restandardize-furas-durations-D1-2026-12-08"
ACTOR = "SYSTEM:restandardize_furas_durations"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
FIELD = "contract_duration_years"


class SyncRunning(RuntimeError):
    pass


def review_counts(db) -> dict:
    conflicts = db.scalar(select(func.count(OpportunityConflict.id)).where(OpportunityConflict.status == "OPEN")) or 0
    duration = db.scalar(select(func.count(OpportunityConflict.id)).where(
        OpportunityConflict.status == "OPEN", OpportunityConflict.conflict_type == "STANDARDIZATION_REVIEW",
        OpportunityConflict.field_name == FIELD)) or 0
    duplicates = db.scalar(select(func.count(DuplicateCandidate.id)).where(DuplicateCandidate.status == "PENDING")) or 0
    locations = db.scalar(select(func.count(LocationReview.id)).where(LocationReview.status == "PENDING")) or 0
    qualifications = db.scalar(select(func.count(QualificationReview.id)).where(QualificationReview.status == "PENDING")) or 0
    return {"open_conflicts": conflicts, "open_duration_reviews": duration,
            "pending_review_total": conflicts + duplicates + locations + qualifications}


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def _attributes(record: SourceOpportunity) -> dict:
    raw = record.raw_data_json if isinstance(record.raw_data_json, dict) else {}
    attributes = raw.get("attributes")
    return attributes if isinstance(attributes, dict) else {}


def _current_field(record: SourceOpportunity) -> dict:
    return ((record.standardized_data_json or {}).get("fields") or {}).get(FIELD) or {}


def build_plan(db) -> dict:
    furas = db.scalar(select(Source).where(Source.source_key == "furas"))
    records, reviews, leftovers = [], [], []
    decisions: dict[int, dict] = {}
    if furas is not None:
        for record in db.scalars(select(SourceOpportunity).where(SourceOpportunity.source_id == furas.id)
                                 .order_by(SourceOpportunity.id)).all():
            decision = decide(_attributes(record))
            if decision is None:
                continue
            decisions[record.id] = decision
            target = standardized_field(decision)
            master = db.get(Opportunity, record.master_opportunity_id) if record.master_opportunity_id else None
            master_action = None
            if decision["status"] == MONTHS and master is not None and master.merged_into_id is None:
                if master.contract_duration_years is None:
                    master_action = "SET_YEARS"
                elif abs(float(master.contract_duration_years) - decision["years"]) >= 1e-9:
                    master_action = "MASTER_HOLDS_DIFFERENT_VALUE"
            if _current_field(record) != target or master_action == "SET_YEARS":
                records.append({"source_record_id": record.id, "furas_id": record.source_opportunity_id,
                                "type": _attributes(record).get("OPPORTUNITYTYPE"), "decision": decision["status"],
                                "display_text": decision["label"], "master_id": master.id if master else None,
                                "master_action": master_action,
                                "internal_years": decision.get("years") if master_action == "SET_YEARS" else None})
    for conflict in db.scalars(select(OpportunityConflict).where(
            OpportunityConflict.status == "OPEN", OpportunityConflict.conflict_type == "STANDARDIZATION_REVIEW",
            OpportunityConflict.field_name == FIELD).order_by(OpportunityConflict.id)).all():
        record = db.get(SourceOpportunity, conflict.source_record_id) if conflict.source_record_id else None
        decision = decisions.get(record.id) if record is not None else None
        master = db.get(Opportunity, conflict.opportunity_id)
        reason = None
        if record is None or furas is None or record.source_id != furas.id:
            reason = "NOT_A_FURAS_RECORD"
        elif decision is None:
            attrs = _attributes(record)
            reason = (f"OUTSIDE_RULE: type={attrs.get('OPPORTUNITYTYPE')!r} DURATION={attrs.get('DURATION')!r} "
                      "(not a bare positive integer on an Investment or TemporaryRental)")
        elif record.master_opportunity_id != conflict.opportunity_id:
            reason = "RECORD_NO_LONGER_LINKED_TO_THIS_MASTER"
        elif (decision["status"] == MONTHS and master is not None and master.contract_duration_years is not None
              and abs(float(master.contract_duration_years) - decision["years"]) >= 1e-9):
            reason = f"MASTER_HOLDS_DIFFERENT_VALUE: {master.contract_duration_years} years vs {decision['years']}"
        if reason:
            leftovers.append({"conflict_id": conflict.id, "master_id": conflict.opportunity_id, "reason": reason})
            continue
        reviews.append({"conflict_id": conflict.id, "master_id": conflict.opportunity_id, "source_record_id": record.id,
                        "furas_id": record.source_opportunity_id, "decision": decision["status"],
                        "status": "RESOLVED_SOURCE" if decision["status"] == MONTHS else "RESOLVED_KEEP",
                        "resolution": ("SOURCE_CONFIRMED_MONTHS" if decision["status"] == MONTHS
                                       else "UNKNOWN_DURATION_PER_USER_DECISION_D1"),
                        "display_text": decision["label"]})
    return {"records": records, "reviews": reviews, "leftovers": leftovers}


def apply_plan(db, plan: dict) -> dict:
    now = datetime.now(timezone.utc)
    # review_audit_version marks this as a versioned review decision; human_decision records that the owner's D1
    # instruction set the rule while the system applied it (2026-12-09).
    meta = {"actor": ACTOR, "actor_role": "system", "decision_kind": "RULE_BASED", "rule_version": RULE_VERSION,
            "user_decision": "D1", "review_audit_version": "1", "human_decision": False}
    done = Counter()
    for item in plan["records"]:
        record = db.get(SourceOpportunity, item["source_record_id"])
        decision = decide(_attributes(record))
        if decision is None:
            continue
        target = standardized_field(decision)
        if _current_field(record) != target:
            standardized = copy.deepcopy(record.standardized_data_json or {})
            before_field = (standardized.get("fields") or {}).get(FIELD)
            standardized.setdefault("fields", {})[FIELD] = target
            standardized["issues"] = [i for i in (standardized.get("issues") or []) if not (
                isinstance(i, dict) and i.get("field") == FIELD and i.get("code") == "UNVERIFIED_DURATION_UNIT_OR_SEMANTICS")]
            record.standardized_data_json = standardized
            flag_modified(record, "standardized_data_json")
            db.add(AuditEvent(user_id=None, event_type="FURAS_DURATION_RESTANDARDIZED", entity_type="source_opportunity",
                              entity_id=str(record.id),
                              before_json={"field": {k: v for k, v in (before_field or {}).items() if k != "raw"}
                                           if decision["status"] == UNKNOWN else before_field},
                              after_json={"field": target, "decision": decision["status"]}, request_metadata=meta,
                              created_at=now))
            done["records_restandardized"] += 1
        master = db.get(Opportunity, record.master_opportunity_id) if record.master_opportunity_id else None
        if (decision["status"] == MONTHS and master is not None and master.merged_into_id is None
                and master.contract_duration_years is None):
            master.contract_duration_years = decision["years"]
            master.updated_at = master.last_updated_at = now
            db.add(ChangeHistory(opportunity_id=master.id, changed_field=FIELD, previous_value=None,
                                 new_value=str(decision["years"]), source_id=record.source_id, detected_at=now))
            db.add(FieldProvenance(opportunity_id=master.id, field_name=FIELD, selected_value=str(decision["years"]),
                                   source_id=record.source_id, source_record_id=record.id, captured_at=now, confidence=1.0))
            db.add(AuditEvent(user_id=None, event_type="FURAS_DURATION_MASTER_SET", entity_type="opportunity",
                              entity_id=str(master.id), before_json={FIELD: None},
                              after_json={FIELD: decision["years"], "source_value": decision["months"],
                                          "source_unit": "month", "display_text": decision["label"],
                                          "provenance": "source_confirmed", "source_record_id": record.id},
                              request_metadata=meta, created_at=now))
            done["masters_set"] += 1
    for item in plan["reviews"]:
        conflict = db.get(OpportunityConflict, item["conflict_id"])
        if conflict is None or conflict.status != "OPEN":
            continue
        conflict.status = item["status"]
        db.add(AuditEvent(user_id=None, event_type="REVIEW_FURAS_DURATION_D1", entity_type="opportunity_conflict",
                          entity_id=str(conflict.id),
                          before_json={"status": "OPEN", "field": FIELD, "conflict_type": conflict.conflict_type},
                          # 2026-12-09: "decision" is what makes this a decision audit event; without it the
                          # closure read as an unaudited one (gate HUMAN_DECISION_WITHOUT_AUDIT).
                          after_json={"status": conflict.status, "decision": item["resolution"],
                                      "resolution": item["resolution"],
                                      "display_text": item["display_text"], "rule": RULE, "master_id": item["master_id"],
                                      "source_record_id": item["source_record_id"]},
                          request_metadata=meta, created_at=now))
        done["reviews_closed"] += 1
    return dict(done)


def run(*, apply: bool, session_factory=None) -> dict:
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        before = review_counts(db)
        plan = build_plan(db)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "before": before,
                  "records_to_update": len(plan["records"]),
                  "records_by_decision": dict(Counter(r["decision"] for r in plan["records"])),
                  "masters_to_set": sum(1 for r in plan["records"] if r["master_action"] == "SET_YEARS"),
                  "reviews_to_close": len(plan["reviews"]),
                  "reviews_by_decision": dict(Counter(r["decision"] for r in plan["reviews"])),
                  "leftovers": plan["leftovers"], "plan": plan}
        if apply:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
            result["after"] = review_counts(db)
        else:
            db.rollback()
            result["after_expected"] = {**before, "open_conflicts": before["open_conflicts"] - len(plan["reviews"]),
                                        "open_duration_reviews": before["open_duration_reviews"] - len(plan["reviews"]),
                                        "pending_review_total": before["pending_review_total"] - len(plan["reviews"])}
    return result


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
    print(f"mode={result['mode']} records_to_update={result['records_to_update']} {result['records_by_decision']} "
          f"masters_to_set={result['masters_to_set']} reviews_to_close={result['reviews_to_close']} "
          f"{result['reviews_by_decision']} leftovers={len(result['leftovers'])}")
    print("before:", json.dumps(result["before"], ensure_ascii=False))
    for item in result["plan"]["reviews"]:
        print(f"  close conflict={item['conflict_id']} master={item['master_id']} furas={item['furas_id']} "
              f"-> {item['status']} ({item['display_text']})")
    for item in result["leftovers"]:
        print(f"  LEFT OPEN conflict={item['conflict_id']} master={item['master_id']}: {item['reason']}")
    print("after:" if args.apply else "after (expected):",
          json.dumps(result.get("after") or result.get("after_expected"), ensure_ascii=False))
    if args.apply:
        print("applied:", json.dumps(result["applied"], ensure_ascii=False))
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
