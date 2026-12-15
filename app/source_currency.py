"""The ONE definition of a CURRENT source record (shared by archive, availability, deadline and status reconcile).

A source record may keep a Master open past its submission deadline only when it is CURRENT:
- its source is enabled and its latest successful sync is inside the source's sync window, and
- the record itself was seen inside that window (last_seen_at), and
- the record is not marked missing (missing_successful_checks below the source's confirmation threshold).

The sync window is SYNC_WINDOW_FACTOR times the source's polling interval. A stale record never overrides a passed
deadline: `source_open` (archive_rule) needs a current open record AND no current record that reports a passed
deadline. Reconcile does not re-derive the state of a record that is not current (it keeps the stored state).

Background: on 2026-12-04 11:00 UTC the hourly status reconcile re-derived source states from the raw status alone.
Stale Furas and Al-Ahsa records marked "Announced" or "متاحة" with no deadline turned 63 expired masters back into
available status; 10 of them became visible. Every surface must use these definitions, nothing else.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_

from .models import Source, SourceOpportunity

SYNC_WINDOW_FACTOR = 2
DEFAULT_POLLING_MINUTES = 60
POLLING_BUCKETS = (60, 360, 720, 1440)
DEFAULT_MISSING_THRESHOLD = 3


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def currency_moment() -> datetime:
    """THE clock of the source-currency window: the real current moment, in UTC.

    2026-12-09 fix: the window used to be anchored at noon UTC of the day a caller asked about. Before noon UTC a
    record seen ten minutes ago therefore looked stale, and a past-deadline Master dropped out of every list until
    noon (03:00–15:00 Riyadh). Deadlines still compare against the Riyadh calendar day; only the window's clock is
    the real moment. Every surface reads the window through archive_rule._rule_now, which calls this.
    """
    return datetime.now(timezone.utc)


def window_start(polling_minutes: int | None, now: datetime) -> datetime:
    """The earliest moment a sync or a sighting may have and still count as current."""
    return now - timedelta(minutes=SYNC_WINDOW_FACTOR * (polling_minutes or DEFAULT_POLLING_MINUTES))


def source_is_fresh(source: Source, now: datetime) -> bool:
    last = _utc(source.last_successful_sync)
    return bool(source.enabled) and last is not None and last >= window_start(source.polling_frequency_minutes, now)


def record_is_current(record: SourceOpportunity, source: Source | None, now: datetime) -> bool:
    """Python form of `current_record_clause` (one row, one source)."""
    if source is None or not source_is_fresh(source, now):
        return False
    seen = _utc(record.last_seen_at)
    if seen is None or seen < window_start(source.polling_frequency_minutes, now):
        return False
    threshold = max(1, int(source.missing_confirmation_threshold or DEFAULT_MISSING_THRESHOLD))
    return (record.missing_successful_checks or 0) < threshold


def current_record_clause(now: datetime):
    """SQL form: the SourceOpportunity row is current. Needs `Source` joined on SourceOpportunity.source_id.

    One clause per polling interval (cutoffs are computed here in Python, so the SQL needs no date arithmetic and
    works on SQLite and PostgreSQL alike). Any other polling value uses the default interval.
    """
    per_interval = []
    for polling in POLLING_BUCKETS:
        cutoff = window_start(polling, now)
        per_interval.append(and_(Source.polling_frequency_minutes == polling,
                                 Source.last_successful_sync >= cutoff, SourceOpportunity.last_seen_at >= cutoff))
    fallback = window_start(None, now)
    per_interval.append(and_(Source.polling_frequency_minutes.not_in(POLLING_BUCKETS),
                             Source.last_successful_sync >= fallback, SourceOpportunity.last_seen_at >= fallback))
    return and_(Source.enabled.is_(True), or_(*per_interval),
                or_(SourceOpportunity.missing_successful_checks.is_(None),
                    SourceOpportunity.missing_successful_checks < Source.missing_confirmation_threshold))
