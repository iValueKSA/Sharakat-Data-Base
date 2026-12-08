"""Owner decision 2026-12-08 on the Furas booklet price (RFPPRICE is in SAR).

RFPPRICE above zero → "<n> ريال"; present and zero → "مجانية"; absent → "غير محدد", never "مجانية".
The same three cases must read the same way in the API payload, the UI payload and the Excel appendix cell, and
scripts/backfill_booklet_price_currency.py records them on the published documents.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.booklet_price import (FREE, PAID, UNKNOWN, PRICE_CLASS_LABELS_AR, currency_for, derive_price,
                               excel_price_text, price_by_master, public_price_for)
from app.models import (AuditEvent, Base, Opportunity, OpportunityDocument, Source, SourceOpportunity, SyncJob)
from scripts import backfill_booklet_price_currency as cmd

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
CASES = {"paid": "1500", "free": "0", "missing": None}


def _price(raw_price):
    attributes = {"OPPORTUNITYTYPE": "Investment"}
    if raw_price is not None:
        attributes["RFPPRICE"] = raw_price
    derived = derive_price("furas", [{"attributes": attributes}])
    return {**derived, "source_key": "furas", "official_page_url": "https://furas.test/x", "rent": None}


@pytest.mark.parametrize("case,raw,expected_class,expected_display,expected_excel", [
    ("paid", "1500", PAID, "قيمة الكراسة: 1,500 ريال", "1,500 ريال"),
    ("free", "0", FREE, "الكراسة مجانية", "مجانية"),
    ("missing", None, UNKNOWN, "قيمة الكراسة: غير محدد", "غير محدد"),
])
def test_the_three_cases_read_the_same_way_everywhere(case, raw, expected_class, expected_display, expected_excel):
    price = _price(raw)
    assert price["class"] == expected_class
    payload = public_price_for(price)                       # the API and the UI both receive this payload
    assert payload["class"] == expected_class and payload["display"] == expected_display
    assert excel_price_text(price) == expected_excel        # the Excel appendix cell
    if case == "paid":
        assert payload["amount"] == 1500.0 and payload["currency"] == "SAR"
    else:
        assert payload["amount"] is None


def test_an_absent_price_is_never_shown_as_free():
    missing = public_price_for(_price(None))
    assert "مجاني" not in missing["display"] and missing["class"] == UNKNOWN
    assert PRICE_CLASS_LABELS_AR[UNKNOWN] == "غير محدد"
    assert missing.get("official_page_url") is None, "no buy/download link without a stated price"


def test_a_master_with_no_priced_source_record_reads_as_unspecified_not_as_nothing():
    """The facet counts it under "غير محدد", so its card must show that same line (no silent blank)."""
    projected = public_price_for(None)
    assert projected["class"] == UNKNOWN and projected["display"] == "قيمة الكراسة: غير محدد"
    assert projected["amount"] is None and projected["currency"] is None, "no amount without an RFPPRICE value"
    assert projected.get("official_page_url") is None and projected["note"] is None
    assert excel_price_text(None) == "غير محدد"


def test_any_amount_above_zero_is_a_price_in_riyals():
    assert derive_price("furas", [{"attributes": {"RFPPRICE": "2.5"}}])["class"] == PAID
    assert currency_for("furas") == "SAR" and currency_for("kfu") is None


# ------------------------------------------------------------------ the command


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed(factory):
    ids = {}
    with factory.begin() as db:
        source = Source(source_key="furas", source_name_ar="furas", organization_name="furas",
                        base_url="https://furas.test", opportunities_url="https://furas.test/l", enabled=True,
                        polling_frequency_minutes=360, missing_confirmation_threshold=3)
        db.add(source); db.flush()
        for case, raw_price in CASES.items():
            master = Opportunity(canonical_id=case, title_ar=case, normalized_title=case, status="متاحة",
                                 primary_publication_platform="furas", opportunity_owner="أمانة الأحساء",
                                 city="الأحساء", location_confidence_score=1, location_detection_method="f",
                                 location_evidence="f", data_quality_score=1, manual_review_required=False,
                                 first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW, created_at=NOW,
                                 updated_at=NOW)
            db.add(master); db.flush()
            attributes = {"OPPORTUNITYTYPE": "Investment"}
            if raw_price is not None:
                attributes["RFPPRICE"] = raw_price
            record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id,
                                       source_opportunity_id=case, source_title=case, normalized_source_title=case,
                                       source_url=f"https://furas.test/{case}?type=Investment", raw_status="متاحة",
                                       canonical_status="متاحة", raw_dates={}, raw_data_json={"attributes": attributes},
                                       first_seen_at=NOW, last_seen_at=NOW, content_hash=case, parser_version="t")
            db.add(record); db.flush()
            document = OpportunityDocument(opportunity_id=master.id, source_id=source.id, title=case,
                                           url=f"https://furas.test/{case}.pdf", document_type="TERMS_AND_SPECIFICATIONS_BOOKLET",
                                           first_seen_at=NOW, source_opportunity_id=record.id,
                                           document_category="TERMS_AND_CONDITIONS_BOOKLET",
                                           source_opportunity_url=record.source_url,
                                           access_status="PUBLIC_SOURCE_PAGE", rights_status="SOURCE_PAGE_LINK_ONLY",
                                           participation_requirement="UNKNOWN",
                                           link_verification_status="VERIFIED_SOURCE_PAGE",
                                           publication_status="APPROVED", created_at=NOW, updated_at=NOW)
            db.add(document); db.flush()
            ids[case] = document.id
    return ids


def test_dry_run_reports_every_class_and_writes_nothing():
    factory = _factory()
    ids = _seed(factory)
    result = cmd.run(apply=False, session_factory=factory)
    assert result["approved_documents"] == 3
    assert result["price_classes"] == {PAID: 1, FREE: 1, UNKNOWN: 1}
    assert result["selected"] == 2, "only the stated prices are written"
    with factory() as db:
        assert all(d.booklet_price_amount is None for d in db.scalars(select(OpportunityDocument)).all())


def test_apply_records_amount_and_sar_leaves_the_unstated_one_empty_and_is_idempotent():
    factory = _factory()
    ids = _seed(factory)
    first = cmd.run(apply=True, session_factory=factory)
    assert first["applied"] == 2
    with factory() as db:
        paid = db.get(OpportunityDocument, ids["paid"])
        free = db.get(OpportunityDocument, ids["free"])
        missing = db.get(OpportunityDocument, ids["missing"])
        assert float(paid.booklet_price_amount) == 1500.0 and paid.currency == "SAR"
        assert float(free.booklet_price_amount) == 0.0 and free.currency == "SAR"
        assert missing.booklet_price_amount is None and missing.currency is None
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "BOOKLET_PRICE_RECORDED")).all()
        assert sorted(int(e.entity_id) for e in events) == sorted([ids["paid"], ids["free"]])
    second = cmd.run(apply=True, session_factory=factory)
    assert second["selected"] == 0 and second["applied"] == 0


def test_refuses_while_a_sync_is_running():
    factory = _factory()
    _seed(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=1, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=False, session_factory=factory)
