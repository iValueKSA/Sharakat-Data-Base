"""A future sync that standardizes a contract duration above 99 years opens one OPEN review conflict (2026-12-08)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.adapters import RawOpportunity
from app.models import Base, Opportunity, OpportunityConflict, Source, SourceOpportunity
from app.service import _safe_record


def _setup():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = Session(engine)
    source = Source(source_key="municipality", source_name_ar="municipality", organization_name="municipality",
                    base_url="https://example.test", opportunities_url="https://example.test", priority=1,
                    polling_frequency_minutes=60, enabled=True, extraction_method="test", notes="",
                    sync_status="HEALTHY", last_record_count=0)
    db.add(source); db.flush()
    return engine, db, source


def _collect(db, source, record):
    counts = {"raw_count": 0, "ahsa_count": 0, "new_count": 0, "duplicate_count": 0, "update_count": 0, "rejected_count": 0}
    _safe_record(db, source, record, counts)
    db.commit()


def _raw(key, duration_text):
    future = (datetime.now(timezone.utc).date() + timedelta(days=30)).isoformat()
    return RawOpportunity(key, "فرصة تشغيل منشأة بالأحساء", f"https://example.test/{key}", location="الأحساء",
                          area_text="4900 م²", deadline=future, status="متاحة", reference=f"REF-{key}",
                          description="فرصة تشغيل منشأة بالأحساء", contract_text=duration_text, raw={"fixture": True})


def test_future_sync_opens_one_open_duration_review_and_keeps_master_empty():
    engine, db, source = _setup()
    _collect(db, source, _raw("dur-1", "2763٫05 سنة"))
    master = db.scalars(select(Opportunity)).one()
    assert master.contract_duration_years is None
    conflicts = db.scalars(select(OpportunityConflict)).all()
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert conflict.conflict_type == "DURATION_OUT_OF_RANGE" and conflict.status == "OPEN"
    assert conflict.field_name == "contract_duration_years" and conflict.selected_value == "غير محدد"
    assert "2763٫05" in conflict.conflicting_value and "99" in conflict.conflicting_value
    record = db.scalars(select(SourceOpportunity)).one()
    assert conflict.source_record_id == record.id and conflict.source_id == source.id

    # The same record observed again does not open a second case.
    _collect(db, source, _raw("dur-1", "2763٫05 سنة"))
    assert len(db.scalars(select(OpportunityConflict)).all()) == 1
    db.close(); engine.dispose()


def test_valid_duration_opens_no_review():
    engine, db, source = _setup()
    _collect(db, source, _raw("dur-ok", "25 سنة"))
    assert db.scalars(select(OpportunityConflict)).all() == []
    db.close(); engine.dispose()
