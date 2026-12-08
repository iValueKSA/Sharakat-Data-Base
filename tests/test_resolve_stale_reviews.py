"""scripts/resolve_stale_reviews.py: condition-based, idempotent, touches only groups A/B/C, never a master field."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AuditEvent, Base, Opportunity, OpportunityConflict, QualificationReview, Source, SourceOpportunity, SyncJob
from scripts import resolve_stale_reviews as rsr

NOW = datetime.now(timezone.utc)
FUTURE = (date.today() + timedelta(days=60)).isoformat()
DESC = "انشاء و تشغيل و صيانة القطعة رقم 60 المخطط رقم 518 بنشاط تشاليح سيارات بمدينة الهفوف"
MASTER_FIELDS = ("status", "full_description", "contract_duration_years", "reference_number", "submission_deadline",
                 "merged_into_id", "updated_at", "last_updated_at")


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _source(key, *, fresh=True):
    return Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://example.test",
                  opportunities_url="https://example.test/list", enabled=True, polling_frequency_minutes=360,
                  missing_confirmation_threshold=3, last_successful_sync=NOW if fresh else NOW - timedelta(days=30))


def _master(cid, status="متاحة", **extra):
    return Opportunity(canonical_id=cid, title_ar=cid, normalized_title=cid, primary_publication_platform="x",
                       opportunity_owner="جهة", city="الأحساء", status=status, location_confidence_score=.9,
                       location_detection_method="x", location_evidence="x", data_quality_score=.8,
                       manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                       created_at=NOW, updated_at=NOW, submission_deadline=FUTURE, **extra)


def _record(source, master, ext, status, *, current=True):
    seen = NOW if current else NOW - timedelta(days=30)
    return SourceOpportunity(source=source, master_opportunity_id=master.id, source_opportunity_id=ext, source_title=ext,
                             normalized_source_title=ext, source_url=f"https://example.test/{ext}", source_owner="جهة",
                             raw_location="الأحساء", raw_dates={"deadline": FUTURE}, raw_status=status,
                             canonical_status=status, raw_data_json={}, first_seen_at=seen, last_seen_at=seen,
                             content_hash=ext, parser_version="t", missing_successful_checks=0 if current else 5)


def _conflict(master, record, field, selected, conflicting, ctype="FIELD_VALUE_CONFLICT"):
    return OpportunityConflict(opportunity_id=master.id, field_name=field, conflict_type=ctype, selected_value=selected,
                               conflicting_value=conflicting, source_id=record.source_id, source_record_id=record.id,
                               detected_at=NOW - timedelta(days=3), status="OPEN")


def _seed(factory) -> dict:
    """One item per group plus look-alikes that must stay OPEN."""
    ids = {}
    with factory() as db:
        furas, stale = _source("furas"), _source("alahsa-opportunities", fresh=False)
        db.add_all([furas, stale]); db.flush()
        m = {k: _master(k, **kw) for k, kw in {
            "closed": {"status": "منتهية"}, "unlisted": {"status": "لم تعد معروضة على منصة فرص"},
            "dur": {"contract_duration_years": 15.0}, "dur_missing": {},
            "desc_same": {"full_description": DESC}, "desc_changed": {"full_description": DESC},
            "stale_ignored": {}, "real_status": {}, "live_field": {}}.items()}
        db.add_all(m.values()); db.flush()
        r = {
            "closed": _record(furas, m["closed"], "c1", "منتهية"),               # current, closed status
            "unlisted": _record(furas, m["unlisted"], "u1", "لم تعد معروضة على منصة فرص", current=False),
            "dur": _record(furas, m["dur"], "d1", "متاحة"),
            "dur_missing": _record(furas, m["dur_missing"], "d2", "متاحة"),
            "desc_same": _record(furas, m["desc_same"], "s1", "متاحة"),
            "desc_changed": _record(furas, m["desc_changed"], "s2", "متاحة"),
            "stale_ignored": _record(furas, m["stale_ignored"], "g1", "متاحة"),
            "real_status": _record(furas, m["real_status"], "t1", "متاحة"),
            "live_field": _record(furas, m["live_field"], "f1", "متاحة"),
        }
        extra = [_record(stale, m["stale_ignored"], "g0", "أزيلت من المصدر", current=False),
                 _record(stale, m["real_status"], "t0", "ملغاة")]             # a CURRENT disagreeing record
        stale.last_successful_sync = NOW                                     # ...so this source is fresh for t0
        extra[0].source = _source("old-portal", fresh=False)
        db.add_all(list(r.values()) + extra); db.flush()
        c = {
            "A1": _conflict(m["closed"], r["closed"], "status", "متاحة", "أزيلت من المصدر | متاحة"),
            "A2": _conflict(m["unlisted"], r["unlisted"], "reference_number", "26-09-1", "06-26-1"),
            "A3": _conflict(m["dur"], r["dur"], "contract_duration_years", "", "180", "STANDARDIZATION_REVIEW"),
            "B": _conflict(m["desc_same"], r["desc_same"], "full_description", DESC,
                           DESC + " - أنشطة الصيانة والتصليح والتركيب - تشاليح سيارات - معمل"),
            "C": _conflict(m["stale_ignored"], r["stale_ignored"], "status", "متاحة", "أزيلت من المصدر | متاحة"),
            # must stay OPEN:
            "keep_dur_missing": _conflict(m["dur_missing"], r["dur_missing"], "contract_duration_years", "", "366",
                                          "STANDARDIZATION_REVIEW"),
            "keep_desc_changed": _conflict(m["desc_changed"], r["desc_changed"], "full_description", DESC,
                                           DESC.replace("60", "61")),
            "keep_real_status": _conflict(m["real_status"], r["real_status"], "status", "متاحة", "ملغاة | متاحة"),
            "keep_live_field": _conflict(m["live_field"], r["live_field"], "land_area_sqm", "5000", "5200"),
            "keep_taxonomy": _conflict(m["live_field"], r["live_field"], "activity", "تجاري", "صناعي", "TAXONOMY_CONFLICT"),
        }
        db.add_all(c.values())
        db.add(QualificationReview(source_id=furas.id, external_id="q1", title="q", source_url="https://example.test/q",
                                   status="PENDING", created_at=NOW, reason="x", proposed_type="x"))
        db.commit()
        ids = {k: v.id for k, v in c.items()}
        ids["masters"] = {k: v.id for k, v in m.items()}
    return ids


def _snapshot(factory, master_ids):
    with factory() as db:
        return {mid: tuple(getattr(db.get(Opportunity, mid), f) for f in MASTER_FIELDS) for mid in master_ids}


def test_empty_database_selects_nothing():
    factory = _factory()
    result = rsr.run(apply=True, session_factory=factory)
    assert result["selected"] == 0 and result["applied"] == 0
    assert result["before"] == result["after"]


def test_only_groups_a_b_c_are_closed_and_masters_are_untouched():
    factory = _factory()
    ids = _seed(factory)
    before_masters = _snapshot(factory, ids["masters"].values())
    plan = rsr.run(apply=False, session_factory=factory)
    assert {i["conflict_id"]: i["rule"] for i in plan["items"]} == {
        ids["A1"]: "A1_STATUS_ON_CLOSED_MASTER", ids["A2"]: "A2_UNLISTED_MASTER",
        ids["A3"]: "A3_DURATION_ALREADY_STANDARDIZED", ids["B"]: "B_DESCRIPTION_EQUAL_AFTER_SUFFIX_NORMALIZER",
        ids["C"]: "C_STALE_SOURCE_IGNORED_BY_CURRENCY_RULE"}
    with factory() as db:
        assert db.scalar(select(AuditEvent.id)) is None, "a dry run writes nothing"
        assert all(c.status == "OPEN" for c in db.scalars(select(OpportunityConflict)))

    result = rsr.run(apply=True, session_factory=factory)
    assert result["applied"] == 5
    assert result["before"]["pending_review_total"] == 11 and result["after"]["pending_review_total"] == 6
    with factory() as db:
        status = {c.id: c.status for c in db.scalars(select(OpportunityConflict))}
        for key in ("A1", "A2", "A3", "B"):
            assert status[ids[key]] == "SUPERSEDED"
        assert status[ids["C"]] == "RESOLVED_KEEP"
        for key in ("keep_dur_missing", "keep_desc_changed", "keep_real_status", "keep_live_field", "keep_taxonomy"):
            assert status[ids[key]] == "OPEN", key
        events = db.scalars(select(AuditEvent)).all()
        assert sorted(int(e.entity_id) for e in events) == sorted(ids[k] for k in ("A1", "A2", "A3", "B", "C"))
        assert all(e.request_metadata["rule_version"] == rsr.RULE_VERSION for e in events)
        assert db.scalars(select(QualificationReview)).one().status == "PENDING"
    assert _snapshot(factory, ids["masters"].values()) == before_masters


def test_second_run_is_a_no_op():
    factory = _factory()
    _seed(factory)
    first = rsr.run(apply=True, session_factory=factory)
    second = rsr.run(apply=True, session_factory=factory)
    assert first["applied"] == 5 and second["selected"] == second["applied"] == 0
    assert second["before"] == second["after"] == first["after"]
    with factory() as db:
        assert len(db.scalars(select(AuditEvent)).all()) == 5


def test_refuses_while_a_sync_is_running():
    factory = _factory()
    _seed(factory)
    with factory() as db:
        source = db.scalars(select(Source)).first()
        db.add(SyncJob(source_id=source.id, started_at=NOW, status="RUNNING", job_state="RUNNING")); db.commit()
    with pytest.raises(rsr.SyncRunning):
        rsr.run(apply=False, session_factory=factory)
    with pytest.raises(rsr.SyncRunning):
        rsr.run(apply=True, session_factory=factory)
    with factory() as db:
        assert all(c.status == "OPEN" for c in db.scalars(select(OpportunityConflict)))
