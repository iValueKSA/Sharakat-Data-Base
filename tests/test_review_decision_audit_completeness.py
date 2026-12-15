"""Every settled review carries a decision audit event, and legacy gaps are acknowledged, not invented.

Gate HUMAN_DECISION_WITHOUT_AUDIT failed for 168 conflicts on 2026-12-08. They were all audited — actor, rule,
status and evidence — but the writers omitted after_json["decision"], which is what makes an event a decision
audit. The writers are fixed; scripts/complete_review_decision_audit.py handles the rows they already wrote, and
distinguishes an incomplete audit shape from a genuine absence of audit, which it marks as legacy without
claiming anybody decided anything.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.data_quality import evaluate_data_quality
from app.models import AuditEvent, Base, Opportunity, OpportunityConflict, Source, SourceOpportunity
from app.stale_review_rules import apply_plan as apply_stale_plan
from scripts import complete_review_decision_audit as cmd

NOW = datetime(2026, 12, 9, 11, 0, tzinfo=timezone.utc)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    source = Source(source_key="furas", source_name_ar="فرص", organization_name="فرص",
                    base_url="https://f.test", opportunities_url="https://f.test/l", priority=1)
    session.add(source); session.flush()
    master = Opportunity(canonical_id="AH-AUDIT-1", title_ar="فرصة", normalized_title="t",
                         primary_publication_platform="furas", city="الأحساء", status="متاحة", sector="صناعي",
                         activity="تجاري", first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                         created_at=NOW, updated_at=NOW)
    session.add(master); session.flush()
    record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id,
                               source_opportunity_id="F-1", source_title="فرصة", normalized_source_title="t",
                               source_url="https://f.test/1", raw_dates={}, raw_data_json={},
                               standardized_data_json={"fields": {}}, first_seen_at=NOW, last_seen_at=NOW,
                               content_hash="c" * 64, parser_version="fixture")
    session.add(record); session.flush()
    session.ids = (source.id, master.id, record.id)
    try:
        yield session
    finally:
        session.close(); engine.dispose()


def _conflict(db, *, status="OPEN", field="status"):
    source_id, master_id, record_id = db.ids
    row = OpportunityConflict(opportunity_id=master_id, field_name=field, conflict_type="FIELD_VALUE_CONFLICT",
                              selected_value="متاحة", conflicting_value="أزيلت من المصدر",
                              source_id=source_id, source_record_id=record_id, detected_at=NOW, status=status)
    db.add(row); db.flush()
    return row


def test_the_stale_rules_writer_now_records_a_decision(db):
    row = _conflict(db)
    apply_stale_plan(db, [{"conflict_id": row.id, "group": "A", "rule": "A2_UNLISTED_MASTER",
                           "status": "SUPERSEDED", "evidence": {"rule": "A2_UNLISTED_MASTER"}}])
    db.flush()

    event = db.scalar(select(AuditEvent).where(AuditEvent.entity_id == str(row.id)))
    assert event.event_type == "REVIEW_STALE_SUPERSEDED"
    assert event.after_json["decision"] == "STALE_SUPERSEDED", "without this the closure reads as unaudited"
    assert event.request_metadata["review_audit_version"] == "1"
    assert event.request_metadata["human_decision"] is False
    assert db.scalar(select(OpportunityConflict.status).where(OpportunityConflict.id == row.id)) == "SUPERSEDED"


def test_an_incomplete_audit_shape_is_completed_from_the_recorded_event(db):
    row = _conflict(db, status="RESOLVED_KEEP")
    db.add(AuditEvent(user_id=None, event_type="REVIEW_FURAS_DURATION_D1", entity_type="opportunity_conflict",
                      entity_id=str(row.id), before_json={"status": "OPEN"},
                      after_json={"status": "RESOLVED_KEEP", "rule": "D1_UNKNOWN_DURATION"},
                      request_metadata={"actor": "SYSTEM:restandardize_furas_durations", "actor_role": "system"},
                      created_at=NOW - timedelta(days=10)))
    db.commit()
    factory = lambda: db                                   # noqa: E731

    plan = cmd.run(apply=False, session_factory=factory)
    assert plan["selected"] == 1 and plan["by_case"] == {"INCOMPLETE_AUDIT_SHAPE": 1}
    assert db.scalar(select(func.count()).select_from(AuditEvent)) == 1, "a dry run writes nothing"

    cmd.run(apply=True, session_factory=factory)
    written = db.scalar(select(AuditEvent).where(AuditEvent.event_type == cmd.COMPLETED_EVENT))
    assert written.after_json["decision"] == "RECORDED_RESOLVED_KEEP"
    assert written.after_json["decision_source"] == "ORIGINAL_AUDIT_EVENT"
    assert written.after_json["original_actor"] == "SYSTEM:restandardize_furas_durations"
    assert written.after_json["original_recorded_at"] == (NOW - timedelta(days=10)).isoformat()
    assert written.request_metadata["backfilled"] is True
    assert written.request_metadata["human_decision"] is False

    run = evaluate_data_quality(db, scope="full", trigger="test", persist=False)
    gate = next(item for item in run["gates"] if item["gate_key"] == "HUMAN_DECISION_WITHOUT_AUDIT")
    assert gate["status"] == "PASS" and gate["observed"] == 0

    assert cmd.run(apply=True, session_factory=factory)["selected"] == 0, "idempotent"


def test_a_closure_with_no_audit_at_all_is_marked_legacy_and_never_fabricated(db):
    row = _conflict(db, status="RESOLVED")
    row_id = row.id
    db.commit()
    factory = lambda: db                                   # noqa: E731

    plan = cmd.run(apply=False, session_factory=factory)
    assert plan["by_case"] == {"NO_ORIGINAL_AUDIT": 1}
    cmd.run(apply=True, session_factory=factory)

    marker = db.scalar(select(AuditEvent).where(AuditEvent.event_type == cmd.LEGACY_EVENT))
    assert marker.entity_id == str(row_id)
    assert "decision" not in marker.after_json, "no decision may be invented where none was recorded"
    assert marker.after_json["actor_of_original_decision"] == "UNKNOWN_NOT_INVENTED"
    assert marker.after_json["original_decision_timestamp"] == "NOT_STORED"
    assert marker.request_metadata["actor"] == cmd.ACTOR and marker.request_metadata["backfilled"] is True
    assert marker.request_metadata["fabricated_decision"] is False
    assert marker.created_at == NOW or marker.created_at is not None  # recorded now, not backdated
    assert marker.created_at.replace(tzinfo=timezone.utc) > NOW - timedelta(days=1)

    run = evaluate_data_quality(db, scope="full", trigger="test", persist=False)
    gate = next(item for item in run["gates"] if item["gate_key"] == "HUMAN_DECISION_WITHOUT_AUDIT")
    assert gate["status"] == "PASS"
    historical = next(item for item in run["gates"]
                      if item["gate_key"] == "HISTORICAL_REVIEW_AUDIT_INCOMPLETE")["sample_ids"]
    acknowledged = [item for item in historical
                    if isinstance(item, dict)
                    and item.get("classification") == "LEGACY_ACKNOWLEDGED_NO_ORIGINAL_AUDIT"]
    assert [item["review_id"] for item in acknowledged] == [row_id]
    assert acknowledged[0]["actor"] == "UNKNOWN_NOT_INVENTED"

    assert cmd.run(apply=True, session_factory=factory)["selected"] == 0, "idempotent"


def test_a_merged_duplicate_keeps_its_merge_audit_as_the_record(db):
    """MergeAudit is the canonical, reversible record of a merge: no marker may claim audit is absent."""
    from app.models import DuplicateCandidate, MergeAudit

    source_id, master_id, record_id = db.ids
    other = Opportunity(canonical_id="AH-AUDIT-2", title_ar="فرصة", normalized_title="t2",
                        primary_publication_platform="furas", city="الأحساء", status="متاحة", sector="صناعي",
                        activity="تجاري", first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                        created_at=NOW, updated_at=NOW)
    db.add(other); db.flush()
    db.add(DuplicateCandidate(left_opportunity_id=master_id, right_opportunity_id=other.id, confidence_score=0.95,
                              status="MERGED", created_at=NOW))
    db.add(MergeAudit(merged_opportunity_id=other.id, target_opportunity_id=master_id, created_at=NOW,
                      merged_at=NOW, source_record_ids=[]))
    db.commit()
    factory = lambda: db                                   # noqa: E731

    plan = cmd.run(apply=False, session_factory=factory)
    assert [item for item in plan["items"] if item["entity_type"] == "duplicate_candidate"] == []
