"""Display deadline: a date supplied only by a stale source record is not shown when the current
source reports none ("الموعد غير محدد"); availability, kind and archive buckets are unchanged."""
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.availability import available_condition
from app.deadline_display import display_deadline
from app.models import Base, Opportunity, Source, SourceOpportunity

NOW = datetime.now(timezone.utc)
PAST = (date.today() - timedelta(days=20)).isoformat()
FUTURE = (date.today() + timedelta(days=60)).isoformat()


def _source(key, *, fresh=True):
    return Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://example.test",
                  opportunities_url="https://example.test/list", enabled=True, polling_frequency_minutes=360,
                  missing_confirmation_threshold=3, last_successful_sync=NOW if fresh else NOW - timedelta(days=30))


def _record(source, master_id, ext, deadline, *, current=True, status="متاحة"):
    seen = NOW if current else NOW - timedelta(days=30)
    return SourceOpportunity(source=source, master_opportunity_id=master_id, source_opportunity_id=ext,
                             source_title=ext, normalized_source_title=ext, source_url=f"https://example.test/{ext}",
                             source_owner="جهة", raw_location="الأحساء", raw_dates={"deadline": deadline},
                             raw_status=status, canonical_status=status if current else "أزيلت من المصدر",
                             raw_data_json={}, first_seen_at=seen, last_seen_at=seen, content_hash=ext,
                             parser_version="test", missing_successful_checks=0 if current else 5)


def test_stale_only_deadline_is_hidden_when_current_source_has_none():
    furas, alahsa = _source("furas"), _source("alahsa-opportunities", fresh=False)
    records = [_record(alahsa, 1, "old", PAST, current=False), _record(furas, 1, "live", None)]
    assert display_deadline(PAST, records, NOW) is None


def test_current_source_deadline_is_always_shown():
    furas, alahsa = _source("furas"), _source("alahsa-opportunities", fresh=False)
    records = [_record(alahsa, 1, "old", PAST, current=False), _record(furas, 1, "live", FUTURE)]
    assert display_deadline(FUTURE, records, NOW) == FUTURE
    assert display_deadline(PAST, [_record(furas, 1, "live", PAST)], NOW) == PAST


def test_no_current_record_keeps_stored_deadline():
    alahsa = _source("alahsa-opportunities", fresh=False)
    assert display_deadline(PAST, [_record(alahsa, 1, "old", PAST, current=False)], NOW) == PAST


def test_deadline_not_from_a_stale_record_is_kept():
    furas, alahsa = _source("furas"), _source("alahsa-opportunities", fresh=False)
    records = [_record(alahsa, 1, "old", FUTURE, current=False), _record(furas, 1, "live", None)]
    assert display_deadline(PAST, records, NOW) == PAST
    assert display_deadline(None, records, NOW) is None


def test_api_shows_undated_label_and_availability_is_unchanged(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "engine", engine)
    common = dict(primary_publication_platform="fixture", opportunity_owner="جهة", city="الأحساء", status="متاحة",
                  location_confidence_score=.9, location_detection_method="fixture", location_evidence="fixture",
                  data_quality_score=.8, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                  last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    with factory() as db:
        furas, alahsa = _source("furas"), _source("alahsa-opportunities", fresh=False)
        db.add_all([furas, alahsa])
        stale_only = Opportunity(canonical_id="DL-1", title_ar="موعد قديم", normalized_title="موعد قديم",
                                 submission_deadline=PAST, **common)
        normal = Opportunity(canonical_id="DL-2", title_ar="موعد حالي", normalized_title="موعد حالي",
                             submission_deadline=FUTURE, **common)
        db.add_all([stale_only, normal]); db.flush()
        db.add_all([_record(alahsa, stale_only.id, "old", PAST, current=False), _record(furas, stale_only.id, "live", None),
                    _record(furas, normal.id, "live-2", FUTURE)])
        db.commit()
        available_before = db.scalar(select(func.count(Opportunity.id)).where(available_condition()))
        ids = (stale_only.id, normal.id)
    client = TestClient(main.app)
    items = {item["id"]: item for item in client.get("/api/opportunities").json()["items"]}
    assert items[ids[0]]["deadline"] is None
    assert items[ids[0]]["deadline_label"] == "الموعد غير محدد"
    assert items[ids[0]]["kind"] == "tender"
    assert items[ids[1]]["deadline"] == FUTURE and items[ids[1]]["deadline_label"] is None
    detail = client.get(f"/api/opportunities/{ids[0]}").json()
    assert detail["deadline"] is None and detail["deadline_label"] == "الموعد غير محدد"
    with factory() as db:
        stored = db.get(Opportunity, ids[0])
        assert stored.submission_deadline == PAST, "display only: the stored deadline is untouched"
        assert db.scalar(select(func.count(Opportunity.id)).where(available_condition())) == available_before == 2
