"""Which deadline a Master's card and detail show (display only; nothing stored changes).

A Master keeps the deadline a source once reported. When every source that still lists the opportunity
(a CURRENT source record, see app/source_currency.py) reports no deadline, and the Master's deadline is
supplied only by source records that are no longer current, that deadline is stale evidence: the card
shows "الموعد غير محدد" instead of a date that the live listing no longer carries.

Availability, kind and archive buckets are unchanged: they keep using the stored deadline and the
archive rule (app/archive_rule.py). Health check 2026-12-08: a Master showed "آخر موعد 2026-11-16" next
to "متاحة" because a removed Al-Ahsa record supplied the date while the current Furas record had none.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from .source_currency import currency_moment, record_is_current


def _raw_deadline_day(record) -> str:
    dates = record.raw_dates if isinstance(record.raw_dates, dict) else {}
    value = dates.get("deadline")
    return str(value).strip()[:10] if value not in (None, "") else ""


def display_deadline(deadline: str | None, records: Iterable, now: datetime | None = None) -> str | None:
    """The deadline to display for a Master with this stored `deadline` and these source records."""
    if not deadline:
        return deadline
    now = now or currency_moment()          # the one currency clock (app/source_currency.py)
    records = list(records)
    current = [record for record in records if record_is_current(record, record.source, now)]
    if not current or any(_raw_deadline_day(record) for record in current):
        # No current evidence at all, or a current source states a deadline: show the stored value.
        return deadline
    day = str(deadline).strip()[:10]
    stale_suppliers = [record for record in records if record not in current and _raw_deadline_day(record) == day]
    return None if stale_suppliers else deadline
