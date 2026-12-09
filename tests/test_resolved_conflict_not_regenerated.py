"""A settled review never comes back unless the values materially changed (2026-12-09).

Gate RESOLVED_CONFLICT_REGENERATED_WITHOUT_MATERIAL_CHANGE failed because the status-projection path in
app/service.py looked only for an OPEN row with the same values: once a reviewer had settled the case, the next
sync opened an identical one. Both direct writers now go through queue_conflict_idempotently, which compares the
logical fingerprint — the same normalizers every other review uses — against settled rows as well.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.data_quality import evaluate_data_quality
from app.models import (AuditEvent, Base, Opportunity, OpportunityConflict, Source, SourceOpportunity,
                        SystemEvent)
from app.service import queue_conflict_idempotently

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    source = Source(source_key="alahsa-opportunities", source_name_ar="الأحساء", organization_name="أمانة",
                    base_url="https://x.test", opportunities_url="https://x.test/l", priority=1)
    session.add(source); session.flush()
    master = Opportunity(canonical_id="AH-REGEN-1", title_ar="فرصة", normalized_title="t",
                         primary_publication_platform="alahsa-opportunities", city="الأحساء", status="متاحة",
                         sector="صناعي", activity="تجاري", first_seen_at=NOW, last_seen_at=NOW,
                         last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    session.add(master); session.flush()
    record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id,
                               source_opportunity_id="AH-REGEN-1-src", source_title="فرصة",
                               normalized_source_title="t", source_url="https://x.test/1", raw_dates={},
                               raw_data_json={}, standardized_data_json={"fields": {}}, first_seen_at=NOW,
                               last_seen_at=NOW, content_hash="b" * 64, parser_version="fixture")
    session.add(record); session.flush()
    session.ids = (source.id, master.id, record.id)
    try:
        yield session
    finally:
        session.close(); engine.dispose()


def _queue(db, *, selected="متاحة", conflicting="أزيلت من المصدر | متاحة"):
    source_id, master_id, record_id = db.ids
    return queue_conflict_idempotently(db, opportunity_id=master_id, field_name="status",
                                       conflict_type="FIELD_VALUE_CONFLICT", selected_value=selected,
                                       conflicting_value=conflicting, source_id=source_id,
                                       source_record_id=record_id, detected_at=NOW)


def test_a_settled_status_conflict_is_not_regenerated_by_the_next_sync(db):
    _queue(db); db.flush()
    conflict = db.scalar(select(OpportunityConflict))
    conflict.status = "RESOLVED_KEEP"                  # a reviewer decided
    db.flush()

    _queue(db); db.flush()                             # the same sync evidence arrives again

    rows = db.scalars(select(OpportunityConflict)).all()
    assert len(rows) == 1 and rows[0].status == "RESOLVED_KEEP", "no second case for the same evidence"
    replay = db.scalars(select(SystemEvent).where(SystemEvent.event_type == "SYSTEM_REEVALUATION")).all()
    assert len(replay) == 1 and replay[0].payload["result"] == "NO_MATERIAL_CHANGE"
    assert replay[0].payload["rule"] == "RESOLVED_CONFLICT_MATERIALITY_V1"


def test_a_materially_different_status_still_opens_a_review(db):
    _queue(db); db.flush()
    db.scalar(select(OpportunityConflict)).status = "RESOLVED_KEEP"
    db.flush()

    _queue(db, conflicting="منتهية | متاحة"); db.flush()   # a different value, not a replay

    rows = db.scalars(select(OpportunityConflict).order_by(OpportunityConflict.id)).all()
    assert len(rows) == 2 and rows[1].status == "OPEN"
    assert rows[1].conflicting_value == "منتهية | متاحة"


def test_the_gate_passes_once_no_open_conflict_repeats_a_settled_one(db):
    _queue(db); db.flush()
    db.scalar(select(OpportunityConflict)).status = "RESOLVED_KEEP"
    db.flush()
    _queue(db); db.commit()

    run = evaluate_data_quality(db, scope="full", trigger="test", persist=False)
    gate = next(item for item in run["gates"]
                if item["gate_key"] == "RESOLVED_CONFLICT_REGENERATED_WITHOUT_MATERIAL_CHANGE")
    assert gate["status"] == "PASS" and gate["observed"] == 0
    assert db.scalar(select(func.count()).select_from(OpportunityConflict)) == 1, "nothing deleted"


# ---------------------------------------------------------------- the clean-up command

def test_the_command_carries_the_prior_decision_forward_and_is_idempotent(db):
    """The rows the old path already created are settled by condition, with audit, and never deleted."""
    from app.security import audit
    from scripts import close_regenerated_conflicts as cmd

    _queue(db); db.flush()
    settled = db.scalar(select(OpportunityConflict))
    settled.status = "RESOLVED_KEEP"
    audit(db, "REVIEW_CONFLICT_DECIDED", user_id=7, entity_type="opportunity_conflict", entity_id=str(settled.id),
          after={"status": "RESOLVED_KEEP"}, metadata={"actor": "reviewer@example.test", "human_decision": True})
    db.flush()
    # the pre-fix behaviour: a second identical OPEN row
    db.add(OpportunityConflict(opportunity_id=settled.opportunity_id, field_name="status",
                               conflict_type="FIELD_VALUE_CONFLICT", selected_value=settled.selected_value,
                               conflicting_value=settled.conflicting_value, source_id=settled.source_id,
                               source_record_id=settled.source_record_id, detected_at=NOW, status="OPEN"))
    db.commit()

    factory = lambda: db                                  # noqa: E731 - the fixture session is the unit under test
    plan = cmd.run(apply=False, session_factory=factory)
    assert plan["selected"] == 1 and plan["items"][0]["prior_status"] == "RESOLVED_KEEP"
    assert plan["items"][0]["prior_decision_event"] == "REVIEW_CONFLICT_DECIDED"
    assert plan["applied"] == {"closed": 0, "skipped": 0}
    assert db.scalar(select(func.count()).select_from(OpportunityConflict)
                     .where(OpportunityConflict.status == "OPEN")) == 1, "a dry run changes nothing"

    applied = cmd.run(apply=True, session_factory=factory)
    assert applied["applied"] == {"closed": 1, "skipped": 0}
    assert applied["counts_after"] == {"open_conflicts": 0, "conflict_rows_total": 2}
    event = db.scalars(select(AuditEvent).where(AuditEvent.event_type == cmd.EVENT_TYPE)).all()
    assert len(event) == 1 and event[0].request_metadata["human_decision"] is False
    assert event[0].after_json["prior_decision_actor"] == "reviewer@example.test"

    again = cmd.run(apply=True, session_factory=factory)
    assert again["selected"] == 0 and again["applied"]["closed"] == 0, "idempotent"
    assert db.scalar(select(func.count()).select_from(OpportunityConflict)) == 2, "nothing deleted"
