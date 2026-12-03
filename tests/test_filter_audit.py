"""Opportunities filter audit: status groups, hidden empty filters, relisting filter, option count = result count."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, status_filter
from app.models import Base, Opportunity, OpportunityRelisting

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
COMMON = dict(primary_publication_platform="fixture", location_confidence_score=.9,
              location_detection_method="fixture", location_evidence="fixture", data_quality_score=.8,
              manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
              created_at=NOW, updated_at=NOW)


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    with factory() as db:
        rows = [
            ("F-1", "متاحة", "صناعي", "مستودع أول", None),
            ("F-2", "غير محددة", "صناعي", "ترويج غير محدد", None),
            ("F-3", None, "تجاري", "ترويج بلا حالة", None),
            ("F-4", "حالة غير معروفة", "تجاري", "مراجعة", None),
            ("F-5", "منتهية", "تجاري", "منتهية", None),
            ("F-6", "متاحة", "تجاري", "مدينة صغيرة", None),
        ]
        masters = {}
        for key, status, sector, title, _ in rows:
            master = Opportunity(canonical_id=key, title_ar=title, normalized_title=title, sector=sector,
                                 status=status, submission_deadline="2027-02-01", **COMMON)
            db.add(master); db.flush(); masters[key] = master
        db.add(OpportunityRelisting(new_master_id=masters["F-6"].id, previous_master_id=masters["F-5"].id,
                                    previous_deadline="2026-01-01", evidence="fixture", decided_by="test", decided_at=NOW))
        db.commit()
    test_client = TestClient(main.app)
    try:
        yield test_client
    finally:
        test_client.close()
        engine.dispose()


def test_each_raw_status_maps_to_one_display_group():
    assert status_filter.group_of("غير محددة") == "متاحة"
    assert status_filter.group_of(None) == "متاحة"
    assert status_filter.group_of("حالة غير معروفة") == "تحتاج مراجعة"
    assert status_filter.group_of("UNKNOWN") == "تحتاج مراجعة"
    assert status_filter.group_of("منتهية") == "منتهية"
    assert status_filter.group_of("لم تعد معروضة على منصة فرص") == "لم تعد معروضة على منصة فرص"
    labels = [status_filter.group_of(raw) for raw in ("متاحة", "غير محددة", "منتهية", "حالة غير معروفة")]
    assert len(set(labels)) == 3  # the two codes behind "غير محددة" do not produce a second label


def test_public_status_options_show_only_the_available_group_and_admin_gets_ordered_groups(client):
    payload = client.get("/api/filters").json()
    public = payload["status_options"]["public"]
    assert [row["label"] for row in public] == ["متاحة"]
    assert public[0]["count"] == 4  # F-1, F-2 (promotional, shown as متاحة), F-3 (no status), F-6
    admin = payload["status_options"]["admin"]
    assert [row["label"] for row in admin] == ["متاحة", "منتهية", "تحتاج مراجعة"]
    assert all(row["count"] > 0 for row in admin)
    assert payload["statuses"] == [row["label"] for row in admin]


def test_option_count_equals_result_count_for_every_listed_filter(client):
    payload = client.get("/api/filters").json()
    counts = payload["option_counts"]
    assert counts["sectors"], "sector options must carry counts"
    for label, count in counts["sectors"].items():
        total = client.get("/api/opportunities", params={"sector": label, "limit": 1}).json()["total"]
        assert total == count, label
    # Admin/analyst status groups are listed across archive views; the same conditions the API uses count them.
    from sqlalchemy import func, select
    from app.models import Opportunity as Master
    with main.SessionLocal() as db:
        for row in payload["status_options"]["admin"]:
            conditions = main._opportunity_filter_conditions(db, status=row["label"], status_scope_all=True)
            total = db.scalar(select(func.count(Master.id)).where(*conditions))
            assert total == row["count"], row["label"]


def test_relisted_filter_returns_only_new_masters_with_a_relation_and_counts_match(client):
    payload = client.get("/api/filters").json()
    assert payload["relisted_count"] == 1
    filtered = client.get("/api/opportunities", params={"relisted": "1"}).json()
    assert filtered["total"] == payload["relisted_count"] == 1
    assert [item["canonical_id"] for item in filtered["items"]] == ["F-6"]
    assert filtered["items"][0]["previously_listed"] is True
    assert client.get("/api/opportunities", params={"relisted": "x"}).status_code == 422


def test_empty_subsector_filter_is_reported_as_empty_and_never_shows_a_missing_label(client):
    payload = client.get("/api/filters").json()
    assert payload["subsectors"] == []
    assert "قيمة مفقودة" not in str(payload)


def _source_record(db, source, master, key):
    from app.models import SourceOpportunity
    record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=key,
        source_title=master.title_ar, normalized_source_title=key, source_url=f"https://{source.source_key}.test/{key}",
        raw_data_json={}, raw_dates={}, standardized_data_json={}, raw_status=master.status, canonical_status=master.status,
        first_seen_at=NOW, last_seen_at=NOW, content_hash="0" * 64, parser_version="fixture")
    db.add(record); db.flush()
    return record


def test_source_and_asset_option_counts_are_over_the_displayed_set_and_equal_the_list(client):
    from sqlalchemy import select
    from app.models import AssetFacilityType, Opportunity as Master, OpportunityAssetFacilityType, Source
    with main.SessionLocal() as db:
        shown_source = Source(source_key="shown-src", source_name_ar="مصدر ظاهر", organization_name="x",
                              base_url="https://shown.test", opportunities_url="https://shown.test/o", enabled=True, priority=1)
        hidden_source = Source(source_key="hidden-src", source_name_ar="مصدر منتهٍ", organization_name="y",
                               base_url="https://hidden.test", opportunities_url="https://hidden.test/o", enabled=True, priority=2)
        db.add_all([shown_source, hidden_source]); db.flush()
        displayed = db.scalar(select(Master).where(Master.canonical_id == "F-1"))
        expired = db.scalar(select(Master).where(Master.canonical_id == "F-5"))
        _source_record(db, shown_source, displayed, "shown-1")
        _source_record(db, hidden_source, expired, "hidden-1")  # its only Master is not displayed
        facility = AssetFacilityType(canonical_id="fixture-facility", label_ar="موقع اختبار", active=True)
        db.add(facility); db.flush()
        record = _source_record(db, shown_source, displayed, "shown-2")
        db.add(OpportunityAssetFacilityType(opportunity_id=displayed.id, canonical_id="fixture-facility",
                                            source_record_id=record.id, raw_value="موقع اختبار"))
        db.commit()
    payload = client.get("/api/filters").json()
    source_keys = [row["key"] for row in payload["sources"]]
    assert "shown-src" in source_keys and "hidden-src" not in source_keys
    assert payload["option_counts"]["sources"]["shown-src"] == client.get(
        "/api/opportunities", params={"source": "shown-src", "limit": 1}).json()["total"] == 1
    assert payload["option_counts"]["asset_facility_types"]["موقع اختبار"] == client.get(
        "/api/opportunities", params={"asset_facility_type": "موقع اختبار", "limit": 1}).json()["total"] == 1
