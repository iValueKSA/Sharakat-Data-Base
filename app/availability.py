"""The ONE definition of "available" (الفرص المتاحة) used by every surface.

A Master is available when it is in the current view (its deadline has not passed and its status is not closed,
see archive_rule) AND its status is not UNKNOWN. Promotional opportunities with an unspecified status ("غير محددة")
count. Masters whose status is UNKNOWN do not count: they appear only to admins in the review list
(`review_condition`). Owner decision, 2026-12-03.

Every count of available opportunities (overview, dashboard KPIs, PDF, Excel appendix, API, sidebar, source cards)
must use `available_condition` (SQL) or `is_available` (Python). Nothing else may re-derive the rule.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import and_, not_, or_

from .status_lifecycle import local_today
from .archive_rule import archive_condition
from .models import Opportunity

UNKNOWN_STATUSES = ("حالة غير معروفة", "UNKNOWN", "Unknown", "unknown")


def available_condition(today: date | None = None, archive=None):
    """SQL form: current view, excluding merged masters and UNKNOWN statuses. NULL status counts as available (not UNKNOWN).

    ONE clock for every caller (2026-12-08): when no day is given it is the Riyadh day from local_today(), and that
    day is passed explicitly to the archive rule, so the source-currency window is measured the same way everywhere
    (the UI count, the navigation badge, the exports and the scripts). `archive` lets the caller pass the archive
    function it is patched with (app.main passes its own name).
    """
    archive = archive or archive_condition
    today = today or local_today()
    current = archive("current", today)
    return and_(current,
                Opportunity.merged_into_id.is_(None),
                or_(Opportunity.status.is_(None), not_(Opportunity.status.in_(UNKNOWN_STATUSES))))


def review_condition(today: date | None = None):
    """SQL form: current view with UNKNOWN status. Admin-only review list ("تحتاج مراجعة")."""
    return and_(archive_condition("current", today or local_today()), Opportunity.status.in_(UNKNOWN_STATUSES))


def is_available(status: str | None, expired: bool) -> bool:
    """Python form. `expired` is the archive rule's verdict for the master (not in the current view when True)."""
    return not expired and (status is None or status not in UNKNOWN_STATUSES)
