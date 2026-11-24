"""Identity mismatch on official-page refresh: in-run retry before any review flag, shared with the 404 policy."""
from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app.document_collection import engine as engine_module
from app.document_collection import not_found
from app.document_collection import runner
from app.document_collection.contracts import PageCapture
from app.document_collection.engine import collect_allowlisted
from app.document_collection.publication import process_candidate
from app.models import DocumentVerificationEvent, OpportunityDocument, OpportunityDocumentVerification

from test_booklet_phase1b_safety import ON, Verifier, _InMemoryRunLog, add_record, db, latest_candidate, page, phrase_found  # noqa: F401

HOST = "https://furas.momah.gov.sa"
OTHER = b'<!doctype html><html lang="ar"><body><main><h1>Other</h1><p>nothing here</p></main></body></html>'


class SequencedPages(Verifier):
    """PAGE responses come from a script; documents are routed to the listing (no PDF)."""

    def __init__(self, bodies):
        super().__init__(b"", document="LISTING_REDIRECT")
        self.bodies = list(bodies)
        self.page_calls = 0

    def verify(self, url, *, allowed_hosts, expected_kind="DOCUMENT", expected_provider_id=None):
        if expected_kind == "PAGE":
            body = self.bodies[min(self.page_calls, len(self.bodies) - 1)]
            self.page_calls += 1
            return PageCapture(200, url, "text/html", body, [], "CONFIRMED_OFFICIAL_PAGE",
                               {"provider_reference": expected_provider_id})
        return super().verify(url, allowed_hosts=allowed_hosts, expected_kind=expected_kind,
                              expected_provider_id=expected_provider_id)


def _sleeps(monkeypatch):
    recorded = []
    monkeypatch.setattr(engine_module.time, "sleep", lambda seconds: recorded.append(seconds))
    return recorded


def _events(db_factory, record_id, event_type):
    with db_factory() as session:
        return session.scalars(select(DocumentVerificationEvent).where(
            DocumentVerificationEvent.source_opportunity_id == record_id,
            DocumentVerificationEvent.event_type == event_type)).all()


def test_transient_identity_mismatch_is_retried_and_records_no_review_flag(db, monkeypatch):
    monkeypatch.setenv("SHARAKAT_DOCUMENT_IDENTITY_RETRY_DELAY_SECONDS", "45")
    sleeps = _sleeps(monkeypatch)
    provider = "01-26-ID-T1"
    record_id, _master = add_record(db, provider)
    result = collect_allowlisted([record_id], session_factory=db,
                                 verifier=SequencedPages([OTHER, page(provider, "", purchase=True)]))
    record = result["records"][0]
    assert record["status"] == "COMPLETED" and record["identity_retry"] == "TRANSIENT"
    assert sleeps == [45.0]
    assert _events(db, record_id, "PUBLISHED_DOCUMENT_IDENTITY_MISMATCH") == []


def test_persistent_identity_mismatch_is_flagged_once_after_the_retry(db, monkeypatch):
    sleeps = _sleeps(monkeypatch)
    provider = "01-26-ID-P1"
    record_id, _master = add_record(db, provider)
    collect_allowlisted([record_id], session_factory=db, verifier=SequencedPages([page(provider, "", purchase=True)]))
    fallback = latest_candidate(db, record_id, "TERMS_AND_CONDITIONS_BOOKLET")
    assert process_candidate(fallback.id, session_factory=db, policy=ON)["outcome"] == "PUBLISHED"
    result = collect_allowlisted([record_id], session_factory=db, verifier=SequencedPages([OTHER]))
    record = result["records"][0]
    assert record["status"] == "IDENTITY_MISMATCH_ON_REFRESH" and record["identity_retry"] == "PERSISTENT"
    assert len(sleeps) == 1
    assert len(_events(db, record_id, "PUBLISHED_DOCUMENT_IDENTITY_MISMATCH")) == 1
    with db() as session:
        document = session.scalar(select(OpportunityDocument).where(OpportunityDocument.source_opportunity_id == record_id))
        state = session.get(OpportunityDocumentVerification, document.id)
        assert document.publication_status == "APPROVED"
        assert (state.verification_state, state.last_verification_result) == ("CHANGED_PENDING_REVIEW", "IDENTITY_MISMATCH_ON_REFRESH")


def test_a_resolved_identity_mismatch_clears_its_stale_review_state(db):
    provider = "01-26-ID-S1"
    record_id, _master = add_record(db, provider)
    collect_allowlisted([record_id], session_factory=db, verifier=SequencedPages([page(provider, "", purchase=True)]))
    process_candidate(latest_candidate(db, record_id, "TERMS_AND_CONDITIONS_BOOKLET").id, session_factory=db, policy=ON)
    collect_allowlisted([record_id], session_factory=db, verifier=SequencedPages([OTHER]))
    collect_allowlisted([record_id], session_factory=db, verifier=SequencedPages([page(provider, "", purchase=True)]))
    with db() as session:
        document = session.scalar(select(OpportunityDocument).where(OpportunityDocument.source_opportunity_id == record_id))
        state = session.get(OpportunityDocumentVerification, document.id)
        assert state.verification_state == "ACTIVE" and state.last_verification_result == "VERIFIED_UNCHANGED"


def test_identity_persistence_counts_toward_the_run_guard():
    guard = not_found.RunGuard(rate_limit=0.10, min_sample=2)
    guard.observe("IDENTITY_MISMATCH_ON_REFRESH")
    guard.observe("COMPLETED")
    assert guard.persistent_404 == 1 and guard.suspicious


def test_run_counts_transient_and_persistent_identity_retries(db, monkeypatch):
    monkeypatch.setattr(runner, "feature_flags", lambda: SimpleNamespace(manual_tasks_allowed=lambda: True))
    monkeypatch.setattr(runner, "Session", _InMemoryRunLog)
    _sleeps(monkeypatch)
    provider = "01-26-ID-R1"
    record_id, _master = add_record(db, provider)
    result = runner.run(source_key="furas", targets=[record_id], dry_run=True, deadline_seconds=600, request_timeout=5,
                        rate_interval=0, session_factory=db,
                        verifier=SequencedPages([OTHER, page(provider, "", purchase=True)]))
    assert result["counters"]["transient_identity_mismatch"] == 1
    assert result["counters"]["persistent_identity_mismatch"] == 0
