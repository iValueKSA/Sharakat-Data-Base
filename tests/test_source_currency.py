"""A stale source record never keeps an expired Master available (app/source_currency.py).

Pattern of 2026-12-04 (10 masters made visible by the hourly reconcile): a past-deadline Master, a portal record with
the passed deadline that is no longer seen, and a Furas record with no deadline and an open status that is also not
seen in the source's latest sync. Only a CURRENT open record may keep a Master open.
"""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.archive_rule import archive_condition
from app.availability import available_condition
from app.models import Base, Opportunity, Source, SourceOpportunity
from app.source_currency import current_record_clause, record_is_current

TODAY = date(2026, 12, 5)
RULE_NOON = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)   # the rule measures its windows from noon of TODAY


@pytest.fixture(autouse=True)
def _frozen_currency_clock(monkeypatch):
    """The currency window reads the real clock. These fixtures are written for one fixed moment, so pin it here."""
    from app import archive_rule, deadline_display, source_currency
    for module in (source_currency, archive_rule, deadline_display):
        monkeypatch.setattr(module, "currency_moment", lambda: RULE_NOON)

FRESH_SYNC = RULE_NOON - timedelta(minutes=30)                  # a source that synced 30 minutes before the rule moment
OLD_SYNC = datetime(2026, 12, 3, 7, 49, tzinfo=timezone.utc)    # a source whose last successful sync is two days old
OLD_SEEN = datetime(2026, 10, 21, 13, 5, tzinfo=timezone.utc)   # the record was last seen in October
COMMON = dict(primary_publication_platform="fixture", location_confidence_score=1, location_detection_method="fixture",
              location_evidence="fixture", data_quality_score=1, manual_review_required=False,
              first_seen_at=OLD_SEEN, last_seen_at=OLD_SEEN, last_updated_at=OLD_SEEN, created_at=OLD_SEEN, updated_at=OLD_SEEN)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        furas = Source(source_key="furas", source_name_ar="فرص", organization_name="x", base_url="https://f.test",
                       opportunities_url="https://f.test/o", enabled=True, polling_frequency_minutes=60, last_successful_sync=OLD_SYNC)
        portal = Source(source_key="alahsa-opportunities", source_name_ar="الأحساء", organization_name="x",
                        base_url="https://a.test", opportunities_url="https://a.test/o", enabled=True,
                        polling_frequency_minutes=60, last_successful_sync=FRESH_SYNC)
        other = Source(source_key="other-portal", source_name_ar="أخرى", organization_name="x", base_url="https://o.test",
                       opportunities_url="https://o.test/o", enabled=True, polling_frequency_minutes=60, last_successful_sync=FRESH_SYNC)
        session.add_all([furas, portal, other]); session.flush()
        session.furas, session.portal, session.other = furas, portal, other

        def master(key, deadline):
            row = Opportunity(canonical_id=f"SC-{key}", title_ar=key, normalized_title=key, status="متاحة",
                              submission_deadline=deadline, **COMMON)
            session.add(row); session.flush()
            return row

        def record(row, source, canonical, deadline, seen, missing=0):
            session.add(SourceOpportunity(source_id=source.id, master_opportunity_id=row.id, source_opportunity_id=f"{row.canonical_id}-{source.source_key}",
                                          source_title=row.title_ar, normalized_source_title=row.canonical_id,
                                          source_url=f"https://{source.source_key}.test/{row.canonical_id}",
                                          raw_dates={"deadline": deadline}, raw_data_json={}, standardized_data_json={},
                                          raw_status=canonical, canonical_status=canonical, first_seen_at=OLD_SEEN,
                                          last_seen_at=seen, missing_successful_checks=missing, content_hash="0" * 64,
                                          parser_version="fixture"))
            session.flush()

        # 10-master pattern: stale open Furas record (no deadline) + stale portal record with a passed deadline.
        session.ten = master("TEN", "2026-11-16")
        record(session.ten, furas, "متاحة", None, OLD_SEEN)
        record(session.ten, portal, "متاحة", "2026-11-16", OLD_SEEN, missing=3)
        # Stale open record on a Master whose deadline passed, with no other source: not available.
        session.stale_only = master("STALE-ONLY", "2026-11-20")
        record(session.stale_only, furas, "متاحة", None, OLD_SEEN)
        # Fresh open record (no deadline) on a Master whose deadline passed: available (the source says so now).
        session.fresh_open = master("FRESH-OPEN", "2026-11-20")
        record(session.fresh_open, portal, "متاحة", None, RULE_NOON - timedelta(minutes=20))
        # Fresh open record, but a current source reports the deadline as passed: not available.
        session.fresh_but_passed = master("FRESH-BUT-PASSED", "2026-11-20")
        record(session.fresh_but_passed, portal, "متاحة", None, RULE_NOON - timedelta(minutes=20))
        record(session.fresh_but_passed, other, "متاحة", "2026-11-20", RULE_NOON - timedelta(minutes=20))
        session.commit()
        yield session
    finally:
        session.rollback()
        session.close()


def _available_ids(session):
    return set(session.scalars(select(Opportunity.id).where(available_condition(TODAY))).all())


def test_stale_open_record_never_keeps_an_expired_master_available(db):
    available = _available_ids(db)
    assert db.ten.id not in available          # the 10-master pattern
    assert db.stale_only.id not in available   # a stale record alone


def test_fresh_open_record_keeps_a_master_available_when_no_current_source_reports_a_passed_deadline(db):
    assert db.fresh_open.id in _available_ids(db)


def test_current_passed_deadline_blocks_even_with_an_open_record(db):
    assert db.fresh_but_passed.id not in _available_ids(db)


def test_archive_view_agrees_with_the_availability_rule(db):
    current = set(db.scalars(select(Opportunity.id).where(archive_condition("current", TODAY))).all())
    assert current == _available_ids(db)     # no UNKNOWN status in this fixture, so the two definitions are equal
    assert db.ten.id not in current


def test_python_and_sql_currency_agree_on_every_record(db):
    rows = db.execute(select(SourceOpportunity, Source).join(Source, Source.id == SourceOpportunity.source_id)).all()
    sql_ids = set(db.scalars(select(SourceOpportunity.id).join(Source, Source.id == SourceOpportunity.source_id)
                             .where(current_record_clause(RULE_NOON))).all())
    python_ids = {record.id for record, source in rows if record_is_current(record, source, RULE_NOON)}
    assert sql_ids == python_ids
    assert python_ids, "the fresh portal records must be current"
    assert all(not record_is_current(record, source, RULE_NOON) for record, source in rows if source.source_key == "furas")


def test_reconcile_gate_refuses_to_re_derive_a_stale_record(db):
    furas_record = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == db.ten.id,
                                                              SourceOpportunity.source_id == db.furas.id)).one()
    assert not record_is_current(furas_record, db.furas, RULE_NOON)


def test_a_successful_sync_marks_the_records_it_saw_and_nothing_else(db, monkeypatch):
    """Every successful sync sets last_seen_at on the records it saw. It never changes status, misses or removals."""
    from app import service
    from app.models import SourceOpportunity as SO
    seen_now = RULE_NOON - timedelta(minutes=5)
    rows = db.scalars(select(SO).where(SO.source_id == db.furas.id)).all()
    assert rows and all(not record_is_current(r, db.furas, RULE_NOON) for r in rows)   # Furas source is stale
    db.furas.last_successful_sync = RULE_NOON - timedelta(minutes=5)                     # ... until its sync succeeds
    before = {r.id: (r.canonical_status, r.missing_successful_checks) for r in rows}
    marked = service.mark_seen_records(db, db.furas, {r.source_opportunity_id for r in rows}, seen_now)
    assert marked == len(rows)
    for r in rows:
        assert r.last_seen_at.replace(tzinfo=timezone.utc) == seen_now
        assert (r.canonical_status, r.missing_successful_checks) == before[r.id]
        assert record_is_current(r, db.furas, RULE_NOON)
    other = db.scalars(select(SO).where(SO.source_id == db.portal.id)).all()
    assert all(r.source_opportunity_id not in {x.source_opportunity_id for x in rows} for r in other)


def test_stale_records_that_disagree_raise_no_review_but_a_current_one_does(db):
    """2026-12-05: ten masters were queued for review by a stale Furas record against a missing portal record.
    The projection is unchanged; only a CURRENT linked record may raise the review."""
    from app import service
    from app.models import Opportunity as Op, OpportunityConflict

    def add_master(key):
        row = Op(canonical_id=f"SC-{key}", title_ar=key, normalized_title=key, status="منتهية",
                 submission_deadline="2026-11-20", **COMMON)
        db.add(row); db.flush()
        return row

    def add_record(row, source, status, seen, missing):
        db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=row.id,
                                 source_opportunity_id=f"{row.canonical_id}-{source.source_key}", source_title=row.title_ar,
                                 normalized_source_title=row.canonical_id, source_url=f"https://x.test/{row.canonical_id}-{source.source_key}",
                                 raw_dates={}, raw_data_json={}, standardized_data_json={}, raw_status=status, canonical_status=status,
                                 first_seen_at=OLD_SEEN, last_seen_at=seen, missing_successful_checks=missing,
                                 content_hash="0" * 64, parser_version="fixture"))
        db.flush()

    stale = add_master("STALE-PAIR")
    add_record(stale, db.furas, "منتهية", OLD_SEEN, 0)
    add_record(stale, db.portal, "أزيلت من المصدر", OLD_SEEN, 4)
    live = add_master("LIVE-PAIR")
    add_record(live, db.furas, "منتهية", OLD_SEEN, 0)
    add_record(live, db.portal, "أزيلت من المصدر", RULE_NOON - timedelta(minutes=20), 0)
    db.commit()
    stale_status, live_status = stale.status, live.status
    service.reconcile_status_lifecycle(db, checked_at=RULE_NOON)
    db.commit()
    reviewed = set(db.scalars(select(OpportunityConflict.opportunity_id)).all())
    assert stale.id not in reviewed
    assert live.id in reviewed
    assert (stale.status, live.status) == (stale_status, live_status)   # the projection did not change
