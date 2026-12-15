"""Unified availability rule: past deadlines, source exception, malformed deadlines, merged masters.

Every surface (list total, dashboard KPI, admin conflict list) must read the same definition.
"""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import archive_rule, main
from app.models import Base, Opportunity, Source, SourceOpportunity

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
COMMON = dict(primary_publication_platform="fixture", location_confidence_score=.9,
              location_detection_method="fixture", location_evidence="fixture", data_quality_score=.8,
              manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
              created_at=NOW, updated_at=NOW)


def _iso(days):
    return (main.local_today() + timedelta(days=days)).isoformat()


# Source records are CURRENT only when their source synced recently and they were seen in that sync (app/source_currency.py).
FRESH = datetime.now(timezone.utc) - timedelta(minutes=10)


@pytest.fixture
def world(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    with factory() as db:
        open_source = Source(source_key="open-src", source_name_ar="مصدر مفتوح", organization_name="x",
                             base_url="https://open.test", opportunities_url="https://open.test/o", enabled=True, priority=1,
                             polling_frequency_minutes=60, last_successful_sync=FRESH)
        off_source = Source(source_key="off-src", source_name_ar="مصدر معطل", organization_name="y",
                            base_url="https://off.test", opportunities_url="https://off.test/o", enabled=False, priority=2)
        db.add_all([open_source, off_source]); db.flush()

        def master(key, status, deadline, **extra):
            row = Opportunity(canonical_id=key, title_ar=key, normalized_title=key, sector="تجاري", status=status,
                              submission_deadline=deadline, **COMMON, **extra)
            db.add(row); db.flush()
            return row

        def link(source, row, canonical):
            db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=row.id, source_opportunity_id=f"{row.canonical_id}-s",
                                     source_title=row.title_ar, normalized_source_title=row.canonical_id,
                                     source_url=f"https://{source.source_key}.test/{row.canonical_id}", raw_data_json={}, raw_dates={},
                                     standardized_data_json={}, raw_status=canonical, canonical_status=canonical,
                                     first_seen_at=NOW, last_seen_at=FRESH, content_hash="0" * 64, parser_version="fixture"))

        past_no_source = master("PAST-NO-SOURCE", "متاحة", _iso(-30))
        past_open_source = master("PAST-OPEN-SOURCE", "متاحة", _iso(-30))
        link(open_source, past_open_source, "متاحة")
        past_disabled_source = master("PAST-DISABLED-SOURCE", "متاحة", _iso(-30))
        link(off_source, past_disabled_source, "متاحة")
        malformed = master("MALFORMED", "متاحة", "2026-13-01")
        future = master("FUTURE", "متاحة", _iso(120))
        merged_target = master("MERGE-TARGET", "متاحة", _iso(120))
        master("MERGED-AWAY", "متاحة", _iso(120), merged_into_id=merged_target.id)
        db.commit()
    test_client = TestClient(main.app)
    try:
        yield test_client
    finally:
        test_client.close()
        engine.dispose()


def _listed_ids(client):
    ids = []
    offset = 0
    while True:
        body = client.get("/api/opportunities", params={"limit": 200, "offset": offset}).json()
        ids += [item["canonical_id"] for item in body["items"]]
        offset += len(body["items"])
        if not body["items"] or offset >= body["total"]:
            return set(ids)


def test_past_deadline_is_not_available_unless_an_enabled_source_says_open(world):
    listed = _listed_ids(world)
    assert "PAST-NO-SOURCE" not in listed
    assert "PAST-DISABLED-SOURCE" not in listed        # a disabled source does not count
    assert "PAST-OPEN-SOURCE" in listed                # an enabled source explicitly says متاحة


def test_malformed_deadline_is_no_deadline_and_stays_available(world):
    listed = _listed_ids(world)
    assert "MALFORMED" in listed
    assert "FUTURE" in listed


def test_merged_masters_are_not_counted_anywhere(world):
    listed = _listed_ids(world)
    assert "MERGED-AWAY" not in listed
    assert "MERGE-TARGET" in listed


def test_dashboard_kpi_and_list_total_agree(world):
    dash = world.get("/api/data-dashboard").json()
    total = world.get("/api/opportunities", params={"limit": 1}).json()["total"]
    assert dash["kpis"]["active"] == total
    buckets = {row["key"]: row["count"] for row in dash["deadline_buckets"]}
    # no_deadline: the malformed master (treated as no reliable deadline) is in this bucket, not in a dated one.
    assert buckets["no_deadline"] >= 1
    assert sum(buckets.values()) == dash["kpis"]["deadline_distribution_total"]


def test_admin_conflict_list_shows_past_open_status_without_a_source_and_the_malformed_deadline(world, monkeypatch):
    monkeypatch.setattr(main, "admin_auth", lambda token: None)
    # The fixture stamps the source's sync with the wall clock. The admin list evaluates source currency at noon UTC of
    # today, which is earlier than the wall clock before noon UTC and made that sync look stale (time-of-day failure).
    # Measure the rule from the same wall clock the fixture uses, so the result does not depend on the time of day.
    monkeypatch.setattr(archive_rule, "_rule_now", lambda today: datetime.now(timezone.utc))
    body = world.get("/api/admin/deadline-conflicts").json()
    passed = {item["canonical_id"] for item in body["passed_deadline_open_status"]["items"]}
    assert "PAST-NO-SOURCE" in passed
    assert "PAST-OPEN-SOURCE" not in passed            # a source says open: it is available, not a conflict
    malformed = {item["canonical_id"] for item in body["malformed_deadline"]["items"]}
    assert malformed == {"MALFORMED"}

pytestmark = pytest.mark.usefixtures("staff_analytics")  # staff analytics view; see tests/conftest.py
