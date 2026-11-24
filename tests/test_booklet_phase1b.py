"""Booklet coverage phase 1b: composite direct-booklet evidence, first-page PDF phrase check,
draft contracts, supersession upgrade, identity mismatch on refresh, verifier timeouts and
price floor. SQLite and synthetic inputs only; no network."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.document_collection import access, pdf_text
from app.document_collection import engine as engine_module
from app.document_collection import verifier as verifier_module
from app.document_collection.config import AutoPublishPolicy
from app.document_collection.contracts import PageCapture
from app.document_collection.publication import process_candidate
from app.document_collection.verifier import SafeURLVerifier
from app.documents import not_superseded_sql
from app.models import (Base, DocumentCandidate, Opportunity, OpportunityDocument, OpportunityDocumentVerification,
                        Source, SourceOpportunity)

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 24, tzinfo=timezone.utc)
HOST = "https://furas.momah.gov.sa"
SCOPED = "SAME_PROVIDER_OPPORTUNITY_ATTACHMENT"
ON = AutoPublishPolicy(enabled=True, sources=frozenset({"furas"}), max_per_run=50)
PHRASE_FOUND = {"status": "PHRASE_FOUND", "method": "pypdf-7.1.1-first-2-pages", "matched_phrase": "كراسة الشروط والمواصفات",
                "page_count": 3, "pages_checked": 2, "sha256": "0" * 64, "size_bytes": 10,
                "checked_at": "2026-11-24T00:00:00+00:00"}


@pytest.fixture(autouse=True)
def phrase_found(monkeypatch):
    monkeypatch.setattr(engine_module, "check_first_pages", lambda data, *, phrases: dict(PHRASE_FOUND))


def pdf_bytes(stream: bytes) -> bytes:
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def test_real_parser_outcomes_for_text_blank_garbage_and_non_pdf():
    text = pdf_bytes(b"BT /F1 12 Tf 10 100 Td (Terms and specifications booklet for the tender) Tj ET")
    assert pdf_text.check_first_pages(text, phrases=pdf_text.BOOKLET_PHRASES)["status"] == "PDF_PHRASE_NOT_FOUND"
    assert pdf_text.check_first_pages(pdf_bytes(b""), phrases=pdf_text.BOOKLET_PHRASES)["status"] == "PDF_TEXT_NOT_EXTRACTABLE"
    assert pdf_text.check_first_pages(b"%PDF-1.4 nonsense", phrases=pdf_text.BOOKLET_PHRASES)["status"] == "PDF_MALFORMED"
    assert pdf_text.check_first_pages(b"<html>", phrases=pdf_text.BOOKLET_PHRASES)["status"] == "PDF_MALFORMED"


def test_oversized_pdf_is_refused_before_parsing():
    oversized = b"%PDF-" + b"\0" * (pdf_text.MAX_PDF_BYTES)
    result = pdf_text.check_first_pages(oversized, phrases=pdf_text.BOOKLET_PHRASES)
    assert result["status"] == "PDF_TOO_LARGE" and "matched_phrase" not in result


def test_parse_timeout_kills_the_child_process(monkeypatch):
    monkeypatch.setattr(pdf_text, "_CHILD", "import time\ntime.sleep(60)")
    started = time.monotonic()
    result = pdf_text.check_first_pages(pdf_bytes(b""), phrases=pdf_text.BOOKLET_PHRASES, timeout_seconds=2)
    assert result["status"] == "PDF_PARSE_TIMEOUT"
    assert time.monotonic() - started < 30


def test_result_persists_metadata_only_never_extracted_text():
    result = pdf_text.check_first_pages(pdf_bytes(b"BT /F1 12 Tf 10 100 Td (Hello) Tj ET"),
                                        phrases=pdf_text.BOOKLET_PHRASES)
    assert set(result) <= {"method", "checked_at", "size_bytes", "sha256", "max_pages", "status", "page_count",
                           "pages_checked", "matched_phrase", "text_order", "text_chars"}
    assert "text" not in result and len(result["sha256"]) == 64


def test_arabic_matching_ignores_diacritics_and_tatweel_and_accepts_visual_order():
    phrase = "كراسة الشروط والمواصفات"
    diacritized = "كِرَاسَةُ الشُّرُوطِ وَالْمُوَاصَفَاتِ"
    assert pdf_text._match(pdf_text.normalize_arabic(diacritized), pdf_text.BOOKLET_PHRASES) == (phrase, "LOGICAL_ORDER")
    stretched = "كراســـة الشروط والمواصفات"
    assert pdf_text._match(pdf_text.normalize_arabic(stretched), pdf_text.BOOKLET_PHRASES)[1] == "LOGICAL_ORDER"
    visual = pdf_text.normalize_arabic(phrase)[::-1]
    assert pdf_text._match(visual, pdf_text.BOOKLET_PHRASES) == (phrase, "VISUAL_ORDER_REVERSED")
    assert pdf_text._match("عقد إيجار وحدة تجارية", pdf_text.BOOKLET_PHRASES) is None
    assert pdf_text._match("مسودة العقد للتوقيع", pdf_text.CONTRACT_PHRASES)[0] == "مسودة العقد"


def _verifier(monkeypatch, outcomes, sleeps):
    calls = []

    def once(self, url, *, allowed_hosts, expected_kind, expected_provider_id):
        calls.append(url)
        return outcomes[min(len(calls), len(outcomes)) - 1](url)

    monkeypatch.setattr(SafeURLVerifier, "_verify_once", once)
    monkeypatch.setattr(verifier_module.time, "sleep", lambda seconds: sleeps.append(seconds))
    return SafeURLVerifier(request_interval_seconds=0), calls


def _timeout(url):
    return PageCapture(0, url, "", b"", [], "TEMPORARY_FAILURE", {"error_class": "TimeoutError"})


def _document(url):
    return PageCapture(200, url, "application/pdf", b"%PDF-1.7", [], "CONFIRMED_DOCUMENT", {"signature": "%PDF-"})


def test_timeouts_are_retried_twice_with_backoff_then_succeed(monkeypatch):
    sleeps = []
    safe, calls = _verifier(monkeypatch, [_timeout, _timeout, _document], sleeps)
    result = safe.verify(f"{HOST}/a.pdf", allowed_hosts=("furas.momah.gov.sa",))
    assert result.outcome == "CONFIRMED_DOCUMENT" and len(calls) == 3
    assert sleeps == [2.0, 4.0]


def test_persistent_timeouts_stop_after_two_retries(monkeypatch):
    sleeps = []
    safe, calls = _verifier(monkeypatch, [_timeout], sleeps)
    result = safe.verify(f"{HOST}/a.pdf", allowed_hosts=("furas.momah.gov.sa",))
    assert result.outcome == "TEMPORARY_FAILURE" and len(calls) == 3


def test_non_timeout_failures_are_not_retried(monkeypatch):
    sleeps = []

    def reset(url):
        return PageCapture(0, url, "", b"", [], "TEMPORARY_FAILURE", {"error_class": "ConnectionResetError"})

    safe, calls = _verifier(monkeypatch, [reset], sleeps)
    safe.verify(f"{HOST}/a.pdf", allowed_hosts=("furas.momah.gov.sa",))
    assert len(calls) == 1 and sleeps == []


def test_timeout_default_is_30_seconds_and_capped_at_60():
    assert SafeURLVerifier().timeout_seconds == 30.0
    assert SafeURLVerifier(timeout_seconds=500).timeout_seconds == 60.0


def test_composite_reasons_for_route_check_and_text_failures():
    fields = {"access_status": "PUBLIC_DIRECT_DOWNLOAD", "rights_status": "DIRECT_LINK_APPROVED",
              "link_verification_status": "VERIFIED_PUBLIC", "authentication_required": False,
              "payment_required_for_document": False, "participation_requirement": "PURCHASE_REQUIRED_FOR_PARTICIPATION"}
    direct = {"outcome": "CONFIRMED_DOCUMENT", "signature": "%PDF-", "content_type": "application/pdf", "status_code": 200,
              "file_size_bytes": 2048, "final_url": f"{HOST}/opportunity/attachment/P1/D1/a.pdf", "route_scope": SCOPED,
              "first_page_check": dict(PHRASE_FOUND)}
    level, reasons = access.derive_investor_access_level(fields, {"direct_link": direct})
    assert level == access.DIRECT_DOWNLOAD and reasons == []
    level, reasons = access.derive_investor_access_level(fields, {"direct_link": {**direct, "route_scope": "UNSCOPED"}})
    assert level is None and "DIRECT_ROUTE_NOT_OPPORTUNITY_SCOPED" in reasons
    level, reasons = access.derive_investor_access_level(fields, {"direct_link": {k: v for k, v in direct.items() if k != "first_page_check"}})
    assert level is None and "PDF_FIRST_PAGE_CHECK_MISSING" in reasons
    scanned = {**direct, "first_page_check": {"status": "PDF_TEXT_NOT_EXTRACTABLE"}}
    level, reasons = access.derive_investor_access_level(fields, {"direct_link": scanned})
    assert level is None and "PDF_TEXT_NOT_EXTRACTABLE" in reasons


def test_price_floor_rejects_placeholders_and_requires_sar():
    evidence = {"verification": "FIELD_MATCHED_TO_BOOKLET_PRICE_LABEL"}
    for placeholder in (0, 0.02, 0.1, 1, 2.5, 9.99):
        assert access.publishable_price(verified_amount=placeholder, verified_currency="SAR",
                                        price_evidence=evidence)[2] == "AMOUNT_IMPLAUSIBLE_PLACEHOLDER"
    assert access.publishable_price(verified_amount=1000, verified_currency=None,
                                    price_evidence=evidence)[2] == "CURRENCY_NOT_VERIFIED"
    amount, currency, status = access.publishable_price(verified_amount=1000, verified_currency="SAR", price_evidence=evidence)
    assert (str(amount), currency, status) == ("1000", "SAR", "VERIFIED")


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


class Verifier:
    def __init__(self, body: bytes, *, document="CONFIRMED_DOCUMENT", page_outcome="CONFIRMED_OFFICIAL_PAGE"):
        self.body, self.document, self.page_outcome = body, document, page_outcome

    def verify(self, url, *, allowed_hosts, expected_kind="DOCUMENT", expected_provider_id=None):
        if expected_kind == "PAGE":
            return PageCapture(200, url, "text/html", self.body, [], self.page_outcome, {"provider_reference": expected_provider_id})
        if self.document == "CONFIRMED_DOCUMENT":
            return PageCapture(200, url, "application/pdf", b"%PDF-1.7\nx", [], "CONFIRMED_DOCUMENT",
                               {"signature": "%PDF-", "status_code": 200, "content_type": "application/pdf", "file_size_bytes": 4096})
        return PageCapture(200, f"{HOST}/ar/list-opportunities", "text/html", b"", [f"{HOST}/ar/list-opportunities"],
                           "LISTING_REDIRECT", {})


def add_record(factory, provider: str) -> tuple[int, int]:
    with factory.begin() as session:
        source = session.scalar(select(Source).where(Source.source_key == "furas"))
        master = Opportunity(canonical_id=f"AH-{provider}", title_ar=f"فرصة {provider}", normalized_title=f"فرصة {provider}",
                             primary_publication_platform="فرص", status="متاحة", first_seen_at=NOW, last_seen_at=NOW,
                             last_updated_at=NOW, created_at=NOW, updated_at=NOW)
        session.add(master)
        session.flush()
        record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=provider,
                                   source_title=master.title_ar, normalized_source_title=master.normalized_title,
                                   source_url=f"{HOST}/index.php/ar/opportunity/{provider}?type=Investment",
                                   raw_status="Announced", canonical_status="متاحة", raw_dates={},
                                   raw_data_json={"feature": {"RFPPRICE": 1500}}, standardized_data_json={},
                                   first_seen_at=NOW, last_seen_at=NOW,
                                   content_hash=hashlib.sha256(provider.encode()).hexdigest(), parser_version="test")
        session.add(record)
        session.flush()
        return record.id, master.id


def page(provider: str, links: str, *, purchase=True) -> bytes:
    buy = f'<a href="{HOST}/ar/services/117">شراء الكراسة</a>' if purchase else ""
    return (f'<!doctype html><html lang="ar"><body><main><h1>فرصة {provider}</h1>'
            f"<section><h2>كراسة الشروط والمواصفات</h2><p>سعر الكراسة 1500 ر.س</p>{links}{buy}</section>"
            f"</main></body></html>").encode("utf-8")


def booklet_link(provider: str, doc: str = "BOOK-1") -> str:
    return f'<a href="/opportunity/attachment/{provider}/{doc}/booklet.pdf">تحميل كراسة الشروط والمواصفات</a>'


def contract_link(provider: str) -> str:
    return f'<a href="/opportunity/attachment/{provider}/CON-7/draft.pdf">مسودة العقد</a>'


def collect(factory, record_id, verifier):
    return engine_module.collect_allowlisted([record_id], session_factory=factory, verifier=verifier)


def latest_candidate(factory, record_id, category):
    with factory() as session:
        return session.scalar(select(DocumentCandidate).where(
            DocumentCandidate.source_opportunity_id == record_id, DocumentCandidate.document_category == category)
            .order_by(DocumentCandidate.document_version.desc()))


def test_draft_contract_publishes_only_as_direct_with_route_and_phrase(db):
    provider = "01-26-CON-1"
    record_id, _master = add_record(db, provider)
    collect(db, record_id, Verifier(page(provider, contract_link(provider), purchase=False)))
    contract = latest_candidate(db, record_id, "DRAFT_CONTRACT")
    assert contract is not None and contract.evidence_json["contract_type_evidence"]
    decision = process_candidate(contract.id, session_factory=db, policy=ON)
    assert decision["outcome"] == "PUBLISHED" and decision["level"] == "DIRECT_DOWNLOAD"
    with db() as session:
        document = session.get(OpportunityDocument, decision["document_id"])
        assert document.document_category == "DRAFT_CONTRACT" and document.investor_access_level == "DIRECT_DOWNLOAD"


def test_draft_contract_without_phrase_stays_unclassified(db, monkeypatch):
    monkeypatch.setattr(engine_module, "check_first_pages", lambda data, *, phrases: {"status": "PDF_PHRASE_NOT_FOUND"})
    provider = "01-26-CON-2"
    record_id, _master = add_record(db, provider)
    collect(db, record_id, Verifier(page(provider, contract_link(provider), purchase=False)))
    assert latest_candidate(db, record_id, "DRAFT_CONTRACT") is None
    with db() as session:
        attachment = session.scalar(select(DocumentCandidate).where(
            DocumentCandidate.source_opportunity_id == record_id, DocumentCandidate.document_category == "UNKNOWN_DOCUMENT_TYPE"))
    assert attachment.evidence_json["category_hint"] == "DRAFT_CONTRACT"
    assert "CATEGORY_HINT_NOT_COMPOSITE" in attachment.missing_evidence_json


def test_direct_upgrade_supersedes_a_purchase_booklet_and_keeps_the_old_row(db):
    provider = "01-26-UP-1"
    record_id, _master = add_record(db, provider)
    body = page(provider, booklet_link(provider))
    collect(db, record_id, Verifier(body, document="LISTING_REDIRECT"))
    first = latest_candidate(db, record_id, "TERMS_AND_CONDITIONS_BOOKLET")
    assert process_candidate(first.id, session_factory=db, policy=ON)["level"] == "PURCHASE_REQUIRED"
    with db() as session:
        old = session.scalar(select(OpportunityDocument).where(OpportunityDocument.source_opportunity_id == record_id))
        old_snapshot = (old.id, old.publication_status, old.investor_access_level, old.updated_at)
    collect(db, record_id, Verifier(body, document="CONFIRMED_DOCUMENT"))
    upgrade = latest_candidate(db, record_id, "TERMS_AND_CONDITIONS_BOOKLET")
    assert upgrade.evidence_json.get("supersedes_document_id") == old_snapshot[0]
    decision = process_candidate(upgrade.id, session_factory=db, policy=ON)
    assert decision["outcome"] == "PUBLISHED" and decision["level"] == "DIRECT_DOWNLOAD", decision
    with db() as session:
        new = session.get(OpportunityDocument, decision["document_id"])
        old = session.get(OpportunityDocument, old_snapshot[0])
        assert new.supersedes_document_id == old.id and new.investor_access_level == "DIRECT_DOWNLOAD"
        assert (old.publication_status, old.investor_access_level, old.updated_at) == old_snapshot[1:]
        visible = session.scalars(select(OpportunityDocument.id).where(
            OpportunityDocument.source_opportunity_id == record_id, OpportunityDocument.publication_status == "APPROVED",
            not_superseded_sql())).all()
        assert list(visible) == [new.id]


def test_identity_mismatch_on_refresh_flags_review_without_unpublishing(db):
    provider = "01-26-2831"
    record_id, _master = add_record(db, provider)
    body = page(provider, booklet_link(provider))
    collect(db, record_id, Verifier(body, document="LISTING_REDIRECT"))
    candidate = latest_candidate(db, record_id, "TERMS_AND_CONDITIONS_BOOKLET")
    assert process_candidate(candidate.id, session_factory=db, policy=ON)["outcome"] == "PUBLISHED"
    with db() as session:
        document = session.scalar(select(OpportunityDocument).where(OpportunityDocument.source_opportunity_id == record_id))
        verified_at = document.last_verified_at
    other = b'<!doctype html><html lang="ar"><body><main><h1>Other</h1><p>nothing here</p></main></body></html>'
    result = collect(db, record_id, Verifier(other))
    assert result["records"][0]["status"] == "IDENTITY_MISMATCH_ON_REFRESH"
    with db() as session:
        document = session.get(OpportunityDocument, document.id)
        state = session.scalar(select(OpportunityDocumentVerification).where(
            OpportunityDocumentVerification.document_id == document.id))
        assert document.publication_status == "APPROVED" and document.last_verified_at == verified_at
        assert state.last_verification_result == "IDENTITY_MISMATCH_ON_REFRESH"
        assert state.verification_state == "CHANGED_PENDING_REVIEW"


def test_frontend_dual_display_and_contract_card_strings_are_present():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for text in ("تحميل الكراسة للاطلاع", "يلزم شراء الكراسة للتقديم على المنافسة", "صفحة الشراء لدى المصدر الرسمي",
                 "مسودة العقد", "ريال سعودي"):
        assert text in app_js
    assert 'document.currency !== "SAR"' in app_js


def test_phase1b_migration_is_additive_on_top_of_0029():
    source = (ROOT / "migrations" / "versions" / "0030_booklet_coverage_phase1b.py").read_text(encoding="utf-8")
    assert 'down_revision = "0029_booklet_coverage_phase1"' in source
    assert "supersedes_document_id" in source and "drop_column" in source


def test_observation_with_a_different_identity_does_not_flag_the_published_booklet(db):
    from app.models import DocumentVerificationEvent
    provider = "01-26-ID-1"
    record_id, _master = add_record(db, provider)
    collect(db, record_id, Verifier(page(provider, "", purchase=True), document="LISTING_REDIRECT"))
    fallback = latest_candidate(db, record_id, "TERMS_AND_CONDITIONS_BOOKLET")
    assert process_candidate(fallback.id, session_factory=db, policy=ON)["outcome"] == "PUBLISHED"
    collect(db, record_id, Verifier(page(provider, booklet_link(provider)), document="LISTING_REDIRECT"))
    with db() as session:
        changed = session.scalars(select(DocumentVerificationEvent).where(
            DocumentVerificationEvent.event_type == "PUBLISHED_DOCUMENT_CHANGE_DETECTED")).all()
        document = session.scalar(select(OpportunityDocument).where(OpportunityDocument.source_opportunity_id == record_id))
        state = session.scalar(select(OpportunityDocumentVerification).where(OpportunityDocumentVerification.document_id == document.id))
        assert changed == [] and state.verification_state == "ACTIVE" and document.publication_status == "APPROVED"
