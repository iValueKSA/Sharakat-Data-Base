"""Display-only archive rule for Master Opportunities (nothing is deleted or changed in the DB).

Buckets, evaluated on the Riyadh calendar day:
- current  ("الفرص المتاحة"): the submission deadline has not passed and the status is not closed.
           A Master without a deadline stays current unless its status is closed.
- recent   ("منتهية حديثاً (حتى 30 يوماً)"): expired, but not more than 30 days ago.
- archive  ("الأرشيف (أكثر من 30 يوماً)"): the deadline passed more than 30 days ago, OR the status is
           closed/cancelled/awarded and the last status change happened more than 30 days ago.

The last status change is the latest `status` row in opportunity_change_history; a Master that has
never changed status since it was first seen uses first_seen_at (it was already closed by then).
Public and viewer requests always get `current`; admin/analyst may ask for `recent` or `archive`.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import and_, func, not_, or_, select

from .models import ChangeHistory, Opportunity, Source, SourceOpportunity
from .source_currency import current_record_clause, currency_moment
from .status_lifecycle import SAUDI_TZ, local_today
from .deadline_distribution import ACTIVE_OPPORTUNITY_STATUSES

# A source record whose canonical status is one of these explicitly says the opportunity is open.
OPEN_SOURCE_STATUSES = tuple(status for status in ACTIVE_OPPORTUNITY_STATUSES)

ARCHIVE_DAYS = 30
ARCHIVE_VIEWS = ("current", "recent", "archive")
ARCHIVE_VIEW_LABELS = {
    "current": "الفرص المتاحة",
    "recent": "منتهية حديثاً (حتى 30 يوماً)",
    "archive": "الأرشيف (أكثر من 30 يوماً)",
}
ARCHIVE_PRIVILEGED_ROLES = frozenset({"admin", "analyst"})
CLOSED_STATUSES = ("منتهية", "منتهي", "ملغاة", "ملغي", "تمت الترسية", "تم الترسية", "مغلقة", "مغلق",
                   "محذوفة من المصدر", "Deleted", "DELETED", "لم تعد معروضة على منصة فرص", "NOT_LISTED_AT_SOURCE",
                   "أزيلت من المصدر", "REMOVED_FROM_SOURCE", "EXPIRED", "CLOSED", "CANCELLED", "AWARDED",
                   "DELETED_FROM_SOURCE")


def resolve_archive_view(role: str | None, requested: str | None) -> str:
    """Public/viewer requests are always limited to current opportunities."""
    if role not in ARCHIVE_PRIVILEGED_ROLES:
        return "current"
    value = (requested or "current").strip().lower()
    if value not in ARCHIVE_VIEWS:
        raise ValueError(value)
    return value


def _cutoffs(today: date | None):
    as_of = today or local_today()
    archive_day = as_of - timedelta(days=ARCHIVE_DAYS)
    # A status change before the start (Riyadh time) of the day 30 days ago is "more than 30 days".
    archive_moment = datetime.combine(archive_day, time.min, SAUDI_TZ).astimezone(timezone.utc)
    return as_of.isoformat(), archive_day.isoformat(), archive_moment


def _rule_now(today: date | None = None) -> datetime:
    """The moment the source-currency window is measured from: the real current moment.

    `today` is accepted for callers that pass their Riyadh day, but it does NOT move the window: the deadline
    comparison uses that day, the currency window uses the clock (app/source_currency.currency_moment).
    """
    return currency_moment()


def _deadline_day():
    return func.substr(Opportunity.submission_deadline, 1, 10)


def _reliable_deadline():
    """A canonical, calendar-shaped YYYY-MM-DD deadline. Anything else is "الموعد غير محدد" (no reliable deadline)."""
    return and_(Opportunity.submission_deadline.is_not(None),
                Opportunity.submission_deadline.like("____-__-__%"),
                func.substr(Opportunity.submission_deadline, 6, 2).between("01", "12"),
                func.substr(Opportunity.submission_deadline, 9, 2).between("01", "31"))


def _current_records(now: datetime):
    """Correlated subquery over the CURRENT source records of this master (see app/source_currency.py)."""
    return (select(SourceOpportunity.id)
            .join(Source, Source.id == SourceOpportunity.source_id)
            .where(SourceOpportunity.master_opportunity_id == Opportunity.id, current_record_clause(now)))


def _source_says_open(today_iso: str, now: datetime):
    """A CURRENT source record for this master reports an open status with no deadline or a deadline not passed,
    AND no CURRENT source record reports a passed deadline.

    A stale record (not seen in its source's latest sync window, or marked missing) never keeps a master open,
    and never overrides a passed deadline. A current record with no deadline at all is taken at its word.
    """
    raw_deadline = SourceOpportunity.raw_dates["deadline"].as_string()
    source_not_passed = or_(raw_deadline.is_(None), raw_deadline == "",
                            func.substr(raw_deadline, 1, 10) >= today_iso)
    deadline_passed = and_(raw_deadline.is_not(None), raw_deadline != "", func.substr(raw_deadline, 1, 10) < today_iso)
    open_now = _current_records(now).where(SourceOpportunity.canonical_status.in_(OPEN_SOURCE_STATUSES),
                                           source_not_passed).correlate(Opportunity).exists()
    passed_now = _current_records(now).where(deadline_passed).correlate(Opportunity).exists()
    return and_(open_now, not_(passed_now))


def archive_parts(today: date | None = None):
    today_iso, archive_iso, archive_moment = _cutoffs(today)
    has_deadline = _reliable_deadline()
    # A passed deadline counts as expired unless an enabled source explicitly says the opportunity is open.
    source_open = _source_says_open(today_iso, _rule_now(today))
    deadline_passed = and_(has_deadline, _deadline_day() < today_iso, not_(source_open))
    deadline_archived = and_(has_deadline, _deadline_day() < archive_iso, not_(source_open))
    closed = func.coalesce(Opportunity.status, "").in_(CLOSED_STATUSES)
    last_status_change = (select(func.max(ChangeHistory.detected_at))
                          .where(ChangeHistory.opportunity_id == Opportunity.id,
                                 ChangeHistory.changed_field == "status")
                          .correlate(Opportunity).scalar_subquery())
    # Fallback chain when no status-change history exists: (1) the submission deadline,
    # (2) a source-reported closing date (not yet used: raw_dates keys are unverified),
    # (3) the first-seen date.
    without_history = or_(and_(has_deadline, _deadline_day() < archive_iso),
                          and_(not_(has_deadline), Opportunity.first_seen_at < archive_moment))
    closed_archived = and_(closed, or_(and_(last_status_change.is_not(None), last_status_change < archive_moment),
                                       and_(last_status_change.is_(None), without_history)))
    expired = or_(deadline_passed, closed)
    archived = or_(deadline_archived, closed_archived)
    return expired, archived


def archive_condition(view: str, today: date | None = None):
    expired, archived = archive_parts(today)
    if view == "current":
        return not_(expired)
    if view == "recent":
        return and_(expired, not_(archived))
    if view == "archive":
        return archived
    raise ValueError(view)
