"""Governed merge of explicit duplicate pairs, through the reversible merge path (app/merge.merge_candidate).

plan(): read-only preview of what each merge would change: the survivor, the records that move, the child rows that
move, the fields that would change on the survivor, the conflicts that would be queued, and the available count.
apply(): for each pair, creates the PENDING candidate if none exists, then merges it through merge_candidate, with one
audit event per pair. Idempotent: a pair already merged is skipped. Refuses while a sync is RUNNING or RETRYING, and
rolls back the whole batch if any pair fails.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .availability import available_condition
from .merge import MERGE_FIELDS, _field_rank, _same, merge_candidate
from .duplicate_candidate_finder import verify_pair
from .duplicate_review_admin import MERGE_ACTOR, audit_event, pair_candidates
from .models import (ChangeHistory, DuplicateCandidate, FieldProvenance, Opportunity, OpportunityConflict,
                     OpportunityDocument, Source, SourceOpportunity)
from .stale_review_rules import ensure_no_sync_running
from .status_lifecycle import local_today

SKIP_FIELDS = {"primary_publication_platform", "location_confidence_score", "location_detection_method",
               "location_evidence"}


def parse_pairs(tokens) -> list[tuple[int, int]]:
    """'survivor:loser' tokens, e.g. 691:858."""
    pairs = []
    for token in tokens:
        left, _, right = str(token).partition(":")
        if not left.isdigit() or not right.isdigit():
            raise ValueError(f"pair must be survivor:loser with numeric ids, got {token!r}")
        pairs.append((int(left), int(right)))
    return pairs


def plan(db, pairs, today=None) -> dict:
    today = today or local_today()
    displayed = set(db.scalars(select(Opportunity.id).where(
        Opportunity.merged_into_id.is_(None), available_condition(today))).all())
    entries, problems = [], []
    for survivor_id, loser_id in pairs:
        survivor, loser = db.get(Opportunity, survivor_id), db.get(Opportunity, loser_id)
        if survivor is None or loser is None or survivor_id == loser_id:
            problems.append({"pair": f"{survivor_id}:{loser_id}", "reason": "MASTER_MISSING_OR_SAME"}); continue
        if loser.merged_into_id is not None and loser.merged_into_id == survivor_id:
            entries.append({"pair": f"{survivor_id}:{loser_id}", "already_merged": True}); continue
        if survivor.merged_into_id or loser.merged_into_id:
            problems.append({"pair": f"{survivor_id}:{loser_id}", "reason": "A_MASTER_IS_ALREADY_MERGED"}); continue
        candidates = pair_candidates(db, survivor_id, loser_id)
        if any(c.status == "MERGED" for c in candidates):
            entries.append({"pair": f"{survivor_id}:{loser_id}", "already_merged": True}); continue
        if any(c.status == "REJECTED" for c in candidates):
            problems.append({"pair": f"{survivor_id}:{loser_id}", "reason": "REJECTED_BY_A_PERSON_OR_SYSTEM"}); continue
        # Same re-check for every pair, whether it came from the finder or was typed as an id (survivor = lower id).
        recheck = verify_pair(db, survivor_id, loser_id, today)
        if recheck:
            problems.append({"pair": f"{survivor_id}:{loser_id}", "reason": "RECHECK_FAILED: " + ", ".join(recheck)}); continue
        loser_records = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == loser_id)).all()
        survivor_sources = {r.source_id for r in db.scalars(select(SourceOpportunity).where(
            SourceOpportunity.master_opportunity_id == survivor_id)).all()}
        if not loser_records or not any(r.source_id not in survivor_sources for r in loser_records):
            problems.append({"pair": f"{survivor_id}:{loser_id}", "reason": "NO_CROSS_SOURCE_RECORD"}); continue
        field_changes, conflicts = [], []
        for field in MERGE_FIELDS:
            if field in SKIP_FIELDS:
                continue
            current, incoming = getattr(survivor, field), getattr(loser, field)
            if incoming is None or incoming == "" or _same(field, current, incoming):
                continue
            selected = incoming if current in (None, "") or _field_rank(db, loser_id, field) > _field_rank(db, survivor_id, field) else current
            if current not in (None, ""):
                conflicts.append(field)
            if selected != current:
                field_changes.append({"field": field, "from": current if current not in (None, "") else None, "to": selected})
        children = {
            "histories": len(db.scalars(select(ChangeHistory.id).where(ChangeHistory.opportunity_id == loser_id)).all()),
            "provenance": len(db.scalars(select(FieldProvenance.id).where(FieldProvenance.opportunity_id == loser_id)).all()),
            "conflicts": len(db.scalars(select(OpportunityConflict.id).where(OpportunityConflict.opportunity_id == loser_id)).all()),
            "documents": len(db.scalars(select(OpportunityDocument.id).where(OpportunityDocument.opportunity_id == loser_id)).all()),
        }
        source_keys = {r.id: db.get(Source, r.source_id).source_key for r in loser_records}
        entries.append({"pair": f"{survivor_id}:{loser_id}", "already_merged": False,
                        "survivor_title": survivor.title_ar, "loser_title": loser.title_ar,
                        "survivor_area": survivor.land_area_sqm, "loser_area": loser.land_area_sqm,
                        "records_move": [{"record_id": r.id, "source": source_keys[r.id]} for r in loser_records],
                        "child_rows_move": children, "field_changes": field_changes,
                        "conflicts_queued": conflicts,
                        "available_change": -1 if (survivor_id in displayed and loser_id in displayed) else 0,
                        "pending_candidate_exists": any(c.status == "PENDING" for c in candidates)})
    return {"today": today.isoformat(), "entries": entries, "problems": problems,
            "available_before": len(displayed),
            "available_after": len(displayed) + sum(e.get("available_change", 0) for e in entries)}


def apply(db, pairs, today=None, selection: str = "EXPLICIT_IDS") -> dict:
    """Merge the pairs. Any problem refuses the whole batch before a write.

    Survivor rule: the lower id stays; the higher id is merged into it. Recorded in each audit event with the selection.
    """
    ensure_no_sync_running(db)
    preview = plan(db, pairs, today)
    if preview["problems"]:
        raise ValueError(f"refused: {preview['problems']}")
    done = []
    now = datetime.now(timezone.utc)
    for entry in preview["entries"]:
        if entry.get("already_merged"):
            continue
        survivor_id, loser_id = (int(x) for x in entry["pair"].split(":"))
        candidate = next((c for c in pair_candidates(db, survivor_id, loser_id) if c.status == "PENDING"), None)
        if candidate is None:
            candidate = DuplicateCandidate(left_opportunity_id=survivor_id, right_opportunity_id=loser_id,
                                           confidence_score=1.0, status="PENDING", created_at=now,
                                           explanation_json={"rule": "GOVERNED_EXPLICIT_PAIR", "auto_merge_safe": False})
            db.add(candidate); db.flush()
        audit = merge_candidate(db, candidate, performed_by=MERGE_ACTOR)
        audit_event(db, "DUPLICATE_MERGED_GOVERNED", candidate.id, {"status": "PENDING"},
                    {"status": "MERGED", "merge_audit_id": audit.id, "survivor": survivor_id, "loser": loser_id,
                     "survivor_rule": "LOWER_ID", "selection": selection},
                    MERGE_ACTOR, "GOVERNED_EXPLICIT_PAIR_MERGE")
        done.append({"pair": entry["pair"], "merge_audit_id": audit.id})
    db.commit()
    return {"merged": done, "available_after": preview["available_after"]}
