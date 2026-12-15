"""Owner decision 2026-12-08: "أمانة الأحساء" is the canonical name everywhere.

Covers the display/filter projection, the ingestion gap (a Master created on an alias is upgraded on a later sync)
and scripts/canonicalize_owner_names.py.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.adapters import RawOpportunity
from app.models import AuditEvent, Base, ChangeHistory, Opportunity, OrganizationAlias, Source, SyncJob
from app.owner_entities import CANONICAL_MUNICIPALITY_OWNER, canonical_owner_name, is_alias_of_canonical
from app.service import _safe_record
from scripts import canonicalize_owner_names as cmd

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
VARIANT = "أمانة محافظة الأحساء"
NO_HAMZA = "أمانة الاحساء"


def test_every_evident_spelling_maps_to_the_one_canonical_name():
    assert CANONICAL_MUNICIPALITY_OWNER == "أمانة الأحساء"
    for spelling in (VARIANT, NO_HAMZA, "امانة الاحساء", CANONICAL_MUNICIPALITY_OWNER):
        assert canonical_owner_name(spelling) == CANONICAL_MUNICIPALITY_OWNER
    assert is_alias_of_canonical(VARIANT) and not is_alias_of_canonical(CANONICAL_MUNICIPALITY_OWNER)
    assert canonical_owner_name("وزارة الاستثمار") == "وزارة الاستثمار"       # unknown owners are untouched


# ------------------------------------------------------------------ ingestion projection


def _ingest_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = Session(engine)
    source = Source(source_key="furas", source_name_ar="furas", organization_name="furas",
                    base_url="https://example.test", opportunities_url="https://example.test", priority=1,
                    polling_frequency_minutes=60, enabled=True, extraction_method="test", notes="",
                    sync_status="HEALTHY", last_record_count=0)
    db.add(source)
    db.add(OrganizationAlias(organization_id="al-ahsa-municipality", canonical_name_ar=CANONICAL_MUNICIPALITY_OWNER,
                             canonical_name_en="Al-Ahsa Municipality", alias=VARIANT, source_key="furas"))
    db.flush()
    return engine, db, source


def _raw(key, owner, *, title="فرصة تشغيل منشأة بالأحساء"):
    future = (datetime.now(timezone.utc).date() + timedelta(days=45)).isoformat()
    return RawOpportunity(key, title, f"https://example.test/{key}", owner=owner, location="الأحساء",
                          area_text="4900 م²", deadline=future, status="متاحة", reference=f"REF-{key}",
                          description=title, raw={"fixture": True})


def _collect(db, source, record):
    _safe_record(db, source, record, {"raw_count": 0, "ahsa_count": 0, "new_count": 0, "duplicate_count": 0,
                                      "update_count": 0, "rejected_count": 0})
    db.commit()


def test_new_master_is_created_on_the_canonical_name_and_the_source_keeps_its_raw_value():
    engine, db, source = _ingest_db()
    _collect(db, source, _raw("own-1", VARIANT))
    master = db.scalars(select(Opportunity)).one()
    assert master.opportunity_owner == CANONICAL_MUNICIPALITY_OWNER
    assert master.source_records[0].source_owner == VARIANT, "the source record keeps the published spelling"
    db.close(); engine.dispose()


def test_a_master_stored_on_an_alias_is_upgraded_by_a_later_sync_instead_of_being_skipped():
    engine, db, source = _ingest_db()
    _collect(db, source, _raw("own-2", VARIANT))
    master = db.scalars(select(Opportunity)).one()
    master.opportunity_owner = VARIANT                       # as created before the alias was registered
    db.commit()

    _collect(db, source, _raw("own-2", VARIANT, title="فرصة تشغيل منشأة بالأحساء — تحديث"))
    db.refresh(master)
    assert master.opportunity_owner == CANONICAL_MUNICIPALITY_OWNER
    history = db.scalars(select(ChangeHistory).where(ChangeHistory.changed_field == "opportunity_owner")).all()
    assert [h.new_value for h in history] == [CANONICAL_MUNICIPALITY_OWNER]
    db.close(); engine.dispose()


# ------------------------------------------------------------------ the command


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _master(db, key, owner, *, merged_into=None):
    master = Opportunity(canonical_id=key, title_ar=key, normalized_title=key, status="متاحة",
                         primary_publication_platform="x", opportunity_owner=owner, city="الأحساء",
                         location_confidence_score=1, location_detection_method="f", location_evidence="f",
                         data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                         last_updated_at=NOW, created_at=NOW, updated_at=NOW, merged_into_id=merged_into)
    db.add(master); db.flush()
    return master


def _seed(factory):
    with factory.begin() as db:
        ids = {"variant": _master(db, "v", VARIANT).id, "no_hamza": _master(db, "n", NO_HAMZA).id,
               "canonical": _master(db, "c", CANONICAL_MUNICIPALITY_OWNER).id,
               "other": _master(db, "o", "وزارة الاستثمار").id}
        survivor = _master(db, "s", CANONICAL_MUNICIPALITY_OWNER)
        ids["merged"] = _master(db, "m", VARIANT, merged_into=survivor.id).id
    return ids


def _owner(factory, master_id):
    with factory() as db:
        return db.get(Opportunity, master_id).opportunity_owner


def test_dry_run_reports_both_variants_and_writes_nothing():
    factory = _factory()
    ids = _seed(factory)
    result = cmd.run(apply=False, session_factory=factory)
    assert result["selected"] == 2 and result["by_previous"] == {VARIANT: 1, NO_HAMZA: 1}
    assert _owner(factory, ids["variant"]) == VARIANT


def test_apply_rewrites_only_the_variants_audits_and_is_idempotent():
    factory = _factory()
    ids = _seed(factory)
    first = cmd.run(apply=True, session_factory=factory)
    assert first["applied"] == 2
    assert _owner(factory, ids["variant"]) == CANONICAL_MUNICIPALITY_OWNER
    assert _owner(factory, ids["no_hamza"]) == CANONICAL_MUNICIPALITY_OWNER
    assert _owner(factory, ids["other"]) == "وزارة الاستثمار"
    assert _owner(factory, ids["merged"]) == VARIANT, "merged masters are left alone"
    with factory() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "OWNER_NAME_CANONICALIZED")).all()
        assert sorted(int(e.entity_id) for e in events) == sorted([ids["variant"], ids["no_hamza"]])
    second = cmd.run(apply=True, session_factory=factory)
    assert second["selected"] == 0 and second["applied"] == 0


def test_refuses_while_a_sync_is_running():
    factory = _factory()
    _seed(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=1, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=False, session_factory=factory)
