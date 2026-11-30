"""Owner entity normalization for display and analysis (source values are never changed).

Only exact, evident aliases are mapped. There is no fuzzy matching. Empty owners are
shown as a single unspecified entity.
"""
from __future__ import annotations

from sqlalchemy import case, func

from .models import Opportunity

UNSPECIFIED_OWNER = "جهة غير محددة"
# raw value (stripped) -> canonical entity
CANONICAL_OWNER_ALIASES: dict[str, str] = {
    "أمانة الأحساء": "أمانة محافظة الأحساء",
    "أمانة محافظة الأحساء": "أمانة محافظة الأحساء",
}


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
