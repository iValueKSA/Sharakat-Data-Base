"""review_queue filters by status in SQL before LIMIT: newer resolved rows never hide an older open one."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.models import Base, LocationReview, Opportunity, OpportunityConflict, Source, SourceOpportunity

NOW = datetime.now(timezone.utc)


def _setup(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "admin_auth", lambda token: {"id": None, "role": "admin"})
    with factory() as db:
        source = Source(source_key="furas", source_name_ar="فرص", organization_name="فرص", base_url="https://example.test",
                        opportunities_url="https://example.test/l", enabled=True)
        master = Opportunity(canonical_id="RQ-1", title_ar="فرصة", normalized_title="فرصة", primary_publication_platform="x",
                             opportunity_owner="جهة", city="الأحساء", status="متاحة", location_confidence_score=.9,
                             location_detection_method="x", location_evidence="x", data_quality_score=.8,
                             manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                             created_at=NOW, updated_at=NOW)
        db.add_all([source, master]); db.flush()
        record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id="r1",
                                   source_title="فرصة", normalized_source_title="فرصة", source_url="https://example.test/r1",
                                   source_owner="جهة", raw_location="الأحساء", raw_dates={}, raw_status="متاحة",
                                   raw_data_json={}, first_seen_at=NOW, last_seen_at=NOW, content_hash="h", parser_version="t")
        db.add(record); db.flush()
        common = dict(opportunity_id=master.id, field_name="full_description", selected_value="أ", conflicting_value="ب",
                      source_id=source.id, source_record_id=record.id)
        db.add(OpportunityConflict(conflict_type="FIELD_VALUE_CONFLICT", status="OPEN",
                                   detected_at=NOW - timedelta(days=30), **common))
        db.add_all([OpportunityConflict(conflict_type="FIELD_VALUE_CONFLICT", status="RESOLVED_KEEP",
                                        detected_at=NOW - timedelta(minutes=i), **common) for i in range(600)])
        db.add(LocationReview(source_id=source.id, external_id="loc-open", title="موقع", status="PENDING",
                              confidence_score=.5, created_at=NOW - timedelta(days=30)))
        db.add_all([LocationReview(source_id=source.id, external_id=f"loc-{i}", title="موقع", status="REJECTED",
                                   confidence_score=.5, created_at=NOW - timedelta(minutes=i)) for i in range(600)])
        db.commit()


def test_old_open_items_survive_600_newer_resolved_rows(monkeypatch):
    _setup(monkeypatch)
    items = main.review_queue(None, domain="all", status_filter="OPEN", limit=500)
    assert {(item["domain"], item["status"]) for item in items} == {("field_conflict", "OPEN"), ("location", "OPEN")}
    assert len(items) == 2
    only_conflicts = main.review_queue(None, domain="field_conflict", status_filter="OPEN", limit=500)
    assert len(only_conflicts) == 1 and only_conflicts[0]["status"] == "OPEN"


def test_resolved_view_still_respects_limit(monkeypatch):
    _setup(monkeypatch)
    items = main.review_queue(None, domain="field_conflict", status_filter="RESOLVED", limit=500)
    assert len(items) == 500 and all(item["status"] == "RESOLVED" for item in items)
