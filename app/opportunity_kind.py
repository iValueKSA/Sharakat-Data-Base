"""Opportunity kind (Round B-4): decided by SOURCE first, then by deadline. One rule, two forms.

PER-SOURCE CONFIGURATION (the only place a source is classified):
- TENDER sources: their records are always "منافسة".
    furas, alahsa-opportunities, kfu
- PROMOTION sources: the authority's own investment-promotion listings.
    invest-saudi, ahda
- Any other source key is UNCLASSIFIED: its records are "قيد التحقق" until it is added here.

RULE, applied to each Master (its linked source records are considered together):
1. Any linked source is a TENDER source                       -> TENDER ("منافسة"). Tender wins.
2. No linked source, or any linked source is UNCLASSIFIED     -> UNCERTAIN ("قيد التحقق").
3. All linked sources are PROMOTION sources:
   a. a valid submission deadline is present                  -> TENDER (a dated submission window)
   b. no deadline and the status is explicitly closed/cancelled/awarded -> UNCERTAIN
   c. no deadline, status not closed                          -> OPEN ("فرصة ترويجية")

A TENDER without a deadline is still a tender: its card shows "الموعد غير محدد — قيد التحقق", never
"مفتوحة لإبداء الاهتمام".

Python (cards) and SQL (counts, filters) implement the same rule; tests check that they agree.
"""
from __future__ import annotations

import re

from sqlalchemy import and_, exists, func, not_, or_, select
from sqlalchemy.sql import ColumnElement

TENDER = "tender"
OPEN = "open"
UNCERTAIN = "uncertain"
KINDS = (TENDER, OPEN, UNCERTAIN)
KIND_LABELS = {TENDER: "منافسة", OPEN: "فرصة ترويجية", UNCERTAIN: "قيد التحقق"}
OPEN_NO_DEADLINE_TEXT = "مفتوحة لإبداء الاهتمام"
UNDATED_TEXT = "الموعد غير محدد"
UNVERIFIED_DEADLINE_TEXT = "الموعد غير محدد — قيد التحقق"

# --- the per-source configuration (source_key -> kind family)
TENDER_SOURCES = ("furas", "alahsa-opportunities", "kfu", "zatca-elan", "umm-al-qura-watchlist")
PROMOTION_SOURCES = ("invest-saudi", "ahda")
SOURCE_KIND_CONFIG = {**{key: "tender" for key in TENDER_SOURCES}, **{key: "promotion" for key in PROMOTION_SOURCES}}

CLOSED_STATUSES = ("منتهية", "منتهي", "ملغاة", "ملغي", "تمت الترسية", "تم الترسية", "أزيلت من المصدر",
                   "محذوفة من المصدر", "Deleted", "لم تعد معروضة على منصة فرص", "NOT_LISTED_AT_SOURCE",
                   "EXPIRED", "CANCELLED", "AWARDED", "REMOVED_FROM_SOURCE", "DELETED_FROM_SOURCE")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def has_valid_deadline(value) -> bool:
    return bool(value) and bool(_DATE.match(str(value)))


def kind_for(deadline, status, source_keys) -> str:
    """Python form of the rule (cards). `source_keys` are the linked sources' source_key values."""
    keys = list(source_keys)
    families = [SOURCE_KIND_CONFIG.get(key) for key in keys]
    if "tender" in families:
        return TENDER
    if not keys or None in families:
        return UNCERTAIN
    if has_valid_deadline(deadline):
        return TENDER
    if status in CLOSED_STATUSES:
        return UNCERTAIN
    return OPEN


def kind_condition(kind: str, Opportunity, SourceOpportunity, Source) -> ColumnElement:
    """SQL form of the rule. `kind` must be one of KINDS."""
    if kind not in KINDS:
        raise ValueError(kind)

    def linked(keys):
        return exists().where(SourceOpportunity.master_opportunity_id == Opportunity.id,
                              SourceOpportunity.source_id == Source.id, Source.source_key.in_(keys))

    deadline_valid = and_(Opportunity.submission_deadline.is_not(None),
                          Opportunity.submission_deadline.like("____-__-__%"))
    has_tender = linked(TENDER_SOURCES)
    has_promotion = linked(PROMOTION_SOURCES)
    has_any = exists().where(SourceOpportunity.master_opportunity_id == Opportunity.id)
    has_unclassified = exists().where(SourceOpportunity.master_opportunity_id == Opportunity.id,
                                      SourceOpportunity.source_id == Source.id,
                                      not_(Source.source_key.in_(TENDER_SOURCES + PROMOTION_SOURCES)))
    fully_classified = and_(has_any, not_(has_unclassified))
    closed = func.coalesce(Opportunity.status, "").in_(CLOSED_STATUSES)
    tender = or_(has_tender, and_(fully_classified, has_promotion, deadline_valid))
    open_ = and_(not_(tender), fully_classified, has_promotion, not_(deadline_valid), not_(closed))
    if kind == TENDER:
        return tender
    if kind == OPEN:
        return open_
    return and_(not_(tender), not_(open_))
