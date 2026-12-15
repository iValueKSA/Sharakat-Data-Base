"""Deadline buckets (dashboard) equal the list counts for the same window; canonical-date rule."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.deadline_distribution import DEADLINE_BUCKETS, deadline_bucket_key
from app.models import Base, Opportunity


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    today = main.local_today()
    offsets = [0, 7, 8, 14, 15, 30, 31, 200, None, -3, "bad"]
    with factory() as db:
        for index, offset in enumerate(offsets):
            if offset is None:
                deadline = None
            elif offset == "bad":
                deadline = "2026-13-01"
            else:
                deadline = (today + timedelta(days=offset)).isoformat()
            db.add(Opportunity(canonical_id=f"D-{index}", title_ar=f"فرصة {index}", normalized_title=f"فرصة {index}",
                               sector="تجاري", status="متاحة", submission_deadline=deadline,
                               primary_publication_platform="fixture", location_confidence_score=.9,
                               location_detection_method="fixture", location_evidence="fixture", data_quality_score=.8,
                               manual_review_required=False, first_seen_at=_now(), last_seen_at=_now(),
                               last_updated_at=_now(), created_at=_now(), updated_at=_now()))
        db.commit()
    test_client = TestClient(main.app)
    try:
        yield test_client, today
    finally:
        test_client.close()
        engine.dispose()


def _now():
    return datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)


def test_bucket_key_boundaries_are_inclusive_and_invalid_or_past_is_no_deadline():
    today = main.local_today()
    assert deadline_bucket_key(today.isoformat(), today) == "7d"
    assert deadline_bucket_key((today + timedelta(days=7)).isoformat(), today) == "7d"
    assert deadline_bucket_key((today + timedelta(days=8)).isoformat(), today) == "8_14d"
    assert deadline_bucket_key((today + timedelta(days=14)).isoformat(), today) == "8_14d"
    assert deadline_bucket_key((today + timedelta(days=15)).isoformat(), today) == "15_30d"
    assert deadline_bucket_key((today + timedelta(days=31)).isoformat(), today) == "over_30d"
    assert deadline_bucket_key((today - timedelta(days=1)).isoformat(), today) == "no_deadline"
    assert deadline_bucket_key("2026-13-01", today) == "no_deadline"
    assert deadline_bucket_key(None, today) == "no_deadline"


def test_dashboard_deadline_bucket_counts_equal_the_list_counts_for_the_same_window(client):
    test_client, today = client
    buckets = {row["key"]: row["count"] for row in test_client.get("/api/data-dashboard").json()["deadline_buckets"]}
    windows = {
        "7d": {"deadline_after": today.isoformat(), "deadline_before": (today + timedelta(days=7)).isoformat()},
        "8_14d": {"deadline_after": (today + timedelta(days=8)).isoformat(), "deadline_before": (today + timedelta(days=14)).isoformat()},
        "15_30d": {"deadline_after": (today + timedelta(days=15)).isoformat(), "deadline_before": (today + timedelta(days=30)).isoformat()},
        "over_30d": {"deadline_after": (today + timedelta(days=31)).isoformat()},
        "no_deadline": {"deadline_status": "without_reliable_deadline"},
    }
    assert [key for key, *_ in DEADLINE_BUCKETS] == list(windows)
    for key, params in windows.items():
        listed = test_client.get("/api/opportunities", params={**params, "limit": 1}).json()["total"]
        assert buckets[key] == listed, key
    # 11 fixture rows: the one with a past deadline is outside the available population, so 10 are bucketed.
    assert sum(buckets.values()) == 10

pytestmark = pytest.mark.usefixtures("staff_analytics")  # staff analytics view; see tests/conftest.py
