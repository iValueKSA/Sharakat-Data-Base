"""Duplicate review round: the entity-resolution rules (taxonomy suffix, neutral location, lot numbers), the reopen,
pending-candidate and governed-merge commands (dry run and apply on a temporary database), and the sync guard.
All records are generated here."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.entity_resolution import compare_source_records
from app.lot_numbers import lot_numbers_conflict
from app.models import AuditEvent, Base, DuplicateCandidate, Opportunity, Source, SourceOpportunity, SyncJob
from app.stale_review_rules import SyncRunning

NOW = datetime.now(timezone.utc)


def record(key, external_id, title, *, location=None, area="321204.45", city=None):
    return SimpleNamespace(source_opportunity_id=external_id, source_reference_number=None, source_title=title,
        source_owner="أمانة الأحساء", raw_location=location, raw_area=area, raw_dates={"deadline": None},
        raw_status="متاحة", raw_data_json={"attributes": {"CITYNAME": city} if city else {}, "geometry": {}, "details": {}},
        source_url=f"https://{key}.example/{external_id}", source=SimpleNamespace(source_key=key))


GARDEN = "انشاء و تشغيل و صيانة حديقة وتطوير مشتل الأمانة المركزي"


# ---- Entity resolution: the suffix, the neutral location, the lot numbers -----------------------------------------

def test_a_858_691_style_pair_becomes_a_candidate_and_is_never_auto_merged():
    alahsa = record("alahsa-opportunities", "858", GARDEN, location=None)
    furas = record("furas", "691", GARDEN + " - أنشطة تجارية - عام", location="الاحساء حي المشاتل", city="الأحساء")
    features = compare_source_records(alahsa, furas)
    assert features["title_similarity"] == 1.0          # the taxonomy suffix is not compared
    assert features["location_unknown"] is True and features["neutral_location_gate"] is True
    assert features["current_duplicate_score"] >= .75   # a candidate
    assert features["auto_merge_safe"] is False         # never automatic


def test_same_scheme_lots_with_equal_area_do_not_become_candidates():
    lot_428 = record("alahsa-opportunities", "1", "إنشاء وتشغيل وصيانة مستودع للقطعة رقم 428 و 429 بالمخطط رقم 154/14", location=None)
    lot_426 = record("furas", "2", "إنشاء وتشغيل وصيانة مستودع للقطعة رقم 426 و 427 بالمخطط رقم 154/14", location="العيون", city="العيون")
    features = compare_source_records(lot_428, lot_426)
    assert features["lot_conflict"] is True
    assert features["current_duplicate_score"] < .75 and features["auto_merge_safe"] is False


def test_a_neutral_location_with_different_areas_stays_below_the_candidate_line():
    alahsa = record("alahsa-opportunities", "3", GARDEN, location=None, area="1000")
    furas = record("furas", "4", GARDEN, location=None, area="1100", city="الأحساء")
    features = compare_source_records(alahsa, furas)
    assert features["neutral_location_gate"] is False
    assert features["current_duplicate_score"] <= .5 and features["auto_merge_safe"] is False


def test_lot_numbers_conflict_only_when_both_titles_carry_different_numbers():
    assert lot_numbers_conflict("للقطعة رقم 428 و 429", "للقطعة رقم 426 و 427") is True
    assert lot_numbers_conflict("للقطعة رقم 428", "للقطعة رقم ٤٢٨") is False          # Arabic digits are the same number
    assert lot_numbers_conflict("حديقة", "حديقة رقم 3") is False                   # one side has no number


# ---- Commands on a temporary database -------------------------------------------------------------------------------

@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    from app import service
    service.seed_sources(session)
    session.commit()
    yield session
    session.close()
    engine.dispose()


def _master(db, index, *, title, area, platform, links):
    master = Opportunity(canonical_id=f"DR-{index}", title_ar=title, normalized_title=title, primary_publication_platform=platform,
                         status="متاحة", submission_deadline=None, sector="السياحة", land_area_sqm=area, city="الأحساء",
                         location_confidence_score=1, location_detection_method="f", location_evidence="f", data_quality_score=1,
                         manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                         created_at=NOW, updated_at=NOW)
    db.add(master); db.flush()
    for key in links:
        source = db.scalar(select(Source).where(Source.source_key == key))
        db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=f"S-{index}-{key}",
            source_title=title, normalized_source_title=title, source_url=f"https://x.example/{index}/{key}",
            raw_status="متاح", canonical_status="متاحة", raw_area=str(area), first_seen_at=NOW, last_seen_at=NOW,
            content_hash="h" * 64, parser_version="test"))
    return master


def _closed_by(db, candidate, *, system):
    actor_kwargs = dict(user_id=None, request_metadata={"actor": "SYSTEM", "actor_role": "system", "decision_kind": "AUTONOMOUS"}) \
        if system else dict(user_id=1, request_metadata={"actor": "Reviewer", "actor_role": "admin", "decision_kind": "HUMAN"})
    db.add(AuditEvent(event_type="REVIEW_DUPLICATE_REJECTED", entity_type="duplicate_candidate", entity_id=str(candidate.id),
                      after_json={"status": "REJECTED"}, created_at=NOW, **actor_kwargs))


def test_reopen_reopens_only_system_closed_candidates_and_is_idempotent(db):
    from app.duplicate_review_admin import apply_reopen, reopen_plan
    a = _master(db, 1, title="فرصة نموذجية", area=800, platform="fixture", links=("furas",))
    b = _master(db, 2, title="فرصة نموذجية", area=800, platform="fixture", links=("alahsa-opportunities",))
    c = _master(db, 3, title="فرصة أخرى", area=900, platform="fixture", links=("furas",))
    d = _master(db, 4, title="فرصة أخرى", area=900, platform="fixture", links=("alahsa-opportunities",))
    system_row = DuplicateCandidate(left_opportunity_id=a.id, right_opportunity_id=b.id, confidence_score=.8, status="REJECTED", created_at=NOW, explanation_json={})
    human_row = DuplicateCandidate(left_opportunity_id=c.id, right_opportunity_id=d.id, confidence_score=.8, status="REJECTED", created_at=NOW, explanation_json={})
    db.add_all([system_row, human_row]); db.flush()
    _closed_by(db, system_row, system=True)
    _closed_by(db, human_row, system=False)
    db.commit()
    plan = reopen_plan(db, [system_row.id, human_row.id])
    assert [e["candidate_id"] for e in plan["entries"]] == [system_row.id]
    assert plan["skipped"] == [(human_row.id, "HUMAN_DECISION")]
    assert apply_reopen(db, plan) == 1
    db.refresh(system_row)
    assert system_row.status == "PENDING"
    assert db.scalar(select(AuditEvent.id).where(AuditEvent.event_type == "DUPLICATE_CANDIDATE_REOPENED")) is not None
    again = reopen_plan(db, [system_row.id])
    assert again["entries"] == [] and again["skipped"] == [(system_row.id, "ALREADY_PENDING")]
    assert apply_reopen(db, again) == 0


def test_pending_candidates_are_created_once_and_never_over_a_decision(db):
    from app.duplicate_candidate_finder import find_pairs
    from app.duplicate_review_admin import apply_pending, pending_plan
    long_title = GARDEN + " بمساحة معتمدة وفق المخطط الحالي للبلدية وتطوير الموقع وفق الاشتراطات"
    _master(db, 10, title=long_title, area=500, platform="fixture", links=("furas",))
    _master(db, 11, title=long_title.replace("الحالي", "المعتمد"), area=500, platform="fixture", links=("alahsa-opportunities",))
    db.commit()
    pairs = [p for p in find_pairs(db)["pairs"] if p.confidence == "MEDIUM"]
    assert len(pairs) == 1                                         # a medium pair is found (the test would be vacuous otherwise)
    plan = pending_plan(db, pairs)
    assert len(plan["entries"]) == 1 and plan["skipped"] == []
    assert apply_pending(db, plan) == 1
    assert db.query(DuplicateCandidate).one().status == "PENDING"
    assert apply_pending(db, pending_plan(db, pairs)) == 0         # a re-run creates nothing
    assert db.query(DuplicateCandidate).count() == 1


def test_governed_merge_plan_then_apply_once(db):
    from app.governed_duplicate_merge import apply, plan
    survivor = _master(db, 20, title=GARDEN, area=321204.45, platform="منصة", links=("alahsa-opportunities",))
    loser = _master(db, 21, title=GARDEN, area=321204.45, platform="فرص", links=("furas",))
    db.commit()
    preview = plan(db, [(survivor.id, loser.id)])
    assert preview["problems"] == []
    entry = preview["entries"][0]
    assert entry["already_merged"] is False and entry["records_move"][0]["source"] == "furas"
    assert preview["available_after"] == preview["available_before"] - 1
    result = apply(db, [(survivor.id, loser.id)])
    assert len(result["merged"]) == 1
    db.refresh(loser)
    assert loser.merged_into_id == survivor.id
    assert db.scalar(select(DuplicateCandidate.status).where(DuplicateCandidate.left_opportunity_id == survivor.id)) == "MERGED"
    assert apply(db, [(survivor.id, loser.id)])["merged"] == []           # idempotent


def test_governed_merge_refuses_while_a_sync_is_running(db):
    from app.governed_duplicate_merge import apply
    survivor = _master(db, 30, title=GARDEN, area=1000, platform="منصة", links=("alahsa-opportunities",))
    loser = _master(db, 31, title=GARDEN, area=1000, platform="فرص", links=("furas",))
    source = db.scalar(select(Source).where(Source.source_key == "furas"))
    db.add(SyncJob(source_id=source.id, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    db.commit()
    with pytest.raises(SyncRunning):
        apply(db, [(survivor.id, loser.id)])
    db.rollback()
    assert db.get(Opportunity, loser.id).merged_into_id is None


# ---- Live-safe selection: the same re-check for selected and typed pairs; condition-based reopen ---------------------

def test_a_pair_with_different_lots_is_refused_even_when_passed_by_id(db):
    from app.governed_duplicate_merge import apply, plan
    survivor = _master(db, 40, title="إنشاء مستودع للقطعة رقم 426 و 427", area=8200, platform="منصة", links=("alahsa-opportunities",))
    loser = _master(db, 41, title="إنشاء مستودع للقطعة رقم 428 و 429", area=8200, platform="فرص", links=("furas",))
    db.commit()
    preview = plan(db, [(survivor.id, loser.id)])
    assert preview["problems"] and "LOT_OR_UNIT_NUMBERS_DIFFER" in preview["problems"][0]["reason"]
    with pytest.raises(ValueError):
        apply(db, [(survivor.id, loser.id)])
    db.refresh(loser)
    assert loser.merged_into_id is None                              # nothing was written


def test_a_pair_with_areas_more_than_one_percent_apart_is_refused_even_when_passed_by_id(db):
    from app.governed_duplicate_merge import plan
    survivor = _master(db, 42, title=GARDEN, area=1000, platform="منصة", links=("alahsa-opportunities",))
    loser = _master(db, 43, title=GARDEN, area=1100, platform="فرص", links=("furas",))
    db.commit()
    reason = plan(db, [(survivor.id, loser.id)])["problems"][0]["reason"]
    assert "AREA_DIFFERS" in reason


def test_a_typed_pair_with_the_higher_id_first_is_refused(db):
    from app.governed_duplicate_merge import plan
    first = _master(db, 44, title=GARDEN, area=500, platform="منصة", links=("alahsa-opportunities",))
    second = _master(db, 45, title=GARDEN, area=500, platform="فرص", links=("furas",))
    db.commit()
    assert "SURVIVOR_MUST_BE_LOWER_ID" in plan(db, [(second.id, first.id)])["problems"][0]["reason"]


def test_high_selection_merges_only_pairs_that_pass_the_same_checks(db):
    from app.duplicate_candidate_finder import select_pairs
    from app.governed_duplicate_merge import apply, plan
    survivor = _master(db, 50, title=GARDEN, area=700, platform="منصة", links=("alahsa-opportunities",))
    loser = _master(db, 51, title=GARDEN, area=700, platform="فرص", links=("furas",))
    db.commit()
    pairs = select_pairs(db, "HIGH")
    assert pairs == [(survivor.id, loser.id)]
    assert plan(db, pairs)["problems"] == []
    result = apply(db, pairs, selection="HIGH_CONFIDENCE_SELECTION")
    assert len(result["merged"]) == 1
    event = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "DUPLICATE_MERGED_GOVERNED").order_by(AuditEvent.id.desc()))
    assert event.after_json["survivor_rule"] == "LOWER_ID"
    assert event.after_json["selection"] == "HIGH_CONFIDENCE_SELECTION"


def test_medium_pairs_are_never_selected_for_a_merge(db):
    from app.duplicate_candidate_finder import select_pairs
    with pytest.raises(ValueError):
        select_pairs(db, "MEDIUM")


def test_reopen_is_selected_by_condition_and_never_reopens_a_human_decision(db):
    from app.duplicate_review_admin import apply_reopen, condition_reopen_plan
    a = _master(db, 60, title="فرصة تجريبية", area=300, platform="fixture", links=("furas",))
    b = _master(db, 61, title="فرصة تجريبية", area=300, platform="fixture", links=("alahsa-opportunities",))
    c = _master(db, 62, title="فرصة أخرى تجريبية", area=400, platform="fixture", links=("furas",))
    d = _master(db, 63, title="فرصة أخرى تجريبية", area=400, platform="fixture", links=("alahsa-opportunities",))
    system_row = DuplicateCandidate(left_opportunity_id=a.id, right_opportunity_id=b.id, confidence_score=.8, status="REJECTED", created_at=NOW, explanation_json={})
    human_row = DuplicateCandidate(left_opportunity_id=c.id, right_opportunity_id=d.id, confidence_score=.8, status="REJECTED", created_at=NOW, explanation_json={})
    db.add_all([system_row, human_row]); db.flush()
    _closed_by(db, system_row, system=True)
    _closed_by(db, human_row, system=False)
    db.commit()
    plan = condition_reopen_plan(db)
    assert [e["candidate_id"] for e in plan["entries"]] == [system_row.id]
    assert (human_row.id, "HUMAN_DECISION") in plan["skipped"]
    assert apply_reopen(db, plan) == 1
    db.refresh(human_row)
    assert human_row.status == "REJECTED"                            # a person's decision is untouched


def test_system_closure_reopens_only_when_the_pair_passes_the_merge_checks(db):
    from app.duplicate_review_admin import apply_reopen, condition_reopen_plan
    ok_a = _master(db, 70, title="مشروع متطابق", area=640, platform="fixture", links=("furas",))
    ok_b = _master(db, 71, title="مشروع متطابق", area=640, platform="fixture", links=("alahsa-opportunities",))
    lot_a = _master(db, 72, title="مستودع للقطعة رقم 426 و 427", area=900, platform="fixture", links=("furas",))
    lot_b = _master(db, 73, title="مستودع للقطعة رقم 428 و 429", area=900, platform="fixture", links=("alahsa-opportunities",))
    ok_row = DuplicateCandidate(left_opportunity_id=ok_a.id, right_opportunity_id=ok_b.id, confidence_score=.8, status="REJECTED", created_at=NOW, explanation_json={})
    lot_row = DuplicateCandidate(left_opportunity_id=lot_a.id, right_opportunity_id=lot_b.id, confidence_score=.8, status="REJECTED", created_at=NOW, explanation_json={})
    db.add_all([ok_row, lot_row]); db.flush()
    _closed_by(db, ok_row, system=True)
    _closed_by(db, lot_row, system=True)
    db.commit()
    plan = condition_reopen_plan(db)
    assert [e["candidate_id"] for e in plan["entries"]] == [ok_row.id]
    failed = {cid: reasons for cid, _, reasons in plan["failed_checks"]}
    assert "LOT_OR_UNIT_NUMBERS_DIFFER" in failed[lot_row.id]
    assert apply_reopen(db, plan) == 1
    db.refresh(lot_row)
    assert lot_row.status == "REJECTED"              # a failing system closure stays rejected
    db.refresh(ok_row)
    assert ok_row.status == "PENDING"
