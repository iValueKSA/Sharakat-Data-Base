"""Status filter groups: one label per group, one predicate per group (display rules only; stored codes unchanged).

- "متاحة" groups the available status plus promotional Masters whose status is unspecified ("غير محددة" and an
  empty/NULL status). The raw value "غير محددة" is a promotional opportunity, not a separate status.
- "تحتاج مراجعة" groups the UNKNOWN raw values (raw "حالة غير معروفة" and its English forms). These are not available
  and appear only in the admin/analyst list.
- Every other group is the canonical label of the raw value (منتهية، أزيلت من المصدر، ...).

Public users (and the default view) see only the groups that exist in the available set. Admin and analyst see the
grouped list in ADMIN_ORDER, each with its count, and only groups with a count above zero.
"""
from __future__ import annotations

from sqlalchemy import func, or_, select

from .availability import UNKNOWN_STATUSES
from .models import Opportunity
from .standardization import canonical_value

AVAILABLE = "متاحة"
REVIEW = "تحتاج مراجعة"
ADMIN_ORDER = (AVAILABLE, "منتهية", "أزيلت من المصدر", "لم تعد معروضة على منصة فرص", "محذوفة من المصدر", REVIEW)
PUBLIC_GROUPS = (AVAILABLE,)
UNSPECIFIED_RAW = ("غير محددة", "UNSPECIFIED", "Unspecified")
ADMIN_ONLY_GROUPS = frozenset(ADMIN_ORDER) - {AVAILABLE}


def group_of(raw) -> str:
    """The display group of one stored status value (None for an empty value)."""
    if raw is None or not str(raw).strip() or str(raw).strip() in UNSPECIFIED_RAW:
        return AVAILABLE
    if str(raw).strip() in UNKNOWN_STATUSES:
        return REVIEW
    label = canonical_value("status", raw)
    return AVAILABLE if label == AVAILABLE else label


def raw_values_for(db, group: str) -> tuple[list[str], bool]:
    """Stored values in the group, and whether NULL belongs to it."""
    distinct = [value for value in db.scalars(select(Opportunity.status).where(Opportunity.status.is_not(None))
                                              .distinct()).all()]
    raws = [value for value in distinct if group_of(value) == group]
    return raws, group == AVAILABLE


def group_condition(db, group: str):
    """SQL predicate for one display group."""
    raws, includes_null = raw_values_for(db, group)
    predicates = []
    if raws:
        predicates.append(Opportunity.status.in_(raws))
    if includes_null:
        predicates.append(Opportunity.status.is_(None))
    return or_(*predicates) if predicates else Opportunity.status.in_([])


def is_group(value: str) -> bool:
    return value in ADMIN_ORDER


def option_counts(db, *, admin: bool, available_condition) -> list[dict]:
    """Options with counts. Public: the available set only. Admin: every Master, grouped, count > 0 only."""
    if not admin:
        count = db.scalar(select(func.count(Opportunity.id)).where(
            Opportunity.merged_into_id.is_(None), available_condition)) or 0
        return [{"label": AVAILABLE, "count": int(count)}] if count else []
    rows = []
    for group in ADMIN_ORDER:
        count = db.scalar(select(func.count(Opportunity.id)).where(
            Opportunity.merged_into_id.is_(None), group_condition(db, group))) or 0
        if count:
            rows.append({"label": group, "count": int(count)})
    return rows
