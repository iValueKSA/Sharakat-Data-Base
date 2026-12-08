"""scripts/classify_masters_missing_sector.py: condition-based, dry-run by default, audited, idempotent.

Covers both conditions it selects by: a Master with no sector, and a Master whose sector its own official source
states but whose classification event carries no provenance (the shape written before 2026-12-08).
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AuditEvent, Base, Opportunity, Source, SourceOpportunity, SyncJob, SystemEvent
from scripts import classify_masters_missing_sector as cmd

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
GOVERNED_ENGINE = "ahda-governed-sector-classifier-1.0.0"


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _master(db, canonical: str, *, sector, source_sector=None, source_key="invest-saudi") -> int:
    source = db.scalar(select(Source).where(Source.source_key == source_key))
    if source is None:
        source = Source(source_key=source_key, source_name_ar=source_key, organization_name=source_key,
                        base_url="https://x.test", opportunities_url="https://x.test/list", enabled=True,
                        missing_confirmation_threshold=3)
        db.add(source)
        db.flush()
    master = Opportunity(canonical_id=canonical, title_ar=f"فرصة {canonical}", normalized_title=f"فرصة {canonical}",
                         primary_publication_platform=source_key, status="متاحة", sector=sector,
                         location_confidence_score=1, location_detection_method="f", location_evidence="f",
                         data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                         last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    db.add(master)
    db.flush()
    db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=canonical,
                             source_title=master.title_ar, normalized_source_title=master.normalized_title,
                             source_url=f"https://x.test/{canonical}", raw_status="Announced", canonical_status="متاحة",
                             source_sector=source_sector, raw_dates={}, raw_data_json={}, standardized_data_json={},
                             first_seen_at=NOW, last_seen_at=NOW, content_hash=(canonical + "a" * 64)[:64],
                             parser_version="test"))
    db.flush()
    return master.id


def _legacy_override_event(db, master_id: int, sector: str) -> None:
    """The pre-2026-12-08 shape: engine version only at the payload head, no positive evidence."""
    db.add(SystemEvent(event_type=cmd.OVERRIDE_EVENT, created_at=NOW, payload={
        "engine_version": "ahda-sector-controlled-relaxation-1.0.1",
        "classifications": [{"master_id": master_id, "sector": sector, "classification_origin": "SOURCE_EXPLICIT",
                             "rule_key": "P2_OFFICIAL_SOURCE_SUPERSEDES_INFERENCE",
                             "evidence_fields": [{"source_key": "invest-saudi", "raw_value": "Real Estate & Construction"}],
                             "inference_timestamp": NOW.isoformat()}]}))
    db.flush()


def _pipeline_event(db) -> None:
    """The gates count Masters created after this event; so does the command's OFFICIAL_SOURCE condition."""
    db.add(SystemEvent(event_type=cmd.PIPELINE_EVENT, created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
                       payload={"engine_version": GOVERNED_ENGINE}))
    db.flush()


def _seed(factory):
    with factory.begin() as db:
        _pipeline_event(db)
        corrected = _master(db, "AH-OFFICIAL", sector="العقارات والإنشاءات", source_sector="Real Estate & Construction")
        _legacy_override_event(db, corrected, "العقارات والإنشاءات")
        covered = _master(db, "AH-COVERED", sector="صناعي", source_sector="Industrial")
        db.add(SystemEvent(event_type="SECTOR_GOVERNED_CLASSIFICATION_APPLIED", created_at=NOW, payload={
            "engine_version": GOVERNED_ENGINE,
            "classifications": [{"master_id": covered, "sector": "صناعي", "engine_version": GOVERNED_ENGINE,
                                 "rule_key": "R1", "positive_evidence": [{"sector_id": "sector:industrial"}],
                                 "evidence_fields": ["sector"], "inference_timestamp": NOW.isoformat()}]}))
        return {"corrected": corrected, "covered": covered}


def test_dry_run_selects_by_condition_and_writes_nothing(factory):
    ids = _seed(factory)
    result = cmd.run(apply=False, session_factory=factory)

    assert result["mode"] == "dry-run" and result["applied"]["OFFICIAL_SOURCE"] == 0
    assert result["by_condition"] == {"OFFICIAL_SOURCE": 1}
    assert [item["master_id"] for item in result["items"]] == [ids["corrected"]]
    assert ids["covered"] not in [item["master_id"] for item in result["items"]]   # already covered
    assert result["coverage_before"]["without_sector"] == 0
    assert result["coverage_before"]["not_covered"] == 1
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0
        assert db.scalar(select(func.count()).select_from(SystemEvent)) == 3


def test_apply_restores_the_provenance_without_changing_the_sector_and_is_idempotent(factory):
    ids = _seed(factory)
    first = cmd.run(apply=True, session_factory=factory)

    assert first["applied"]["OFFICIAL_SOURCE"] == 1
    assert first["coverage_after"]["not_covered"] == 0 and first["coverage_after"]["without_sector"] == 0
    with factory() as db:
        master = db.get(Opportunity, ids["corrected"])
        assert master.sector == "العقارات والإنشاءات"                    # the sector itself is untouched
        audit = db.scalars(select(AuditEvent)).all()
        assert len(audit) == 1 and audit[0].event_type == cmd.EVENT_TYPE
        assert audit[0].request_metadata["rule_version"] == cmd.RULE_VERSION
        assert audit[0].request_metadata["rule"] == "OFFICIAL_SOURCE"
        written = db.scalars(select(SystemEvent).where(SystemEvent.event_type == cmd.SOURCE_VALUE_EVENT)).all()[-1]
        item = written.payload["classifications"][0]
        assert item["engine_version"] == GOVERNED_ENGINE and item["positive_evidence"]
        assert item["rule_key"] == cmd.SOURCE_VALUE_RULE_KEY and item["sector_changed"] is False

    second = cmd.run(apply=True, session_factory=factory)
    assert second["selected"] == 0 and second["applied"]["OFFICIAL_SOURCE"] == 0
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == 1


def test_a_master_with_no_sector_is_selected_and_the_classifier_decides(factory):
    _seed(factory)
    with factory.begin() as db:
        blank = _master(db, "AH-BLANK", sector=None, source_sector="Industrial")
    plan = cmd.run(apply=False, session_factory=factory)
    conditions = {item["master_id"]: item["condition"] for item in plan["items"]}
    assert conditions[blank] == "UNSPECIFIED"
    assert plan["coverage_before"]["without_sector"] == 1

    result = cmd.run(apply=True, session_factory=factory)
    with factory() as db:
        master = db.get(Opportunity, blank)
        # Either the governed classifier gave it a sector, or it declined and nothing was invented.
        assert (master.sector is not None) == (result["applied"]["UNSPECIFIED"] == 1)
        if master.sector is None:
            assert result["applied"]["unchanged"] >= 1


def test_a_master_from_before_the_pipeline_event_is_left_alone(factory):
    """No gate counts it, so the command does not rewrite its history."""
    _seed(factory)
    with factory.begin() as db:
        old = _master(db, "AH-OLD", sector="تجاري", source_sector="تجاري")
        db.get(Opportunity, old).created_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
    plan = cmd.run(apply=False, session_factory=factory)
    assert old not in [item["master_id"] for item in plan["items"]]
    assert plan["coverage_before"]["not_covered"] == 2       # still reported, not changed


def test_refuses_while_a_sync_is_running(factory):
    _seed(factory)
    with factory.begin() as db:
        source = db.scalar(select(Source))
        db.add(SyncJob(source_id=source.id, started_at=NOW, status="RUNNING", job_state="RUNNING", queued_at=NOW))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=True, session_factory=factory)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0
