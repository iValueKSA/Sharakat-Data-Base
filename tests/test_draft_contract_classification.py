"""Draft contracts are a second document type with the same gate (2026-12-09).

Staged candidates whose only file is a draft contract were left UNKNOWN_DOCUMENT_TYPE. The command classifies them
as DRAFT_CONTRACT by condition, through the existing document-type mechanism. It never approves them, and the
publication gate still requires a direct download for a draft contract, so a link-only one stays held.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.document_collection.publication import DRAFT_CONTRACT, HUMAN_APPROVAL, evaluate_candidate
from app.models import AuditEvent, Base, DocumentCandidate, DocumentCollectionRun, Opportunity, Source, SourceOpportunity
from scripts import classify_draft_contract_candidates as cmd

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
CONTRACT_EXCERPT = "مسودة العقد تحميل"


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    session.factory = factory          # the command opens and closes its own sessions, like production
    session.add(Source(source_key="furas", source_name_ar="فرص", organization_name="فرص",
                       base_url="https://furas.test", opportunities_url="https://furas.test/l", priority=1))
    session.flush()
    session.run = DocumentCollectionRun(source_id=session.scalar(select(Source.id)), source_key="furas",
                                        started_at=NOW, status="COMPLETED")
    session.add(session.run); session.flush()
    try:
        yield session
    finally:
        session.close(); engine.dispose()


def _record(db, suffix: str) -> SourceOpportunity:
    source_id = db.scalar(select(Source.id))
    master = Opportunity(canonical_id=f"AH-DC-{suffix}", title_ar="فرصة", normalized_title=f"t{suffix}",
                         primary_publication_platform="furas", city="الأحساء", status="متاحة", sector="صناعي",
                         activity="تجاري", first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                         created_at=NOW, updated_at=NOW)
    db.add(master); db.flush()
    record = SourceOpportunity(source_id=source_id, master_opportunity_id=master.id,
                               source_opportunity_id=f"F-DC-{suffix}", source_title="فرصة",
                               normalized_source_title=f"t{suffix}",
                               source_url=f"https://furas.test/opportunity/{suffix}", raw_dates={}, raw_data_json={},
                               standardized_data_json={"fields": {}}, first_seen_at=NOW, last_seen_at=NOW,
                               content_hash=suffix.ljust(64, "e"), parser_version="fixture")
    db.add(record); db.flush()
    return record


def _candidate(db, record, *, suffix: str, category="UNKNOWN_DOCUMENT_TYPE", hint="DRAFT_CONTRACT",
               excerpt=CONTRACT_EXCERPT, review="PENDING") -> DocumentCandidate:
    candidate = DocumentCandidate(
        run_id=db.run.id, source_id=record.source_id, source_opportunity_id=record.id,
        opportunity_id=record.master_opportunity_id, provider_opportunity_id=f"F-DC-{suffix}",
        identity_key=f"k{suffix}", original_title="مسودة العقد", document_type=category,
        document_category=category, source_opportunity_url=record.source_url, url=record.source_url,
        verification_status="NEEDS_REVIEW", review_status=review, access_status="PUBLIC_SOURCE_PAGE",
        rights_status="SOURCE_PAGE_LINK_ONLY", link_verification_status="VERIFIED_SOURCE_PAGE",
        evidence_json={"category_hint": hint, "category_hint_source": "HREF_FILENAME", "page_excerpt": excerpt,
                       "booklet_type_evidence": [], "contract_type_evidence": []},
        missing_evidence_json=["DIRECT_DOWNLOAD_LISTING_REDIRECT", "CATEGORY_HINT_NOT_COMPOSITE"],
        provenance_json={}, source_payload_sha256="a" * 64, parser_version="fixture", collector_version="fixture",
        last_seen_at=NOW, created_at=NOW, updated_at=NOW)
    db.add(candidate); db.flush()
    return candidate


def test_only_pending_unclassified_draft_contract_candidates_are_selected(db):
    draft = _candidate(db, _record(db, "1"), suffix="1")
    _candidate(db, _record(db, "2"), suffix="2", hint="TERMS_AND_CONDITIONS_BOOKLET", excerpt="كراسة الشروط")
    _candidate(db, _record(db, "3"), suffix="3", excerpt="صفحة بلا عقد")
    _candidate(db, _record(db, "4"), suffix="4", review="REJECTED")
    _candidate(db, _record(db, "5"), suffix="5", category=DRAFT_CONTRACT)   # already classified
    db.commit()

    plan = cmd.run(apply=False, session_factory=db.factory)
    assert [item["candidate_id"] for item in plan["items"]] == [draft.id]
    assert plan["items"][0]["before_category"] == "UNKNOWN_DOCUMENT_TYPE"


def test_apply_classifies_writes_one_audit_event_and_approves_nothing(db):
    draft = _candidate(db, _record(db, "6"), suffix="6")
    db.commit()

    result = cmd.run(apply=True, session_factory=db.factory)

    assert result["applied"] == 1
    db.expire_all()
    row = db.get(DocumentCandidate, draft.id)
    assert row.document_category == DRAFT_CONTRACT and row.document_type == DRAFT_CONTRACT
    assert row.review_status == "PENDING" and row.verification_status == "NEEDS_REVIEW"
    assert "CATEGORY_HINT_NOT_COMPOSITE" in row.missing_evidence_json, "missing evidence is never removed"
    event = db.scalar(select(AuditEvent).where(AuditEvent.event_type == cmd.EVENT_TYPE))
    assert event.before_json["document_category"] == "UNKNOWN_DOCUMENT_TYPE"
    assert event.request_metadata["human_decision"] is False


def test_the_command_is_idempotent_and_deletes_nothing(db):
    _candidate(db, _record(db, "7"), suffix="7")
    db.commit()
    cmd.run(apply=True, session_factory=db.factory)
    db.expire_all()
    again = cmd.run(apply=True, session_factory=db.factory)
    assert again["selected"] == 0 and again["applied"] == 0
    assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_type == cmd.EVENT_TYPE)) == 1
    assert db.scalar(select(func.count()).select_from(DocumentCandidate)) == 1


def test_a_link_only_draft_contract_is_still_refused_by_the_gate(db):
    """The owner's rule: the same gate for every document type. A draft contract needs a direct download."""
    draft = _candidate(db, _record(db, "8"), suffix="8")
    db.commit()
    cmd.run(apply=True, session_factory=db.factory)
    db.expire_all()

    result = evaluate_candidate(db, draft, None, mode=HUMAN_APPROVAL)

    assert "CONTRACT_REQUIRES_DIRECT_DOWNLOAD" in result.reasons
    assert "CONTRACT_TYPE_NOT_ROUTE_VERIFIED" in result.reasons


def test_refuses_while_a_collection_run_is_in_progress(db):
    _candidate(db, _record(db, "9"), suffix="9")
    db.run.status = "RUNNING"
    db.commit()
    with pytest.raises(cmd.RunInProgress):
        cmd.run(apply=True, session_factory=db.factory)
    assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0


def test_the_plan_reports_the_gate_on_the_classified_state_and_restores_the_row(db):
    draft = _candidate(db, _record(db, "10"), suffix="10")
    db.commit()

    plan = cmd.run(apply=False, session_factory=db.factory)

    reasons = plan["items"][0]["gate_reasons"]
    assert "NOT_A_BOOKLET" not in reasons, "the gate must judge the draft-contract type, not the old category"
    assert "CONTRACT_REQUIRES_DIRECT_DOWNLOAD" in reasons
    db.expire_all()
    assert db.get(DocumentCandidate, draft.id).document_category == "UNKNOWN_DOCUMENT_TYPE", "a dry run changes nothing"
    applied = cmd.run(apply=True, session_factory=db.factory)
    assert applied["applied"] == 1, "the restored row is still selected for the apply"
