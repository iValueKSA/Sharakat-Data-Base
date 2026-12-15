"""POST_SYNC_AUTO_RESOLUTION: strict (default) closes only what the master already settles plus the stale-review
A/B/C rules; off closes nothing; the blanket "keep current" never runs after a sync."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.autonomous_review_resolution import post_sync_auto_resolution_mode, resolve_post_sync_reviews
from app.models import AuditEvent, Opportunity, OpportunityConflict, SyncJob
from test_autonomous_review_resolution import fixture

NOW = datetime.now(timezone.utc)


def _setup(monkeypatch):
    """Three OPEN conflicts on one master: settled (master equals competing), closed-master status (A1), undecided."""
    factory, engine, source_id, master_id, record_id, undecided_id = fixture(monkeypatch)
    with factory() as db:
        master = db.get(Opportunity, master_id)
        settled = OpportunityConflict(opportunity_id=master_id, field_name="sector", conflict_type="TAXONOMY_CONFLICT",
                                      selected_value="صناعي", conflicting_value=master.sector, source_id=source_id,
                                      source_record_id=record_id, detected_at=NOW, status="OPEN")
        db.add(settled)
        job = SyncJob(source_id=source_id, started_at=NOW + timedelta(seconds=1), status="RUNNING", job_state="RUNNING")
        db.add(job); db.commit()
        return factory, engine, source_id, master_id, {"settled": settled.id, "undecided": undecided_id}, job.id


def _run(factory, source_id, job_id):
    with factory() as db:
        result = resolve_post_sync_reviews(db, source_id=source_id, job_id=job_id)
        db.commit()
    return result


def _status(factory, conflict_id):
    with factory() as db:
        return db.get(OpportunityConflict, conflict_id).status


@pytest.mark.parametrize("value,expected", [(None, "strict"), ("strict", "strict"), ("off", "off"),
                                            ("OFF", "off"), ("blanket", "strict")])
def test_mode_setting(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("POST_SYNC_AUTO_RESOLUTION", raising=False)
    else:
        monkeypatch.setenv("POST_SYNC_AUTO_RESOLUTION", value)
    assert post_sync_auto_resolution_mode() == expected


def test_strict_closes_the_settled_case_and_keeps_the_undecided_one_open(monkeypatch):
    monkeypatch.setenv("POST_SYNC_AUTO_RESOLUTION", "strict")
    factory, engine, source_id, master_id, ids, job_id = _setup(monkeypatch)
    try:
        with factory() as db:
            before = {k: getattr(db.get(Opportunity, master_id), k) for k in ("sector", "activity", "status")}
        result = _run(factory, source_id, job_id)
        assert result["reviews_auto_resolved"] == 1 and result["reviews_left_open"] == 1
        assert _status(factory, ids["settled"]) == "SUPERSEDED"
        assert _status(factory, ids["undecided"]) == "OPEN", "keep-current never runs automatically"
        with factory() as db:
            assert {k: getattr(db.get(Opportunity, master_id), k) for k in before} == before
            assert db.scalar(select(AuditEvent.id).where(AuditEvent.event_type == "REVIEW_FIELD_KEEP")) is None
    finally:
        engine.dispose()


def test_strict_applies_the_condition_based_stale_rules(monkeypatch):
    monkeypatch.setenv("POST_SYNC_AUTO_RESOLUTION", "strict")
    factory, engine, source_id, master_id, ids, job_id = _setup(monkeypatch)
    try:
        with factory() as db:
            master = db.get(Opportunity, master_id)
            master.status = "منتهية"                                       # closed master, no current source record
            closed = OpportunityConflict(opportunity_id=master_id, field_name="status", conflict_type="FIELD_VALUE_CONFLICT",
                                         selected_value="متاحة", conflicting_value="أزيلت من المصدر | متاحة",
                                         source_id=source_id, source_record_id=db.get(OpportunityConflict, ids["undecided"]).source_record_id,
                                         detected_at=NOW, status="OPEN")
            db.add(closed); db.commit(); closed_id = closed.id
        _run(factory, source_id, job_id)
        assert _status(factory, closed_id) == "SUPERSEDED"
        with factory() as db:
            audit = db.scalar(select(AuditEvent).where(AuditEvent.entity_id == str(closed_id)))
            assert audit.request_metadata["actor"] == "SYSTEM:post_sync_strict"
    finally:
        engine.dispose()


def test_off_closes_nothing(monkeypatch):
    monkeypatch.setenv("POST_SYNC_AUTO_RESOLUTION", "off")
    factory, engine, source_id, _master_id, ids, job_id = _setup(monkeypatch)
    try:
        result = _run(factory, source_id, job_id)
        assert result["reviews_auto_resolved"] == 0
        assert _status(factory, ids["settled"]) == _status(factory, ids["undecided"]) == "OPEN"
        with factory() as db:
            assert db.scalar(select(AuditEvent.id)) is None
    finally:
        engine.dispose()
