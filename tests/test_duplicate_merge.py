"""Furas OBJECTID duplicate merge (D3): same OBJECTID merges through the governed path; anything else is refused."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import duplicate_merge as dm
from app.merge import merge_candidate
from app.models import Base, DuplicateCandidate, Opportunity, Source, SourceOpportunity

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 3)


def _master(db, key, status, deadline):
    row = Opportunity(canonical_id=f"DM-{key}", title_ar=f"فرصة {key}", normalized_title=key, status=status,
                      primary_publication_platform="fixture", submission_deadline=deadline,
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    db.add(row)
    db.flush()
    return row


def _record(db, source, master, key, objectid):
    db.add(SourceOpportunity(
        source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=f"{key}-src",
        source_title=master.title_ar, normalized_source_title=key, source_url=f"https://furas.test/{key}",
        raw_data_json={"attributes": {"OBJECTID": objectid}} if objectid else {}, raw_dates={},
        standardized_data_json={}, raw_status=master.status, canonical_status=master.status,
        first_seen_at=NOW, last_seen_at=NOW, content_hash="0" * 64, parser_version="fixture"))
    db.flush()


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        furas = Source(source_key="furas", source_name_ar="f", organization_name="f", base_url="https://furas.test",
                       opportunities_url="https://furas.test/o", source_type="structured_opportunity_platform", enabled=True)
        session.add(furas)
        session.flush()
        session.furas = furas
        survivor = _master(session, "keep", "متاحة", "2027-02-01")
        loser = _master(session, "dup", "متاحة", "2027-02-01")
        other = _master(session, "other", "متاحة", "2027-02-01")
        _record(session, furas, survivor, "keep", "1823036")
        _record(session, furas, loser, "dup", "1823036")
        _record(session, furas, other, "other", "1999999")
        session.survivor_id, session.loser_id, session.other_id = survivor.id, loser.id, other.id
        session.commit()
        yield session
    finally:
        session.rollback()
        session.close()


def test_same_furas_objectid_merges_and_a_different_one_is_refused(db):
    candidate = DuplicateCandidate(left_opportunity_id=db.survivor_id, right_opportunity_id=db.loser_id,
                                   confidence_score=1.0, status="PENDING", created_at=NOW, explanation_json={})
    db.add(candidate)
    db.flush()
    merge_candidate(db, candidate, performed_by="test")
    assert db.get(Opportunity, db.loser_id).merged_into_id == db.survivor_id

    other = DuplicateCandidate(left_opportunity_id=db.survivor_id, right_opportunity_id=db.other_id,
                               confidence_score=1.0, status="PENDING", created_at=NOW, explanation_json={})
    db.add(other)
    db.flush()
    with pytest.raises(ValueError):
        merge_candidate(db, other, performed_by="test")


def test_plan_lists_the_pair_and_refuses_a_pair_without_a_shared_objectid(db):
    result = dm.plan(db, [{"survivor": db.survivor_id, "loser": db.loser_id},
                          {"survivor": db.survivor_id, "loser": db.other_id}], TODAY)
    assert [(e["survivor"], e["loser"], e["objectid"], e["displayed_change"]) for e in result["entries"]] == \
        [(db.survivor_id, db.loser_id, "1823036", -1)]
    assert result["problems"] == [{"survivor": db.survivor_id, "loser": db.other_id,
                                   "reason": "NO_SINGLE_SHARED_FURAS_OBJECTID"}]


def test_apply_needs_a_backup_and_refuses_a_changed_live_plan(db):
    planned = dm.plan(db, [{"survivor": db.survivor_id, "loser": db.loser_id}], TODAY)
    with pytest.raises(dm.DuplicateMergeRefused):
        dm.apply(db, planned, backup_id="", now=NOW)
    stale = dict(planned, entries=[dict(planned["entries"][0], objectid="0")])
    with pytest.raises(dm.DuplicateMergeRefused):
        dm.apply(db, stale, backup_id="bk-d3", now=NOW)
    assert db.get(Opportunity, db.loser_id).merged_into_id is None


def test_apply_merges_the_planned_pair_and_moves_the_displayed_count_by_one(db):
    planned = dm.plan(db, [{"survivor": db.survivor_id, "loser": db.loser_id}], TODAY)
    result = dm.apply(db, planned, backup_id="bk-d3", now=NOW)
    assert result["displayed_before"] - result["displayed_after"] == 1
    assert db.get(Opportunity, db.loser_id).merged_into_id == db.survivor_id
    assert db.scalar(select(func.count(DuplicateCandidate.id)).where(DuplicateCandidate.status == "MERGED")) == 1
    revert = dm.revert_file(result)
    assert revert["undo"][0]["loser"] == db.loser_id and revert["backup_id"] == "bk-d3"
