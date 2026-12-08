"""The hourly reconcile_status_lifecycle honours SYNC_REMOVAL_RECONCILIATION_ENABLED (2026-12-08 incident):
off -> the miss counter changes nothing and never reopens a removal; on -> removed at the threshold;
date-based closures apply either way."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Opportunity, Source, SourceOpportunity
from app.service import reconcile_status_lifecycle

NOW = datetime.now(timezone.utc)
FUTURE = (date.today() + timedelta(days=60)).isoformat()
PAST = (date.today() - timedelta(days=5)).isoformat()
REMOVED = "أزيلت من المصدر"


def _db(*, misses=5, status="متاحة", deadline=FUTURE, raw_status="متاحة"):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = Session(engine)
    source = Source(source_key="alahsa-opportunities", source_name_ar="الأحساء", organization_name="أمانة",
                    base_url="https://example.test", opportunities_url="https://example.test/l", enabled=True,
                    polling_frequency_minutes=360, missing_confirmation_threshold=3, last_successful_sync=NOW)
    db.add(source); db.flush()
    master = Opportunity(canonical_id="LC-1", title_ar="فرصة", normalized_title="فرصة", status=status,
                         primary_publication_platform="x", opportunity_owner="أمانة", city="الأحساء",
                         location_confidence_score=1, location_detection_method="f", location_evidence="f",
                         data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                         last_updated_at=NOW, created_at=NOW, updated_at=NOW, submission_deadline=deadline)
    db.add(master); db.flush()
    record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id="r1",
                               source_title="فرصة", normalized_source_title="فرصة", source_url="https://example.test/r1",
                               raw_status=raw_status, canonical_status=status, raw_dates={"deadline": deadline},
                               raw_data_json={}, first_seen_at=NOW, last_seen_at=NOW, content_hash="h",
                               parser_version="t", missing_successful_checks=misses)
    db.add(record); db.commit()
    return engine, db, master.id, record.id


def _run(db, master_id, record_id):
    result = reconcile_status_lifecycle(db, NOW)
    db.commit()
    return result, db.get(SourceOpportunity, record_id).canonical_status, db.get(Opportunity, master_id).status


def test_switch_off_miss_counter_changes_nothing(monkeypatch):
    monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", "false")
    engine, db, master_id, record_id = _db()
    result, record_status, master_status = _run(db, master_id, record_id)
    assert record_status == master_status == "متاحة"
    assert result["updated_source_statuses"] == result["updated_master_statuses"] == 0
    db.close(); engine.dispose()


@pytest.mark.parametrize("value", ["true", None])
def test_switch_on_removes_at_threshold(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", raising=False)   # unset means true
    else:
        monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", value)
    engine, db, master_id, record_id = _db()
    _, record_status, master_status = _run(db, master_id, record_id)
    assert record_status == master_status == REMOVED
    db.close(); engine.dispose()


def test_switch_on_below_threshold_keeps_the_record(monkeypatch):
    monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", "true")
    engine, db, master_id, record_id = _db(misses=2)
    assert _run(db, master_id, record_id)[1] == "متاحة"
    db.close(); engine.dispose()


def test_switch_off_never_reopens_an_existing_removal(monkeypatch):
    monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", "false")
    engine, db, master_id, record_id = _db(status=REMOVED)
    _, record_status, master_status = _run(db, master_id, record_id)
    assert record_status == master_status == REMOVED
    db.close(); engine.dispose()


@pytest.mark.parametrize("misses", [0, 5])
def test_switch_off_date_closure_still_applies(monkeypatch, misses):
    monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", "false")
    # The date rule closes a record whose source states no explicit status (an explicit "متاحة" is flagged instead).
    engine, db, master_id, record_id = _db(misses=misses, deadline=PAST, raw_status=None)
    _, record_status, master_status = _run(db, master_id, record_id)
    assert record_status == master_status == "منتهية"
    db.close(); engine.dispose()
