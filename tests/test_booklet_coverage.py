"""Booklet coverage phase 1: access levels, strict auto-publication gates, refresh,
withdrawal, runner, API filters and frontend render states. SQLite only; no network."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.document_collection import access
from app.document_collection.adapters.furas import FurasDocumentAdapter
from app.document_collection.config import AutoPublishPolicy, auto_publish_policy
from app.document_collection.contracts import PageCapture, SourceOpportunityContext
from app.document_collection.engine import MAX_WITHDRAWAL_CONFIRMATIONS, collect_allowlisted
from app.document_collection.publication import (REASON_CODES, RunBudget, process_candidate,
                                                 unpublish_document)
from app.document_collection.verifier import _file_size
from app.documents import document_json
from app.models import (AuditEvent, Base, DocumentCandidate, Opportunity, OpportunityDocument,
                        OpportunityDocumentVerification, Source, SourceOpportunity, User)

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 23, tzinfo=timezone.utc)
HOST = "https://furas.momah.gov.sa"
ON = AutoPublishPolicy(enabled=True, sources=frozenset({"furas"}), max_per_run=50)
OFF = AutoPublishPolicy(enabled=False, sources=frozenset({"furas"}), max_per_run=50)


def page_html(provider: str, *, section=True, purchase=True, anchor=True, price="1500 ر.س", anchor_in_section=True) -> bytes:
    link = (f'<a href="/opportunity/attachment/{provider}/BOOK-1/booklet.pdf">تحميل كراسة الشروط والمواصفات</a>' if anchor else "")
    heading = "<h2>كراسة الشروط والمواصفات</h2>" if section else "<h2>تفاصيل الفرصة</h2>"
    buy = f'<a href="{HOST}/ar/services/117">شراء الكراسة</a>' if purchase else ""
    price_html = f"<p>سعر الكراسة {price}</p>" if price else ""
    inside, outside = (link, "") if anchor_in_section else ("", f"<div><p>مرفقات</p>{link}</div>")
    return (f'<!doctype html><html lang="ar"><body><main><h1>فرصة {provider}</h1>'
            f"<section>{heading}{price_html}{inside}{buy}</section>{outside}</main></body></html>").encode("utf-8")


PHRASE_FOUND = {"status": "PHRASE_FOUND", "method": "pypdf-7.1.1-first-2-pages", "matched_phrase": "كراسة الشروط والمواصفات",
                "page_count": 3, "pages_checked": 2, "sha256": "0" * 64, "size_bytes": 10, "checked_at": "2026-11-23T00:00:00+00:00"}
SCOPED = "SAME_PROVIDER_OPPORTUNITY_ATTACHMENT"


@pytest.fixture(autouse=True)
def first_page_phrase_found(monkeypatch):
    """The PDF text check needs real Arabic PDFs; these tests stub its verdict. Real parsing is covered separately."""
    from app.document_collection import engine as engine_module
    monkeypatch.setattr(engine_module, "check_first_pages", lambda data, *, phrases: dict(PHRASE_FOUND))


class Verifier:
    """Deterministic stand-in for SafeURLVerifier (no network)."""

    def __init__(self, body: bytes, *, document="CONFIRMED_DOCUMENT", size=245_760, page_outcome="CONFIRMED_OFFICIAL_PAGE",
                 delay=0.0):
        self.body, self.document, self.size, self.page_outcome, self.delay = body, document, size, page_outcome, delay
        self.http_attempts = 0

    def verify(self, url, *, allowed_hosts, expected_kind="DOCUMENT", expected_provider_id=None):
        self.http_attempts += 1
        if self.delay:
            time.sleep(self.delay)
        if expected_kind == "PAGE":
            if self.page_outcome != "CONFIRMED_OFFICIAL_PAGE":
                status = {"NOT_FOUND": 404, "TEMPORARY_FAILURE": 0}.get(self.page_outcome, 0)
                return PageCapture(status, url, "", b"", [], self.page_outcome, {})
            return PageCapture(200, url, "text/html", self.body, [], "CONFIRMED_OFFICIAL_PAGE",
                               {"provider_reference": expected_provider_id})
        if self.document == "CONFIRMED_DOCUMENT":
            return PageCapture(206, url, "application/pdf", b"%PDF-1.7\nx", [], "CONFIRMED_DOCUMENT",
                               {"signature": "%PDF-", "status_code": 206, "content_type": "application/pdf",
                                "file_size_bytes": self.size})
        if self.document == "LOGIN_REDIRECT":
            return PageCapture(302, url, "text/html", b"", [f"{HOST}/account/login"], "LOGIN_REDIRECT", {})
        return PageCapture(200, f"{HOST}/ar/list-opportunities", "text/html", b"", [f"{HOST}/ar/list-opportunities"],
                           "LISTING_REDIRECT", {})


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as session:
        session.add(Source(source_key="furas", source_name_ar="فرص", organization_name="وزارة البلديات والإسكان",
                           base_url=HOST, opportunities_url=f"{HOST}/ar/list-opportunities", source_type="official",
                           enabled=True, technical_health="HEALTHY", coverage_status="UNKNOWN_COVERAGE"))
    try:
        yield factory
    finally:
        engine.dispose()


def add_record(factory, provider: str, *, raw=None) -> tuple[int, int]:
    with factory.begin() as session:
        source = session.scalar(select(Source).where(Source.source_key == "furas"))
        master = Opportunity(canonical_id=f"AH-{provider}", title_ar=f"فرصة {provider}", normalized_title=f"فرصة {provider}",
                             primary_publication_platform="فرص", status="متاحة", first_seen_at=NOW, last_seen_at=NOW,
                             last_updated_at=NOW, created_at=NOW, updated_at=NOW)
        session.add(master); session.flush()
        record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=provider,
                                   source_title=master.title_ar, normalized_source_title=master.normalized_title,
                                   source_url=f"{HOST}/index.php/ar/opportunity/{provider}?type=Investment",
                                   raw_status="Announced", canonical_status="متاحة", raw_dates={},
                                   raw_data_json=raw if raw is not None else {"feature": {"RFPPRICE": 1500}},
                                   standardized_data_json={}, first_seen_at=NOW, last_seen_at=NOW,
                                   content_hash=hashlib.sha256(provider.encode()).hexdigest(), parser_version="test")
        session.add(record); session.flush()
        return record.id, master.id


def collect(factory, record_id, verifier):
    return collect_allowlisted([record_id], session_factory=factory, verifier=verifier)


def booklet_candidate(factory, record_id) -> DocumentCandidate:
    with factory() as session:
        return session.scalar(select(DocumentCandidate).where(
            DocumentCandidate.source_opportunity_id == record_id,
            DocumentCandidate.document_category == "TERMS_AND_CONDITIONS_BOOKLET").order_by(DocumentCandidate.document_version.desc()))


def stage(factory, provider, *, verifier=None, raw=None, **page):
    record_id, master_id = add_record(factory, provider, raw=raw)
    collect(factory, record_id, verifier or Verifier(page_html(provider, **page)))
    return record_id, master_id, booklet_candidate(factory, record_id)


def doc_row_hash(document) -> str:
    values = {column.name: getattr(document, column.name) for column in document.__table__.columns}
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


# ---------------------------------------------------------------- A. access level model
def test_direct_download_requires_complete_file_evidence():
    fields = {"access_status": "PUBLIC_DIRECT_DOWNLOAD", "rights_status": "DIRECT_LINK_APPROVED",
              "link_verification_status": "VERIFIED_PUBLIC", "authentication_required": False,
              "payment_required_for_document": False, "participation_requirement": "UNKNOWN"}
    good = {"direct_link": {"outcome": "CONFIRMED_DOCUMENT", "signature": "%PDF-", "content_type": "application/pdf",
                            "status_code": 206, "file_size_bytes": 1024, "final_url": f"{HOST}/a.pdf",
                            "route_scope": SCOPED, "first_page_check": dict(PHRASE_FOUND)}}
    assert access.derive_investor_access_level(fields, good) == ("DIRECT_DOWNLOAD", [])
    no_size = {"direct_link": {**good["direct_link"], "file_size_bytes": None}}
    level, reasons = access.derive_investor_access_level(fields, no_size)
    assert level is None and "DIRECT_DOWNLOAD_SIZE_UNKNOWN" in reasons
    html = {"direct_link": {**good["direct_link"], "signature": None, "content_type": "text/html"}}
    level, reasons = access.derive_investor_access_level(fields, html)
    assert level is None and {"DIRECT_DOWNLOAD_SIGNATURE_UNVERIFIED", "DIRECT_DOWNLOAD_CONTENT_TYPE_UNVERIFIED"} <= set(reasons)
    http = {"direct_link": {**good["direct_link"], "final_url": "http://furas.momah.gov.sa/a.pdf"}}
    assert "DIRECT_DOWNLOAD_NOT_HTTPS" in access.derive_investor_access_level(fields, http)[1]


def test_purchase_and_page_levels_and_restricted_access():
    page = {"access_status": "PUBLIC_SOURCE_PAGE", "rights_status": "SOURCE_PAGE_LINK_ONLY",
            "link_verification_status": "VERIFIED_SOURCE_PAGE", "authentication_required": False,
            "payment_required_for_document": None, "participation_requirement": "PURCHASE_REQUIRED_FOR_PARTICIPATION"}
    assert access.derive_investor_access_level(page, {"purchase_action_observed": True}) == ("PURCHASE_REQUIRED", [])
    # Participation flag without observed purchase evidence is not enough.
    assert access.derive_investor_access_level(page, {"purchase_action_observed": False}) == ("OFFICIAL_PAGE_ONLY", [])
    pay = {**page, "access_status": "PAYMENT_REQUIRED_FOR_DOCUMENT", "payment_required_for_document": True,
           "participation_requirement": "UNKNOWN"}
    assert access.derive_investor_access_level(pay, {})[0] == "PURCHASE_REQUIRED"
    assert access.derive_investor_access_level({**page, "access_status": "LOGIN_REQUIRED"}, {}) == (None, ["ACCESS_LOGIN_REQUIRED"])
    assert access.derive_investor_access_level({**page, "access_status": "RESTRICTED"}, {}) == (None, ["ACCESS_RESTRICTED"])
    assert access.derive_investor_access_level({**page, "rights_status": "UNVERIFIED"}, {}) == (None, ["ACCESS_LEVEL_UNVERIFIED"])
    assert access.best_level(["OFFICIAL_PAGE_ONLY", "DIRECT_DOWNLOAD", "PURCHASE_REQUIRED"]) == "DIRECT_DOWNLOAD"


def test_price_is_public_only_with_booklet_label_and_verified_currency():
    verified = {"verification": "FIELD_MATCHED_TO_BOOKLET_PRICE_LABEL", "raw_field": "RFPPRICE"}
    assert access.publishable_price(verified_amount=Decimal("1500"), verified_currency="SAR", price_evidence=verified) \
        == (Decimal("1500"), "SAR", "VERIFIED")
    assert access.publishable_price(verified_amount=Decimal("1500"), verified_currency=None, price_evidence=verified) \
        == (None, None, "CURRENCY_NOT_VERIFIED")
    for evidence in ({"verification": "LABEL_NOT_CONFIRMED", "raw_field": "RFPPRICE"},
                     {"verification": "PAGE_LABEL_AMOUNT_MISMATCH", "raw_field": "RFPPRICE"}):
        assert access.publishable_price(verified_amount=None, verified_currency=None, price_evidence=evidence) \
            == (None, None, "AMOUNT_NOT_VERIFIED_AS_BOOKLET_PRICE")
    assert access.publishable_price(verified_amount=None, verified_currency=None, price_evidence={}) == (None, None, "NO_PRICE")


@pytest.mark.parametrize("label,currency", [("1500 ر.س", "SAR"), ("1500 ريال سعودي", "SAR"), ("1500 SAR", "SAR"),
                                            ("1500 ريال", None), ("1500", None)])
def test_furas_currency_needs_an_explicit_saudi_riyal_marker(label, currency):
    provider = "01-26-CUR-1"
    context = SourceOpportunityContext(1, "furas", "فرص", 1, provider, f"{HOST}/index.php/ar/opportunity/{provider}", 1, False,
                                       HOST, f"{HOST}/ar/list-opportunities", {"RFPPRICE": 1500}, "Announced")
    page = PageCapture(200, f"{HOST}/index.php/ar/opportunity/{provider}", "text/html", page_html(provider, price=label),
                       [], "CONFIRMED_OFFICIAL_PAGE", {})
    booklet = next(o for o in FurasDocumentAdapter().discover(context, page) if o.document_category == "TERMS_AND_CONDITIONS_BOOKLET")
    assert booklet.verified_amount == Decimal("1500") and booklet.verified_currency == currency


def test_bid_security_or_other_amounts_are_never_a_booklet_price():
    provider = "01-26-BID-1"
    context = SourceOpportunityContext(1, "furas", "فرص", 1, provider, f"{HOST}/index.php/ar/opportunity/{provider}", 1, False,
                                       HOST, f"{HOST}/ar/list-opportunities", {"RFPPRICE": 1500}, "Announced")
    body = page_html(provider, price=None).replace(b"</section>", "<p>الضمان البنكي 1500 ر.س</p></section>".encode())
    page = PageCapture(200, context.source_opportunity_url, "text/html", body, [], "CONFIRMED_OFFICIAL_PAGE", {})
    booklet = next(o for o in FurasDocumentAdapter().discover(context, page) if o.document_category == "TERMS_AND_CONDITIONS_BOOKLET")
    assert booklet.verified_amount is None and booklet.evidence["price"]["verification"] == "LABEL_NOT_CONFIRMED"


def client_rendered_page(provider: str, *, booklet_price=1000, purchase=True, booklet_text=True) -> bytes:
    """Synthetic page shaped like the live Furas detail page (2026-11): details rendered client-side,
    exact identity only in the page's Drupal settings JSON, generic "تحميل" attachment links."""
    settings = json.dumps({"path": {"baseUrl": "/index.php/", "currentPath": f"opportunity/{provider}",
                                    "currentQuery": {"opportunity_booklet_price": booklet_price, "type": "Investment",
                                                     "opportunity_title": "فرصة اختبار"}}}, ensure_ascii=False)
    buy = f"<div>شراء الكراسة {booklet_price}</div>" if purchase else ""
    details = (f"<div><span>180 شهر</span> مدة العقد <span>{booklet_price}</span> سعر الكراسة</div>"
               "<ul><li>سجل تجاري ساري المفعول</li><li>الضمان البنكي</li><li>كراسة الشروط</li></ul>") if booklet_text else ""
    return (f'<!doctype html><html lang="ar"><body><div class="page"><h1>فرصة اختبار</h1>{buy}{details}'
            f'<h3>المرفقات</h3><a href="/opportunity/attachment/{provider}/259981585/كراسة الشروط و المواصفات /pdf"> تحميل </a>'
            f'</div><script type="application/json" data-drupal-selector="drupal-settings-json">{settings}</script>'
            f"</body></html>").encode("utf-8")


def test_live_furas_page_shape_route_scoped_attachment_is_a_booklet_with_purchase_flag(db):
    provider = "01-26-LIVE-1"
    record_id, master_id = add_record(db, provider, raw={"feature": {"RFPPRICE": 1000}})
    result = collect(db, record_id, Verifier(client_rendered_page(provider)))
    assert result["status"] == "COMPLETED"                 # identity corroborated by the settings JSON
    with db() as session:
        candidates = session.scalars(select(DocumentCandidate).where(DocumentCandidate.source_opportunity_id == record_id)).all()
    booklet = next(candidate for candidate in candidates if candidate.document_category == "TERMS_AND_CONDITIONS_BOOKLET")
    assert booklet.url.startswith(f"{HOST}/opportunity/attachment/{provider}/")
    assert booklet.evidence_json["category_hint"] == "TERMS_AND_CONDITIONS_BOOKLET"
    assert booklet.participation_requirement == "PURCHASE_REQUIRED_FOR_PARTICIPATION"
    assert {"SOURCE_FIELD:RFPPRICE", "SOURCE_FIELD:opportunity_booklet_price", "PAGE_LABEL:سعر الكراسة"} <= set(
        booklet.evidence_json["booklet_type_evidence"])
    assert booklet.evidence_json["direct_link"]["route_scope"] == SCOPED
    assert booklet.verified_amount == Decimal("1000") and booklet.verified_currency is None   # no explicit currency
    decision = process_candidate(booklet.id, session_factory=db, policy=ON)
    assert decision["outcome"] == "PUBLISHED" and decision["level"] == "DIRECT_DOWNLOAD"
    assert decision["price_status"] == "CURRENCY_NOT_VERIFIED"
    with db() as session:
        document = session.get(OpportunityDocument, decision["document_id"])
        assert document.participation_requirement == "PURCHASE_REQUIRED_FOR_PARTICIPATION"
        assert document.booklet_price_amount is None and document.currency is None and document.opportunity_id == master_id


def test_scanned_or_phrase_missing_direct_attachment_is_never_a_composite_booklet(db, monkeypatch):
    from app.document_collection import engine as engine_module
    provider = "01-26-LIVE-SCAN"
    for status in ("PDF_TEXT_NOT_EXTRACTABLE", "PDF_PHRASE_NOT_FOUND"):
        monkeypatch.setattr(engine_module, "check_first_pages",
                            lambda data, *, phrases, status=status: {"status": status, "sha256": "0" * 64, "size_bytes": 1,
                                                                    "method": "pypdf-7.1.1-first-2-pages"})
        record_id, _master = add_record(db, f"{provider}-{status[:6]}", raw={"feature": {"RFPPRICE": 1000}})
        collect(db, record_id, Verifier(client_rendered_page(f"{provider}-{status[:6]}")))
        with db() as session:
            attachment = session.scalar(select(DocumentCandidate).where(
                DocumentCandidate.source_opportunity_id == record_id,
                DocumentCandidate.document_category == "UNKNOWN_DOCUMENT_TYPE"))
        assert attachment.evidence_json["direct_link"]["first_page_check"]["status"] == status
        assert "CATEGORY_HINT_NOT_COMPOSITE" in attachment.missing_evidence_json
        assert attachment.evidence_json["category_hint"] == "TERMS_AND_CONDITIONS_BOOKLET"


def test_page_without_identity_in_text_or_settings_is_rejected(db):
    provider = "01-26-LIVE-2"
    record_id, _master = add_record(db, provider)
    body = client_rendered_page("01-26-SOMEONE-ELSE")      # settings JSON names another opportunity
    result = collect(db, record_id, Verifier(body))
    assert result["records"][0]["status"] == "IDENTITY_MISMATCH_ON_REFRESH"


def test_placeholder_booklet_prices_are_not_booklet_evidence(db):
    provider = "01-26-TEMP-1"
    record_id, _master = add_record(db, provider, raw={"feature": {"RFPPRICE": 0.02}})
    collect(db, record_id, Verifier(client_rendered_page(provider, booklet_price=0.02, purchase=False, booklet_text=False)))
    assert booklet_candidate(db, record_id) is None        # temporary rental with a placeholder price: no booklet


def test_file_size_from_content_range_or_length():
    assert _file_size(206, "bytes 0-8191/245760", None) == 245760
    assert _file_size(200, None, "1234") == 1234
    assert _file_size(206, None, "8192") is None          # a range length is not the file size
    assert _file_size(206, "bytes 0-8191/*", None) is None


# ---------------------------------------------------------------- B. gates: passing paths
def test_direct_download_booklet_auto_publishes_with_audit_and_evidence(db):
    record_id, master_id, candidate = stage(db, "01-26-DIR-1")
    assert candidate.verification_status == "READY_FOR_APPROVAL"
    decision = process_candidate(candidate.id, session_factory=db, policy=ON)
    assert decision["outcome"] == "PUBLISHED" and decision["level"] == "DIRECT_DOWNLOAD"
    with db() as session:
        document = session.get(OpportunityDocument, decision["document_id"])
        assert document.publication_status == "APPROVED" and document.investor_access_level == "DIRECT_DOWNLOAD"
        assert document.file_size_bytes == 245_760 and document.file_content_type == "application/pdf"
        assert document.opportunity_id == master_id and document.source_opportunity_id == record_id
        assert document.published_by == "system:document-auto-publisher" and document.source_candidate_id == candidate.id
        assert document.booklet_price_amount == Decimal("1500") and document.currency == "SAR"
        assert document.source_provenance_json["raw_price"]["amount"] == "1500.00"
        audit = session.scalar(select(AuditEvent).where(AuditEvent.event_type == "DOCUMENT_AUTO_PUBLISHED"))
        assert audit.user_id is None and audit.request_metadata["actor"] == "system:document-auto-publisher"
        assert all(gate["passed"] for gate in audit.request_metadata["gates"].values())
        assert session.get(OpportunityDocumentVerification, document.id).verification_state == "ACTIVE"
        record = session.get(SourceOpportunity, record_id)
        payload = document_json(document, record, session.get(Source, record.source_id))
        assert payload["investor_access_level"] == "DIRECT_DOWNLOAD" and payload["file_size_bytes"] == 245_760
        assert "raw_price" not in json.dumps(payload)                 # private evidence never serialized
        assert session.get(Opportunity, master_id).merged_into_id is None


def test_purchase_required_booklet_links_to_the_official_page(db):
    record_id, _master_id, candidate = stage(db, "01-26-BUY-1", verifier=Verifier(page_html("01-26-BUY-1"), document="LISTING_REDIRECT"))
    decision = process_candidate(candidate.id, session_factory=db, policy=ON)
    assert decision["outcome"] == "PUBLISHED" and decision["level"] == "PURCHASE_REQUIRED"
    with db() as session:
        document = session.get(OpportunityDocument, decision["document_id"])
        record = session.get(SourceOpportunity, record_id)
        assert document.rights_status == "SOURCE_PAGE_LINK_ONLY" and document.url == record.source_url
        assert document.official_purchase_url is None          # an unverified purchase action is never exposed
        assert document.file_size_bytes is None


def test_page_only_booklet_when_no_file_and_no_purchase_evidence(db):
    provider = "01-26-PAGE-1"
    _record_id, _master_id, candidate = stage(db, provider, verifier=Verifier(page_html(provider, purchase=False, anchor=False)))
    decision = process_candidate(candidate.id, session_factory=db, policy=ON)
    assert decision["outcome"] == "PUBLISHED" and decision["level"] == "OFFICIAL_PAGE_ONLY"


# ---------------------------------------------------------------- B. gates: each failure reason
def test_policy_gate_disabled_unlisted_and_cap(db):
    _r, _m, candidate = stage(db, "01-26-POL-1")
    assert "AUTO_PUBLISH_DISABLED" in process_candidate(candidate.id, session_factory=db, policy=OFF)["reasons"]
    unlisted = AutoPublishPolicy(enabled=True, sources=frozenset({"kfu"}), max_per_run=5)
    assert "SOURCE_NOT_ALLOWLISTED" in process_candidate(candidate.id, session_factory=db, policy=unlisted)["reasons"]
    zero = AutoPublishPolicy(enabled=True, sources=frozenset({"furas"}), max_per_run=0)
    assert "RUN_CAP_REACHED" in process_candidate(candidate.id, session_factory=db, policy=zero)["reasons"]
    with db() as session:
        assert session.scalar(select(func.count()).select_from(OpportunityDocument)) == 0
        held = session.get(DocumentCandidate, candidate.id)
        assert held.review_status == "PENDING" and held.auto_publish_status == "HELD_FOR_REVIEW"
        assert set(held.review_reason_codes) <= REASON_CODES


def test_run_cap_counts_across_candidates_in_one_run(db):
    budget = RunBudget()
    capped = AutoPublishPolicy(enabled=True, sources=frozenset({"furas"}), max_per_run=1)
    first = stage(db, "01-26-CAP-1")[2]
    second = stage(db, "01-26-CAP-2")[2]
    assert process_candidate(first.id, session_factory=db, policy=capped, budget=budget)["outcome"] == "PUBLISHED"
    held = process_candidate(second.id, session_factory=db, policy=capped, budget=budget)
    assert held["outcome"] == "HELD_FOR_REVIEW" and held["reasons"] == ["RUN_CAP_REACHED"]


def test_kill_switch_stops_further_publication_without_touching_published(db, monkeypatch):
    monkeypatch.setenv("DOCUMENT_AUTO_PUBLISH_ENABLED", "true")
    monkeypatch.setenv("DOCUMENT_AUTO_PUBLISH_SOURCES", "furas")
    monkeypatch.setenv("DOCUMENT_AUTO_PUBLISH_MAX_PER_RUN", "50")
    first = stage(db, "01-26-KILL-1")[2]
    published = process_candidate(first.id, session_factory=db)
    assert published["outcome"] == "PUBLISHED"
    with db() as session:
        before = doc_row_hash(session.get(OpportunityDocument, published["document_id"]))
    monkeypatch.setenv("DOCUMENT_AUTO_PUBLISH_ENABLED", "false")      # flipped mid-run
    second = stage(db, "01-26-KILL-2")[2]
    held = process_candidate(second.id, session_factory=db)
    assert held["outcome"] == "HELD_FOR_REVIEW" and "AUTO_PUBLISH_DISABLED" in held["reasons"]
    with db() as session:
        assert doc_row_hash(session.get(OpportunityDocument, published["document_id"])) == before
        assert session.get(OpportunityDocument, published["document_id"]).publication_status == "APPROVED"


def test_policy_defaults_are_off_empty_and_capped(monkeypatch):
    for key in ("DOCUMENT_AUTO_PUBLISH_ENABLED", "DOCUMENT_AUTO_PUBLISH_SOURCES", "DOCUMENT_AUTO_PUBLISH_MAX_PER_RUN"):
        monkeypatch.delenv(key, raising=False)
    policy = auto_publish_policy()
    assert policy.enabled is False and policy.sources == frozenset() and policy.max_per_run == 0
    monkeypatch.setenv("DOCUMENT_AUTO_PUBLISH_MAX_PER_RUN", "100000")
    assert auto_publish_policy().max_per_run == 200


def test_source_record_gate_master_merged_and_association_mismatch(db):
    record_id, master_id, candidate = stage(db, "01-26-G1-1")
    with db.begin() as session:
        other = Opportunity(canonical_id="AH-OTHER", title_ar="x", normalized_title="x", primary_publication_platform="فرص",
                            status="متاحة", first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW)
        session.add(other); session.flush()
        session.get(Opportunity, master_id).merged_into_id = other.id
    reasons = process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]
    assert "MASTER_MISSING_OR_MERGED" in reasons
    with db.begin() as session:
        session.get(Opportunity, master_id).merged_into_id = None
        session.get(SourceOpportunity, record_id).source_opportunity_id = "01-26-G1-CHANGED"
    reasons = process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]
    assert "PROVIDER_ID_MISMATCH" in reasons
    with db() as session:
        assert session.scalar(select(func.count()).select_from(Opportunity)) == 2      # no Master created or merged


def test_quarantined_or_unresolved_identity_is_held(db):
    from app.models import SourceIdentityAlias
    record_id, master_id, candidate = stage(db, "01-26-Q-1")
    with db.begin() as session:
        record = session.get(SourceOpportunity, record_id)
        columns = {column.name for column in SourceIdentityAlias.__table__.columns}
        # An ACTIVE alias that collides with the record's canonical key makes identity resolution
        # fail closed, exactly like an unresolved/quarantined national Furas identity.
        values = dict(source_id=record.source_id, alias_provider_id=record.source_opportunity_id,
                      target_source_opportunity_id=record.id, canonical_source_key="01-26-Q-CANONICAL",
                      expected_master_opportunity_id=master_id, status="ACTIVE", source_namespace="furas")
        from sqlalchemy import JSON, DateTime, Integer
        for column in SourceIdentityAlias.__table__.columns:
            if column.name not in values and not column.nullable and column.default is None and not column.primary_key:
                kind = column.type
                values[column.name] = (NOW if isinstance(kind, DateTime) else {} if isinstance(kind, JSON)
                                       else 0 if isinstance(kind, Integer) else "a" * 64 if "sha256" in column.name else "fixture")
        session.add(SourceIdentityAlias(**{key: value for key, value in values.items() if key in columns}))
    reasons = process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]
    assert "SOURCE_IDENTITY_UNRESOLVED_OR_QUARANTINED" in reasons


def test_booklet_type_needs_structured_evidence_not_link_text(db):
    provider = "01-26-TYPE-1"
    # No RFPPRICE field, no booklet heading, no price label: only link text names the booklet.
    body = (f'<!doctype html><html><body><main><h1>فرصة {provider}</h1><div><h2>المرفقات</h2>'
            f'<a href="/opportunity/attachment/{provider}/B-1/booklet.pdf">كراسة الشروط</a></div></main></body></html>').encode()
    _r, _m, candidate = stage(db, provider, raw={}, verifier=Verifier(body))
    reasons = process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]
    assert "BOOKLET_TYPE_NOT_STRUCTURALLY_VERIFIED" in reasons


def test_direct_link_outside_the_booklet_section_is_publishable_only_with_composite_evidence(db, monkeypatch):
    from app.document_collection import engine as engine_module
    provider = "01-26-SEC-1"
    _r, _m, candidate = stage(db, provider, verifier=Verifier(page_html(provider, anchor_in_section=False)))
    assert candidate.document_category == "TERMS_AND_CONDITIONS_BOOKLET"
    assert process_candidate(candidate.id, session_factory=db, policy=ON)["outcome"] == "PUBLISHED"
    monkeypatch.setattr(engine_module, "check_first_pages", lambda data, *, phrases: {"status": "PDF_PHRASE_NOT_FOUND"})
    record_id, _master = add_record(db, "01-26-SEC-2")
    collect(db, record_id, Verifier(page_html("01-26-SEC-2", anchor_in_section=False)))
    with db() as session:
        attachment = session.scalar(select(DocumentCandidate).where(
            DocumentCandidate.source_opportunity_id == record_id, DocumentCandidate.document_category == "UNKNOWN_DOCUMENT_TYPE"))
    assert "CATEGORY_HINT_NOT_COMPOSITE" in attachment.missing_evidence_json


def decision_has_any(reasons, expected):
    return bool(set(reasons) & expected)


def test_url_gate_host_scheme_and_redirects(db):
    _r, _m, candidate = stage(db, "01-26-URL-1")
    with db.begin() as session:
        session.get(DocumentCandidate, candidate.id).url = "https://evil.example.com/booklet.pdf"
    assert "URL_HOST_NOT_ALLOWLISTED" in process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]
    with db.begin() as session:
        session.get(DocumentCandidate, candidate.id).url = "http://furas.momah.gov.sa/booklet.pdf"
    assert "URL_NOT_HTTPS" in process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]
    with db.begin() as session:
        row = session.get(DocumentCandidate, candidate.id)
        row.url = candidate.url
        row.evidence_json = {**row.evidence_json, "redirect_chain": ["https://cdn.example.net/x"]}
    assert "REDIRECT_OUTSIDE_ALLOWLIST" in process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]


def test_access_gate_incomplete_direct_evidence_and_login(db):
    _r, _m, candidate = stage(db, "01-26-ACC-1", verifier=Verifier(page_html("01-26-ACC-1"), size=None))
    reasons = process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]
    assert {"DIRECT_DOWNLOAD_EVIDENCE_INCOMPLETE", "DIRECT_DOWNLOAD_SIZE_UNKNOWN"} <= set(reasons)
    _r, _m, _login = stage(db, "01-26-ACC-2", verifier=Verifier(page_html("01-26-ACC-2"), document="LOGIN_REDIRECT"))
    with db() as session:
        attachment = session.scalar(select(DocumentCandidate).where(DocumentCandidate.source_opportunity_id == _r,
            DocumentCandidate.document_category == "UNKNOWN_DOCUMENT_TYPE"))
    assert attachment.evidence_json["category_hint"] == "TERMS_AND_CONDITIONS_BOOKLET"
    assert "DIRECT_DOWNLOAD_LOGIN_REDIRECT" in attachment.missing_evidence_json
    assert "CATEGORY_HINT_NOT_COMPOSITE" in attachment.missing_evidence_json


def test_rights_gate(db):
    _r, _m, candidate = stage(db, "01-26-RIG-1")
    with db.begin() as session:
        session.get(DocumentCandidate, candidate.id).rights_status = "UNVERIFIED"
    assert "RIGHTS_NOT_LINK_ALLOWED" in process_candidate(candidate.id, session_factory=db, policy=ON)["reasons"]


def test_dedupe_against_published_and_competing_candidates(db):
    record_id, _m, candidate = stage(db, "01-26-DUP-1")
    assert process_candidate(candidate.id, session_factory=db, policy=ON)["outcome"] == "PUBLISHED"
    # Re-collection finds the same booklet: the published record is preserved, never duplicated.
    result = collect(db, record_id, Verifier(page_html("01-26-DUP-1")))
    assert result["duplicates_prevented"] == 1
    with db() as session:
        assert session.scalar(select(func.count()).select_from(OpportunityDocument)) == 1
    # A competing booklet candidate for the same record is never published as a second record.
    with db.begin() as session:
        base = session.get(DocumentCandidate, candidate.id)
        twin = DocumentCandidate(**{column.name: getattr(base, column.name) for column in base.__table__.columns
                                    if column.name not in {"id"}})
        twin.identity_key = "f" * 64; twin.review_status = "PENDING"; twin.auto_publish_status = None
        session.add(twin); session.flush(); twin_id = twin.id
    reasons = process_candidate(twin_id, session_factory=db, policy=ON)["reasons"]
    assert {"ALREADY_PUBLISHED_FOR_SOURCE_RECORD", "DUPLICATE_BOOKLET_CANDIDATE"} <= set(reasons)
    with db() as session:
        assert session.scalar(select(func.count()).select_from(OpportunityDocument)) == 1


def test_process_candidate_is_idempotent(db):
    _r, _m, candidate = stage(db, "01-26-IDEM-1")
    first = process_candidate(candidate.id, session_factory=db, policy=ON)
    again = process_candidate(candidate.id, session_factory=db, policy=ON)
    assert first["outcome"] == "PUBLISHED" and again["outcome"] == "ALREADY_PUBLISHED"
    _r, _m, held = stage(db, "01-26-IDEM-2")
    assert process_candidate(held.id, session_factory=db, policy=OFF)["written"] is True
    assert process_candidate(held.id, session_factory=db, policy=OFF)["written"] is False
    with db() as session:
        assert session.scalar(select(func.count()).select_from(OpportunityDocument)) == 1


def test_dry_run_never_publishes(db):
    _r, _m, candidate = stage(db, "01-26-DRY-1")
    decision = process_candidate(candidate.id, session_factory=db, policy=ON, dry_run=True)
    assert decision["outcome"] == "WOULD_PUBLISH"
    with db() as session:
        assert session.scalar(select(func.count()).select_from(OpportunityDocument)) == 0
        assert session.get(DocumentCandidate, candidate.id).review_status == "PENDING"


# ---------------------------------------------------------------- C. refresh / withdrawal
def test_change_to_published_document_goes_to_review_without_overwrite(db):
    provider = "01-26-CHG-1"
    record_id, _m, candidate = stage(db, provider)
    document_id = process_candidate(candidate.id, session_factory=db, policy=ON)["document_id"]
    with db() as session:
        before = doc_row_hash(session.get(OpportunityDocument, document_id))
    changed = collect(db, record_id, Verifier(page_html(provider, price="2500 ر.س")))   # price change on the source
    assert any(item["outcome"] == "PUBLISHED_CHANGE_STAGED_FOR_REVIEW"
               for record in changed["records"] for item in record.get("results", []))
    with db() as session:
        assert doc_row_hash(session.get(OpportunityDocument, document_id)) == before
        state = session.get(OpportunityDocumentVerification, document_id)
        assert state.verification_state == "CHANGED_PENDING_REVIEW"
        staged = session.get(DocumentCandidate, state.pending_review_candidate_id)
        assert staged.review_status == "PENDING" and "PUBLISHED_DOCUMENT_CHANGED" in staged.review_reason_codes
        assert session.scalar(select(func.count()).select_from(OpportunityDocument)) == 1
    held = process_candidate(staged.id, session_factory=db, policy=ON)
    assert held["outcome"] == "HELD_FOR_REVIEW" and "ALREADY_PUBLISHED_FOR_SOURCE_RECORD" in held["reasons"]


def test_unchanged_refresh_updates_verification_only(db):
    provider = "01-26-REF-1"
    record_id, _m, candidate = stage(db, provider)
    document_id = process_candidate(candidate.id, session_factory=db, policy=ON)["document_id"]
    with db() as session:
        before = doc_row_hash(session.get(OpportunityDocument, document_id))
    collect(db, record_id, Verifier(page_html(provider)))
    with db() as session:
        assert doc_row_hash(session.get(OpportunityDocument, document_id)) == before
        state = session.get(OpportunityDocumentVerification, document_id)
        assert state.last_verification_result == "VERIFIED_UNCHANGED" and state.verification_state == "ACTIVE"


def test_single_failure_never_unpublishes_or_downgrades(db):
    provider = "01-26-FAIL-1"
    record_id, _m, candidate = stage(db, provider)
    document_id = process_candidate(candidate.id, session_factory=db, policy=ON)["document_id"]
    for outcome in ("TEMPORARY_FAILURE", "NOT_FOUND"):
        collect(db, record_id, Verifier(b"", page_outcome=outcome))
        with db() as session:
            document = session.get(OpportunityDocument, document_id)
            state = session.get(OpportunityDocumentVerification, document_id)
            assert document.publication_status == "APPROVED" and document.investor_access_level == "DIRECT_DOWNLOAD"
            assert state.verification_state == "ACTIVE" and state.last_verification_result == outcome


def test_repeated_official_404_over_a_window_marks_suspected_withdrawn_for_review(db):
    provider = "01-26-WD-1"
    record_id, _m, candidate = stage(db, provider)
    document_id = process_candidate(candidate.id, session_factory=db, policy=ON)["document_id"]
    for attempt in range(MAX_WITHDRAWAL_CONFIRMATIONS):
        if attempt == 1:     # the evidence must span the minimum time window
            with db.begin() as session:
                session.get(OpportunityDocumentVerification, document_id).first_definitive_failure_at = \
                    datetime.now(timezone.utc) - timedelta(hours=25)
        collect(db, record_id, Verifier(b"", page_outcome="NOT_FOUND"))
    with db() as session:
        state = session.get(OpportunityDocumentVerification, document_id)
        assert state.verification_state == "SUSPECTED_WITHDRAWN"
        assert session.get(OpportunityDocument, document_id).publication_status == "APPROVED"     # never auto-unpublished
        audit = session.scalar(select(AuditEvent).where(AuditEvent.event_type == "DOCUMENT_SUSPECTED_WITHDRAWN"))
        assert audit.request_metadata["automatic_unpublish"] is False


def test_404s_within_the_window_do_not_mark_withdrawn(db):
    provider = "01-26-WD-2"
    record_id, _m, candidate = stage(db, provider)
    document_id = process_candidate(candidate.id, session_factory=db, policy=ON)["document_id"]
    for _ in range(MAX_WITHDRAWAL_CONFIRMATIONS + 1):
        collect(db, record_id, Verifier(b"", page_outcome="NOT_FOUND"))
    with db() as session:
        assert session.get(OpportunityDocumentVerification, document_id).verification_state == "ACTIVE"


def test_unpublish_is_authorized_audited_reversible_and_never_republished(db):
    provider = "01-26-UNP-1"
    record_id, _m, candidate = stage(db, provider)
    document_id = process_candidate(candidate.id, session_factory=db, policy=ON)["document_id"]
    with pytest.raises(PermissionError):
        unpublish_document(document_id, actor_id=None, actor_role="analyst", reason="not allowed for analysts", session_factory=db)
    result = unpublish_document(document_id, actor_id=None, actor_role="admin", reason="Withdrawn by the source owner",
                                session_factory=db)
    assert result["publication_status"] == "REVOKED"
    with db() as session:
        document = session.get(OpportunityDocument, document_id)
        assert document is not None and document.revoked_at is not None          # no hard delete
        assert session.scalar(select(AuditEvent).where(AuditEvent.event_type == "DOCUMENT_UNPUBLISHED")) is not None
    collect(db, record_id, Verifier(page_html(provider)))
    again = process_candidate(booklet_candidate(db, record_id).id, session_factory=db, policy=ON)
    assert again["outcome"] in {"ALREADY_PUBLISHED", "HELD_FOR_REVIEW"}
    with db() as session:
        assert session.scalar(select(func.count()).select_from(OpportunityDocument).where(
            OpportunityDocument.publication_status == "APPROVED")) == 0


# ---------------------------------------------------------------- D. runner
def _runner_env(monkeypatch, *, publish: bool):
    for key in ("DOCUMENT_COLLECTION_ENGINE_ENABLED", "DOCUMENT_COLLECTION_MANUAL_ENABLED", "DOCUMENT_COLLECTION_STAGING_ENABLED"):
        monkeypatch.setenv(key, "true")
    monkeypatch.setenv("DOCUMENT_AUTO_PUBLISH_ENABLED", "true" if publish else "false")
    monkeypatch.setenv("DOCUMENT_AUTO_PUBLISH_SOURCES", "furas")
    monkeypatch.setenv("DOCUMENT_AUTO_PUBLISH_MAX_PER_RUN", "50")


class RoutingVerifier(Verifier):
    def __init__(self, bodies: dict[str, bytes], **kwargs):
        super().__init__(b"", **kwargs)
        self.bodies = bodies

    def verify(self, url, *, allowed_hosts, expected_kind="DOCUMENT", expected_provider_id=None):
        if expected_kind == "PAGE":
            self.body = self.bodies[expected_provider_id]
        return super().verify(url, allowed_hosts=allowed_hosts, expected_kind=expected_kind,
                              expected_provider_id=expected_provider_id)


def test_runner_requires_collection_flags(db, monkeypatch):
    from app.document_collection.runner import run
    monkeypatch.delenv("DOCUMENT_COLLECTION_ENGINE_ENABLED", raising=False)
    result = run(source_key="furas", targets=[1], dry_run=True, deadline_seconds=5, request_timeout=1, rate_interval=0,
                 session_factory=db, verifier=Verifier(b""))
    assert result["status"] == "DISABLED"


def test_runner_dry_run_then_real_run_then_idempotent_rerun(db, monkeypatch):
    from app.document_collection.runner import run
    providers = ["01-26-RUN-1", "01-26-RUN-2", "01-26-RUN-3"]
    ids = [add_record(db, provider)[0] for provider in providers]
    bodies = {providers[0]: page_html(providers[0]), providers[1]: page_html(providers[1], purchase=False, anchor=False),
              providers[2]: page_html(providers[2], section=False, price=None, anchor=False, purchase=False)}
    _runner_env(monkeypatch, publish=False)
    dry = run(source_key="furas", targets=ids, dry_run=True, deadline_seconds=60, request_timeout=1, rate_interval=0,
              session_factory=db, verifier=RoutingVerifier(bodies))
    assert dry["status"] == "COMPLETED" and dry["counters"]["auto_published"] == 0
    assert dry["counters"]["would_auto_publish_dry_run"] == 2
    assert dry["counters"]["opportunities_processed"] == 3 and dry["counters"]["http_attempts"] >= 4
    _runner_env(monkeypatch, publish=True)
    real = run(source_key="furas", targets=ids, dry_run=False, deadline_seconds=60, request_timeout=1, rate_interval=0,
               session_factory=db, verifier=RoutingVerifier(bodies))
    assert real["counters"]["auto_published"] == 2
    levels = {row["source_opportunity_id"]: row["access_level"] for row in real["rows"]}
    assert levels[ids[0]] == "DIRECT_DOWNLOAD" and levels[ids[1]] == "OFFICIAL_PAGE_ONLY"
    assert next(row for row in real["rows"] if row["source_opportunity_id"] == ids[2])["outcome"] == "NO_BOOKLET_REFERENCE_FOUND"
    with db() as session:
        documents = session.scalar(select(func.count()).select_from(OpportunityDocument))
        candidates = session.scalar(select(func.count()).select_from(DocumentCandidate))
    rerun = run(source_key="furas", targets=ids, dry_run=False, deadline_seconds=60, request_timeout=1, rate_interval=0,
                session_factory=db, verifier=RoutingVerifier(bodies))
    assert rerun["counters"]["auto_published"] == 0 and rerun["counters"]["candidates_staged"] == 0
    assert rerun["counters"]["duplicates_prevented"] == 2
    with db() as session:
        assert session.scalar(select(func.count()).select_from(OpportunityDocument)) == documents
        assert session.scalar(select(func.count()).select_from(DocumentCandidate)) == candidates


def test_runner_deadline_stops_cleanly_and_resume_finishes(db, monkeypatch):
    from app.document_collection.runner import Session, run
    providers = [f"01-26-DL-{index}" for index in range(4)]
    ids = [add_record(db, provider)[0] for provider in providers]
    bodies = {provider: page_html(provider) for provider in providers}
    _runner_env(monkeypatch, publish=False)
    started = time.monotonic()
    first = run(source_key="furas", targets=ids, dry_run=True, deadline_seconds=1.0, request_timeout=1, rate_interval=0,
                session_factory=db, verifier=RoutingVerifier(bodies, delay=0.4))
    assert time.monotonic() - started < 6
    assert first["status"] == "PARTIAL_DEADLINE" and first["remaining_ids"]
    resumed = run(source_key="furas", targets=ids, dry_run=True, deadline_seconds=60, request_timeout=1, rate_interval=0,
                  session_factory=db, verifier=RoutingVerifier(bodies), session=Session.load(db, first["session_id"]))
    assert resumed["status"] == "COMPLETED" and resumed["remaining_ids"] == []
    assert resumed["counters"]["opportunities_processed"] == len(ids)


def test_collect_deadline_leaves_a_resumable_partial_run(db):
    ids = [add_record(db, f"01-26-CD-{index}")[0] for index in range(3)]
    bodies = {f"01-26-CD-{index}": page_html(f"01-26-CD-{index}") for index in range(3)}
    result = collect_allowlisted(ids, session_factory=db, verifier=RoutingVerifier(bodies), deadline=time.monotonic() - 1)
    assert result["status"] == "PARTIAL" and result["deadline_reached"] and result["unprocessed_ids"] == ids
    resumed = collect_allowlisted(ids, session_factory=db, verifier=RoutingVerifier(bodies), resume_run_id=result["run_id"])
    assert resumed["status"] == "COMPLETED"


# ---------------------------------------------------------------- API
@pytest.fixture
def api(db, monkeypatch):
    monkeypatch.setattr(main, "SessionLocal", db)
    monkeypatch.setattr(security, "SessionLocal", db)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    direct = stage(db, "01-26-API-1")
    buy = stage(db, "01-26-API-2", verifier=Verifier(page_html("01-26-API-2"), document="LISTING_REDIRECT"))
    page = stage(db, "01-26-API-3", verifier=Verifier(page_html("01-26-API-3", purchase=False, anchor=False)))
    plain = add_record(db, "01-26-API-4")
    for _record, _master, candidate in (direct, buy, page):
        assert process_candidate(candidate.id, session_factory=db, policy=ON)["outcome"] == "PUBLISHED"
    client = TestClient(main.app)
    try:
        yield client, {"direct": direct[1], "purchase": buy[1], "page": page[1], "none": plain[1]}
    finally:
        client.close()


def test_list_filters_by_booklet_level_with_counts_and_badges(api):
    client, masters = api
    def ids(query):
        body = client.get(f"/api/opportunities?{query}").json()
        return body["total"], {item["id"] for item in body["items"]}
    assert ids("booklet=any") == (3, {masters["direct"], masters["purchase"], masters["page"]})
    assert ids("booklet=direct") == (1, {masters["direct"]})
    assert ids("booklet=purchase") == (1, {masters["purchase"]})
    assert ids("booklet=page") == (1, {masters["page"]})
    assert client.get("/api/opportunities?booklet=bogus").status_code == 422
    items = {item["id"]: item for item in client.get("/api/opportunities").json()["items"]}
    assert items[masters["direct"]]["booklet"] == {"level": "DIRECT_DOWNLOAD"}
    assert items[masters["none"]]["booklet"] is None


def test_detail_documents_payload_carries_level_file_facts_and_verification(api):
    client, masters = api
    direct = client.get(f"/api/opportunities/{masters['direct']}").json()["documents"][0]
    assert direct["investor_access_level"] == "DIRECT_DOWNLOAD" and direct["file_size_bytes"] == 245_760
    assert direct["link_url"].startswith(HOST) and direct["last_verified_at"]
    assert direct["booklet_price_amount"] == 1500.0 and direct["currency"] == "SAR"
    purchase = client.get(f"/api/opportunities/{masters['purchase']}").json()["documents"][0]
    assert purchase["investor_access_level"] == "PURCHASE_REQUIRED" and purchase["file_size_bytes"] is None
    assert client.get(f"/api/opportunities/{masters['none']}").json()["documents"] == []


def test_review_and_publish_endpoints_reject_anonymous_access(api):
    client, _masters = api
    assert client.get("/api/admin/document-collection/candidates").status_code == 401
    assert client.get("/api/admin/document-collection/candidates?reason_code=RUN_CAP_REACHED").status_code == 401
    assert client.post("/api/admin/documents/1/unpublish", json={"reason": "anonymous attempt"}).status_code in (401, 403)
    assert client.post("/api/admin/document-collection/candidates/1/approve", json={"reason": "anonymous attempt"}).status_code in (401, 403)


def test_unpublish_endpoint_is_admin_only(api, db):
    client, masters = api
    def cookie(role):
        with db.begin() as session:
            user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="x", is_active=True,
                        created_at=datetime.now(timezone.utc))
            session.add(user); session.flush()
            return security.new_session(session, user)
    with db() as session:
        document_id = session.scalar(select(OpportunityDocument.id).where(OpportunityDocument.opportunity_id == masters["direct"]))
    analyst = client.post(f"/api/admin/documents/{document_id}/unpublish", json={"reason": "analyst should not"},
                          cookies={security.SESSION_COOKIE: cookie("analyst")})
    assert analyst.status_code == 403
    admin = client.post(f"/api/admin/documents/{document_id}/unpublish", json={"reason": "admin withdrawal check"},
                        cookies={security.SESSION_COOKIE: cookie("admin")})
    assert admin.status_code == 200 and admin.json()["publication_status"] == "REVOKED"
    assert client.get(f"/api/opportunities/{masters['direct']}").json()["documents"] == []


# ---------------------------------------------------------------- E. frontend (static)
def test_frontend_renders_three_booklet_states_and_list_controls():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    for text in ("تحميل الكراسة", "يلزم شراء الكراسة للتقديم على المنافسة", "شراء الكراسة من المصدر الرسمي",
                 "رابط تحميل الكراسة غير متاح حاليًا", "عرض الفرصة لدى المصدر الرسمي", "آخر تحقق:",
                 "كراسة متاحة للتحميل", "كراسة للشراء", "مستندات الفرصة الاستثمارية"):
        assert text in js, text
    assert 'rel="noopener noreferrer"' in js and 'target="_blank"' in js
    assert 'if (!documents.length) return "";' in js                     # hidden when nothing is published
    for state in ("DIRECT_DOWNLOAD", "PURCHASE_REQUIRED", "OFFICIAL_PAGE_ONLY"):
        assert state in js
    assert re.search(r'id="bookletFilter"[^>]*>.*?كراسة منشورة: الكل.*?كراسة منشورة: تحميل مباشر.*?كراسة منشورة: تتطلب الشراء.*?كراسة منشورة: صفحة رسمية', html, re.S)
    assert 'booklet: $("bookletFilter").value' in js
    for rule in (".booklet-badge-direct", ".booklet-badge-purchase", ".document-level-badge"):
        assert rule in css
    # One card per row and RTL are untouched.
    assert 'class="opportunity-card" role="listitem"' in js and 'dir="rtl"' in html


# ---------------------------------------------------------------- beat entry stays disabled by default
def test_document_refresh_beat_entry_exists_only_when_enabled():
    code = "from app.celery_app import celery_app; print('daily-document-refresh' in celery_app.conf.beat_schedule)"
    env = {key: value for key, value in os.environ.items() if key != "DOCUMENT_REFRESH_SCHEDULE_ENABLED"}
    env["DATABASE_URL"] = "sqlite:///:memory:"
    default = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    enabled = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**env, "DOCUMENT_REFRESH_SCHEDULE_ENABLED": "true"},
                             capture_output=True, text=True)
    assert default.stdout.strip() == "False", default.stderr
    assert enabled.stdout.strip() == "True", enabled.stderr


def test_refresh_task_is_disabled_without_its_flags(monkeypatch):
    from app.document_collection.tasks import refresh_published_documents
    monkeypatch.delenv("DOCUMENT_REFRESH_SCHEDULE_ENABLED", raising=False)
    assert refresh_published_documents.run()["status"] == "DISABLED"
