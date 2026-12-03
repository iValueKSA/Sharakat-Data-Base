"""Re-listing relation (إعادة طرح): stored as a relation, shown on the new Master, never merged."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, relisting
from app.models import Base, Opportunity, OpportunityRelisting

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    with factory() as session:
        old = Opportunity(canonical_id="RL-OLD", title_ar="مركز تجاري قديم", normalized_title="مركز تجاري",
                          primary_publication_platform="fixture", status="متاحة", submission_deadline="2026-11-10",
                          location_confidence_score=1, location_detection_method="f", location_evidence="f",
                          data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                          last_updated_at=NOW, created_at=NOW, updated_at=NOW)
        new = Opportunity(canonical_id="RL-NEW", title_ar="مركز تجاري جديد", normalized_title="مركز تجاري",
                          primary_publication_platform="fixture", status="متاحة", submission_deadline="2027-01-25",
                          location_confidence_score=1, location_detection_method="f", location_evidence="f",
                          data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                          last_updated_at=NOW, created_at=NOW, updated_at=NOW)
        session.add_all([old, new])
        session.commit()
        session.old_id, session.new_id = old.id, new.id
        yield session


def test_plan_validates_and_apply_needs_a_backup(db):
    pairs = [{"new_master_id": db.new_id, "old_master_id": db.old_id, "evidence": "owner review"},
             {"new_master_id": db.new_id, "old_master_id": 999999, "evidence": "missing"}]
    planned = relisting.plan(db, pairs)
    assert planned["counts"] == {"link": 1, "problems": 1}
    assert planned["entries"][0]["previous_deadline"] == "2026-11-10"
    with pytest.raises(relisting.RelistingRefused):
        relisting.apply(db, planned, backup_id="")
    assert db.scalar(select(func.count(OpportunityRelisting.id))) == 0


def test_apply_stores_the_relation_without_merging_and_is_idempotent(db):
    planned = relisting.plan(db, [{"new_master_id": db.new_id, "old_master_id": db.old_id, "evidence": "owner review"}])
    relisting.apply(db, planned, backup_id="bk-rl", now=NOW)
    assert db.scalar(select(func.count(OpportunityRelisting.id))) == 1
    assert db.get(Opportunity, db.old_id).merged_into_id is None and db.get(Opportunity, db.new_id).merged_into_id is None
    again = relisting.plan(db, [{"new_master_id": db.new_id, "old_master_id": db.old_id}])
    assert again["counts"] == {"link": 0, "problems": 1} and again["problems"][0]["reason"] == "ALREADY_LINKED"


def test_detail_shows_the_previous_listing(db):
    planned = relisting.plan(db, [{"new_master_id": db.new_id, "old_master_id": db.old_id}])
    relisting.apply(db, planned, backup_id="bk-rl", now=NOW)
    with TestClient(main.app) as client:
        detail = client.get(f"/api/opportunities/{db.new_id}").json()
        other = client.get(f"/api/opportunities/{db.old_id}").json()
    assert detail["relisted_from"] == [{"id": db.old_id, "title": "مركز تجاري قديم", "deadline": "2026-11-10"}]
    assert other["relisted_from"] == []
