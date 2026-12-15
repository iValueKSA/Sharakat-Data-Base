"""Governed Furas promotion: outcomes, gates, exact-evidence only, dry run writes nothing, idempotent apply."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import furas_promotion
from app.models import (AuditEvent, Base, ChangeHistory, Opportunity, QualificationReview, Source,
                        SourceIdentityAlias, SourceOpportunity)
from app.normalization import normalize_arabic

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)
AHSA = "1949"   # a CITY_ID in the reviewed Al-Ahsa set
OUT_OF_SCOPE = "9999"


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        furas = Source(source_key="furas", source_name_ar="فرص", organization_name="فرص", base_url="https://f.test",
                       opportunities_url="https://f.test/o", source_type="structured_opportunity_platform", enabled=True)
        other = Source(source_key="alahsa-opportunities", source_name_ar="الأحساء", organization_name="الأحساء",
                       base_url="https://a.test", opportunities_url="https://a.test/o",
                       source_type="structured_opportunity_platform", enabled=True)
        session.add_all([furas, other])
        session.flush()
        session.furas, session.other = furas, other
        yield session
        session.rollback()
    finally:
        session.close()


def _master(session, key, title=None, reference=None):
    title = title or f"فرصة {key}"
    row = Opportunity(canonical_id=f"PR-{key}", title_ar=title, normalized_title=normalize_arabic(title),
                      primary_publication_platform="fixture", status="متاحة", submission_deadline=None,
                      reference_number_normalized=reference,
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    session.add(row)
    session.flush()
    return row


def _furas_row(session, ext, objectid, title, *, city=AHSA, master=None, reference=None):
    attrs = {"OBJECTID": objectid, "OPPORTUNITYID": ext, "OPPORTUNITYDESCRIPTION": title, "CITY_ID": city,
             "OPPORTUNITYACTIVESTATUS": "Announced", "QualifyingOpportunity": 0, "CITYNAME": "الهفوف"}
    row = SourceOpportunity(
        source_id=session.furas.id, master_opportunity_id=master.id if master else None, source_opportunity_id=ext,
        source_title=title, normalized_source_title=normalize_arabic(title), source_reference_number=reference,
        source_reference_number_normalized=normalize_arabic(reference) if reference else None,
        source_url="https://f.test/1", raw_dates={"deadline": None}, raw_status="Announced", canonical_status="متاحة",
        raw_data_json={"attributes": attrs, "geometry": {}, "source_endpoint": "https://layer.test/0",
                       "enumeration_scope": "AL_AHSA_SUBSET_V1", "source_filter_where": "fixture"},
        missing_successful_checks=0, first_seen_at=NOW, last_seen_at=NOW, content_hash="0" * 64,
        parser_version="fixture")
    session.add(row)
    session.flush()
    return row


def _alt_row(session, source, ext, title, master, reference=None):
    row = SourceOpportunity(
        source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=ext, source_title=title,
        normalized_source_title=normalize_arabic(title), source_reference_number=reference,
        source_reference_number_normalized=normalize_arabic(reference) if reference else None,
        source_url="https://a.test/1", raw_dates={}, raw_status="متاحة", canonical_status="متاحة",
        raw_data_json={"attributes": {}}, missing_successful_checks=0, first_seen_at=NOW, last_seen_at=NOW,
        content_hash="1" * 64, parser_version="fixture")
    session.add(row)
    session.flush()
    return row


def _counts(session):
    return {table: session.scalar(select(func.count()).select_from(Base.metadata.tables[table]))
            for table in ("opportunities", "source_opportunities", "qualification_reviews", "audit_events",
                          "opportunity_change_history")}


def _plan(session, public):
    return {entry["source_opportunity_id"]: entry for entry in furas_promotion.classify(session, session.furas, set(public))}


# ----------------------------------------------------------------- dry run
def test_dry_run_writes_nothing(db):
    _master(db, "a", "مجمع تجاري")
    _furas_row(db, "f-1", 101, "مركز تجاري جديد")
    _furas_row(db, "f-2", 102, "مجمع تجاري")
    db.commit()
    before = _counts(db)
    plan = furas_promotion.classify(db, db.furas, {101, 102})
    db.rollback()
    assert plan and _counts(db) == before


# ----------------------------------------------------------------- outcomes
def test_create_when_there_is_no_exact_evidence_and_no_same_title(db):
    _furas_row(db, "f-c", 201, "مستودع فريد لم يُعرف")
    db.commit()
    entry = _plan(db, [201])["f-c"]
    assert entry["outcome"] == furas_promotion.CREATE and entry["master_ids"] == []


def test_link_on_the_same_furas_objectid(db):
    master = _master(db, "o", "عنوان مختلف تماماً")
    _furas_row(db, "f-old", 301, "عنوان قديم", master=master)
    _furas_row(db, "f-new", 301, "عنوان آخر للسجل نفسه")
    db.commit()
    entry = _plan(db, [301])["f-new"]
    assert entry["outcome"] == furas_promotion.LINK
    assert entry["master_ids"] == [master.id] and entry["evidence"] == "SAME_FURAS_OBJECTID"


def test_link_on_the_same_official_reference_from_another_source(db):
    master = _master(db, "r", "مشروع بالمرجع")
    _alt_row(db, db.other, "a-1", "اسم آخر", master, reference="REF-77")
    _furas_row(db, "f-r", 401, "اسم مختلف تماماً", reference="REF-77")
    db.commit()
    entry = _plan(db, [401])["f-r"]
    assert entry["outcome"] == furas_promotion.LINK and entry["evidence"] == "SAME_OFFICIAL_REFERENCE"


def test_link_on_an_active_approved_alias(db):
    master = _master(db, "al", "هدف الاسم البديل")
    target = _furas_row(db, "f-target", 501, "هدف", master=master)
    candidate = _furas_row(db, "f-alias", 502, "صف بمعرف بديل")
    db.add(SourceIdentityAlias(
        source_id=db.furas.id, source_namespace="furas", alias_provider_id="f-alias", canonical_source_key="f-target",
        target_source_opportunity_id=target.id, status="ACTIVE", created_at=NOW, evidence_reference_json={},
        approval_artifact_reference="fixture", approval_artifact_sha256="0" * 64, approval_decision_fingerprint="0" * 64,
        approval_method="fixture", approval_authority="fixture", approval_timestamp=NOW,
        application_timestamp=NOW, application_batch_id="fixture", audit_metadata_json={}))
    db.commit()
    targets = furas_promotion._exact_link_targets(db, db.furas, candidate, 502)
    assert targets.get(master.id) == "APPROVED_ALIAS"


def test_review_when_exact_evidence_names_several_masters(db):
    first = _master(db, "m1", "أ")
    second = _master(db, "m2", "ب")
    _furas_row(db, "f-x", 601, "عنوان", master=first)
    _furas_row(db, "f-y", 601, "عنوان آخر", master=second)
    _furas_row(db, "f-z", 601, "عنوان ثالث")
    db.commit()
    entry = _plan(db, [601])["f-z"]
    assert entry["outcome"] == furas_promotion.REVIEW
    assert set(entry["master_ids"]) == {first.id, second.id}


def test_review_on_same_normalized_title_without_exact_evidence(db):
    master = _master(db, "re", "مجمع تجاري إعادة طرح")
    _furas_row(db, "f-re", 701, "مجمع تجاري إعادة طرح")
    db.commit()
    entry = _plan(db, [701])["f-re"]
    assert entry["outcome"] == furas_promotion.REVIEW and master.id in entry["master_ids"]
    assert entry["reason"] == "SAME_NORMALIZED_TITLE_WITHOUT_EXACT_EVIDENCE"


def test_no_fuzzy_matching_a_similar_title_is_still_create(db):
    _master(db, "sim", "مجمع تجاري متعدد الأنشطة للقطعة رقم 5")
    _furas_row(db, "f-sim", 801, "مجمع تجاري متعدد الأنشطة للقطعة رقم 6")
    db.commit()
    assert _plan(db, [801])["f-sim"]["outcome"] == furas_promotion.CREATE


# ----------------------------------------------------------------- gates
def test_blocked_outside_the_al_ahsa_scope(db):
    _furas_row(db, "f-out", 901, "خارج النطاق", city=OUT_OF_SCOPE)
    db.commit()
    entry = _plan(db, [901])["f-out"]
    assert entry["outcome"] == furas_promotion.BLOCKED and entry["reason"] == "OUTSIDE_AL_AHSA_SCOPE"


def test_blocked_by_identity_quarantine(db, monkeypatch):
    _furas_row(db, "f-q", 902, "سجل متنازع")
    db.commit()
    monkeypatch.setattr(furas_promotion, "resolve_or_quarantine_furas_national",
                        lambda session, source, raw: (None, {"quarantine_reason": "TEST_CONFLICT"}))
    entry = _plan(db, [902])["f-q"]
    assert entry["outcome"] == furas_promotion.BLOCKED and entry["reason"] == "IDENTITY_QUARANTINE:TEST_CONFLICT"


def test_only_rows_in_the_public_listing_are_candidates(db):
    _furas_row(db, "f-public", 1001, "معروض")
    _furas_row(db, "f-hidden", 1002, "غير معروض")
    db.commit()
    plan = _plan(db, [1001])
    assert "f-public" in plan and "f-hidden" not in plan


def test_rows_that_already_have_a_master_are_not_candidates(db):
    master = _master(db, "done", "منجز")
    _furas_row(db, "f-done", 1101, "منجز", master=master)
    db.commit()
    assert _plan(db, [1101]) == {}


# ----------------------------------------------------------------- code-level guards
def test_the_promotion_module_has_no_fuzzy_matcher():
    source = (ROOT / "app" / "furas_promotion.py").read_text(encoding="utf-8")
    assert "difflib" not in source and "SequenceMatcher" not in source and "rapidfuzz" not in source


def test_the_record_path_skips_reference_and_fuzzy_matching_when_asked():
    service = (ROOT / "app" / "service.py").read_text(encoding="utf-8")
    assert "if match_existing and not master and normalized_ref:" in service
    assert "if match_existing and not master:" in service


def test_scan_where_is_the_public_listing_rule():
    where = furas_promotion.scan_where(datetime(2026, 11, 29).date())
    assert "OPPORTUNITYACTIVESTATUS='Announced'" in where and "QualifyingOpportunity=0" in where
    assert "LASTRFPSELLDATE >= DATE '2026-11-29'" in where and "CITY_ID IN (" in where


# ----------------------------------------------------------------- apply (idempotent, audited)
def test_apply_is_idempotent_and_audited(db, monkeypatch):
    _furas_row(db, "f-ap", 1201, "سجل للإنشاء")
    _furas_row(db, "f-rv", 1202, "عنوان مكرر")
    _master(db, "dup", "عنوان مكرر")
    db.commit()
    created = []

    def fake_safe_record(session, source, raw, counts, **kwargs):
        assert kwargs["match_existing"] is False and kwargs["allow_master_creation"] is True
        master = _master(session, f"new-{raw.external_id}", raw.title)
        row = session.scalar(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == raw.external_id))
        row.master_opportunity_id = master.id
        created.append(master.id)

    import app.service as service
    monkeypatch.setattr(service, "_safe_record", fake_safe_record)
    first = furas_promotion.apply(db, db.furas, {1201, 1202}, now=NOW)
    db.commit()
    assert first["CREATE"] == 1 and first["REVIEW"] == 1 and len(created) == 1
    assert db.scalar(select(func.count(QualificationReview.id))) == 1
    assert db.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.event_type == "FURAS_PROMOTION_CREATE")) == 1
    second = furas_promotion.apply(db, db.furas, {1201, 1202}, now=NOW)
    db.commit()
    assert second == {"CREATE": 0, "LINK": 0, "REVIEW": 0, "BLOCKED": 0}
    assert db.scalar(select(func.count(QualificationReview.id))) == 1


def test_plan_workbook_is_written_with_arabic_headers(db, tmp_path):
    plan = [{"source_record_id": 1, "source_opportunity_id": "f-w", "objectid": 1, "title": "عنوان", "outcome": "CREATE",
             "reason": "NO_EXACT_EVIDENCE_NO_SAME_TITLE", "evidence": "", "master_ids": [], }]
    path = furas_promotion.write_plan_xlsx(plan, tmp_path / "plan.xlsx")
    from openpyxl import load_workbook
    book = load_workbook(path)
    headers = [cell.value for cell in book["خطة الترقية"][1]]
    assert headers[0] == "معرف فرص" and headers[3] == "النتيجة"
    assert book["خطة الترقية"].sheet_view.rightToLeft is True


# ----------------------------------------------------------------- CREATE-only apply
def test_apply_creates_only_create_rows_and_refuses_a_stale_plan(db, monkeypatch):
    _furas_row(db, "f-ac", 1301, "سجل للإنشاء المحدد")
    _furas_row(db, "f-ar", 1302, "عنوان مكرر محدد")
    _master(db, "dup-ac", "عنوان مكرر محدد")
    db.commit()
    planned = furas_promotion.classify(db, db.furas, {1301, 1302})
    db.rollback()
    assert {e["outcome"] for e in planned} == {furas_promotion.CREATE, furas_promotion.REVIEW}

    created = []

    def fake_safe_record(session, source, raw, counts, **kwargs):
        assert kwargs["match_existing"] is False and kwargs["allow_master_creation"] is True
        master = _master(session, f"ac-{raw.external_id}", raw.title)
        row = session.scalar(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == raw.external_id))
        row.master_opportunity_id = master.id
        created.append(master.id)

    import app.service as service
    monkeypatch.setattr(service, "_safe_record", fake_safe_record)

    with pytest.raises(furas_promotion.PromotionRefused):
        furas_promotion.apply_creates(db, db.furas, {1301, 1302}, planned, backup_id="")
    stale = planned + [{"outcome": furas_promotion.CREATE, "source_record_id": 999999, "objectid": 1}]
    with pytest.raises(furas_promotion.PromotionRefused):
        furas_promotion.apply_creates(db, db.furas, {1301, 1302}, stale, backup_id="bk-1")
    assert created == []

    result = furas_promotion.apply_creates(db, db.furas, {1301, 1302}, planned, backup_id="bk-1")
    assert len(result["created"]) == 1 and len(created) == 1
    assert db.scalar(select(func.count(QualificationReview.id))) == 0
    review_row = db.scalar(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == "f-ar"))
    assert review_row.master_opportunity_id is None
    assert db.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.event_type == "FURAS_PROMOTION_CREATE")) == 1


# ----------------------------------------------------------------- D1: Furas identity rule
def test_same_title_with_a_different_furas_objectid_does_not_block(db):
    title = "تاجير مؤقت لموقع من نوع الحدائق"
    master = _master(db, "fa-diff", title)
    _furas_row(db, "opp-diff-a", 5001, title, master=master)
    _furas_row(db, "opp-diff-b", 5002, title)
    db.commit()
    assert _plan(db, [5002])["opp-diff-b"]["outcome"] == furas_promotion.CREATE


def test_same_title_with_the_same_furas_objectid_is_linked_by_exact_evidence(db):
    title = "تاجير مؤقت لموقع من نوع الحدائق"
    master = _master(db, "fa-same", title)
    _furas_row(db, "opp-same-a", 5003, title, master=master)
    _furas_row(db, "opp-same-b", 5003, title)
    db.commit()
    entry = _plan(db, [5003])["opp-same-b"]
    assert entry["outcome"] == furas_promotion.LINK and entry["master_ids"] == [master.id]


def test_same_title_against_a_non_furas_master_still_blocks(db):
    title = "مركز تجاري بعنوان مشترك"
    master = _master(db, "alt-block", title)
    _alt_row(db, db.other, "alt-1", title, master)
    _furas_row(db, "opp-alt", 5004, title)
    db.commit()
    assert _plan(db, [5004])["opp-alt"]["outcome"] == furas_promotion.REVIEW


def test_same_title_within_batch_blocks_non_furas_sources_only():
    from types import SimpleNamespace
    def entries():
        return [{"outcome": "CREATE", "title_norm": "نفس العنوان", "source_record_id": 1, "evidence": "", "reason": "x"},
                {"outcome": "CREATE", "title_norm": "نفس العنوان", "source_record_id": 2, "evidence": "", "reason": "x"},
                {"outcome": "CREATE", "title_norm": "عنوان آخر", "source_record_id": 3, "evidence": "", "reason": "x"}]
    non_furas = furas_promotion.same_title_within_batch(entries(), SimpleNamespace(source_key="alahsa-opportunities"))
    assert [e["outcome"] for e in non_furas] == ["REVIEW", "REVIEW", "CREATE"]
    assert non_furas[0]["reason"] == "SAME_NORMALIZED_TITLE_WITHIN_BATCH"
    furas = furas_promotion.same_title_within_batch(entries(), SimpleNamespace(source_key="furas"))
    assert [e["outcome"] for e in furas] == ["CREATE", "CREATE", "CREATE"]


# ----------------------------------------------------------------- D2: governed LINK path
def test_apply_links_links_only_the_approved_row_and_refuses_bad_plans(db, monkeypatch):
    master = _master(db, "lk-820", "تطوير مخطط المنح لضاحية تجريبية")
    _furas_row(db, "f-link", 6001, "تطوير مخطط المنح لضاحية تجريبية")
    _furas_row(db, "f-other", 6002, "عنوان آخر فريد للاختبار")
    db.commit()
    link_id = db.scalar(select(SourceOpportunity.id).where(SourceOpportunity.source_opportunity_id == "f-link"))
    planned = furas_promotion.classify(db, db.furas, {6001, 6002}, approved_links={link_id: master.id})
    db.rollback()
    assert {e["outcome"] for e in planned} == {furas_promotion.LINK, furas_promotion.CREATE}
    links_only = [e for e in planned if e["outcome"] == furas_promotion.LINK]
    assert links_only[0]["evidence"] == "OWNER_APPROVED_LINK"

    with pytest.raises(furas_promotion.PromotionRefused):
        furas_promotion.apply_links(db, db.furas, {6001, 6002}, links_only, backup_id="")
    stale = links_only + [{"outcome": furas_promotion.LINK, "source_record_id": 999999, "objectid": 1, "master_ids": [master.id]}]
    with pytest.raises(furas_promotion.PromotionRefused):
        furas_promotion.apply_links(db, db.furas, {6001, 6002}, stale, backup_id="bk-2")
    assert db.scalar(select(SourceOpportunity.master_opportunity_id).where(SourceOpportunity.id == link_id)) is None

    result = furas_promotion.apply_links(db, db.furas, {6001, 6002}, links_only, backup_id="bk-2")
    assert len(result["linked"]) == 1
    assert db.scalar(select(SourceOpportunity.master_opportunity_id).where(SourceOpportunity.id == link_id)) == master.id
    other = db.scalar(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == "f-other"))
    assert other.master_opportunity_id is None
    assert db.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.event_type == "FURAS_PROMOTION_LINK")) == 1


# ----------------------------------------------------------------- admin indicator "<n> بانتظار الترحيل"

def test_pending_promotion_count_uses_the_promotion_query_in_the_al_ahsa_scope(db):
    master = _master(db, "done-2", "منجز ٢")
    _furas_row(db, "p-1", 2001, "أولى")
    _furas_row(db, "p-2", 2002, "ثانية")
    _furas_row(db, "p-out", 2003, "خارج النطاق", city=OUT_OF_SCOPE)
    _furas_row(db, "p-done", 2004, "منجز ٢", master=master)
    db.commit()
    assert furas_promotion.pending_promotion_count(db, db.furas) == 2
    candidates = {row.source_opportunity_id for row in db.scalars(furas_promotion.unpromoted_rows_query(db.furas))}
    assert candidates == {"p-1", "p-2", "p-out"}          # the command's own query; the scope gate drops p-out
def _fake_create(monkeypatch, created):
    def fake_safe_record(session, source, raw, counts, **kwargs):
        assert kwargs["match_existing"] is False and kwargs["allow_master_creation"] is True
        master = _master(session, f"auto-{raw.external_id}", raw.title)
        row = session.scalar(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == raw.external_id))
        row.master_opportunity_id = master.id
        created.append(master.id)
    import app.service as service
    monkeypatch.setattr(service, "_safe_record", fake_safe_record)


def _after_sync(db, ids, *, status="SUCCESS", complete=True):
    """Run the post-sync promotion the way the sync calls it: a SUCCESS job with a complete listing."""
    from types import SimpleNamespace
    job = SimpleNamespace(id=1, status=status, pagination_complete=complete)
    return furas_promotion.auto_promote_after_sync(db, db.furas, job, {"snapshot_object_ids": list(ids)}, now=NOW)


def test_auto_promote_creates_new_rows_and_never_duplicates(db, monkeypatch):
    monkeypatch.delenv("FURAS_AUTO_PROMOTION", raising=False)
    monkeypatch.delenv(furas_promotion.AUTO_PROMOTION_FLAG, raising=False)
    existing = _master(db, "same-oid")
    _furas_row(db, "f-old", 1301, "سجل مربوط", master=existing)
    new_row = _furas_row(db, "f-new", 1302, "فرصة جديدة")
    same_oid = _furas_row(db, "f-same-oid", 1301, "سجل مربوط")
    _furas_row(db, "f-ambiguous", 1303, "عنوان مكرر")
    _master(db, "dup", "عنوان مكرر")
    db.commit()
    created = []
    _fake_create(monkeypatch, created)
    result = _after_sync(db, [1301, 1302, 1303])
    db.commit()
    assert result["ran"] is True and result["mode"] == "gated"
    assert (result["CREATE"], result["LINK"], result["REVIEW"], result["BLOCKED"]) == (1, 1, 1, 0)
    assert len(created) == 1 and db.get(SourceOpportunity, new_row.id).master_opportunity_id == created[0]
    assert db.get(SourceOpportunity, same_oid.id).master_opportunity_id == existing.id   # linked, not a second master
    assert db.scalar(select(func.count(QualificationReview.id))) == 1                      # ambiguous -> review queue
    again = _after_sync(db, [1301, 1302, 1303])
    assert again["ran"] is True and (again["CREATE"], again["LINK"], again["REVIEW"]) == (0, 0, 0)


def test_gated_auto_promotion_never_promotes_a_duplicate(db, monkeypatch):
    """Gated mode (the default): a Furas row that matches an existing Master is linked or queued, never created as a new Master."""
    monkeypatch.delenv("FURAS_AUTO_PROMOTION", raising=False)
    monkeypatch.delenv(furas_promotion.AUTO_PROMOTION_FLAG, raising=False)
    _master(db, "existing-title", "عنوان مكرر تماماً")
    _furas_row(db, "f-dup", 1601, "عنوان مكرر تماماً")
    db.commit()
    masters_before = db.scalar(select(func.count(Opportunity.id)))
    created = []
    _fake_create(monkeypatch, created)
    result = _after_sync(db, [1601])
    db.commit()
    assert result["ran"] is True and result["CREATE"] == 0
    assert created == [] and db.scalar(select(func.count(Opportunity.id))) == masters_before


def test_auto_promote_can_be_switched_off_and_needs_a_listing(db, monkeypatch):
    _furas_row(db, "f-off", 1401, "فرصة جديدة")
    db.commit()
    created = []
    _fake_create(monkeypatch, created)
    monkeypatch.delenv("FURAS_AUTO_PROMOTION", raising=False)
    monkeypatch.setenv(furas_promotion.AUTO_PROMOTION_FLAG, "false")
    assert _after_sync(db, [1401])["ran"] is False
    monkeypatch.setenv(furas_promotion.AUTO_PROMOTION_FLAG, "true")
    monkeypatch.setenv("FURAS_AUTO_PROMOTION", "off")
    assert _after_sync(db, [1401])["ran"] is False
    monkeypatch.setenv("FURAS_AUTO_PROMOTION", "gated")
    assert _after_sync(db, [])["ran"] is False          # no listing membership: nothing runs
    assert _after_sync(db, [1401], status="FAILED")["ran"] is False   # not a successful sync
    assert created == []


def test_auto_promote_failure_rolls_back_only_the_promotion(db, monkeypatch):
    monkeypatch.delenv("FURAS_AUTO_PROMOTION", raising=False)
    monkeypatch.delenv(furas_promotion.AUTO_PROMOTION_FLAG, raising=False)
    row = _furas_row(db, "f-boom", 1501, "فرصة جديدة")
    db.commit()

    def boom(*args, **kwargs):
        raise RuntimeError("simulated")
    monkeypatch.setattr(furas_promotion, "apply", boom)
    # The sync wraps the promotion in a savepoint (service.py): a failure rolls back only the promotion.
    savepoint = db.begin_nested()
    try:
        _after_sync(db, [1501])
        savepoint.commit()
    except RuntimeError:
        savepoint.rollback()
    db.commit()
    assert db.get(SourceOpportunity, row.id).master_opportunity_id is None
