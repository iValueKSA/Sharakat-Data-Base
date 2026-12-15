"""Furas 'Investment' becomes the approved type استثمار (Furas only); the backfill selects by condition, is
idempotent, refuses while a sync runs, and audits each master."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AuditEvent, Base, Opportunity, Source, SourceOpportunity, SyncJob
from app.standardization import standardize_field
from scripts import backfill_opportunity_type as cmd

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)


def test_furas_investment_maps_to_the_approved_label_only_for_furas():
    mapped = standardize_field("opportunity_type", "Investment", source_key="furas")
    assert (mapped["canonical_label"], mapped["mapping_status"], mapped["rule"]) == ("استثمار", "MAPPED", "approved_furas_investment_type_v1")
    other = standardize_field("opportunity_type", "Investment", source_key="ahda")
    assert other["mapping_status"] != "MAPPED" and other["canonical_label"] != "استثمار"
    rental = standardize_field("opportunity_type", "TemporaryRental", source_key="furas")
    assert rental["canonical_label"] == "تأجير مؤقت"


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed(factory, *, typed_master=False):
    with factory.begin() as db:
        furas = Source(source_key="furas", source_name_ar="f", organization_name="f", base_url="x", opportunities_url="x", enabled=True)
        ahda = Source(source_key="ahda", source_name_ar="a", organization_name="a", base_url="x", opportunities_url="x", enabled=True)
        db.add_all([furas, ahda]); db.flush()

        def master(key, opportunity_type=None):
            m = Opportunity(canonical_id=key, title_ar=key, normalized_title=key, status="متاحة", primary_publication_platform="x",
                            opportunity_owner="أمانة", city="الأحساء", location_confidence_score=1, location_detection_method="f",
                            location_evidence="f", data_quality_score=1, manual_review_required=False, first_seen_at=NOW,
                            last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW, opportunity_type=opportunity_type)
            db.add(m); db.flush(); return m

        def record(source, m, key, otype):
            db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=m.id, source_opportunity_id=key, source_title=key,
                                     normalized_source_title=key, source_url="https://x.test", raw_dates={}, raw_data_json={"attributes": {"OPPORTUNITYTYPE": otype}},
                                     first_seen_at=NOW, last_seen_at=NOW, content_hash=key, parser_version="t", missing_successful_checks=0))

        investment = master("inv")
        record(furas, investment, "f-inv", "Investment")
        rental = master("rent", "تأجير مؤقت")
        record(furas, rental, "f-rent", "TemporaryRental")
        already = master("typed", "أخرى" if typed_master else None)
        record(furas, already, "f-typed", "Investment")
        other = master("ahda-item")
        record(ahda, other, "a-1", "Investment")


def test_dry_run_writes_nothing_and_apply_is_idempotent_and_audited():
    factory = _factory(); _seed(factory)
    dry = cmd.run(apply=False, session_factory=factory)
    assert dry["selected"] == 2 and {i["new_type"] for i in dry["items"]} == {"استثمار"}   # inv + untyped f-typed
    with factory() as db:
        assert db.scalar(select(Opportunity.opportunity_type).where(Opportunity.canonical_id == "inv")) is None
    first = cmd.run(apply=True, session_factory=factory)
    assert first["applied"] == 2
    with factory() as db:
        assert db.scalar(select(Opportunity.opportunity_type).where(Opportunity.canonical_id == "inv")) == "استثمار"
        assert db.scalar(select(Opportunity.opportunity_type).where(Opportunity.canonical_id == "ahda-item")) is None
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "OPPORTUNITY_TYPE_BACKFILLED")).all()
        assert len(events) == 2                                             # one audit event per master
        assert all(e.after_json == {"opportunity_type": "استثمار"} and e.request_metadata["rule_version"] == cmd.RULE_VERSION for e in events)
    second = cmd.run(apply=True, session_factory=factory)
    assert second["selected"] == 0 and second["applied"] == 0


def test_a_master_that_already_has_a_type_is_never_changed():
    factory = _factory(); _seed(factory, typed_master=True)
    assert cmd.run(apply=False, session_factory=factory)["selected"] == 1      # only the untyped "inv"
    cmd.run(apply=True, session_factory=factory)
    with factory() as db:
        assert db.scalar(select(Opportunity.opportunity_type).where(Opportunity.canonical_id == "typed")) == "أخرى"


def test_refuses_while_a_sync_is_running():
    factory = _factory(); _seed(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=1, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=True, session_factory=factory)
