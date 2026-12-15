"""Heuristic listing sources (owner decision 2026-12-08): chamber-alahsa, chamber-eastern, sar-railways, ncvc-alahsa.

The fixtures below are reduced copies of pages saved by `probe-sources --save-samples` on 2026-12-08: the Al-Ahsa
chamber page (one announcement, its h1 the bare words "فرصة استثمارية"), the Eastern chamber home page (links that
name other governorates) and the SAR home page (no announcement at all). Contact details are not reproduced.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.adapters import ADAPTERS, RawOpportunity
from app.heuristic_listing import LISTING_SOURCES, extract_items, in_ahsa_scope, records_from_page
from app.models import Base, Opportunity, Source, SourceOpportunity, SourceReviewItem
from app.new_sources import REVIEW_SOURCE_KEYS, gate_review_record
from app.service import _safe_record

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
FUTURE = (datetime.now(timezone.utc).date() + timedelta(days=40)).isoformat()

ONE_ANNOUNCEMENT = """<html><body><main>
  <h1>فرصة استثمارية</h1>
  <h3>صالة مركز الأحساء للمعارض</h3>
  <p>الأحساء - طريق عين النجم بمساحة 4900 متر مربع. رقم: HCCI-2026-14</p>
  <h3>مدة العقد</h3><p>سنة</p>
  <p>آخر موعد 28/12/2026</p>
</main></body></html>"""

OTHER_GOVERNORATE = """<html><body><main>
  <ul>
    <li><a href="/news/1">منافسة تشغيل موقع بالدمام</a><span>14/12/2026</span></li>
    <li><a href="/news/2">فرصة استثمارية في الجبيل</a></li>
  </ul>
</main></body></html>"""

NO_ANNOUNCEMENT = """<html><body><main>
  <h1>الخطوط الحديدية السعودية</h1>
  <ul><li><a href="/about">من نحن</a></li><li><a href="/contact">تواصل معنا</a></li></ul>
  <p>شبكة السكك الحديدية في المملكة.</p>
</main></body></html>"""


# ------------------------------------------------------------------ extraction


def test_a_page_with_no_announcement_yields_no_record_and_is_not_a_failure():
    records, counts = records_from_page("sar-railways", NO_ANNOUNCEMENT, "https://www.sar.com.sa/")
    assert records == [] and counts == {"items_found": 0, "not_ahsa": 0, "records": 0}


def test_an_al_ahsa_announcement_becomes_one_record_with_its_evidence():
    records, counts = records_from_page("chamber-alahsa", ONE_ANNOUNCEMENT, "https://portal.hcci.org.sa/investment")
    assert counts["records"] == 1 and len(records) == 1
    record = records[0]
    assert record.title == "فرصة استثمارية — صالة مركز الأحساء للمعارض"
    assert record.owner == LISTING_SOURCES["chamber-alahsa"]["owner"]
    assert record.reference == "HCCI-2026-14" and record.external_id == "chamber-alahsa:HCCI-2026-14"
    assert record.deadline == "2026-12-28" and record.location == "الأحساء"
    assert record.raw["extraction"] == "heuristic_listing_v1" and record.raw["ahsa_terms"]


def test_items_outside_al_ahsa_are_found_and_then_filtered_out():
    items = extract_items(OTHER_GOVERNORATE, "https://www.chamber.org.sa/")
    assert len(items) == 2 and not any(in_ahsa_scope(item) for item in items)
    records, counts = records_from_page("chamber-eastern", OTHER_GOVERNORATE, "https://www.chamber.org.sa/")
    assert records == [] and counts["items_found"] == 2 and counts["not_ahsa"] == 2


def test_every_listing_source_is_registered_and_review_gated():
    for key in LISTING_SOURCES:
        assert ADAPTERS[key].entry_urls, key
        assert key in REVIEW_SOURCE_KEYS, key


# ------------------------------------------------------------------ the review gate and the duplicate gate


def _db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = Session(engine)
    sources = {}
    for key in ("chamber-alahsa", "furas"):
        source = Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://example.test",
                        opportunities_url="https://example.test", priority=1, polling_frequency_minutes=360,
                        enabled=True, extraction_method="test", notes="", sync_status="HEALTHY", last_record_count=0)
        db.add(source); sources[key] = source
    db.flush()
    return engine, db, sources


def _counts():
    return {"raw_count": 0, "ahsa_count": 0, "new_count": 0, "duplicate_count": 0, "update_count": 0,
            "rejected_count": 0}


def _record():
    records, _ = records_from_page("chamber-alahsa", ONE_ANNOUNCEMENT, "https://portal.hcci.org.sa/investment")
    record = records[0]
    record.deadline = FUTURE
    return record


def test_a_new_item_is_staged_for_review_and_creates_nothing_public():
    engine, db, sources = _db()
    counts = _counts()
    staged = gate_review_record(db, sources["chamber-alahsa"], _record(), counts, _safe_record)
    db.commit()
    assert staged is True and counts["new_count"] == 0
    assert db.scalars(select(Opportunity)).all() == [], "nothing public before approval"
    item = db.scalars(select(SourceReviewItem)).one()
    assert item.status == "PENDING" and item.reason_code == "NEW_MASTER_PENDING_APPROVAL"
    assert item.source_key == "chamber-alahsa"

    gate_review_record(db, sources["chamber-alahsa"], _record(), _counts(), _safe_record)
    db.commit()
    assert len(db.scalars(select(SourceReviewItem)).all()) == 1, "a second sync does not stage it twice"
    db.close(); engine.dispose()


def test_an_item_already_known_from_another_source_never_creates_a_second_master():
    """The duplicate gate runs first. Here the cross-source reference match is not a trusted official match, so the
    item is queued for a human decision instead of being linked silently — and no second Master appears either way.
    """
    engine, db, sources = _db()
    known = RawOpportunity("furas-1", "فرصة استثمارية — صالة مركز الأحساء للمعارض",
                           "https://furas.test/1", owner="أمانة الأحساء", location="الأحساء", area_text="4900 م²",
                           deadline=FUTURE, status="متاحة", reference="HCCI-2026-14",
                           description="صالة مركز الأحساء للمعارض", raw={"fixture": True})
    _safe_record(db, sources["furas"], known, _counts())
    db.commit()
    master = db.scalars(select(Opportunity)).one()

    counts = _counts()
    gate_review_record(db, sources["chamber-alahsa"], _record(), counts, _safe_record)
    db.commit()
    assert counts["new_count"] == 0
    assert [o.id for o in db.scalars(select(Opportunity)).all()] == [master.id], "no second Master"
    item = db.scalars(select(SourceReviewItem)).one()
    assert item.source_key == "chamber-alahsa" and item.status == "PENDING"
    assert item.payload_json["reference"] == "HCCI-2026-14", "the reviewer sees the reference that matched"
    db.close(); engine.dispose()


def test_a_rejected_item_is_not_staged_again_by_a_later_sync():
    engine, db, sources = _db()
    gate_review_record(db, sources["chamber-alahsa"], _record(), _counts(), _safe_record)
    db.commit()
    item = db.scalars(select(SourceReviewItem)).one()
    item.status = "REJECTED"
    db.commit()

    counts = _counts()
    gate_review_record(db, sources["chamber-alahsa"], _record(), counts, _safe_record)
    db.commit()
    assert counts.get("review_rejected_skipped") == 1
    assert db.scalars(select(Opportunity)).all() == []
    assert len(db.scalars(select(SourceReviewItem)).all()) == 1
    db.close(); engine.dispose()
