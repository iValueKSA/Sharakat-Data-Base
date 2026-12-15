"""Priced Masters without a booklet reach the existing collection engine (2026-12-09).

23 available Masters carried a Furas booklet price and showed no booklet. The price comes from the record's own
attributes (RFPPRICE); the booklet LINK is produced by the document-collection engine, which nothing enqueued
after ingestion. The condition is now stated in code — eligible records whose Master has no approved booklet and
no candidate — and a successful sync hands exactly those to the engine, behind the existing fail-closed flags.
The publication gate itself is not touched.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import tasks
from app.document_collection.runner import BOOKLET_DOCUMENT_TYPE, missing_booklet_targets
from app.models import (Base, DocumentCandidate, DocumentCollectionRun, Opportunity, OpportunityDocument, Source,
                        SourceOpportunity)

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(Source(source_key="furas", source_name_ar="فرص", organization_name="فرص",
                       base_url="https://furas.test", opportunities_url="https://furas.test/l", priority=1))
    session.flush()
    try:
        yield session
    finally:
        session.close(); engine.dispose()


def _approved_booklet(master, record, source_id, **extra) -> OpportunityDocument:
    """A published booklet as the pipeline writes one: link-only to the official page, purchase required."""
    return OpportunityDocument(opportunity_id=master.id, source_id=source_id, source_opportunity_id=record.id,
                               title="كراسة الشروط والمواصفات", url=record.source_url,
                               source_opportunity_url=record.source_url, document_type=BOOKLET_DOCUMENT_TYPE,
                               document_category="TERMS_AND_CONDITIONS_BOOKLET",
                               access_status="PUBLIC_SOURCE_PAGE", rights_status="SOURCE_PAGE_LINK_ONLY",
                               link_verification_status="VERIFIED_SOURCE_PAGE",
                               investor_access_level="PURCHASE_REQUIRED",
                               participation_requirement="PURCHASE_REQUIRED_FOR_PARTICIPATION",
                               publication_status="APPROVED", first_seen_at=NOW, created_at=NOW, updated_at=NOW,
                               **extra)


def _master_with_record(db, suffix: str) -> tuple[Opportunity, SourceOpportunity]:
    source_id = db.scalar(select(Source.id))
    master = Opportunity(canonical_id=f"AH-BOOK-{suffix}", title_ar="فرصة", normalized_title=f"t{suffix}",
                         primary_publication_platform="furas", city="الأحساء", status="متاحة", sector="صناعي",
                         activity="تجاري", first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                         created_at=NOW, updated_at=NOW)
    db.add(master); db.flush()
    record = SourceOpportunity(source_id=source_id, master_opportunity_id=master.id,
                               source_opportunity_id=f"F-{suffix}", source_title="فرصة",
                               normalized_source_title=f"t{suffix}",
                               source_url=f"https://furas.test/opportunity/{suffix}", raw_dates={},
                               raw_data_json={"attributes": {"RFPPRICE": 1000}},
                               standardized_data_json={"fields": {}}, first_seen_at=NOW, last_seen_at=NOW,
                               content_hash=suffix.ljust(64, "d"), parser_version="fixture")
    db.add(record); db.flush()
    return master, record


def test_the_condition_selects_only_masters_with_no_booklet_and_no_candidate(db):
    source_id = db.scalar(select(Source.id))
    _, uncollected = _master_with_record(db, "1")
    published_master, published_record = _master_with_record(db, "2")
    staged_master, staged_record = _master_with_record(db, "3")
    revoked_master, revoked_record = _master_with_record(db, "4")

    db.add(_approved_booklet(published_master, published_record, source_id))
    db.add(_approved_booklet(revoked_master, revoked_record, source_id, revoked_at=NOW))
    run = DocumentCollectionRun(source_id=source_id, source_key="furas", started_at=NOW, status="COMPLETED")
    db.add(run); db.flush()
    db.add(DocumentCandidate(run_id=run.id, source_opportunity_id=staged_record.id, source_id=source_id,
                             opportunity_id=staged_master.id, provider_opportunity_id="F-3",
                             identity_key="k3", original_title="كراسة الشروط والمواصفات",
                             document_category="TERMS_AND_CONDITIONS_BOOKLET",
                             source_opportunity_url=staged_record.source_url, url=staged_record.source_url,
                             verification_status="NEEDS_REVIEW", review_status="PENDING",
                             source_payload_sha256="a" * 64, parser_version="fixture",
                             collector_version="fixture"))
    db.flush()

    targets = missing_booklet_targets(db, "furas")
    assert uncollected.id in targets, "a priced Master with no booklet must be collected"
    assert published_record.id not in targets, "an approved booklet is not collected again"
    assert staged_record.id not in targets, "a staged candidate waits for the gate, not for another run"
    assert revoked_record.id in targets, "a revoked booklet leaves the Master uncovered again"


def test_a_record_without_a_current_master_is_never_collected(db):
    source_id = db.scalar(select(Source.id))
    _, linked = _master_with_record(db, "5")
    db.add(SourceOpportunity(source_id=source_id, master_opportunity_id=None, source_opportunity_id="F-6",
                             source_title="فرصة", normalized_source_title="t6",
                             source_url="https://furas.test/opportunity/6", raw_dates={}, raw_data_json={},
                             standardized_data_json={}, first_seen_at=NOW, last_seen_at=NOW,
                             content_hash="e" * 64, parser_version="fixture"))
    db.flush()
    assert missing_booklet_targets(db, "furas") == [linked.id]


def test_the_post_sync_enqueue_stays_closed_until_the_flags_are_on(monkeypatch):
    for name in ("DOCUMENT_COLLECTION_SCHEDULED_ENABLED", "DOCUMENT_COLLECTION_ENGINE_ENABLED",
                 "DOCUMENT_COLLECTION_MANUAL_ENABLED", "DOCUMENT_COLLECTION_STAGING_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    result = tasks.enqueue_booklet_collection("furas")
    assert result["status"] == "DISABLED" and "DOCUMENT_COLLECTION_SCHEDULED_ENABLED" in result["reason"]


def test_with_the_flags_on_the_post_sync_enqueue_hands_the_condition_to_the_engine(monkeypatch):
    for name in ("DOCUMENT_COLLECTION_SCHEDULED_ENABLED", "DOCUMENT_COLLECTION_ENGINE_ENABLED",
                 "DOCUMENT_COLLECTION_MANUAL_ENABLED", "DOCUMENT_COLLECTION_STAGING_ENABLED"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setattr("app.document_collection.runner.missing_booklet_targets", lambda db, key, observed_404=None: [11, 12, 13])
    sent = []
    monkeypatch.setattr("app.document_collection.tasks.collect_allowlisted_batch.delay",
                        lambda ids: sent.append(list(ids)))

    result = tasks.enqueue_booklet_collection("furas", job_id=99)

    assert result == {"status": "QUEUED", "source_key": "furas", "records": 3, "job_id": 99}
    assert sent == [[11, 12, 13]], "the existing batch task and its gates do the work"


def test_a_source_without_a_document_adapter_is_skipped(monkeypatch):
    for name in ("DOCUMENT_COLLECTION_SCHEDULED_ENABLED", "DOCUMENT_COLLECTION_ENGINE_ENABLED",
                 "DOCUMENT_COLLECTION_MANUAL_ENABLED", "DOCUMENT_COLLECTION_STAGING_ENABLED"):
        monkeypatch.setenv(name, "true")
    assert tasks.enqueue_booklet_collection("zatca-elan")["status"] == "NO_ADAPTER"
