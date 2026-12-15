"""Condition-based rules that close review items the platform's own rules already settle (2026-12-08).

Shared by scripts/resolve_stale_reviews.py (manual, dry-run first) and the strict post-sync resolver
(app/autonomous_review_resolution.py). See the script's docstring for groups A1/A2/A3/B/C.
Never changes a master field, visibility, availability or a booklet link; one AuditEvent per closed item.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select

from .archive_rule import CLOSED_STATUSES
from .availability import available_condition
from .entity_resolution import description_comparison_key
from .models import (AuditEvent, DuplicateCandidate, LocationReview, Opportunity, OpportunityConflict,
                     QualificationReview, Source, SourceOpportunity, SyncJob)
from .source_currency import record_is_current

RULE_VERSION = "resolve-stale-reviews-2026-12-08"
ACTOR = "SYSTEM:resolve_stale_reviews"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")
OPEN_STATUSES = frozenset({"متاحة", "منشورة", "AVAILABLE", "OPEN", "PUBLISHED"})
CLOSED = frozenset(CLOSED_STATUSES)


class SyncRunning(RuntimeError):
    pass


def review_counts(db) -> dict:
    """The same counts the nav badge (pending_review_total) is built from."""
    conflicts = db.scalar(select(func.count(OpportunityConflict.id)).where(OpportunityConflict.status == "OPEN")) or 0
    duplicates = db.scalar(select(func.count(DuplicateCandidate.id)).where(DuplicateCandidate.status == "PENDING")) or 0
    locations = db.scalar(select(func.count(LocationReview.id)).where(LocationReview.status == "PENDING")) or 0
    qualifications = db.scalar(select(func.count(QualificationReview.id)).where(QualificationReview.status == "PENDING")) or 0
    return {"open_conflicts": conflicts, "pending_duplicates": duplicates, "pending_locations": locations,
            "pending_qualifications": qualifications,
            "pending_review_total": conflicts + duplicates + locations + qualifications}


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}). "
                          "Run again when no sync is in progress.")


def _records(db, master_id: int, now: datetime) -> list[tuple[SourceOpportunity, bool]]:
    rows = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master_id)).all()
    return [(row, record_is_current(row, db.get(Source, row.source_id), now)) for row in rows]


def _valid_years(value) -> bool:
    try:
        years = float(value)
    except (TypeError, ValueError):
        return False
    return 0 < years <= 99


def classify(db, conflict: OpportunityConflict, master: Opportunity | None, available: bool,
             now: datetime) -> dict | None:
    """Return the group decision for one OPEN conflict, or None when no rule settles it (left for a human)."""
    if master is None or master.merged_into_id is not None:
        return None
    records = _records(db, master.id, now)
    current = [row for row, is_current in records if is_current]
    stale = [row for row, is_current in records if not is_current]
    evidence = {"master_id": master.id, "master_status": master.status, "master_available": available,
                "current_records": [r.id for r in current], "stale_records": [r.id for r in stale]}

    if (conflict.conflict_type == "FIELD_VALUE_CONFLICT" and conflict.field_name == "status" and not available
            and master.status in CLOSED and not any(r.canonical_status in OPEN_STATUSES for r in current)):
        return {"group": "A", "rule": "A1_STATUS_ON_CLOSED_MASTER", "status": "SUPERSEDED", "evidence": evidence}
    if not available and not current:
        return {"group": "A", "rule": "A2_UNLISTED_MASTER", "status": "SUPERSEDED", "evidence": evidence}
    if (conflict.conflict_type == "STANDARDIZATION_REVIEW" and conflict.field_name == "contract_duration_years"
            and _valid_years(master.contract_duration_years)):
        return {"group": "A", "rule": "A3_DURATION_ALREADY_STANDARDIZED", "status": "SUPERSEDED",
                "evidence": {**evidence, "master_contract_duration_years": master.contract_duration_years,
                             "conflicting_value": conflict.conflicting_value}}
    if (conflict.conflict_type == "FIELD_VALUE_CONFLICT" and conflict.field_name == "full_description"
            and master.full_description and conflict.conflicting_value
            and description_comparison_key(conflict.conflicting_value) == description_comparison_key(master.full_description)):
        return {"group": "B", "rule": "B_DESCRIPTION_EQUAL_AFTER_SUFFIX_NORMALIZER", "status": "SUPERSEDED",
                "evidence": evidence}
    if (conflict.conflict_type == "FIELD_VALUE_CONFLICT" and conflict.field_name == "status" and available
            and current and all(r.canonical_status == master.status for r in current)
            and any(r.canonical_status != master.status for r in stale)
            and any(r.id == conflict.source_record_id for r in current)):
        return {"group": "C", "rule": "C_STALE_SOURCE_IGNORED_BY_CURRENCY_RULE", "status": "RESOLVED_KEEP",
                "evidence": {**evidence, "stale_statuses": sorted({r.canonical_status or "" for r in stale
                                                                   if r.canonical_status != master.status})}}
    return None


def build_plan(db, now: datetime | None = None, *, source_id: int | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    query = select(OpportunityConflict).where(OpportunityConflict.status == "OPEN")
    if source_id is not None:
        query = query.where(OpportunityConflict.source_id == source_id)
    conflicts = db.scalars(query.order_by(OpportunityConflict.id)).all()
    master_ids = {c.opportunity_id for c in conflicts}
    available_ids = set(db.scalars(select(Opportunity.id).where(Opportunity.id.in_(master_ids), available_condition())).all()) \
        if master_ids else set()
    plan = []
    for conflict in conflicts:
        master = db.get(Opportunity, conflict.opportunity_id)
        decision = classify(db, conflict, master, conflict.opportunity_id in available_ids, now)
        if decision:
            plan.append({"conflict_id": conflict.id, "conflict_type": conflict.conflict_type, "field": conflict.field_name,
                         "selected_value": (conflict.selected_value or "")[:120],
                         "conflicting_value": (conflict.conflicting_value or "")[:120], **decision})
    return plan


def apply_plan(db, plan: list[dict], *, actor: str | None = None) -> int:
    now = datetime.now(timezone.utc)
    applied = 0
    for item in plan:
        conflict = db.get(OpportunityConflict, item["conflict_id"])
        if conflict is None or conflict.status != "OPEN":
            continue
        before = {"status": conflict.status, "field": conflict.field_name, "conflict_type": conflict.conflict_type,
                  "selected_value": conflict.selected_value, "conflicting_value": conflict.conflicting_value}
        conflict.status = item["status"]
        db.add(AuditEvent(user_id=None, event_type=f"REVIEW_STALE_{item['status']}", entity_type="opportunity_conflict",
                          entity_id=str(conflict.id), before_json=before,
                          # 2026-12-09: "decision" is what makes this a decision audit event; without it the
                          # closure read as an unaudited one (gate HUMAN_DECISION_WITHOUT_AUDIT).
                          after_json={"status": conflict.status, "decision": f"STALE_{item['status']}",
                                      "group": item["group"], "rule": item["rule"],
                                      "evidence": item["evidence"]},
                          request_metadata={"actor": actor or ACTOR, "actor_role": "system", "decision_kind": "RULE_BASED",
                                            "rule_version": RULE_VERSION, "review_audit_version": "1",
                                            "human_decision": False},
                          created_at=now))
        applied += 1
    return applied


