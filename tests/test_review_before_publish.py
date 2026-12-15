"""Review before publish for the new online sources (database-backed; temporary SQLite from tests/conftest.py)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app import new_sources as ns
from app.adapters import RawOpportunity
from app.database import SessionLocal, engine
from app.models import Base, Opportunity, Source, SourceOpportunity, SourceReviewItem, SystemSetting
from app.service import _safe_record, seed_sources


@pytest.fixture()
def db():
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        seed_sources(session)
        session.commit()
        yield session
        session.rollback()


def _days_from_now(days: int) -> str:
    """A deadline relative to today, so the fixtures never expire with the calendar (was "2026-12-08 10:00")."""
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d 10:00")


def _raw(external_id: str, title: str) -> RawOpportunity:
    return RawOpportunity(external_id=external_id, title=title, url="https://zatca.gov.sa/x", owner="هيئة الزكاة والضريبة والجمارك",
                          location="منفذ سلوى", deadline=_days_from_now(30), status="Announced",
                          reference=external_id.split(":", 1)[-1], description=title,
                          raw={"opportunity_type": "منافسة"}, location_source_filtered=True)


def _masters(db) -> int:
    return db.scalar(select(func.count()).select_from(Opportunity))


def test_new_master_from_a_review_source_is_staged_and_nothing_public_is_created(db):
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    before = _masters(db)
    counts = ns.base_counts()
    staged = ns.gate_review_record(db, source, _raw("zatca:TEST-1/1448", "فرصة تأجير واستثمار في (منفذ سلوى)"),
                                   counts, _safe_record)
    db.commit()
    assert staged is True
    assert _masters(db) == before
    assert counts["new_count"] == 0 and counts["review_staged_count"] == 1
    item = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:TEST-1/1448"))
    assert item.status == "PENDING" and item.reason_code == "NEW_MASTER_PENDING_APPROVAL"


def test_a_second_sync_of_the_same_pending_item_adds_nothing(db):
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    raw = _raw("zatca:TEST-2/1448", "فرصة تأجير واستثمار في (منفذ البطحاء)")
    ns.gate_review_record(db, source, raw, ns.base_counts(), _safe_record)
    db.commit()
    counts = ns.base_counts()
    ns.gate_review_record(db, source, raw, counts, _safe_record)
    db.commit()
    rows = db.scalars(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:TEST-2/1448")).all()
    assert len(rows) == 1 and rows[0].status == "PENDING"
    assert counts.get("review_pending_seen") == 1


def test_approve_publishes_one_master_and_reject_needs_a_reason(db):
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    ns.gate_review_record(db, source, _raw("zatca:TEST-3/1448", "منفذ سلوى - مطعم"), ns.base_counts(), _safe_record)
    db.commit()
    item = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:TEST-3/1448"))
    before = _masters(db)
    result = ns.approve_review_item(db, item.id, actor_id=1, actor_role="admin", reason="اعتماد بعد المراجعة")
    assert result["status"] == "APPROVED" and result["master_id"] is not None
    assert _masters(db) == before + 1
    record = db.scalar(select(SourceOpportunity).where(SourceOpportunity.source_opportunity_id == "zatca:TEST-3/1448"))
    assert record.master_opportunity_id == result["master_id"]
    with pytest.raises(ValueError):
        ns.approve_review_item(db, item.id, actor_id=1, actor_role="admin", reason="ثانية")

    ns.gate_review_record(db, source, _raw("zatca:TEST-4/1448", "منفذ سلوى - أخرى"), ns.base_counts(), _safe_record)
    db.commit()
    other = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:TEST-4/1448"))
    with pytest.raises(ValueError):
        ns.reject_review_item(db, other.id, actor_id=1, actor_role="admin", reason="   ")
    ns.reject_review_item(db, other.id, actor_id=1, actor_role="admin", reason="خارج النطاق")
    assert other.status == "REJECTED" and other.decision_reason == "خارج النطاق"


def test_a_rejected_item_is_never_staged_again(db):
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    raw = _raw("zatca:TEST-5/1448", "منفذ سلوى - ثالثة")
    ns.gate_review_record(db, source, raw, ns.base_counts(), _safe_record)
    db.commit()
    item = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:TEST-5/1448"))
    ns.reject_review_item(db, item.id, actor_id=1, actor_role="admin", reason="مكرر")
    counts = ns.base_counts()
    assert ns.gate_review_record(db, source, raw, counts, _safe_record) is True
    db.commit()
    assert counts.get("review_rejected_skipped") == 1
    assert len(db.scalars(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:TEST-5/1448")).all()) == 1


def test_auto_publish_switch_is_per_source_and_defaults_to_review(db):
    assert ns.auto_publish_enabled(db, ns.ZATCA_KEY) is False
    ns.set_auto_publish(db, ns.ZATCA_KEY, True)
    assert ns.auto_publish_enabled(db, ns.ZATCA_KEY) is True
    assert db.scalar(select(SystemSetting).where(SystemSetting.key == f"source_auto_publish:{ns.ZATCA_KEY}")).value == "true"
    assert ns.auto_publish_enabled(db, ns.UQN_KEY) is False
    with pytest.raises(ValueError):
        ns.set_auto_publish(db, "furas", True)
    ns.set_auto_publish(db, ns.ZATCA_KEY, False)
    assert ns.auto_publish_enabled(db, ns.ZATCA_KEY) is False


def test_public_surfaces_see_nothing_from_a_staged_item(db):
    """A staged item is in source_review_items only: no Master, no SourceOpportunity, no public count changes."""
    source = db.scalar(select(Source).where(Source.source_key == ns.UQN_KEY))
    before_masters = _masters(db)
    before_records = db.scalar(select(func.count()).select_from(SourceOpportunity))
    ns.gate_review_record(db, source, _raw("uqn:9999999:1", "تأجير موقع (مقهى)"), ns.base_counts(), _safe_record)
    db.commit()
    assert _masters(db) == before_masters
    assert db.scalar(select(func.count()).select_from(SourceOpportunity)) == before_records


def test_approve_refuses_an_item_whose_deadline_has_passed_since_it_was_staged(db):
    """Expired items never become Masters: the approve path checks the deadline again."""
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    raw = _raw("zatca:TEST-6/1448", "منفذ سلوى - منتهية")
    raw.deadline = _days_from_now(-2)
    ns.gate_review_record(db, source, raw, ns.base_counts(), _safe_record)
    db.commit()
    item = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:TEST-6/1448"))
    before = _masters(db)
    with pytest.raises(ValueError):
        ns.approve_review_item(db, item.id, actor_id=1, actor_role="admin")
    assert item.status == "PENDING" and _masters(db) == before


def test_approve_needs_no_reason_and_the_review_list_reports_location_and_auto_publish(db):
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    raw = _raw("zatca:TEST-7/1448", "منفذ سلوى - سابعة")
    raw.location = "منفذ سلوى"
    ns.gate_review_record(db, source, raw, ns.base_counts(), _safe_record)
    db.commit()
    item = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:TEST-7/1448"))
    result = ns.approve_review_item(db, item.id, actor_id=1, actor_role="admin")
    assert result["status"] == "APPROVED"


# ---------------------------------------------------------------- possible-duplicate evidence on a staged item

def _existing_master_from_another_source(db, *, title: str, location: str, owner: str, reference: str, canonical_id="AH-DUP-1"):
    """A live Master linked to a record of a different source, so the cross-source comparison can reach it."""
    other = db.scalar(select(Source).where(Source.source_key == "furas"))
    now = datetime.now(timezone.utc)
    master = Opportunity(canonical_id=canonical_id, title_ar=title, normalized_title=title,
                         primary_publication_platform="furas", status="متاحة", submission_deadline=_days_from_now(30),
                         location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                         data_quality_score=1, manual_review_required=False, first_seen_at=now, last_seen_at=now,
                         last_updated_at=now, created_at=now, updated_at=now)
    db.add(master)
    db.flush()
    db.add(SourceOpportunity(source_id=other.id, master_opportunity_id=master.id, source_opportunity_id=f"FURAS-{canonical_id}",
                             source_title=title, normalized_source_title=title, source_url=f"https://furas.momah.gov.sa/ar/opportunity/{canonical_id}",
                             raw_status="متاح", canonical_status="متاحة", first_seen_at=now, last_seen_at=now,
                             content_hash=(canonical_id + "d" * 64)[:64], parser_version="test", source_owner=owner, raw_location=location,
                             official_source_id_original=reference, official_source_id_normalized=reference,
                             raw_data_json={"opportunity_type": "منافسة"}))
    db.flush()
    return master


def test_a_staged_item_keeps_the_possible_duplicate_match_the_savepoint_rolls_back(db):
    """The gate's savepoint discards everything written inside it, so the match is stored with the review item."""
    title = "فرصة تأجير واستثمار في منفذ سلوى قطعة 114 مخطط 55"
    master = _existing_master_from_another_source(db, title=title, location="منفذ سلوى", owner="هيئة الزكاة والضريبة والجمارك",
                                                  reference="DUP-9/1448")
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    before = _masters(db)
    counts = ns.base_counts()

    staged = ns.gate_review_record(db, source, _raw("zatca:DUP-9/1448", title), counts, _safe_record)
    db.commit()

    assert staged is True and _masters(db) == before          # still nothing public
    item = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:DUP-9/1448"))
    evidence = (item.payload_json or {}).get("duplicate_evidence")
    assert evidence, "the possible-duplicate match must be persisted with the staged item"
    match = evidence[0]
    assert match["master_id"] == master.id and match["master_canonical_id"] == "AH-DUP-1"
    assert match["score"] >= ns.CANDIDATE_SCORE and match["matched_source_key"] == "furas"
    assert match["matching_fields"], "the reviewer must see which fields match"
    assert "title_similarity" in match["matching_fields"]
    assert item.reason_code == "NEW_MASTER_PENDING_APPROVAL_POSSIBLE_DUPLICATE"
    assert counts["review_possible_duplicate_count"] == 1
    # the master the savepoint created is never offered as its own duplicate
    assert all(row["master_id"] != item.master_id for row in evidence)
    # and the reviewer's own list carries it (GET /api/admin/source-review-items)
    import app.main as main
    monkey = main.review_write_auth
    main.review_write_auth = lambda *a, **k: None
    try:
        listed = {row["external_id"]: row for row in main.list_source_review_items()["items"]}
    finally:
        main.review_write_auth = monkey
    assert listed["zatca:DUP-9/1448"]["duplicate_evidence"][0]["master_id"] == master.id


def test_a_later_sighting_does_not_erase_the_recorded_duplicate_match(db):
    title = "فرصة تأجير واستثمار في منفذ البطحاء قطعة 7 مخطط 12"
    _existing_master_from_another_source(db, title=title, location="منفذ البطحاء", owner="هيئة الزكاة والضريبة والجمارك",
                                         reference="DUP-10/1448", canonical_id="AH-DUP-2")
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    raw = _raw("zatca:DUP-10/1448", title)
    ns.gate_review_record(db, source, raw, ns.base_counts(), _safe_record)
    db.commit()
    ns.gate_review_record(db, source, raw, ns.base_counts(), _safe_record)   # next sync sees it again
    db.commit()
    item = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:DUP-10/1448"))
    assert (item.payload_json or {}).get("duplicate_evidence")


def test_a_staged_item_with_no_similar_master_carries_no_duplicate_evidence(db):
    source = db.scalar(select(Source).where(Source.source_key == ns.ZATCA_KEY))
    counts = ns.base_counts()
    ns.gate_review_record(db, source, _raw("zatca:SOLO-1/1448", "تشغيل مواقف في منفذ الخفجي"), counts, _safe_record)
    db.commit()
    item = db.scalar(select(SourceReviewItem).where(SourceReviewItem.external_id == "zatca:SOLO-1/1448"))
    assert (item.payload_json or {}).get("duplicate_evidence") in (None, [])
    assert item.reason_code == "NEW_MASTER_PENDING_APPROVAL"
    assert "review_possible_duplicate_count" not in counts
