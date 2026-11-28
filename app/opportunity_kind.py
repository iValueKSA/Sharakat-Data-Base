"""Opportunity kind (Round B-3): one rule, two forms (Python for cards, SQL for counts and filters).

Rule (applied to each Master, in this order):
1. A valid submission deadline is present  -> TENDER  ("منافسة").
2. No deadline, the Master status is active, and it is linked to a promotion-type source
   (structured or national opportunity platform)  -> OPEN ("فرصة مفتوحة لإبداء الاهتمام").
3. Anything else  -> UNCERTAIN ("قيد التحقق"). An uncertain record is never shown as open.

Promotion-type source types (see app/service.py DEFAULT_SOURCES):
- structured_opportunity_platform: Furas
- national_opportunity_platform: Invest Saudi
Other source types (local platform, announcement-driven, unstructured publisher, ...) do not
establish an open-promotion kind by themselves.
"""
from __future__ import annotations

import re

from sqlalchemy import and_, exists, not_, select
from sqlalchemy.sql import ColumnElement

TENDER = "tender"
OPEN = "open"
UNCERTAIN = "uncertain"
KINDS = (TENDER, OPEN, UNCERTAIN)
KIND_LABELS = {TENDER: "منافسة", OPEN: "فرصة مفتوحة", UNCERTAIN: "قيد التحقق"}
OPEN_NO_DEADLINE_TEXT = "مفتوحة لإبداء الاهتمام"
UNCERTAIN_DEADLINE_TEXT = "الموعد غير محدد — قيد التحقق"
PROMOTION_SOURCE_TYPES = ("structured_opportunity_platform", "national_opportunity_platform")
ACTIVE_STATUSES = ("متاحة", "Announced", "ANNOUNCED", "PUBLISHED", "AVAILABLE", "ACTIVE", "منشورة")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def has_valid_deadline(value) -> bool:
    return bool(value) and bool(_DATE.match(str(value)))


def kind_for(deadline, status, source_types) -> str:
    """Python form of the rule (used for each card)."""
    if has_valid_deadline(deadline):
        return TENDER
    if status in ACTIVE_STATUSES and any(source_type in PROMOTION_SOURCE_TYPES for source_type in source_types):
        return OPEN
    return UNCERTAIN


def kind_condition(kind: str, Opportunity, SourceOpportunity, Source) -> ColumnElement:
    """SQL form of the rule. `kind` must be one of KINDS."""
    if kind not in KINDS:
        raise ValueError(kind)
    deadline_valid = and_(Opportunity.submission_deadline.is_not(None),
                          Opportunity.submission_deadline.like("____-__-__%"))
    promotion_link = exists().where(
        SourceOpportunity.master_opportunity_id == Opportunity.id,
        SourceOpportunity.source_id == Source.id,
        Source.source_type.in_(PROMOTION_SOURCE_TYPES))
    open_condition = and_(not_(deadline_valid), Opportunity.status.in_(ACTIVE_STATUSES), promotion_link)
    if kind == TENDER:
        return deadline_valid
    if kind == OPEN:
        return open_condition
    return and_(not_(deadline_valid), not_(open_condition))
