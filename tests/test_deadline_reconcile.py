"""Governed deadline reconcile: only masters whose deadline passed, not displayed, with no source still open."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import deadline_reconcile as dr
from app.availability import available_condition
from app.models import Base, Opportunity, Source, SourceOpportunity

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
SEEN = datetime(2026, 12, 3, 11, 30, tzinfo=timezone.utc)   # inside the 2-interval window before noon TODAY
TODAY = date(2026, 12, 3)


@pytest.fixture(autouse=True)
def _frozen_currency_clock(monkeypatch):
    """The currency window reads the real clock. These fixtures are written for one fixed moment, so pin it here."""
    from app import archive_rule, deadline_display, source_currency
    for module in (source_currency, archive_rule, deadline_display):
        monkeypatch.setattr(module, "currency_moment", lambda: NOW)



@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        # The source synced just before the rule's moment (noon of TODAY), so its records are CURRENT.
        source = Source(source_key="fixture", source_name_ar="x", organization_name="x", base_url="https://x.test",
                        opportunities_url="https://x.test/o", source_type="structured_opportunity_platform", enabled=True,
                        polling_frequency_minutes=60, last_successful_sync=SEEN)
        session.add(source)
        session.flush()
        session.source = source

        def master(key, status, deadline, raw_deadline):
            row = Opportunity(canonical_id=f"DR-{key}", title_ar=f"فرصة {key}", normalized_title=key,
                              primary_publication_platform="fixture", status=status, submission_deadline=deadline,
                              location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                              data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                              last_updated_at=NOW, created_at=NOW, updated_at=NOW)
            session.add(row)
            session.flush()
            session.add(SourceOpportunity(
                source_id=source.id, master_opportunity_id=row.id, source_opportunity_id=f"DR-{key}-src",
                source_title=row.title_ar, normalized_source_title=key, source_url="https://x.test/1",
                raw_dates={"deadline": raw_deadline} if raw_deadline else {}, raw_data_json={}, standardized_data_json={},
                raw_status=status, canonical_status=status, first_seen_at=NOW, last_seen_at=SEEN,
                content_hash="0" * 64, parser_version="fixture"))
            session.flush()
            return row

        session.expired_ok = master("expired_ok", "متاحة", "2026-11-17", "2026-11-17")
        session.still_open = master("still_open", "متاحة", "2026-11-20", "2027-01-15")
        session.future = master("future", "متاحة", "2027-02-01", "2027-02-01")
        session.unknown = master("unknown", "حالة غير معروفة", "2026-11-01", None)
        session.commit()
        yield session
    finally:
        session.rollback()
        session.close()


def test_classify_expires_only_passed_non_displayed_masters_without_open_source(db):
    plan = dr.classify(db, TODAY)
    assert [e["master_id"] for e in plan["entries"]] == [db.expired_ok.id]
    reasons = {x["master_id"]: x["reason"] for x in plan["excluded"]}
    # still_open: its master deadline passed, but an enabled source is still متاحة with a future deadline,
    # so the unified availability rule displays it; it is therefore excluded as DISPLAYED, never expired.
    assert reasons == {db.still_open.id: "DISPLAYED"}
    assert db.still_open.id not in [e["master_id"] for e in plan["entries"]]


def test_apply_is_refused_without_backup_or_for_a_stale_plan(db):
    plan = dr.classify(db, TODAY)
    with pytest.raises(dr.ReconcileRefused):
        dr.apply(db, plan, backup_id="", now=NOW)
    stale = dict(plan, entries=plan["entries"] + [dict(plan["entries"][0], master_id=999999)])
    with pytest.raises(dr.ReconcileRefused):
        dr.apply(db, stale, backup_id="bk-3", now=NOW)
    assert db.get(Opportunity, db.expired_ok.id).status == "متاحة"


def test_apply_expires_master_and_its_records_and_keeps_displayed_count(db):
    plan = dr.classify(db, TODAY)
    before = db.scalar(select(func.count(Opportunity.id)).where(Opportunity.merged_into_id.is_(None), available_condition(TODAY)))
    result = dr.apply(db, plan, backup_id="bk-3", now=NOW)
    assert result["displayed_before"] == result["displayed_after"] == before
    master = db.get(Opportunity, db.expired_ok.id)
    assert master.status == dr.EXPIRED
    record = db.scalar(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master.id))
    assert record.canonical_status == dr.EXPIRED
    assert db.get(Opportunity, db.still_open.id).status == "متاحة"
    assert revert_ok(plan)


def revert_ok(plan) -> bool:
    revert = dr.revert_file(plan)
    return revert["masters"][0]["status"] == "متاحة" and revert["masters"][0]["master_id"] == plan["entries"][0]["master_id"]
