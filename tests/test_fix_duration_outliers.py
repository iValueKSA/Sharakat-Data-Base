"""scripts/fix_duration_outliers.py: >99-year durations are cleared, reviewed with a reason, audited, idempotent."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AuditEvent, Base, Opportunity, OpportunityConflict, Source, SourceOpportunity, SyncJob
from scripts import fix_duration_outliers as cmd

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _master(db, key, duration, *, merged_into=None):
    master = Opportunity(canonical_id=key, title_ar=key, normalized_title=key, status="متاحة",
                         primary_publication_platform="x", opportunity_owner="أمانة", city="الأحساء",
                         location_confidence_score=1, location_detection_method="f", location_evidence="f",
                         data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                         last_updated_at=NOW, created_at=NOW, updated_at=NOW, contract_duration_years=duration,
                         merged_into_id=merged_into)
    db.add(master); db.flush()
    return master


def _seed(factory):
    with factory.begin() as db:
        source = Source(source_key="alahsa-opportunities", source_name_ar="a", organization_name="a",
                        base_url="https://e.test", opportunities_url="https://e.test/l", enabled=True,
                        polling_frequency_minutes=360, missing_confirmation_threshold=3)
        db.add(source); db.flush()
        outlier = _master(db, "m833", 2763.05)
        ok = _master(db, "m-ok", 25)
        db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=outlier.id, source_opportunity_id="3557",
                                 source_title="t", normalized_source_title="t", source_url="https://e.test/3557",
                                 raw_status="متاحة", canonical_status="متاحة", raw_dates={}, raw_data_json={},
                                 first_seen_at=NOW, last_seen_at=NOW, content_hash="h", parser_version="t"))
        return outlier.id, ok.id


def test_dry_run_writes_nothing():
    factory = _factory()
    outlier_id, ok_id = _seed(factory)
    result = cmd.run(apply=False, session_factory=factory)
    assert result["selected"] == 1 and result["items"][0]["master_id"] == outlier_id
    with factory() as db:
        assert db.get(Opportunity, outlier_id).contract_duration_years == 2763.05
        assert db.scalars(select(OpportunityConflict)).all() == []


def test_apply_clears_reviews_audits_and_is_idempotent():
    factory = _factory()
    outlier_id, ok_id = _seed(factory)
    first = cmd.run(apply=True, session_factory=factory)
    assert first["applied"] == 1
    with factory() as db:
        assert db.get(Opportunity, outlier_id).contract_duration_years is None
        assert db.get(Opportunity, ok_id).contract_duration_years == 25
        conflicts = db.scalars(select(OpportunityConflict)).all()
        assert len(conflicts) == 1
        assert conflicts[0].status == "OPEN" and conflicts[0].field_name == "contract_duration_years"
        assert conflicts[0].conflict_type == "DURATION_OUT_OF_RANGE"
        assert "99" in conflicts[0].conflicting_value and "2763.05" in conflicts[0].conflicting_value
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "DURATION_OUT_OF_RANGE_CLEARED")).all()
        assert [e.entity_id for e in events] == [str(outlier_id)]
    second = cmd.run(apply=True, session_factory=factory)
    assert second["selected"] == 0 and second["applied"] == 0
    with factory() as db:
        assert len(db.scalars(select(OpportunityConflict)).all()) == 1


def test_merged_masters_are_not_selected():
    factory = _factory()
    with factory.begin() as db:
        survivor = _master(db, "survivor", 10)
        _master(db, "merged", 2763.05, merged_into=survivor.id)
    assert cmd.run(apply=False, session_factory=factory)["selected"] == 0


def test_refuses_while_a_sync_is_running():
    factory = _factory()
    _seed(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=1, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=False, session_factory=factory)
