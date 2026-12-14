"""One definition of "available" (owner decision 2026-12-03): current view, UNKNOWN status excluded.

Every public surface that counts available opportunities must report the same number.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.availability import available_condition, is_available, review_condition
from app.models import Base, Opportunity, Source, SourceOpportunity

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
FUTURE = "2099-12-31"
PAST = "2020-01-01"
# key: (status, deadline)
MASTERS = {
    "tender_future": ("متاحة", FUTURE),               # available
    "promo_unspecified": ("غير محددة", None),          # promotional, unspecified: COUNTS
    "unknown_status": ("حالة غير معروفة", None),       # UNKNOWN: not available, review list only
    "expired_by_deadline": ("متاحة", PAST),            # not current
    "closed": ("منتهية", None),                        # not current
}


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    with factory.begin() as session:
        source = Source(source_key="invest-saudi", source_name_ar="x", organization_name="x", base_url="https://x.test",
                        opportunities_url="https://x.test/o", source_type="national_opportunity_platform", enabled=True)
        session.add(source)
        session.flush()
        for key, (status, deadline) in MASTERS.items():
            row = Opportunity(canonical_id=f"AV-{key}", title_ar=f"فرصة {key}", normalized_title=key,
                              primary_publication_platform="fixture", status=status, submission_deadline=deadline,
                              location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                              data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                              last_updated_at=NOW, created_at=NOW, updated_at=NOW)
            session.add(row)
            session.flush()
            session.add(SourceOpportunity(
                source_id=source.id, master_opportunity_id=row.id, source_opportunity_id=f"AV-{key}",
                source_title=row.title_ar, normalized_source_title=key, source_url="https://x.test/1", raw_dates={},
                raw_data_json={}, standardized_data_json={}, first_seen_at=NOW, last_seen_at=NOW,
                content_hash="0" * 64, parser_version="fixture"))
    return factory


def _ids(factory, condition):
    with factory() as session:
        return sorted(session.scalars(select(Opportunity.canonical_id).where(
            Opportunity.merged_into_id.is_(None), condition)).all())


def test_available_excludes_unknown_and_expired_and_keeps_unspecified(db):
    today = NOW.date()
    assert _ids(db, available_condition(today)) == ["AV-promo_unspecified", "AV-tender_future"]
    assert _ids(db, review_condition(today)) == ["AV-unknown_status"]


def test_python_form_agrees_with_sql_form():
    assert is_available("متاحة", expired=False)
    assert is_available("غير محددة", expired=False)
    assert is_available(None, expired=False)
    assert not is_available("حالة غير معروفة", expired=False)
    assert not is_available("متاحة", expired=True)


def test_every_public_surface_reports_the_same_available_total(db):
    with TestClient(main.app) as client:
        dashboard = client.get("/api/data-dashboard").json()
        listing = client.get("/api/opportunities", params={"limit": 1}).json()
        active_listing = client.get("/api/opportunities", params={"limit": 1, "lifecycle": "active"}).json()
    assert dashboard["global_total"] == 2
    assert dashboard["kpis"]["total"] == 2
    assert dashboard["kpis"]["active"] == 2
    assert listing["total"] == 2
    assert active_listing["total"] == 2


def test_unknown_review_list_is_admin_only(db):
    with TestClient(main.app) as client:
        assert client.get("/api/admin/unknown-status-masters").status_code == 401

pytestmark = pytest.mark.usefixtures("staff_analytics")  # staff analytics view; see tests/conftest.py
