"""Booklet phase 1b safety: side-effect-free dry run, hint-only classification, 404 confirmation,
run guard and withdrawal finalization. SQLite and synthetic inputs only; no network."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.document_collection import engine as engine_module
from app.document_collection import not_found
from app.document_collection import runner
from app.document_collection import verifier as verifier_module
from app.document_collection.config import AutoPublishPolicy
from app.document_collection.contracts import PageCapture
from app.document_collection.engine import collect_allowlisted, finalize_not_found_for_runs
from app.document_collection.publication import process_candidate
from app.document_collection.verifier import SafeURLVerifier
from app.models import (AuditEvent, Base, DocumentCandidate, DocumentCollectionRun, DocumentVerificationEvent, Opportunity,
                        OpportunityDocument, OpportunityDocumentVerification, Source, SourceOpportunity)

NOW = datetime(2026, 11, 24, tzinfo=timezone.utc)
HOST = "https://furas.momah.gov.sa"
ON = AutoPublishPolicy(enabled=True, sources=frozenset({"furas"}), max_per_run=50)
PHRASE_FOUND = {"status": "PHRASE_FOUND", "method": "stub", "matched_phrase": "كراسة الشروط والمواصفات", "sha256": "0" * 64,
                "size_bytes": 1}


@pytest.fixture(autouse=True)
def phrase_found(monkeypatch):
    monkeypatch.setattr(engine_module, "check_first_pages", lambda data, *, phrases: dict(PHRASE_FOUND))


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _no_implicit_transactions(dbapi_connection, connection_record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _explicit_begin(connection):
        connection.exec_driver_sql("BEGIN")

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
    def __init__(self, body: bytes, *, document="CONFIRMED_DOCUMENT"):
        self.body, self.document = body, document

    def verify(self, url, *, allowed_hosts, expected_kind="DOCUMENT", expected_provider_id=None):
        if expected_kind == "PAGE":
            return PageCapture(200, url, "text/html", self.body, [], "CONFIRMED_OFFICIAL_PAGE",
                               {"provider_reference": expected_provider_id})
        if self.document == "CONFIRMED_DOCUMENT":
            return _document(url)
        return PageCapture(200, f"{HOST}/ar/list-opportunities", "text/html", b"", [f"{HOST}/ar/list-opportunities"],
                           "LISTING_REDIRECT", {})


def _document(url):
    return PageCapture(200, url, "application/pdf", b"%PDF-1.7", [], "CONFIRMED_DOCUMENT", {"signature": "%PDF-"})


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


def latest_candidate(factory, record_id, category):
    with factory() as session:
        return session.scalar(select(DocumentCandidate).where(
            DocumentCandidate.source_opportunity_id == record_id, DocumentCandidate.document_category == category)
            .order_by(DocumentCandidate.document_version.desc()))


def _snapshot(factory):
    tables = [OpportunityDocument, OpportunityDocumentVerification, DocumentCandidate, DocumentVerificationEvent,
              DocumentCollectionRun, AuditEvent]
    result = {}
    with factory() as session:
        for model in tables:
            rows = session.scalars(select(model)).all()
            result[model.__tablename__] = sorted(
                json.dumps({c.name: str(getattr(row, c.name)) for c in model.__table__.columns}, sort_keys=True) for row in rows)
    return result


class _InMemoryRunLog:
    """Stands in for the runner's system_events checkpoint, which is outside the business tables."""

    def __init__(self, payload):
        self.payload = payload

    @classmethod
    def create(cls, session_factory, payload):
        return cls(payload)

    def save(self):
        return None


def test_dry_run_leaves_every_business_table_unchanged(db, monkeypatch):
    monkeypatch.setattr(runner, "feature_flags", lambda: SimpleNamespace(manual_tasks_allowed=lambda: True))
    monkeypatch.setattr(runner, "Session", _InMemoryRunLog)
    provider = "01-26-DRY-1"
    record_id, _master = add_record(db, provider)
    collect_allowlisted([record_id], session_factory=db, verifier=Verifier(page(provider, "", purchase=True), document="LISTING_REDIRECT"))
    fallback = latest_candidate(db, record_id, "TERMS_AND_CONDITIONS_BOOKLET")
    assert process_candidate(fallback.id, session_factory=db, policy=ON)["outcome"] == "PUBLISHED"
    before = _snapshot(db)
    result = runner.run(source_key="furas", targets=[record_id], dry_run=True, deadline_seconds=600,
                        request_timeout=5, rate_interval=0, session_factory=db,
                        verifier=Verifier(page(provider, booklet_link(provider)), document="CONFIRMED_DOCUMENT"))
    assert result["status"] == "COMPLETED" and result["counters"]["opportunities_processed"] == 1
    assert _snapshot(db) == before


def test_href_hint_alone_never_sets_booklet_category(db):
    provider = "01-26-HINT-1"
    record_id, _master = add_record(db, provider)
    body = page(provider, '<a href="/opportunity/attachment/%s/BOOK-9/%s.pdf">تحميل</a>'
                % (provider, "كراسة الشروط والمواصفات"), purchase=False)
    collect_allowlisted([record_id], session_factory=db, verifier=Verifier(body, document="LISTING_REDIRECT"))
    with db() as session:
        attachment = session.scalar(select(DocumentCandidate).where(
            DocumentCandidate.source_opportunity_id == record_id, DocumentCandidate.source_document_id == "BOOK-9"))
    assert attachment.document_category == "UNKNOWN_DOCUMENT_TYPE"
    assert attachment.evidence_json["category_hint"] == "TERMS_AND_CONDITIONS_BOOKLET"
    assert attachment.evidence_json["category_hint_source"] == "HREF_FILENAME"
    assert "CATEGORY_HINT_NOT_COMPOSITE" in attachment.missing_evidence_json


def test_not_found_is_confirmed_by_one_delayed_retry_and_transient_is_not_counted(monkeypatch):
    sleeps, calls = [], []

    def once(self, url, *, allowed_hosts, expected_kind, expected_provider_id):
        calls.append(url)
        if len(calls) == 1:
            return PageCapture(404, url, "", b"", [], "NOT_FOUND", {})
        return _document(url)

    monkeypatch.setattr(SafeURLVerifier, "_verify_once", once)
    monkeypatch.setattr(verifier_module.time, "sleep", lambda seconds: sleeps.append(seconds))
    safe = SafeURLVerifier(request_interval_seconds=0, not_found_retry_delay_seconds=45)
    result = safe.verify(f"{HOST}/a.pdf", allowed_hosts=("furas.momah.gov.sa",))
    assert result.outcome == "CONFIRMED_DOCUMENT" and len(calls) == 2 and sleeps == [45]
    assert (safe.transient_404_count, safe.persistent_404_count) == (1, 0)


def test_persistent_404_after_retry_is_recorded(monkeypatch):
    sleeps, calls = [], []

    def gone(self, url, *, allowed_hosts, expected_kind, expected_provider_id):
        calls.append(url)
        return PageCapture(404, url, "", b"", [], "NOT_FOUND", {})

    monkeypatch.setattr(SafeURLVerifier, "_verify_once", gone)
    monkeypatch.setattr(verifier_module.time, "sleep", lambda seconds: sleeps.append(seconds))
    safe = SafeURLVerifier(request_interval_seconds=0, not_found_retry_delay_seconds=45)
    result = safe.verify(f"{HOST}/a.pdf", allowed_hosts=("furas.momah.gov.sa",))
    assert result.outcome == "NOT_FOUND" and len(calls) == 2 and sleeps == [45]
    assert (safe.transient_404_count, safe.persistent_404_count) == (0, 1)


def test_404_thresholds_and_retry_delay_are_configurable(monkeypatch):
    monkeypatch.setenv("SHARAKAT_DOCUMENT_NOT_FOUND_RETRY_DELAY_SECONDS", "12")
    monkeypatch.setenv("SHARAKAT_DOCUMENT_PERSISTENT_404_RATE_LIMIT", "0.25")
    monkeypatch.setenv("SHARAKAT_DOCUMENT_PERSISTENT_404_MIN_SAMPLE", "4")
    assert SafeURLVerifier().not_found_retry_delay_seconds == 12.0
    guard = not_found.RunGuard()
    for status in ("NOT_FOUND", "COMPLETED", "COMPLETED", "COMPLETED"):
        guard.observe(status)
    assert guard.rate == 0.25 and not guard.suspicious
    guard.observe("COMPLETED")
    assert not guard.suspicious
    guard.observe("NOT_FOUND")
    assert guard.suspicious


def _finished_run(factory, record_id, status):
    with factory.begin() as session:
        source = session.scalar(select(Source).where(Source.source_key == "furas"))
        run = DocumentCollectionRun(source_id=source.id, source_key="furas", scope="EXPLICIT_ALLOWLIST", status="COMPLETED",
                                    requested_count=1,
                                    checkpoint_json={"allowlist": [record_id], "processed_ids": [record_id],
                                                     "record_results": {str(record_id): {"status": status}}},
                                    summary_json={}, started_at=NOW)
        session.add(run)
        session.flush()
        return run.id


def test_withdrawal_counts_once_per_distinct_run_and_never_from_a_suspicious_run(db):
    provider = "01-26-WD-1"
    record_id, _master = add_record(db, provider)
    collect_allowlisted([record_id], session_factory=db, verifier=Verifier(page(provider, booklet_link(provider)),
                                                                          document="LISTING_REDIRECT"))
    process_candidate(latest_candidate(db, record_id, "TERMS_AND_CONDITIONS_BOOKLET").id, session_factory=db, policy=ON)
    with db() as session:
        document_id = session.scalar(select(OpportunityDocument.id).where(OpportunityDocument.source_opportunity_id == record_id))

    def state():
        with db() as session:
            row = session.get(OpportunityDocumentVerification, document_id)
            return row.definitive_failure_count, row.verification_state

    runs = [_finished_run(db, record_id, "NOT_FOUND") for _ in range(4)]
    assert finalize_not_found_for_runs(db, [runs[3]], suspicious=True) == 0
    assert state() == (0, "ACTIVE")
    finalize_not_found_for_runs(db, [runs[0]], suspicious=False)
    assert state()[0] == 1
    finalize_not_found_for_runs(db, [runs[1]], suspicious=False)
    assert state() == (2, "ACTIVE")
    with db.begin() as session:
        session.get(OpportunityDocumentVerification, document_id).first_definitive_failure_at = NOW - timedelta(hours=25)
    finalize_not_found_for_runs(db, [runs[2]], suspicious=False)
    assert state() == (3, "SUSPECTED_WITHDRAWN")
    with db() as session:
        assert session.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_type == "DOCUMENT_SUSPECTED_WITHDRAWN")) == 1
