"""RCJY and RCU are disabled by command (dry-run, audited, idempotent), never scheduled, and never listed."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AuditEvent, Base, Opportunity, Source, SourceOpportunity, SyncJob
from app.source_scope import scheduled_in_scope, visibility
from scripts import disable_out_of_scope_sources as cmd

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
FUTURE = "2030-01-01"


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed(factory):
    with factory.begin() as db:
        for key, enabled in (("rcjy-investment-opportunities", True), ("rcu-investment-opportunities", True),
                             ("alahsa-opportunities", True)):
            db.add(Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://e.test",
                          opportunities_url="https://e.test/l", enabled=enabled, polling_frequency_minutes=1440,
                          missing_confirmation_threshold=3, sync_status="HEALTHY"))
        db.flush()
        rcjy = db.scalar(select(Source).where(Source.source_key == "rcjy-investment-opportunities"))
        master = Opportunity(canonical_id="rcjy-1", title_ar="t", normalized_title="t", status="متاحة",
                             primary_publication_platform="x", opportunity_owner="x", city="الجبيل",
                             location_confidence_score=1, location_detection_method="f", location_evidence="f",
                             data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                             last_updated_at=NOW, created_at=NOW, updated_at=NOW, submission_deadline=FUTURE)
        db.add(master); db.flush()
        db.add(SourceOpportunity(source_id=rcjy.id, master_opportunity_id=master.id, source_opportunity_id="r1",
                                 source_title="t", normalized_source_title="t", source_url="https://e.test/r1",
                                 raw_status="متاحة", canonical_status="متاحة", raw_dates={}, raw_data_json={},
                                 first_seen_at=NOW, last_seen_at=NOW, content_hash="h", parser_version="t"))


def test_dry_run_reports_and_writes_nothing():
    factory = _factory()
    _seed(factory)
    result = cmd.run(apply=False, session_factory=factory)
    assert result["selected"] == 2
    rcjy = next(s for s in result["sources"] if s["source_key"] == "rcjy-investment-opportunities")
    assert rcjy["records"] == 1 and rcjy["masters"] == 1
    with factory() as db:
        assert all(s.enabled for s in db.scalars(select(Source)).all())


def test_apply_disables_only_the_two_sources_audits_and_is_idempotent():
    factory = _factory()
    _seed(factory)
    first = cmd.run(apply=True, session_factory=factory)
    assert first["applied"] == 2
    with factory() as db:
        states = {s.source_key: s.enabled for s in db.scalars(select(Source)).all()}
        assert states == {"rcjy-investment-opportunities": False, "rcu-investment-opportunities": False,
                          "alahsa-opportunities": True}
        assert db.scalar(select(Source).where(Source.source_key == "rcjy-investment-opportunities")).sync_status == "DISABLED"
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "SOURCE_DISABLED")).all()
        assert sorted(e.entity_id for e in events) == ["rcjy-investment-opportunities", "rcu-investment-opportunities"]
        assert db.scalars(select(SourceOpportunity)).one().source_id is not None   # rows kept
    second = cmd.run(apply=True, session_factory=factory)
    assert second["selected"] == 0 and second["applied"] == 0


def test_disabled_sources_are_not_scheduled_and_not_visible_on_public_list():
    for key in ("rcjy-investment-opportunities", "rcu-investment-opportunities"):
        assert not scheduled_in_scope(key)
        assert visibility(key, ever_masters=5)["visible"] is False


def test_refuses_while_a_sync_is_running():
    factory = _factory()
    _seed(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=1, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=False, session_factory=factory)
