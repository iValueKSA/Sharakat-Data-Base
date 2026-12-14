"""Finds likely cross-source duplicate pairs among the available masters (read-only).

Used by scripts/find_cross_source_duplicates.py (listing) and scripts/create_pending_duplicate_candidates.py (review rows).
A pair is listed only when both masters are available and not merged, both areas are at least 10 m² and equal within 1%,
the records come from more than one source between them, and the titles are identical or similar (>= 0.95) after the
Furas taxonomy suffix is removed. Towns are rejected only when both are present and different. Nothing here writes.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select

from .area_rules import MIN_AREA_SQM, TITLE_MATCH, title_key
from .availability import available_condition
from .entity_resolution import _title_similarity
from .lot_numbers import lot_numbers_conflict
from .models import DuplicateCandidate, Opportunity, Source, SourceOpportunity
from .status_lifecycle import local_today

AREA_WINDOW = 0.01


@dataclass
class Pair:
    left: Opportunity          # the lower id: the survivor when merged
    right: Opportunity
    confidence: str            # HIGH (identical title, equal area, town equal or missing) or MEDIUM
    similarity: float
    area_gap_pct: float
    reason: str
    left_sources: tuple
    right_sources: tuple
    existing: str              # status of an existing candidate for the pair, or "NONE"


def find_pairs(db, today=None) -> dict:
    today = today or local_today()
    masters = db.scalars(select(Opportunity).where(
        Opportunity.merged_into_id.is_(None), available_condition(today))).all()
    sources_of: dict[int, set[str]] = {m.id: set() for m in masters}
    for master_id, key in db.execute(select(SourceOpportunity.master_opportunity_id, Source.source_key)
                                     .join(Source, Source.id == SourceOpportunity.source_id)
                                     .where(SourceOpportunity.master_opportunity_id.is_not(None))).all():
        if master_id in sources_of:
            sources_of[master_id].add(key)
    candidates: dict[frozenset, str] = {}
    for row in db.scalars(select(DuplicateCandidate)).all():
        candidates[frozenset((row.left_opportunity_id, row.right_opportunity_id))] = row.status

    usable = sorted([m for m in masters if m.land_area_sqm and m.land_area_sqm >= MIN_AREA_SQM],
                    key=lambda m: (m.land_area_sqm, m.id))
    keys = {m.id: title_key(m.title_ar) for m in usable}
    pairs: list[Pair] = []
    rejected: list[tuple[int, int]] = []
    lot_mismatch: list[tuple[int, int]] = []
    for i, first in enumerate(usable):
        for second in usable[i + 1:]:
            if (second.land_area_sqm - first.land_area_sqm) / second.land_area_sqm > AREA_WINDOW:
                break
            left, right = sorted((first, second), key=lambda m: m.id)
            if len(sources_of[left.id] | sources_of[right.id]) < 2:
                continue
            similarity = 1.0 if keys[left.id] == keys[right.id] else _title_similarity(keys[left.id], keys[right.id])
            if similarity < TITLE_MATCH:
                continue
            town_a, town_b = (left.city or "").strip(), (right.city or "").strip()
            if town_a and town_b and town_a != town_b:
                continue
            if lot_numbers_conflict(left.title_ar, right.title_ar):
                lot_mismatch.append((left.id, right.id))   # different lots or units with the same area: not a candidate
                continue
            existing = candidates.get(frozenset((left.id, right.id)), "NONE")
            if existing == "REJECTED":
                rejected.append((left.id, right.id))
                continue
            gap = abs(left.land_area_sqm - right.land_area_sqm) / right.land_area_sqm * 100
            high = similarity == 1.0 and gap == 0 and (not town_a or not town_b or town_a == town_b)
            reason = (f"title {'identical' if similarity == 1.0 else f'similarity {similarity:.3f}'} after removing the "
                      f"Furas taxonomy suffix; area {'equal' if gap == 0 else f'differs {gap:.2f}%'}; "
                      f"town {'equal' if town_a and town_b else 'not compared (one side empty)'}; "
                      f"sources {sorted(sources_of[left.id])} / {sorted(sources_of[right.id])}")
            pairs.append(Pair(left=left, right=right, confidence="HIGH" if high else "MEDIUM", similarity=similarity,
                              area_gap_pct=gap, reason=reason, left_sources=tuple(sorted(sources_of[left.id])),
                              right_sources=tuple(sorted(sources_of[right.id])), existing=existing))
    return {"today": today.isoformat(), "available": len(masters), "usable": len(usable), "pairs": pairs,
            "rejected": rejected, "lot_mismatch": lot_mismatch}


def _source_keys(db, master_id: int) -> set[str]:
    return set(db.scalars(select(Source.source_key).join(SourceOpportunity, SourceOpportunity.source_id == Source.id)
                          .where(SourceOpportunity.master_opportunity_id == master_id)).all())


def verify_pair(db, survivor_id: int, loser_id: int, today=None) -> list[str]:
    """Re-check one pair on the database it runs on. Returns the reasons it fails; an empty list means it passes.

    Used for every merge, whether the pair came from the finder or was typed as an id: the same rules, the same
    reasons. The survivor is the lower id. Nothing here writes.
    """
    today = today or local_today()
    reasons: list[str] = []
    if survivor_id >= loser_id:
        reasons.append("SURVIVOR_MUST_BE_LOWER_ID")
    left, right = db.get(Opportunity, survivor_id), db.get(Opportunity, loser_id)
    if left is None or right is None:
        return reasons + ["MASTER_MISSING"]
    if left.merged_into_id or right.merged_into_id:
        return reasons + ["A_MASTER_IS_MERGED"]
    available = set(db.scalars(select(Opportunity.id).where(
        Opportunity.id.in_([left.id, right.id]), available_condition(today))).all())
    if available != {left.id, right.id}:
        reasons.append("NOT_AVAILABLE")
    if not left.land_area_sqm or not right.land_area_sqm or min(left.land_area_sqm, right.land_area_sqm) < MIN_AREA_SQM:
        reasons.append("AREA_MISSING_OR_UNDER_MINIMUM")
    else:
        gap = abs(left.land_area_sqm - right.land_area_sqm) / max(left.land_area_sqm, right.land_area_sqm)
        if gap > AREA_WINDOW:
            reasons.append(f"AREA_DIFFERS_{gap * 100:.2f}_PCT")
    left_sources, right_sources = _source_keys(db, left.id), _source_keys(db, right.id)
    if not (left_sources ^ right_sources):
        reasons.append("NOT_CROSS_SOURCE")
    left_key, right_key = title_key(left.title_ar), title_key(right.title_ar)
    if left_key != right_key and _title_similarity(left_key, right_key) < TITLE_MATCH:
        reasons.append("TITLE_MISMATCH")
    town_a, town_b = (left.city or "").strip(), (right.city or "").strip()
    if town_a and town_b and town_a != town_b:
        reasons.append("TOWN_DIFFERS")
    if lot_numbers_conflict(left.title_ar, right.title_ar):
        reasons.append("LOT_OR_UNIT_NUMBERS_DIFFER")
    return reasons


def select_pairs(db, confidence: str = "HIGH", today=None) -> list[tuple[int, int]]:
    """Pairs chosen by condition on this database: the finder's pairs at the given confidence, survivor = lower id."""
    if confidence != "HIGH":
        raise ValueError("only HIGH pairs can be selected for a merge")
    found = find_pairs(db, today)
    return [(p.left.id, p.right.id) for p in found["pairs"] if p.confidence == confidence]
