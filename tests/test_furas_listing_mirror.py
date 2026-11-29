"""Furas public-listing mirror: scan rule, identifier verification, NOT_LISTED never public, idempotent correction."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import furas_listing, furas_listing_mirror
from app.archive_rule import archive_condition
from app.models import Base, ChangeHistory, Opportunity, Source, SourceOpportunity
from app.status_lifecycle import DELETED, NOT_LISTED, REMOVED, local_today, status_is_historical

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)


def _furas_section():
    text = (ROOT / "app" / "adapters.py").read_text(encoding="utf-8")
    start = text.index("class FurasAdapter")
    rest = text[start + 1:]
    end = re.search(r"^(class |def )", rest, re.M)
    return text[start:start + 1 + end.start()] if end else text[start:]


# ------------------------------------------------------------------ the scan mirrors the public listing
def test_the_scan_uses_the_listing_rule_with_the_date_clause():
    scan = re.search(r"filters=\[(.*?)\]", _furas_section(), re.S).group(1)
    assert "LASTRFPSELLDATE >= DATE" in scan
    assert "OPPORTUNITYACTIVESTATUS='Announced'" in scan and "QualifyingOpportunity=0" in scan
    assert "main.js" in _furas_section() and "not a submission deadline" in _furas_section()


def _furas_mapping_section():
    """The per-record mapping lives in the shared module-level function, before the class."""
    text = (ROOT / "app" / "adapters.py").read_text(encoding="utf-8")
    return text[text.index("def furas_raw_from_feature"):text.index("class FurasAdapter")]


def test_the_listing_date_clause_is_not_a_deadline():
    section = _furas_section() + _furas_mapping_section()
    assert "deadline=None" in section
    assert "furas_closing_date" not in section


# ------------------------------------------------------------------ statuses
def test_not_listed_is_historical_and_distinct():
    assert status_is_historical(NOT_LISTED)
    assert NOT_LISTED == "لم تعد معروضة على منصة فرص"
    assert NOT_LISTED not in (REMOVED, DELETED)


# ------------------------------------------------------------------ fixtures
@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        source = Source(source_key="furas", source_name_ar="فرص", organization_name="فرص", base_url="https://f.test",
                        opportunities_url="https://f.test/o", source_type="structured_opportunity_platform", enabled=True)
        session.add(source)
        session.flush()
        yield session, source
        session.rollback()
    finally:
        session.close()


def _master(session, key, status):
    row = Opportunity(canonical_id=f"LM-{key}", title_ar=f"فرصة {key}", normalized_title=key,
                      primary_publication_platform="fixture", status=status, submission_deadline=None,
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    session.add(row)
    session.flush()
    return row


def _record(session, source, master, external, objectid, canonical, missing=0, raw_status="Announced"):
    so = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id if master else None,
                           source_opportunity_id=external, source_title="t", normalized_source_title="t",
                           source_url="https://f.test/1", raw_dates={},
                           raw_data_json={"attributes": {"OBJECTID": objectid, "OPPORTUNITYID": external,
                                                         "OPPORTUNITYACTIVESTATUS": raw_status}},
                           raw_status=raw_status, canonical_status=canonical, missing_successful_checks=missing,
                           first_seen_at=NOW, last_seen_at=NOW, content_hash="0" * 64, parser_version="fixture")
    session.add(so)
    session.flush()
    return so


def _fake_fetch(answers):
    """answers: {objectid: attributes or None}. Serves a fake layer query for objectIds=..."""
    def fetch(url):
        ids = [int(x) for x in url.split("objectIds=")[1].split("&")[0].split(",")]
        return {"features": [{"attributes": answers[i]} for i in ids if answers.get(i)]}
    return fetch


@pytest.fixture
def no_layer(monkeypatch):
    monkeypatch.setattr(furas_listing, "layer_url", lambda: "https://layer.test/0")
    monkeypatch.setattr(furas_listing, "PAUSE_SECONDS", 0)


# ------------------------------------------------------------------ by-identifier verification
def test_announced_but_not_listed_becomes_not_listed_and_is_not_aged(db, no_layer):
    session, source = db
    master = _master(session, "a", "متاحة")
    row = _record(session, source, master, "ext-a", 1001, "متاحة", missing=2)
    session.commit()
    result = furas_listing.verify_listed_absences(
        session, source, set(), NOW,
        fetch=_fake_fetch({1001: {"OBJECTID": 1001, "OPPORTUNITYACTIVESTATUS": "Announced"}}))
    assert "ext-a" in result["keep_present"]
    assert result["summary"]["not_listed"] == 1
    assert row.canonical_status == NOT_LISTED and row.missing_successful_checks == 2
    assert session.get(Opportunity, master.id).status == NOT_LISTED


def test_deleted_at_the_source_becomes_deleted(db, no_layer):
    session, source = db
    master = _master(session, "d", "متاحة")
    row = _record(session, source, master, "ext-d", 1002, "متاحة")
    session.commit()
    result = furas_listing.verify_listed_absences(
        session, source, set(), NOW,
        fetch=_fake_fetch({1002: {"OBJECTID": 1002, "OPPORTUNITYACTIVESTATUS": "Deleted"}}))
    assert row.canonical_status == DELETED and result["summary"]["deleted"] == 1
    assert session.get(Opportunity, master.id).status == DELETED


def test_not_found_is_left_to_the_absence_path(db, no_layer):
    session, source = db
    master = _master(session, "n", "متاحة")
    row = _record(session, source, master, "ext-n", 1003, "متاحة", missing=1)
    session.commit()
    result = furas_listing.verify_listed_absences(session, source, set(), NOW, fetch=_fake_fetch({}))
    assert "ext-n" not in result["keep_present"] and result["summary"]["not_found"] == 1
    assert row.canonical_status == "متاحة"


def test_a_failed_lookup_never_ages_the_record(db, no_layer):
    session, source = db
    master = _master(session, "e", "متاحة")
    row = _record(session, source, master, "ext-e", 1004, "متاحة", missing=0)
    session.commit()

    def boom(url):
        raise OSError("network down")

    result = furas_listing.verify_listed_absences(session, source, set(), NOW, fetch=boom)
    assert "ext-e" in result["keep_present"] and result["summary"]["lookup_error"] == 1
    assert row.canonical_status == "متاحة"


def test_records_still_in_the_listing_scan_are_not_verified(db, no_layer):
    session, source = db
    master = _master(session, "s", "متاحة")
    _record(session, source, master, "ext-s", 1005, "متاحة")
    session.commit()
    result = furas_listing.verify_listed_absences(session, source, {"ext-s"}, NOW, fetch=_fake_fetch({}))
    assert result["summary"]["candidates"] == 0


# ------------------------------------------------------------------ NOT_LISTED is never public
def test_not_listed_is_hidden_from_the_public_view(db):
    session, source = db
    master = _master(session, "hidden", NOT_LISTED)
    session.commit()
    visible = [Opportunity.merged_into_id.is_(None), archive_condition("current", local_today())]
    assert session.scalar(select(func.count(Opportunity.id)).where(*visible, Opportunity.id == master.id)) == 0


# ------------------------------------------------------------------ the correction
def test_the_correction_sets_not_listed_with_history_audit_and_is_idempotent(db):
    session, source = db
    unlisted = _master(session, "unlisted", "متاحة")
    _record(session, source, unlisted, "ext-u", 2001, "متاحة")
    listed = _master(session, "listed", "متاحة")
    _record(session, source, listed, "ext-l", 2002, "متاحة")
    excluded = _master(session, "excluded", "متاحة")
    _record(session, source, excluded, "ext-x", 2003, "متاحة")
    session.commit()
    public = {2002}
    changed = furas_listing_mirror.apply_listing_mirror(session, public, {excluded.id})
    session.commit()
    assert [c["master_id"] for c in changed] == [unlisted.id]
    assert session.get(Opportunity, unlisted.id).status == NOT_LISTED
    assert session.get(Opportunity, listed.id).status == "متاحة"
    assert session.get(Opportunity, excluded.id).status == "متاحة"
    history = session.scalars(select(ChangeHistory).where(ChangeHistory.opportunity_id == unlisted.id)).all()
    assert [(h.previous_value, h.new_value) for h in history] == [("متاحة", NOT_LISTED)]
    again = furas_listing_mirror.apply_listing_mirror(session, public, {excluded.id})
    session.commit()
    assert again == []
    assert session.scalar(select(func.count(ChangeHistory.id)).where(ChangeHistory.opportunity_id == unlisted.id)) == 1
