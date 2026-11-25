"""KFU document adapter: identity, typing, access levels, prices, URL safety, idempotency.

Fixtures are minimal synthetic HTML that reproduce the structure of KFU's official
investment-notices page (top-level li.AccordionPanel notices with PDF links). They are
built in code; no downloaded page or PDF is stored in the repository.
"""
from __future__ import annotations

import asyncio
import socket
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.adapters import KfuAdapter
from app.document_collection.access import (DIRECT_DOWNLOAD, OFFICIAL_PAGE_ONLY, PURCHASE_REQUIRED,
                                            derive_investor_access_level)
from app.document_collection.adapters.kfu import LISTING_URL, KfuDocumentAdapter, booklet_price, notice_identity
from app.document_collection.config import AutoPublishPolicy
from app.document_collection.contracts import IdentityNotCorroborated, PageCapture, SourceOpportunityContext
from app.document_collection.engine import collect_allowlisted
from app.document_collection.publication import evaluate_candidate
from app.document_collection.registry import adapter_for, capability_for, ssl_context_for
from app.document_collection.verifier import SafeURLVerifier
from app.models import Base, DocumentCandidate, Opportunity, OpportunityDocument, Source, SourceOpportunity

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
ASSETS = "https://www.kfu.edu.sa/ar/Departments/Investment/Documents/Newdesign/assets/"
BOOKLET_URL = ASSETS + "booklet-restaurants.pdf"
CONTRACT_URL = ASSETS + "draft-contract-restaurants.pdf"
GUIDE_URL = ASSETS + "investor-journey.pdf"
TITLE_A = "طرح مواقع مطاعم ومتاجر داخل مباني كليات جامعة الملك فيصل للتشغيل"
TITLE_B = "تأجير موقع تجاري في حرم الجامعة"
PID_A = notice_identity(TITLE_A)
PID_B = notice_identity(TITLE_B)


def panel(title, body, links=()):
    anchors = "".join(f'<a href="{href}">{label}</a> ' for label, href in links)
    return f'<li class="AccordionPanel"><div><strong>{title}</strong> {body} {anchors}</div></li>'


def page(*panels):
    return ('<html><body><main><ul>' + "".join(panels) + "</ul></main></body></html>").encode("utf-8")


PANEL_A = panel(TITLE_A, "موعد التقديم 2026/12/01 قيمة الكراسة: 500 ريال سعودي. شراء الكراسة وتقديم العطاءات يتم "
                         "عن طريق إدارة المشتريات بمبنى إدارة الجامعة. قيمة الضمان البنكي 25000 ريال سعودي.",
                [("كراسة الشروط و المواصفات", BOOKLET_URL), ("مسودة العقد", CONTRACT_URL), ("رحلة المستثمر", GUIDE_URL)])
PANEL_B = panel(TITLE_B, "موعد التقديم 2026/12/05 كراسة الشروط والمواصفات متاحة على هذه الصفحة.")


def context(pid=PID_A, master=1):
    return SourceOpportunityContext(1, "kfu", "جامعة الملك فيصل", 10, pid, LISTING_URL, master, False,
                                    "https://www.kfu.edu.sa", LISTING_URL, {}, "UNKNOWN")


def capture(body, url=LISTING_URL):
    return PageCapture(200, url, "text/html", body, [], "PAGE_IDENTITY_UNVERIFIED", {})


# ---------------------------------------------------------------- identity
def test_notice_identity_matches_the_kfu_source_adapter():
    body = page(PANEL_A, PANEL_B)

    class Response:
        text = body.decode("utf-8")
        def raise_for_status(self): pass

    class Client:
        async def get(self, url, headers=None): return Response()

    records, _ = asyncio.run(KfuAdapter().fetch(Client()))
    assert {record.external_id for record in records} == {PID_A, PID_B}


def test_identity_requires_exactly_one_matching_panel_on_the_official_page():
    adapter = KfuDocumentAdapter()
    with pytest.raises(IdentityNotCorroborated):
        adapter.discover(context(PID_A), capture(page(PANEL_B)))                   # notice absent
    with pytest.raises(IdentityNotCorroborated):
        adapter.discover(context(PID_A), capture(page(PANEL_A, PANEL_A)))          # title collision
    with pytest.raises(IdentityNotCorroborated):
        adapter.discover(context(PID_A), capture(page(PANEL_A), "https://www.kfu.edu.sa/ar/other.html"))
    with pytest.raises(ValueError):
        adapter.discover(context(PID_A, master=None), capture(page(PANEL_A)))      # no Master


def test_official_page_url_is_the_listing_without_fragment_only():
    adapter = KfuDocumentAdapter()
    assert adapter.official_page_url(LISTING_URL + "#" + PID_A, {}) == LISTING_URL
    assert adapter.official_page_url("", {"source_listing_url": LISTING_URL}) == LISTING_URL
    assert adapter.official_page_url("https://evil.example/x.html", {}) is None
    assert adapter.official_page_url(None, {}) is None


# ---------------------------------------------------------------- typing, price, purchase
def test_booklet_contract_and_guide_are_typed_separately():
    observations = KfuDocumentAdapter().discover(context(PID_A), capture(page(PANEL_A, PANEL_B)))
    by_url = {o.document_url: o for o in observations}
    assert set(by_url) == {BOOKLET_URL, CONTRACT_URL, GUIDE_URL}
    # Label hints never set the category alone: the engine's composite check does.
    assert by_url[BOOKLET_URL].document_category == "UNKNOWN_DOCUMENT_TYPE"
    assert by_url[BOOKLET_URL].evidence["category_hint"] == "TERMS_AND_CONDITIONS_BOOKLET"
    assert by_url[CONTRACT_URL].evidence["category_hint"] == "DRAFT_CONTRACT"
    assert by_url[GUIDE_URL].document_category == "INVESTMENT_BROCHURE" and by_url[GUIDE_URL].evidence["category_hint"] is None
    for item in observations:
        assert item.participation_requirement == "PURCHASE_REQUIRED_FOR_PARTICIPATION"
        assert item.evidence["purchase_action_observed"] is True and item.evidence["purchase_action_url"] is None
    # The price belongs to the booklet only, never to the contract or the guide.
    assert by_url[BOOKLET_URL].verified_amount == Decimal("500") and by_url[BOOKLET_URL].verified_currency == "SAR"
    assert by_url[CONTRACT_URL].verified_amount is None and by_url[GUIDE_URL].raw_amount is None


@pytest.mark.parametrize("text, raw, verified, currency, verification", [
    ("قيمة الكراسة: 500 ريال سعودي", "500", "500", "SAR", "FIELD_MATCHED_TO_BOOKLET_PRICE_LABEL"),
    ("سعر الكراسة 1,000 ر.س", "1000", "1000", "SAR", "FIELD_MATCHED_TO_BOOKLET_PRICE_LABEL"),
    ("قيمة الكراسة: 300 ريال", "300", None, None, "CURRENCY_NOT_EXPLICIT"),          # bare riyal: unverified
    ("قيمة الكراسة: ٣٠٠ SAR", "300", "300", "SAR", "FIELD_MATCHED_TO_BOOKLET_PRICE_LABEL"),
    ("قيمة الكراسة: تحدد لاحقاً", None, None, None, "LABEL_WITHOUT_AMOUNT"),
])
def test_booklet_price_needs_label_amount_and_explicit_currency(text, raw, verified, currency, verification):
    raw_amount, verified_amount, verified_currency, evidence = booklet_price(text)
    assert (str(raw_amount) if raw_amount is not None else None) == raw
    assert (str(verified_amount) if verified_amount is not None else None) == verified
    assert verified_currency == currency and evidence["verification"] == verification


@pytest.mark.parametrize("text", [
    "قيمة الضمان البنكي 25000 ريال سعودي",                       # bid security, no booklet label
    "قيمة الإيجار السنوي 120000 ريال سعودي",                      # rent
    "رسوم الاشتراك 200 ريال سعودي وقيمة العقد 900000 ريال سعودي",  # fees and contract value
    "قيمة الكراسة: الضمان البنكي 25000 ريال سعودي",               # another term between label and amount
])
def test_bid_security_rent_and_fees_are_never_the_booklet_price(text):
    _raw, verified_amount, verified_currency, evidence = booklet_price(text)
    assert verified_amount is None and verified_currency is None
    assert evidence["verification"] in {"NO_BOOKLET_PRICE_LABEL", "AMOUNT_BELONGS_TO_ANOTHER_TERM"}


def test_document_shared_across_notices_is_not_opportunity_scoped():
    shared_b = panel(TITLE_B, "موعد التقديم 2026/12/05", [("كراسة الشروط و المواصفات", BOOKLET_URL)])
    adapter = KfuDocumentAdapter()
    observation = next(o for o in adapter.discover(context(PID_A), capture(page(PANEL_A, shared_b)))
                       if o.document_url == BOOKLET_URL)
    assert observation.document_scope == "SOURCE" and observation.evidence["shared_across_notices"] is True
    assert adapter.route_scope(BOOKLET_URL, context(PID_A), observation) == "UNSCOPED"


def test_route_scope_requires_the_same_file_url():
    adapter = KfuDocumentAdapter()
    observation = next(o for o in adapter.discover(context(PID_A), capture(page(PANEL_A))) if o.document_url == BOOKLET_URL)
    assert adapter.route_scope(BOOKLET_URL, context(PID_A), observation) == "SAME_PROVIDER_OPPORTUNITY_ATTACHMENT"
    assert adapter.route_scope(ASSETS + "elsewhere.pdf", context(PID_A), observation) == "UNSCOPED"


# ---------------------------------------------------------------- registry, TLS, publication policy
def test_registry_tls_and_review_only_policy():
    adapter = adapter_for("kfu")
    assert isinstance(adapter, KfuDocumentAdapter) and adapter.auto_publication_allowed is False
    assert capability_for("kfu").status == "IMPLEMENTED"
    import ssl
    context_ = ssl_context_for("kfu")
    assert context_.verify_mode == ssl.CERT_REQUIRED and context_.check_hostname is True
    assert ssl_context_for("furas") is None                              # Furas keeps the default trust


# ---------------------------------------------------------------- URL safety (real verifier, fake socket)
class _FakeResponse:
    def __init__(self, status=200, headers=None, body=b""):
        self.status, self._headers, self._body = status, headers or {}, body
    def getheader(self, name): return self._headers.get(name)
    def read(self, amount=-1): return self._body[:amount] if amount >= 0 else self._body


class _FakeConnection:
    responses, calls = [], []
    def __init__(self, host, port, pinned_ip, timeout, context=None):
        type(self).calls.append((host, pinned_ip, context))
    def request(self, method, path, headers): pass
    def getresponse(self): return type(self).responses.pop(0)
    def close(self): pass


def _safe_verifier(monkeypatch, responses=(), dns="93.184.216.34"):
    _FakeConnection.responses, _FakeConnection.calls = list(responses), []
    monkeypatch.setattr("app.document_collection.verifier._PinnedHTTPSConnection", _FakeConnection)
    resolve = lambda host, port, type=socket.SOCK_STREAM: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (dns, port))]
    return SafeURLVerifier(timeout_seconds=3, request_interval_seconds=0, resolver=resolve,
                           ssl_context=ssl_context_for("kfu"))


@pytest.mark.parametrize("url", [
    "https://user:pass@www.kfu.edu.sa/booklet.pdf",                       # credentials in URL
    "https://www.kfu.edu.sa.evil.example/booklet.pdf",                    # disallowed host
    "https://kfu.edu.sa/booklet.pdf",                                     # not the exact approved host
    "http://www.kfu.edu.sa/booklet.pdf",                                  # not HTTPS
    "https://www.kfu.edu.sa/booklet.pdf?token=abc",                       # sensitive query
])
def test_unsafe_kfu_urls_are_rejected_before_any_request(monkeypatch, url):
    verifier = _safe_verifier(monkeypatch)
    assert verifier.verify(url, allowed_hosts=KfuDocumentAdapter.allowed_hosts).outcome == "UNSAFE_DESTINATION"
    assert _FakeConnection.calls == []


def test_private_ip_answer_and_off_host_redirect_are_rejected(monkeypatch):
    verifier = _safe_verifier(monkeypatch, dns="10.0.0.5")
    result = verifier.verify(BOOKLET_URL, allowed_hosts=KfuDocumentAdapter.allowed_hosts)
    assert result.outcome == "UNSAFE_DESTINATION" and result.evidence["reason"] == "DNS_RESOLVED_TO_NON_PUBLIC_ADDRESS"
    verifier = _safe_verifier(monkeypatch, [_FakeResponse(302, {"Location": "https://evil.example/b.pdf"})])
    assert verifier.verify(BOOKLET_URL, allowed_hosts=KfuDocumentAdapter.allowed_hosts).outcome == "UNSAFE_REDIRECT"
    assert len(_FakeConnection.calls) == 1
    assert _FakeConnection.calls[0][2] is not None                        # the strict KFU context is used


# ---------------------------------------------------------------- engine end to end (fake network)
@pytest.fixture
def kfu_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    ids = {}
    with factory.begin() as db:
        source = Source(source_key="kfu", source_name_ar="جامعة الملك فيصل", organization_name="جامعة الملك فيصل",
                        base_url="https://www.kfu.edu.sa", opportunities_url=LISTING_URL, source_type="official",
                        enabled=True, technical_health="HEALTHY", coverage_status="UNKNOWN_COVERAGE")
        db.add(source); db.flush()
        for key, pid, url in (("a", PID_A, ""), ("b", PID_B, LISTING_URL + "#")):
            master = Opportunity(canonical_id=f"KFU-TEST-{key}", title_ar=key, normalized_title=key,
                                 primary_publication_platform="جامعة الملك فيصل", status="متاحة", first_seen_at=NOW,
                                 last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW)
            db.add(master); db.flush()
            record = SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=pid,
                source_title=key, normalized_source_title=key, source_url=url, raw_status="UNKNOWN",
                canonical_status="متاحة", raw_dates={}, raw_data_json={"source_listing_url": LISTING_URL},
                standardized_data_json={}, first_seen_at=NOW, last_seen_at=NOW, content_hash=key, parser_version="test")
            db.add(record); db.flush()
            ids[key] = record.id
    try:
        yield factory, ids
    finally:
        engine.dispose()


class FakeVerifier:
    """Real verifier outcomes, no network. Pages come back PAGE_IDENTITY_UNVERIFIED, as the
    real verifier reports for a page without a /opportunity/ route."""
    def __init__(self, body, documents=None, page_outcome="PAGE_IDENTITY_UNVERIFIED"):
        self.body, self.documents, self.page_outcome, self.calls = body, documents or {}, page_outcome, []
        self.http_attempts = 0

    def verify(self, url, *, allowed_hosts, expected_kind="DOCUMENT", expected_provider_id=None):
        self.calls.append((url, expected_kind))
        self.http_attempts += 1
        assert "#" not in url and allowed_hosts == KfuDocumentAdapter.allowed_hosts
        if expected_kind == "PAGE":
            if self.page_outcome == "TEMPORARY_FAILURE":
                return PageCapture(0, url, "", b"", [], "TEMPORARY_FAILURE", {"error_class": "TimeoutError"})
            return PageCapture(200, url, "text/html", self.body, [], self.page_outcome, {})
        outcome = self.documents.get(url, "CONFIRMED_DOCUMENT")
        if outcome == "CONFIRMED_DOCUMENT":
            return PageCapture(200, url, "application/pdf", b"%PDF-1.7 synthetic", [], "CONFIRMED_DOCUMENT",
                               {"signature": "%PDF-", "status_code": 200, "file_size_bytes": 18,
                                "content_type": "application/pdf"})
        if outcome == "LOGIN_REDIRECT":
            return PageCapture(302, url, "text/html", b"", ["https://www.kfu.edu.sa/login"], "LOGIN_REDIRECT", {})
        if outcome == "PAYMENT_REDIRECT":
            return PageCapture(302, url, "text/html", b"", ["https://www.kfu.edu.sa/payment"], "PAYMENT_REDIRECT", {})
        return PageCapture(200, url, "text/html", b"<html></html>", [], outcome, {})


@pytest.fixture(autouse=True)
def phrase_found(monkeypatch):
    """The synthetic PDF bytes carry no text; stub the first-page phrase check as the Furas tests do."""
    from app.document_collection import engine as engine_module
    monkeypatch.setattr(engine_module, "check_first_pages", lambda data, *, phrases: {
        "status": "PHRASE_FOUND", "method": "stub", "matched_phrase": phrases[0], "sha256": "0" * 64, "size_bytes": 1})


def _candidates(factory, record_id):
    with factory() as db:
        return db.scalars(select(DocumentCandidate).where(DocumentCandidate.source_opportunity_id == record_id)).all()


def _level(candidate):
    return derive_investor_access_level(candidate, candidate.evidence_json)[0]


def test_direct_download_with_composite_evidence_and_purchase_to_bid_stated(kfu_db):
    factory, ids = kfu_db
    result = collect_allowlisted([ids["a"]], session_factory=factory, verifier=FakeVerifier(page(PANEL_A, PANEL_B)))
    assert [r["status"] for r in result["records"]] == ["COMPLETED"]
    candidates = {c.url: c for c in _candidates(factory, ids["a"])}
    booklet, contract = candidates[BOOKLET_URL], candidates[CONTRACT_URL]
    assert booklet.document_category == "TERMS_AND_CONDITIONS_BOOKLET"
    assert contract.document_category == "DRAFT_CONTRACT"
    assert _level(booklet) == DIRECT_DOWNLOAD
    # Downloadable, AND purchase is still required to participate: both are recorded.
    assert booklet.participation_requirement == "PURCHASE_REQUIRED_FOR_PARTICIPATION"
    assert booklet.evidence_json["direct_link"]["route_scope"] == "SAME_PROVIDER_OPPORTUNITY_ATTACHMENT"


def test_purchase_required_and_official_page_only_levels(kfu_db):
    factory, ids = kfu_db
    verifier = FakeVerifier(page(PANEL_A, PANEL_B), documents={BOOKLET_URL: "INVALID_FILE_RESPONSE"})
    collect_allowlisted([ids["a"], ids["b"]], session_factory=factory, verifier=verifier)
    booklet_a = next(c for c in _candidates(factory, ids["a"]) if c.url in (BOOKLET_URL, LISTING_URL)
                     and (c.evidence_json or {}).get("category_hint") in ("TERMS_AND_CONDITIONS_BOOKLET", None)
                     and c.document_category != "DRAFT_CONTRACT" and "investor-journey" not in (c.url or ""))
    assert _level(booklet_a) == PURCHASE_REQUIRED                          # no file; purchase stated on the page
    fallback_b = _candidates(factory, ids["b"])
    assert len(fallback_b) == 1 and fallback_b[0].url == LISTING_URL
    assert fallback_b[0].document_category == "TERMS_AND_CONDITIONS_BOOKLET"
    assert _level(fallback_b[0]) == OFFICIAL_PAGE_ONLY                     # named on the page, no purchase wording


@pytest.mark.parametrize("outcome, access_status, flag", [
    ("LOGIN_REDIRECT", "LOGIN_REQUIRED", "authentication_required"),
    ("PAYMENT_REDIRECT", "PAYMENT_REQUIRED_FOR_DOCUMENT", "payment_required_for_document"),
])
def test_login_and_payment_to_access_stay_distinct(kfu_db, outcome, access_status, flag):
    factory, ids = kfu_db
    collect_allowlisted([ids["a"]], session_factory=factory,
                        verifier=FakeVerifier(page(PANEL_A, PANEL_B), documents={BOOKLET_URL: outcome}))
    booklet = next(c for c in _candidates(factory, ids["a"]) if c.url != CONTRACT_URL and c.url != GUIDE_URL)
    assert booklet.access_status == access_status and getattr(booklet, flag) is True
    assert booklet.participation_requirement == "PURCHASE_REQUIRED_FOR_PARTICIPATION"


def test_temporary_failure_is_not_a_withdrawal(kfu_db):
    factory, ids = kfu_db
    collect_allowlisted([ids["a"]], session_factory=factory, verifier=FakeVerifier(page(PANEL_A, PANEL_B)))
    before = {c.id: c.verification_status for c in _candidates(factory, ids["a"])}
    result = collect_allowlisted([ids["a"]], session_factory=factory,
                                 verifier=FakeVerifier(b"", page_outcome="TEMPORARY_FAILURE"))
    after = {c.id: c.verification_status for c in _candidates(factory, ids["a"])}
    assert set(after) == set(before)                                      # nothing removed
    assert all(status not in {"WITHDRAWN", "REMOVED", "NOT_FOUND_CONFIRMED"} for status in after.values())
    assert [r["status"] for r in result["records"]] == ["TEMPORARY_FAILURE"]


def test_identity_mismatch_creates_no_candidates(kfu_db, monkeypatch):
    from app.document_collection import not_found
    monkeypatch.setattr(not_found, "identity_retry_delay_seconds", lambda: 0)
    factory, ids = kfu_db
    result = collect_allowlisted([ids["a"]], session_factory=factory, verifier=FakeVerifier(page(PANEL_B)))
    assert _candidates(factory, ids["a"]) == []
    assert [r["status"] for r in result["records"]] == ["IDENTITY_MISMATCH_ON_REFRESH"]


def test_rerun_is_idempotent_and_nothing_is_published(kfu_db):
    factory, ids = kfu_db
    for _ in range(2):
        collect_allowlisted([ids["a"], ids["b"]], session_factory=factory, verifier=FakeVerifier(page(PANEL_A, PANEL_B)))
    with factory() as db:
        assert db.scalar(select(func.count(DocumentCandidate.id))) == 4      # 3 links on A + 1 page fallback on B
        assert db.scalar(select(func.count(OpportunityDocument.id))) == 0
        policy = AutoPublishPolicy(enabled=True, sources=frozenset({"kfu"}), max_per_run=200)
        for candidate in db.scalars(select(DocumentCandidate)).all():
            gate = evaluate_candidate(db, candidate, policy)
            assert "SOURCE_AUTO_PUBLICATION_DISABLED" in str(gate)          # review only, even if policy allowed it


# ---------------------------------------------------------------- review-only: automatic blocked, human approval publishes
def test_human_approval_publishes_a_review_only_source_candidate(kfu_db):
    from app.document_collection.engine import approve_candidate
    from app.document_collection.publication import process_candidate
    from app.models import AuditEvent
    factory, ids = kfu_db
    collect_allowlisted([ids["a"]], session_factory=factory, verifier=FakeVerifier(page(PANEL_A, PANEL_B)))
    booklet = next(c for c in _candidates(factory, ids["a"]) if c.url == BOOKLET_URL)
    # Automatic publication stays blocked even with a permissive policy.
    automatic = process_candidate(booklet.id, session_factory=factory,
                                  policy=AutoPublishPolicy(enabled=True, sources=frozenset({"kfu"}), max_per_run=200))
    assert automatic["outcome"] == "HELD_FOR_REVIEW" and "SOURCE_AUTO_PUBLICATION_DISABLED" in automatic["reasons"]
    with pytest.raises(ValueError, match="REVIEW_ROLE_NOT_AUTHORIZED"):
        approve_candidate(booklet.id, actor_id=3, actor_role="viewer", reason="Viewer cannot approve.", session_factory=factory)
    with pytest.raises(ValueError, match="at least 8 characters"):
        approve_candidate(booklet.id, actor_id=1, actor_role="admin", reason="short", session_factory=factory)
    result = approve_candidate(booklet.id, actor_id=1, actor_role="analyst",
                               reason="Booklet verified on the official KFU notice.", session_factory=factory)
    assert result["document_publication"] == "PUBLISHED" and result["investor_access_level"] == DIRECT_DOWNLOAD
    with factory() as db:
        document = db.get(OpportunityDocument, result["document_id"])
        assert document.url == BOOKLET_URL and document.source_opportunity_url == LISTING_URL
        assert document.participation_requirement == "PURCHASE_REQUIRED_FOR_PARTICIPATION"
        assert document.booklet_price_amount == Decimal("500") and document.currency == "SAR"
        assert document.published_by == "analyst:1"
        events = {e.event_type for e in db.scalars(select(AuditEvent)).all()}
        assert {"DOCUMENT_CANDIDATE_REVIEW_APPROVED", "DOCUMENT_HUMAN_APPROVED_PUBLISHED"} <= events
