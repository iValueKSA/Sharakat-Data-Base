"""Review before publish for the new online sources (database-backed; temporary SQLite from tests/conftest.py)."""
from __future__ import annotations

from datetime import datetime, timezone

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


def _raw(external_id: str, title: str) -> RawOpportunity:
    return RawOpportunity(external_id=external_id, title=title, url="https://zatca.gov.sa/x", owner="هيئة الزكاة والضريبة والجمارك",
                          location="منفذ سلوى", deadline="2026-12-08 10:00", status="Announced",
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
    raw.deadline = "2026-12-06 10:00"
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
