"""One clock for the source-currency window (2026-12-09).

The window used to be anchored at noon UTC of the Riyadh day. Before noon UTC a record synced ten minutes ago was
therefore stale, and a past-deadline Master that a current source still reports as open dropped out of every list.
These tests freeze the clock on both halves of the UTC day and check that every surface agrees.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import archive_rule, deadline_display, source_currency
from app.availability import available_condition
from app.archive_rule import archive_condition
from app.models import Base, Opportunity, Source, SourceOpportunity

MORNING = datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)     # 00:00–12:00 UTC
AFTERNOON = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)  # 12:00–24:00 UTC
PAST_DEADLINE = (date(2026, 12, 9) - timedelta(days=30)).isoformat()


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close(); engine.dispose()


def _world(db, *, synced_minutes_ago: int, seen_minutes_ago: int, now: datetime):
    """A past-deadline Master that one enabled source, synced recently, still reports as open."""
    source = Source(source_key="open-src", source_name_ar="م", organization_name="x", base_url="https://o.test",
                    opportunities_url="https://o.test/o", enabled=True, priority=1, polling_frequency_minutes=60,
                    last_successful_sync=now - timedelta(minutes=synced_minutes_ago))
    db.add(source); db.flush()
    master = Opportunity(canonical_id="PAST-OPEN", title_ar="ف", normalized_title="ف", sector="تجاري",
                         status="متاحة", submission_deadline=PAST_DEADLINE, primary_publication_platform="open-src",
                         first_seen_at=now, last_seen_at=now, last_updated_at=now, created_at=now, updated_at=now,
                         location_confidence_score=0.9, location_detection_method="fixture",
                         location_evidence="fixture", data_quality_score=0.8, manual_review_required=False)
    db.add(master); db.flush()
    db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id="PO-s",
                             source_title="ف", normalized_source_title="ف", source_url="https://o.test/po",
                             raw_data_json={}, raw_dates={}, standardized_data_json={}, raw_status="متاحة",
                             canonical_status="متاحة", first_seen_at=now,
                             last_seen_at=now - timedelta(minutes=seen_minutes_ago),
                             content_hash="0" * 64, parser_version="fixture"))
    db.commit()
    return master


def _freeze(monkeypatch, moment: datetime):
    monkeypatch.setattr(source_currency, "currency_moment", lambda: moment)
    monkeypatch.setattr(archive_rule, "currency_moment", lambda: moment)
    monkeypatch.setattr(deadline_display, "currency_moment", lambda: moment)


def _available(db, day: date) -> bool:
    return db.scalar(select(func.count()).select_from(Opportunity).where(
        Opportunity.canonical_id == "PAST-OPEN", available_condition(day, archive=archive_condition))) == 1


@pytest.mark.parametrize("moment", [MORNING, AFTERNOON], ids=["00-12-utc", "12-24-utc"])
def test_a_source_synced_ten_minutes_ago_is_current_on_both_halves_of_the_day(db, monkeypatch, moment):
    _freeze(monkeypatch, moment)
    _world(db, synced_minutes_ago=10, seen_minutes_ago=10, now=moment)
    assert _available(db, moment.date()), "a current source keeps the past-deadline Master open"


@pytest.mark.parametrize("moment", [MORNING, AFTERNOON], ids=["00-12-utc", "12-24-utc"])
def test_a_source_silent_for_three_hours_is_stale_on_both_halves_of_the_day(db, monkeypatch, moment):
    _freeze(monkeypatch, moment)
    _world(db, synced_minutes_ago=180, seen_minutes_ago=180, now=moment)
    assert not _available(db, moment.date()), "a stale record never keeps an expired Master open"


def test_the_window_does_not_depend_on_the_day_asked_about(db, monkeypatch):
    """Asking about yesterday must not move the window: the clock is the clock."""
    _freeze(monkeypatch, MORNING)
    _world(db, synced_minutes_ago=10, seen_minutes_ago=10, now=MORNING)
    assert _available(db, MORNING.date())
    assert archive_rule._rule_now(date(2026, 12, 8)) == MORNING


def test_every_surface_reads_the_same_helper():
    """No second clock: the currency rule, the archive rule and the display all call currency_moment."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "app"
    assert "currency_moment()" in (root / "archive_rule.py").read_text(encoding="utf-8")
    assert "currency_moment()" in (root / "deadline_display.py").read_text(encoding="utf-8")
    for name in ("archive_rule.py", "deadline_display.py", "deadline_reconcile.py", "availability.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "time(12, 0)" not in text, f"{name} still anchors the window at noon"
