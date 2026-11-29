"""Furas scan fix: no LASTRFPSELLDATE filter, "Deleted" -> محذوفة من المصدر, the correction is idempotent."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import furas_scan_fix
from app.archive_rule import archive_condition
from app.models import AuditEvent, Base, ChangeHistory, Opportunity, Source, SourceOpportunity
from app.status_lifecycle import DELETED, REMOVED, canonical_source_status, status_is_historical
from app.standardization import canonical_identity
from app.status_lifecycle import local_today

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)
PAST_MS = int((NOW - timedelta(days=40)).timestamp() * 1000)


def _adapter_section():
    text = (ROOT / "app" / "adapters.py").read_text(encoding="utf-8")
    start = text.index("class FurasAdapter")
    rest = text[start + 1:]
    end = re.search(r"^(class |def )", rest, re.M)
    return text[start:start + 1 + end.start()] if end else text[start:]


# ------------------------------------------------------------------ the scan
def test_the_furas_scan_no_longer_filters_by_lastrfpselldate():
    section = _adapter_section()
    scan = re.search(r"filters=\[(.*?)\]", section, re.S).group(1)
    assert "LASTRFPSELLDATE" not in scan
    assert "OPPORTUNITYACTIVESTATUS='Announced'" in scan and "QualifyingOpportunity=0" in scan
    assert "CITY_ID IN" in section                           # the Al-Ahsa scope is kept
    assert "LASTRFPSELLDATE" in section and "not a reliable" in section   # the reason is recorded in the comment


# ------------------------------------------------------------------ the status mapping
def test_furas_deleted_maps_to_the_new_status_not_the_absence_label():
    assert canonical_source_status("furas", "Deleted")[0] == DELETED == "محذوفة من المصدر"
    assert canonical_identity("status", "Deleted")["label"] == "محذوفة من المصدر"
    assert canonical_identity("status", "Deleted")["label"] != "أزيلت من المصدر"
    assert status_is_historical(DELETED)


def test_absence_removal_keeps_its_own_label():
    assert REMOVED == "أزيلت من المصدر"
    assert canonical_identity("status", "أزيلت من المصدر")["label"] == "أزيلت من المصدر"


def test_announced_maps_to_available():
    assert canonical_source_status("furas", "Announced")[0] == "متاحة"


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        source = Source(source_key="furas", source_name_ar="فرص", organization_name="فرص", base_url="https://f.test",
                        opportunities_url="https://f.test/o", source_type="structured_opportunity_platform", enabled=True)
        session.add(source); session.flush()
        yield session, source
        session.rollback()
    finally:
        session.close()


def _master(session, key, status):
    row = Opportunity(canonical_id=f"FS-{key}", title_ar=f"فرصة {key}", normalized_title=key,
                      primary_publication_platform="fixture", status=status, submission_deadline=None,
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    session.add(row); session.flush()
    return row


def _furas_record(session, source, master, external, raw_status, missing=0):
    so = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=external,
                           source_title=master.title_ar, normalized_source_title=master.normalized_title,
                           source_url="https://f.test/1", raw_dates={}, raw_data_json={"attributes": {
                               "OPPORTUNITYACTIVESTATUS": raw_status, "LASTRFPSELLDATE": PAST_MS, "ENDDATE": PAST_MS}},
                           raw_status=raw_status, canonical_status=REMOVED, missing_successful_checks=missing,
                           last_missing_at=NOW, first_seen_at=NOW, last_seen_at=NOW, content_hash="0" * 64,
                           parser_version="fixture")
    session.add(so); session.flush()
    return so


# ------------------------------------------------------------------ a record with a passed sell date stays available
def test_an_announced_record_with_a_passed_sell_date_stays_available(db):
    session, source = db
    master = _master(session, "passed-sell", "متاحة")
    _furas_record(session, source, master, "ext-passed", "Announced")
    session.commit()
    visible = [Opportunity.merged_into_id.is_(None), archive_condition("current", local_today())]
    assert session.scalar(select(func.count(Opportunity.id)).where(*visible, Opportunity.id == master.id)) == 1


# ------------------------------------------------------------------ the archive rule hides the deleted status
def test_the_deleted_status_is_not_available(db):
    session, source = db
    deleted = _master(session, "deleted", DELETED)
    session.commit()
    visible = [Opportunity.merged_into_id.is_(None), archive_condition("current", local_today())]
    assert session.scalar(select(func.count(Opportunity.id)).where(*visible, Opportunity.id == deleted.id)) == 0


# ------------------------------------------------------------------ the correction
def test_the_correction_restores_announced_and_marks_deleted_with_history_and_audit(db):
    session, source = db
    a = _master(session, "class-a", REMOVED)
    _furas_record(session, source, a, "ext-a", "Announced", missing=41)
    b = _master(session, "class-b", REMOVED)
    _furas_record(session, source, b, "ext-b", "Deleted", missing=72)
    untouched = _master(session, "untouched", REMOVED)
    _furas_record(session, source, untouched, "ext-x", "Announced")
    session.commit()

    changed = furas_scan_fix.apply_correction(session, [a.id], [b.id])
    session.commit()
    assert {c["master_id"] for c in changed} == {a.id, b.id}
    assert session.get(Opportunity, a.id).status == "متاحة"
    assert session.get(Opportunity, b.id).status == DELETED
    assert session.get(Opportunity, untouched.id).status == REMOVED           # not in either list: untouched

    history = session.scalars(select(ChangeHistory).where(ChangeHistory.opportunity_id == a.id)).all()
    assert [(h.previous_value, h.new_value) for h in history] == [(REMOVED, "متاحة")]
    audits = session.scalars(select(AuditEvent).where(AuditEvent.event_type == "FURAS_SCAN_FIX_STATUS")).all()
    assert len(audits) == 2
    assert all(event.request_metadata.get("actor") == "system:furas-scan-fix-correction" for event in audits)
    record = session.scalars(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == "ext-a")).one()
    assert record.missing_successful_checks == 0 and record.last_missing_at is None


def test_the_correction_is_idempotent(db):
    session, source = db
    a = _master(session, "again", REMOVED)
    _furas_record(session, source, a, "ext-again", "Announced")
    session.commit()
    first = furas_scan_fix.apply_correction(session, [a.id], [])
    session.commit()
    second = furas_scan_fix.apply_correction(session, [a.id], [])
    session.commit()
    assert len(first) == 1 and second == []
    assert session.scalar(select(func.count(ChangeHistory.id)).where(ChangeHistory.opportunity_id == a.id)) == 1
    assert session.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.event_type == "FURAS_SCAN_FIX_STATUS")) == 1


def test_the_correction_never_overwrites_a_status_it_did_not_expect(db):
    session, source = db
    other = _master(session, "other", "منتهية")
    _furas_record(session, source, other, "ext-other", "Announced")
    session.commit()
    changed = furas_scan_fix.apply_correction(session, [other.id], [])
    session.commit()
    assert changed[0]["skipped"] is True
    assert session.get(Opportunity, other.id).status == "منتهية"
