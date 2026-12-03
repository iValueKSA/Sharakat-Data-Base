"""Governed authority-sector run (owner S): rule-based and owner assignments only; refused when the live plan differs."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import authority_sector_run as run
from app.models import Base, Opportunity, OpportunityAuthoritySector

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)


def _master(db, key, title, sector):
    row = Opportunity(canonical_id=f"AS-{key}", title_ar=title, normalized_title=title, sector=sector,
                      primary_publication_platform="fixture", status="متاحة", submission_deadline="2027-02-01",
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    db.add(row)
    db.flush()
    return row


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        session.tourism = _master(session, "tour", "منتجع سياحي على الشاطئ", "تجاري")
        session.plain = _master(session, "plain", "تأجير موقع لنشاط غير محدد", "تجاري")
        session.kept = _master(session, "kept", "مصنع للأغذية", "صناعي")
        session.commit()
        yield session
    finally:
        session.rollback()
        session.close()


def test_plan_writes_only_rule_matches_and_lists_the_uncovered(db):
    planned = run.plan(db, [db.tourism.id, db.plain.id, db.kept.id])
    by_id = {e["master_id"]: e for e in planned["entries"]}
    assert by_id[db.tourism.id]["sector"] == "السياحة" and by_id[db.tourism.id]["action"] == "CREATE"
    assert by_id[db.plain.id]["action"] == "UNCOVERED_LIST"
    assert by_id[db.kept.id]["action"] == "UNCOVERED_LIST" and by_id[db.kept.id]["sector"] == "صناعي"


def test_apply_needs_a_backup_and_refuses_a_changed_plan(db):
    planned = run.plan(db, [db.tourism.id, db.plain.id])
    with pytest.raises(run.AuthoritySectorRefused):
        run.apply(db, planned, backup_id="", now=NOW)
    stale = dict(planned, entries=[dict(e, sector="الزراعة") if e["master_id"] == db.tourism.id else e
                                   for e in planned["entries"]])
    with pytest.raises(run.AuthoritySectorRefused):
        run.apply(db, stale, backup_id="bk-s", now=NOW)
    assert db.scalar(select(OpportunityAuthoritySector).where(
        OpportunityAuthoritySector.opportunity_id == db.tourism.id)) is None


def test_apply_writes_the_rule_assignment_and_nothing_for_uncovered_masters(db):
    planned = run.plan(db, [db.tourism.id, db.plain.id, db.kept.id])
    result = run.apply(db, planned, backup_id="bk-s", now=NOW)
    assert [w["master_id"] for w in result["written"]] == [db.tourism.id]
    row = db.scalar(select(OpportunityAuthoritySector).where(OpportunityAuthoritySector.opportunity_id == db.tourism.id))
    assert (row.sector, row.rule_id, row.decided_by) == ("السياحة", "R01", "rule")
    assert db.scalar(select(OpportunityAuthoritySector).where(
        OpportunityAuthoritySector.opportunity_id == db.plain.id)) is None
    assert run.revert_file(result)["restore"] == [{"master_id": db.tourism.id, "before": None}]


def test_apply_records_one_governed_event_with_keep_items_and_is_idempotent(db):
    from app.models import SystemEvent

    other = _master(db, "other", "مكتب خدمات عامة", "أخرى")
    planned = run.plan(db, [db.tourism.id, db.plain.id, db.kept.id, other.id])
    result = run.apply(db, planned, backup_id="bk-s", now=NOW)
    assert result["governed_items"] == 4 and result["governed_event_id"] is not None
    event = db.get(SystemEvent, result["governed_event_id"])
    assert event.event_type == run.GOVERNED_EVENT
    items = {item["master_id"]: item for item in event.payload["classifications"]}
    assert items[db.kept.id]["decision"] == "KEEP_SOURCE_SECTOR" and items[db.kept.id]["sector"] == "صناعي"
    assert items[db.kept.id]["authority_sector"] is None
    assert items[other.id]["decision"] == "MAP_OTHER_TO_UNCLASSIFIED" and items[other.id]["authority_sector"] == "غير مصنف"
    assert items[db.tourism.id]["decision"] == "AUTHORITY_RULE_RECORDED"
    for item in items.values():
        for key in ("positive_evidence", "evidence_fields", "rule_key", "engine_version", "inference_timestamp"):
            assert item[key], (item["master_id"], key)
    # Second run: the Masters are already recorded, so no new event and no new authority row.
    again = run.apply(db, run.plan(db, [db.tourism.id, db.plain.id, db.kept.id, other.id]), backup_id="bk-s2", now=NOW)
    assert again["governed_event_id"] is None and again["skipped_already_recorded"] == 4
    assert db.scalar(select(func.count(SystemEvent.id)).where(SystemEvent.event_type == run.GOVERNED_EVENT)) == 1
    # Source sectors are never changed by the run.
    assert db.get(Opportunity, db.kept.id).sector == "صناعي"
