"""Owner entity normalization for display and analysis (source values are never changed).

Only exact, evident aliases are mapped. There is no fuzzy matching. Empty owners are
shown as a single unspecified entity.
"""
from __future__ import annotations

from sqlalchemy import case, func

from .models import Opportunity

UNSPECIFIED_OWNER = "جهة غير محددة"
# Owner decision 2026-12-08: the canonical name of the municipality is "أمانة الأحساء". Every evident spelling of it
# maps to that one entity, in the stored master projection (app/service.py) and in every display, filter and export.
CANONICAL_MUNICIPALITY_OWNER = "أمانة الأحساء"
# raw value (stripped) -> canonical entity
CANONICAL_OWNER_ALIASES: dict[str, str] = {
    "أمانة الأحساء": CANONICAL_MUNICIPALITY_OWNER,
    "أمانة محافظة الأحساء": CANONICAL_MUNICIPALITY_OWNER,
    "أمانة الاحساء": CANONICAL_MUNICIPALITY_OWNER,
    "أمانة محافظة الاحساء": CANONICAL_MUNICIPALITY_OWNER,
    "امانة الاحساء": CANONICAL_MUNICIPALITY_OWNER,
    "امانة محافظة الاحساء": CANONICAL_MUNICIPALITY_OWNER,
}


def is_alias_of_canonical(value) -> bool:
    """True when `value` is a known spelling that is not itself the canonical name of its entity."""
    key = str(value or "").strip()
    canonical = CANONICAL_OWNER_ALIASES.get(key)
    return canonical is not None and canonical != key


def canonical_owner_name(value) -> str:
    key = str(value or "").strip()
    if not key:
        return UNSPECIFIED_OWNER
    return CANONICAL_OWNER_ALIASES.get(key, key)


def _owner_entity_expression():
    stripped = func.trim(Opportunity.opportunity_owner)
    whens = [(stripped.in_(list(CANONICAL_OWNER_ALIASES)), case(*[(stripped == raw, canonical) for raw, canonical in CANONICAL_OWNER_ALIASES.items()]))]
    whens.append((func.coalesce(stripped, "") == "", UNSPECIFIED_OWNER))
    return case(*whens, else_=stripped)


OWNER_ENTITY = _owner_entity_expression()
