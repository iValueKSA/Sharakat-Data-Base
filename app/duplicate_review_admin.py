"""Duplicate review commands: reopen system-closed candidates, and create PENDING candidates for human review.

Rules shared by the commands (every write is audited, nothing is deleted, a re-run changes nothing):
- A candidate is "closed by the system" when its last decision audit has no user (the post-sync resolver).
  Only those are reopened. A human decision (a user on the audit row) is never changed.
- A pair that already has any candidate row is never proposed again (its status is the decision).
- Refuses while any sync job is RUNNING or RETRYING (app/stale_review_rules.ensure_no_sync_running).
Dry run is the default in the scripts; apply is the only path that writes.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .models import AuditEvent, DuplicateCandidate, Opportunity
from .stale_review_rules import ensure_no_sync_running

RULE = "DUPLICATE_REVIEW_ADMIN_V1"
DECISION_EVENTS = ("REVIEW_DUPLICATE_REJECTED", "REVIEW_DUPLICATE_MERGED", "REVIEW_DUPLICATE_UNDONE")
REOPEN_ACTOR = "SYSTEM:reopen_system_closed_duplicates"
PENDING_ACTOR = "SYSTEM:create_pending_duplicate_candidates"
MERGE_ACTOR = "CLI:governed_duplicate_merge"


def audit_event(db, event_type: str, candidate_id: int, before: dict, after: dict, actor: str, decision_kind: str) -> None:
    db.add(AuditEvent(user_id=None, event_type=event_type, entity_type="duplicate_candidate", entity_id=str(candidate_id),
                      before_json=before, after_json=after,
                      request_metadata={"actor": actor, "actor_role": "system", "decision_kind": decision_kind,
                                        "rule_version": RULE},
                      created_at=datetime.now(timezone.utc)))


def decision_origin(db, candidate_id: int) -> dict | None:
    """The last decision recorded for a candidate, with whether a person made it."""
    row = db.scalars(select(AuditEvent).where(
        AuditEvent.entity_type == "duplicate_candidate", AuditEvent.entity_id == str(candidate_id),
        AuditEvent.event_type.in_(DECISION_EVENTS)).order_by(AuditEvent.id.desc())).first()
    if row is None:
        return None
    meta = row.request_metadata or {}
    return {"audit_id": row.id, "event_type": row.event_type, "user_id": row.user_id, "actor": meta.get("actor"),
            "decision_kind": meta.get("decision_kind"), "human": row.user_id is not None or meta.get("actor_role") != "system",
            "at": row.created_at.isoformat() if row.created_at else None}


def pair_candidates(db, left_id: int, right_id: int):
    return db.scalars(select(DuplicateCandidate).where(
        ((DuplicateCandidate.left_opportunity_id == left_id) & (DuplicateCandidate.right_opportunity_id == right_id))
        | ((DuplicateCandidate.left_opportunity_id == right_id) & (DuplicateCandidate.right_opportunity_id == left_id))
    ).order_by(DuplicateCandidate.id)).all()


def reopen_plan(db, candidate_ids) -> dict:
    entries, skipped = [], []
    for candidate_id in candidate_ids:
        row = db.get(DuplicateCandidate, candidate_id)
        if row is None:
            skipped.append((candidate_id, "NOT_FOUND")); continue
        if row.status == "PENDING":
            skipped.append((candidate_id, "ALREADY_PENDING")); continue
        if row.status != "REJECTED":
            skipped.append((candidate_id, f"STATUS_{row.status}")); continue
        origin = decision_origin(db, candidate_id)
        if origin is None:
            skipped.append((candidate_id, "NO_DECISION_AUDIT")); continue
        if origin["human"]:
            skipped.append((candidate_id, "HUMAN_DECISION")); continue
        if origin["decision_kind"] not in ("AUTONOMOUS", None) or origin["actor"] != "SYSTEM":
            skipped.append((candidate_id, "UNKNOWN_ORIGIN")); continue
        entries.append({"candidate_id": row.id, "left": row.left_opportunity_id, "right": row.right_opportunity_id,
                        "origin_audit_id": origin["audit_id"], "origin_actor": origin["actor"], "origin_at": origin["at"]})
    return {"entries": entries, "skipped": skipped}


def apply_reopen(db, plan: dict) -> int:
    ensure_no_sync_running(db)
    reopened = 0
    for entry in plan["entries"]:
        row = db.get(DuplicateCandidate, entry["candidate_id"])
        if row is None or row.status != "REJECTED":
            continue                                  # idempotent: a re-run finds it pending or changed
        row.status = "PENDING"
        audit_event(db, "DUPLICATE_CANDIDATE_REOPENED", row.id, {"status": "REJECTED"},
                    {"status": "PENDING", "reopened_from_audit_id": entry["origin_audit_id"],
                     "reason": "CLOSED_BY_SYSTEM_NOT_A_HUMAN_DECISION"}, REOPEN_ACTOR, "REOPEN_FOR_HUMAN_REVIEW")
        reopened += 1
    db.commit()
    return reopened


def pending_plan(db, pairs) -> dict:
    """pairs: Pair objects from find_pairs. A pair with any candidate row is skipped (its status is a decision)."""
    entries, skipped = [], []
    for pair in pairs:
        existing = pair_candidates(db, pair.left.id, pair.right.id)
        if existing:
            skipped.append(((pair.left.id, pair.right.id), "EXISTING_" + "_".join(sorted({c.status for c in existing}))))
            continue
        entries.append({"survivor": pair.left.id, "loser": pair.right.id, "confidence": pair.confidence,
                        "similarity": round(pair.similarity, 4), "area_gap_pct": round(pair.area_gap_pct, 3),
                        "reason": pair.reason})
    return {"entries": entries, "skipped": skipped}


def apply_pending(db, plan: dict) -> int:
    ensure_no_sync_running(db)
    created = 0
    for entry in plan["entries"]:
        if pair_candidates(db, entry["survivor"], entry["loser"]):
            continue                                  # idempotent: created by an earlier run or decided since the plan
        row = DuplicateCandidate(left_opportunity_id=entry["survivor"], right_opportunity_id=entry["loser"],
                                 confidence_score=entry["similarity"], status="PENDING",
                                 created_at=datetime.now(timezone.utc),
                                 explanation_json={"positive_evidence": [entry["reason"]], "contradicting_evidence": [],
                                                   "features": {"title_similarity": entry["similarity"],
                                                                "area_difference_percentage": entry["area_gap_pct"]},
                                                   "auto_merge_safe": False, "rule": RULE, "confidence": entry["confidence"]})
        db.add(row); db.flush()
        audit_event(db, "DUPLICATE_CANDIDATE_CREATED_FOR_REVIEW", row.id, {}, {"status": "PENDING",
                    "left": entry["survivor"], "right": entry["loser"], "confidence": entry["confidence"],
                    "reason": entry["reason"]}, PENDING_ACTOR, "CREATE_PENDING_FOR_HUMAN_REVIEW")
        created += 1
    db.commit()
    return created


def condition_reopen_plan(db) -> dict:
    """Every REJECTED candidate, judged by the condition: reopened only when the last decision is the system's
    (no user, actor SYSTEM, AUTONOMOUS) AND the pair passes the same checks as a merge (app/duplicate_candidate_finder
    verify_pair: cross-source, core titles match, areas within 1%, no lot or unit conflict, both available and unmerged).
    A closure that fails a check stays REJECTED and is listed with the failing check. A human decision is never reopened.
    No id list is used, so the same rule runs on live."""
    from .duplicate_candidate_finder import verify_pair
    ids = db.scalars(select(DuplicateCandidate.id).where(DuplicateCandidate.status == "REJECTED")
                     .order_by(DuplicateCandidate.id)).all()
    plan = reopen_plan(db, ids)
    kept, failed = [], []
    for entry in plan["entries"]:
        low, high = sorted((entry["left"], entry["right"]))
        reasons = verify_pair(db, low, high)
        if reasons:
            failed.append((entry["candidate_id"], f"{low}/{high}", reasons))
        else:
            kept.append(entry)
    plan["entries"] = kept
    plan["failed_checks"] = failed
    plan["skipped"] = plan["skipped"] + [(cid, "FAILS_CHECK: " + ", ".join(reasons)) for cid, _, reasons in failed]
    return plan
