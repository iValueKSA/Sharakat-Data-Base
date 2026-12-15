"""Gated Furas promotion (2026-12-08 user decision): every Al-Ahsa opportunity enters the platform, never as a duplicate.

A row becomes a new Master only when it has no reference match (raw or normalized), no same normalized title and no
cross-source candidate scoring >= 0.75. A certain match is linked; anything else opens a review item. The same gate
runs after each successful, complete Furas sync while FURAS_AUTO_PROMOTION=gated (default)."""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import furas_promotion as fp
from app.normalization import normalize_reference
from app.models import AuditEvent, QualificationReview, SourceOpportunity, SyncJob
from test_furas_promotion import NOW, _alt_row, _furas_row, _master, db  # noqa: F401  (db is a fixture)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def created(monkeypatch):
    """Stand-in for the validated record path: makes a Master for the row and remembers it."""
    made = []

    def fake_safe_record(session, source, raw, counts, **kwargs):
        assert kwargs["match_existing"] is False and kwargs["allow_master_creation"] is True
        master = _master(session, f"new-{raw.external_id}", raw.title)
        row = session.scalar(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == raw.external_id))
        row.master_opportunity_id = master.id
        made.append(raw.external_id)

    import app.service as service
    monkeypatch.setattr(service, "_safe_record", fake_safe_record)
    return made


def _entry(db, public, ext):
    return {e["source_opportunity_id"]: e for e in fp.classify(db, db.furas, set(public))}[ext]


def _job(db, *, status="SUCCESS", complete=True):
    job = SyncJob(source_id=db.furas.id, started_at=NOW, finished_at=NOW, status=status,
                  job_state="COMPLETED" if status == "SUCCESS" else "FAILED", pagination_complete=complete)
    db.add(job)
    db.flush()
    return job


def _events(db, kind):
    return db.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.event_type == "FURAS_PROMOTION_" + kind))


# ----------------------------------------------------------------- the gate, row by row

def test_new_row_is_created(db, created):
    _furas_row(db, "g-new", 7001, "إنشاء مركز خدمات فريد", reference="02-26-017001-99001")
    db.commit()
    entry = _entry(db, [7001], "g-new")
    assert (entry["outcome"], entry["verdict"]) == (fp.CREATE, "NEW")
    counts = fp.apply(db, db.furas, {7001}, now=NOW)
    assert counts[fp.CREATE] == 1 and created == ["g-new"] and _events(db, "CREATE") == 1


@pytest.mark.parametrize("where", ["master_raw", "master_normalized", "record_raw"])
def test_reference_match_is_not_created(db, created, where):
    ref = "02-26-017001-99002"
    master = _master(db, "ref-target", "عنوان مختلف تماما",
                     reference=normalize_reference(ref) if where == "master_normalized" else None)
    if where == "master_raw":
        master.reference_number = ref
    if where == "record_raw":
        alt = _alt_row(db, db.other, "alt-ref", "عنوان آخر", master)
        alt.source_reference_number = ref                       # raw only: the normalized column stays empty
    _furas_row(db, "g-ref", 7002, "إنشاء مركز بعنوان جديد", reference=ref)
    db.commit()
    entry = _entry(db, [7002], "g-ref")
    assert entry["outcome"] == fp.LINK and entry["verdict"] == "DUPLICATE" and entry["master_ids"] == [master.id]
    fp.apply(db, db.furas, {7002}, now=NOW)
    row = db.scalar(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == "g-ref"))
    assert created == [] and row.master_opportunity_id == master.id and _events(db, "LINK") == 1


def test_reference_shared_with_another_furas_lot_goes_to_review(db, created):
    ref = "02-26-017001-99003"
    sibling_master = _master(db, "sibling", "تأجير موقع عربة أطعمة رقم 1", reference=ref)
    _furas_row(db, "g-sibling", 7100, "تأجير موقع عربة أطعمة رقم 1", master=sibling_master, reference=ref)
    _furas_row(db, "g-lot", 7101, "تأجير موقع عربة أطعمة رقم 2", reference=ref)
    db.commit()
    entry = _entry(db, [7101], "g-lot")
    assert entry["outcome"] == fp.REVIEW and entry["reason"] == "REFERENCE_SHARED_WITH_ANOTHER_FURAS_LOT"
    fp.apply(db, db.furas, {7101}, now=NOW)
    assert created == [] and db.scalar(select(func.count(QualificationReview.id))) == 1


def test_title_match_is_not_created(db, created):
    master = _master(db, "title-target", "إنشاء وتشغيل مجمع تجاري بحي الروضة")
    _alt_row(db, db.other, "alt-title", "إنشاء وتشغيل مجمع تجاري بحي الروضة", master)
    _furas_row(db, "g-title", 7003, "إنشاء وتشغيل مجمع تجاري بحي الروضة")
    db.commit()
    entry = _entry(db, [7003], "g-title")
    assert entry["outcome"] == fp.REVIEW and entry["verdict"] == "POSSIBLE DUPLICATE"
    assert master.id in entry["master_ids"] and "same normalized title" in entry["evidence"]
    fp.apply(db, db.furas, {7003}, now=NOW)
    assert created == [] and db.scalar(select(func.count(QualificationReview.id))) == 1 and _events(db, "REVIEW") == 1


def _fuzzy_pair(db, *, furas_area="500"):
    master = _master(db, "fuzzy-target", "إنشاء وتشغيل وصيانة مجمع تجاري في حي المحمدية .")
    alt = _alt_row(db, db.other, "alt-fuzzy", "إنشاء وتشغيل وصيانة مجمع تجاري في حي المحمدية", master)
    alt.raw_location, alt.raw_area = "الهفوف", "500"
    row = _furas_row(db, "g-fuzzy", 7004, "إنشاء وتشغيل وصيانة مجمع تجاري بحي المحمدية")
    row.raw_area = furas_area
    db.commit()
    return master


def test_fuzzy_candidate_at_or_above_075_opens_a_review_and_is_not_created(db, created):
    master = _fuzzy_pair(db)
    entry = _entry(db, [7004], "g-fuzzy")
    assert entry["outcome"] == fp.REVIEW and entry["reason"] == "CROSS_SOURCE_CANDIDATE"
    assert entry["master_ids"] == [master.id] and f"master {master.id} score 0." in entry["evidence"]
    fp.apply(db, db.furas, {7004}, now=NOW)
    review = db.scalars(select(QualificationReview)).one()
    assert created == [] and review.proposed_type == fp.REVIEW_PROPOSED_TYPE and review.status == "PENDING"


def test_fuzzy_candidate_below_075_does_not_block(db, created):
    _fuzzy_pair(db, furas_area="50000")                           # same title, very different site size
    assert _entry(db, [7004], "g-fuzzy")["outcome"] == fp.CREATE


def test_same_source_similarity_is_never_a_fuzzy_candidate(db, created):
    sibling = _master(db, "furas-sibling", "تأجير موقع عربة أطعمة منتزه جبل الشعبة موقع 77")
    _furas_row(db, "g-s1", 7200, "تأجير موقع عربة أطعمة منتزه جبل الشعبة موقع 77", master=sibling)
    _furas_row(db, "g-s2", 7201, "تأجير موقع عربة أطعمة منتزه جبل الشعبة موقع 78")
    db.commit()
    assert _entry(db, [7201], "g-s2")["outcome"] == fp.CREATE   # a different Furas lot (Furas identity rule)


# ----------------------------------------------------------------- manual --apply

def test_manual_apply_runs_the_gate_and_refuses_a_stale_plan(db, created):
    _furas_row(db, "g-m1", 7301, "إنشاء مركز جديد للخدمات")
    _furas_row(db, "g-m2", 7302, "إنشاء وتشغيل مجمع تجاري بحي الروضة")
    _master(db, "m-title", "إنشاء وتشغيل مجمع تجاري بحي الروضة")
    db.commit()
    planned = fp.classify(db, db.furas, {7301, 7302})
    db.rollback()
    with pytest.raises(fp.PromotionRefused):
        fp.apply_gated(db, db.furas, {7301, 7302}, planned, backup_id="")
    stale = [dict(e, outcome=fp.CREATE) for e in planned]
    with pytest.raises(fp.PromotionRefused):
        fp.apply_gated(db, db.furas, {7301, 7302}, stale, backup_id="bk")
    assert created == []
    result = fp.apply_gated(db, db.furas, {7301, 7302}, planned, backup_id="bk")
    assert result["counts"][fp.CREATE] == 1 and result["counts"][fp.REVIEW] == 1 and created == ["g-m1"]
    event = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "FURAS_PROMOTION_CREATE")).one()
    assert event.request_metadata["backup_id"] == "bk" and event.after_json["verdict"] == "NEW"


def test_dry_run_workbook_shows_the_verdict(db, tmp_path):
    _furas_row(db, "g-x", 7401, "إنشاء مركز للاختبار")
    db.commit()
    plan = fp.classify(db, db.furas, {7401})
    from openpyxl import load_workbook
    sheet = load_workbook(fp.write_plan_xlsx(plan, tmp_path / "plan.xlsx"))["خطة الترقية"]
    assert sheet[1][8].value == "الحكم" and sheet[2][8].value == "NEW"


# ----------------------------------------------------------------- automatic, after a Furas sync

def test_auto_mode_defaults_to_gated(monkeypatch):
    monkeypatch.delenv("FURAS_AUTO_PROMOTION", raising=False)
    assert fp.auto_promotion_mode() == "gated"
    for value, mode in (("off", "off"), ("OFF", "off"), ("gated", "gated"), ("bogus", "gated")):
        monkeypatch.setenv("FURAS_AUTO_PROMOTION", value)
        assert fp.auto_promotion_mode() == mode


def test_checkpoint_listing_excludes_members_that_vanished():
    assert fp.public_ids_from_checkpoint({"snapshot_object_ids": [1, "2", 3], "missing_object_ids": [3]}) == {1, 2}
    assert fp.public_ids_from_checkpoint(None) == set() and fp.public_ids_from_checkpoint({}) == set()


def test_auto_promotion_after_a_successful_complete_sync(db, created, monkeypatch):
    monkeypatch.delenv("FURAS_AUTO_PROMOTION", raising=False)
    _furas_row(db, "g-a1", 7501, "إنشاء مركز خدمات آلي")
    _furas_row(db, "g-a2", 7502, "إنشاء وتشغيل مجمع تجاري بحي الروضة")
    _furas_row(db, "g-gone", 7503, "فرصة لم تعد معروضة")
    _master(db, "a-title", "إنشاء وتشغيل مجمع تجاري بحي الروضة")
    job = _job(db)
    checkpoint = {"snapshot_object_ids": [7501, 7502, 7503], "missing_object_ids": [7503]}
    result = fp.auto_promote_after_sync(db, db.furas, job, checkpoint, now=NOW)
    assert result["ran"] is True and result[fp.CREATE] == 1 and result[fp.REVIEW] == 1
    assert created == ["g-a1"]                                   # g-gone left the listing during the sync
    events = db.scalars(select(AuditEvent).where(AuditEvent.event_type.like("FURAS_PROMOTION_%"))).all()
    assert len(events) == 2
    assert all(e.request_metadata["actor"] == fp.AUTO_ACTOR and e.request_metadata["sync_job_id"] == job.id
               for e in events)
    again = fp.auto_promote_after_sync(db, db.furas, job, checkpoint, now=NOW)
    assert (again[fp.CREATE], again[fp.LINK], again[fp.REVIEW]) == (0, 0, 0)      # idempotent
    assert db.scalar(select(func.count(QualificationReview.id))) == 1 and created == ["g-a1"]


def test_auto_promotion_off_does_nothing(db, created, monkeypatch):
    monkeypatch.setenv("FURAS_AUTO_PROMOTION", "off")
    _furas_row(db, "g-off", 7601, "إنشاء مركز خدمات")
    result = fp.auto_promote_after_sync(db, db.furas, _job(db), {"snapshot_object_ids": [7601]}, now=NOW)
    assert result["ran"] is False and created == [] and _events(db, "CREATE") == 0


@pytest.mark.parametrize("status,complete", [("FAILED", False), ("INCOMPLETE_COLLECTION_WARNING", False),
                                             ("SUCCESS", False), ("SUCCESS", None)])
def test_failed_or_incomplete_sync_does_nothing(db, created, monkeypatch, status, complete):
    monkeypatch.delenv("FURAS_AUTO_PROMOTION", raising=False)
    _furas_row(db, "g-inc", 7701, "إنشاء مركز خدمات")
    result = fp.auto_promote_after_sync(db, db.furas, _job(db, status=status, complete=complete),
                                        {"snapshot_object_ids": [7701]}, now=NOW)
    assert result["ran"] is False and created == []
    assert db.scalar(select(func.count(AuditEvent.id))) == 0


def test_the_furas_sync_calls_the_gate_only_on_success_and_never_fails_because_of_it():
    source = (ROOT / "app" / "service.py").read_text(encoding="utf-8")
    hook = source.index("auto_promote_after_sync(db,source,job,checkpoint")
    block = source[source.rindex('if outcome=="SUCCESS":', 0, hook):hook]
    assert "begin_nested()" in block
    assert "except Exception" in source[hook:hook + 400] and "savepoint.rollback()" in source[hook:hook + 400]
