"""Governed correction of the masters re-opened by the 2026-12-04 reconcile (app/stale_reopen_correction.py)."""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import stale_reopen_correction as sc
from app.models import Base, ChangeHistory, Opportunity, Source, SourceOpportunity

TODAY = date(2026, 12, 5)
OLD = datetime(2026, 10, 21, 13, 5, tzinfo=timezone.utc)
BATCH = datetime(2026, 12, 4, 11, 0, 23, tzinfo=timezone.utc)
COMMON = dict(primary_publication_platform="fixture", location_confidence_score=1, location_detection_method="fixture",
              location_evidence="fixture", data_quality_score=1, manual_review_required=False,
              first_seen_at=OLD, last_seen_at=OLD, last_updated_at=OLD, created_at=OLD, updated_at=OLD)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(sc, "EXPECTED_MASTER_IDS", (1, 2))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        source = Source(source_key="furas", source_name_ar="فرص", organization_name="x", base_url="https://f.test",
                        opportunities_url="https://f.test/o", enabled=True, polling_frequency_minutes=60,
                        last_successful_sync=datetime(2026, 12, 3, 7, 49, tzinfo=timezone.utc))
        session.add(source); session.flush()
        for master_id in (1, 2):
            row = Opportunity(id=master_id, canonical_id=f"SC-{master_id}", title_ar=f"f{master_id}", normalized_title=f"f{master_id}",
                              status="متاحة", submission_deadline="2026-11-16", **COMMON)
            session.add(row); session.flush()
            session.add(ChangeHistory(opportunity_id=master_id, changed_field="status", previous_value="منتهية",
                                      new_value="متاحة", source_id=None, detected_at=BATCH))
            session.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master_id, source_opportunity_id=f"s{master_id}",
                                          source_title=row.title_ar, normalized_source_title=row.canonical_id,
                                          source_url="https://f.test/x", raw_dates={"deadline": None}, raw_data_json={},
                                          standardized_data_json={}, raw_status="Announced", canonical_status="متاحة",
                                          first_seen_at=OLD, last_seen_at=OLD, content_hash="0" * 64, parser_version="fixture"))
        session.commit()
        yield session
    finally:
        session.rollback()
        session.close()


def test_dry_run_then_apply_expires_the_masters_and_their_records_and_keeps_the_displayed_count(db):
    plan = sc.build_plan(db, today=TODAY)
    assert plan["displayed_before"] == 0 and [e["master_id"] for e in plan["entries"]] == [1, 2]
    revert = sc.revert_file(plan)
    assert {m["status"] for m in revert["masters"]} == {"متاحة"} and {r["canonical_status"] for r in revert["source_records"]} == {"متاحة"}
    result = sc.apply(db, plan, backup_id="bk-test", now=datetime(2026, 12, 5, 9, tzinfo=timezone.utc))
    assert result["displayed_before"] == result["displayed_after"] == 0
    assert {m.status for m in db.scalars(select(Opportunity)).all()} == {"منتهية"}
    assert {r.canonical_status for r in db.scalars(select(SourceOpportunity)).all()} == {"منتهية"}


def test_refuses_a_list_other_than_the_expected_masters(db):
    with pytest.raises(sc.StaleReopenRefused):
        sc.build_plan(db, expected_ids=[1, 3], today=TODAY)


def test_refuses_to_apply_without_a_backup(db):
    plan = sc.build_plan(db, today=TODAY)
    with pytest.raises(sc.StaleReopenRefused):
        sc.apply(db, plan, backup_id="  ")


def test_align_refuses_unless_exactly_the_ten_missing_portal_records_are_present(db):
    plan = sc.build_plan(db, today=TODAY)
    sc.apply(db, plan, backup_id="bk-test", now=datetime(2026, 12, 5, 9, tzinfo=timezone.utc))
    with pytest.raises(sc.StaleReopenRefused):
        sc.build_align_plan(db, today=TODAY)   # fixture records are not missing: not the ten portal records
