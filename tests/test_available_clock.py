"""One availability clock (2026-12-08): the UI count, the navigation badge, the exports and the scripts resolve
the same Riyadh day, so they can never disagree because one of them measured the source window at 'now'."""
from __future__ import annotations

import pytest
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects import sqlite

from app import availability
from app.archive_rule import archive_condition
from app.status_lifecycle import local_today

MOMENT = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)   # a fixed moment, so the two SQL builds in each test match


@pytest.fixture(autouse=True)
def _frozen_currency_clock(monkeypatch):
    from app import archive_rule, deadline_display, source_currency
    for module in (source_currency, archive_rule, deadline_display):
        monkeypatch.setattr(module, "currency_moment", lambda: MOMENT)


def _sql(condition) -> str:
    return str(condition.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))


def test_default_clock_is_the_riyadh_day():
    assert _sql(availability.available_condition()) == _sql(availability.available_condition(local_today()))


def test_review_condition_uses_the_same_day():
    assert _sql(availability.review_condition()) == _sql(availability.review_condition(local_today()))


def test_main_helper_uses_the_same_definition():
    import app.main as main
    assert _sql(main._available()) == _sql(availability.available_condition(local_today(), archive=archive_condition))


def test_explicit_day_is_respected():
    from datetime import date
    assert _sql(availability.available_condition(date(2026, 1, 1))) != _sql(availability.available_condition(date(2026, 6, 1)))
