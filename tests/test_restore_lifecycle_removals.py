"""scripts/restore_lifecycle_removals.py restores only class (1): removed by the lifecycle task while the switch was
off, then present in a later successful complete sync. Classes (2)/(3), sync removals and audited ones are untouched."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.availability import available_condition
from app.models import AuditEvent, Base, ChangeHistory, Opportunity, Source, SourceOpportunity, SyncJob
from scripts import restore_lifecycle_removals as cmd

NOW = datetime.now(timezone.utc)
REMOVED_AT = NOW - timedelta(days=3)
FUTURE = (date.today() + timedelta(days=60)).isoformat()
REMOVED = "أزيلت من المصدر"


@pytest.fixture(autouse=True)
def switch_off(monkeypatch):
    monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", "false")


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _source(db, key):
    source = Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://example.test",
                    opportunities_url="https://example.test/l", enabled=True, polling_frequency_minutes=360,
                    missing_confirmation_threshold=3, last_successful_sync=NOW)
    db.add(source); db.flush()
    return source


def _removed(db, source, key, *, misses, removal_at=REMOVED_AT, audited=False):
    master = Opportunity(canonical_id=key, title_ar=key, normalized_title=key, status=REMOVED,
                         primary_publication_platform="x", opportunity_owner="أمانة", city="الأحساء",
                         location_confidence_score=1, location_detection_method="f", location_evidence="f",
                         data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                         last_updated_at=NOW, created_at=NOW, updated_at=NOW, submission_deadline=FUTURE)
    db.add(master); db.flush()
    record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=key,
                               source_title=key, normalized_source_title=key, source_url=f"https://example.test/{key}",
                               raw_status="متاحة", canonical_status=REMOVED, raw_dates={"deadline": FUTURE},
                               raw_data_json={}, first_seen_at=NOW, last_seen_at=NOW, content_hash=key,
                               parser_version="t", missing_successful_checks=misses,
                               last_missing_at=NOW - timedelta(hours=1) if misses else None)
    db.add(record); db.flush()
    db.add(ChangeHistory(opportunity_id=master.id, changed_field="source_status", previous_value="متاحة",
                         new_value=REMOVED, source_id=source.id, detected_at=removal_at))
    if audited:
        db.add(AuditEvent(user_id=None, event_type="OTHER_COMMAND", entity_type="source_opportunity",
                          entity_id=str(record.id), request_metadata={}, created_at=removal_at))
    return master.id, record.id


def _job(db, source, start, status="SUCCESS", complete=True):
    db.add(SyncJob(source_id=source.id, started_at=start, finished_at=start + timedelta(minutes=5), status=status,
                   job_state="COMPLETED", pagination_complete=complete))


def _seed(factory) -> dict:
    with factory.begin() as db:
        synced, silent = _source(db, "alahsa-opportunities"), _source(db, "kfu")
        ids = {
            "class1": _removed(db, synced, "present", misses=0),
            "class2": _removed(db, synced, "absent", misses=3),
            "class3": _removed(db, silent, "no-sync-since", misses=0),
            "sync_removal": _removed(db, synced, "removed-by-sync", misses=0, removal_at=REMOVED_AT - timedelta(days=1, minutes=-2)),
            "audited": _removed(db, synced, "audited", misses=0, removal_at=REMOVED_AT - timedelta(hours=5), audited=True),
        }
        _job(db, synced, REMOVED_AT - timedelta(days=1))                     # contains the sync-path removal
        _job(db, synced, REMOVED_AT + timedelta(days=1))                     # later complete success
        _job(db, silent, REMOVED_AT + timedelta(days=1), status="FAILED", complete=False)   # 403 etc.
    return ids


def _status(factory, ids, key):
    with factory() as db:
        return db.get(SourceOpportunity, ids[key][1]).canonical_status, db.get(Opportunity, ids[key][0]).status


def test_empty_database():
    result = cmd.run(apply=True, session_factory=_factory())
    assert result["selected"] == 0 and result["applied"] == 0


def test_only_class_one_is_restored_and_rerun_is_a_no_op():
    factory = _factory()
    ids = _seed(factory)
    dry = cmd.run(apply=False, session_factory=factory)
    assert dry["lifecycle_removals_by_class"] == {1: 1, 2: 1, 3: 1}
    assert [i["source_record_id"] for i in dry["items"]] == [ids["class1"][1]]
    assert _status(factory, ids, "class1") == (REMOVED, REMOVED), "dry run writes nothing"

    first = cmd.run(apply=True, session_factory=factory)
    assert first["applied"] == 1 and first["available_after"] == first["available_before"] + 1
    assert _status(factory, ids, "class1") == ("متاحة", "متاحة")
    for key in ("class2", "class3", "sync_removal", "audited"):
        assert _status(factory, ids, key) == (REMOVED, REMOVED), key
    with factory() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "LIFECYCLE_REMOVAL_RESTORED")).all()
        assert [e.entity_id for e in events] == [str(ids["class1"][1])]

    second = cmd.run(apply=True, session_factory=factory)
    assert second["selected"] == second["applied"] == 0


def test_restored_status_is_re_evaluated_by_deadline():
    factory = _factory()
    ids = _seed(factory)
    with factory.begin() as db:
        record = db.get(SourceOpportunity, ids["class1"][1])
        record.raw_status = None                                              # no explicit status: the date decides
        record.raw_dates = {"deadline": (date.today() - timedelta(days=2)).isoformat()}
    cmd.run(apply=True, session_factory=factory)
    assert _status(factory, ids, "class1") == ("منتهية", "منتهية")
    with factory() as db:
        assert db.get(Opportunity, ids["class1"][0]).id not in set(db.scalars(select(Opportunity.id).where(available_condition())))


def test_switch_on_restores_nothing(monkeypatch):
    monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", "true")
    factory = _factory()
    ids = _seed(factory)
    result = cmd.run(apply=True, session_factory=factory)
    assert result["selected"] == 0 and _status(factory, ids, "class1") == (REMOVED, REMOVED)


def test_refuses_while_a_sync_is_running():
    factory = _factory()
    _seed(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=1, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=False, session_factory=factory)
