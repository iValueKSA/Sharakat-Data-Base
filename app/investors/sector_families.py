"""Sector families for investor matching (2026-12-12).

The official sector list has overlapping values. Matching treats the values of one family as the same area of
activity, so an investor who picks one member also sees opportunities tagged with another member of that family.

  * Only the families below are linked. Any other pair of sectors is unrelated and never matches.
  * Data is NOT changed: each opportunity keeps its official sector value, and the reason says which value it has.
  * "أخرى" (other) is handled by the matching engine as before, not here.

To change a family, edit FAMILIES only. A test checks that every member is an official sector label.
"""
from __future__ import annotations

FAMILIES: tuple[frozenset[str], ...] = (
    # Agriculture and the environment: the combined official value sits with both of its parts.
    frozenset({"الزراعة", "البيئة", "البيئة والمياه والزراعة"}),
    # Logistics: the short label and the transport-plus-logistics label.
    frozenset({"الخدمات اللوجستية", "النقل والخدمات اللوجستية"}),
)


def family_of(sector: str | None) -> frozenset[str] | None:
    if not sector:
        return None
    for family in FAMILIES:
        if sector in family:
            return family
    return None


def family_choice(sector: str | None, chosen: set[str]) -> str | None:
    """The investor's chosen sector that this opportunity's sector belongs to through a family, or None.

    An exact match is not a family match: the caller checks exact equality first.
    """
    family = family_of(sector)
    if family is None:
        return None
    for label in sorted(chosen):
        if label in family and label != sector:
            return label
    return None
