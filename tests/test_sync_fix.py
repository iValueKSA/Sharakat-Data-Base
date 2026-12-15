"""Status reconcile fix, serial source syncs, review guard for queued jobs, and scheduled scope.

Covers: the shared listing rule (NOT_LISTED and DELETED are sticky until a sync returns the record), the database
reconcile (both transitions, expired listing date, deleted master, idempotent second run), a batch of sources that
each commit through the serial gate, the review guard for queued vs running jobs, and the scheduled scope."""
from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import status_lifecycle as sl
from app.models import Base, Opportunity, Source, SourceOpportunity, SyncJob


# ---------------------------------------------------------------- the shared rule
def test_not_listed_and_deleted_are_kept_by_the_reconcile_rule():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    state, flags = sl.resolve_source_state("furas", sl.NOT_LISTED, "Announced", "2026-11-13", now=now)
    assert state == sl.NOT_LISTED and "LISTING_STATE_STICKY" in flags
    state, _ = sl.resolve_source_state("furas", sl.DELETED, "Announced", None, now=now)
    assert state == sl.DELETED                       # a deleted record is never resurrected by a reconcile


def test_positive_listing_evidence_from_a_sync_is_the_only_way_back_to_public():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    state, _ = sl.resolve_source_state("furas", sl.NOT_LISTED, "Announced", "2027-01-31", now=now,
                                       positive_listing_evidence=True)
    assert state == sl.AVAILABLE


def test_expired_listing_date_is_not_a_reason_to_publish_a_not_listed_record():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    state, _ = sl.resolve_source_state("furas", sl.NOT_LISTED, "Announced", "2026-11-13", now=now)
    assert state == sl.NOT_LISTED


def test_other_sources_keep_the_raw_status_projection():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    assert sl.resolve_source_state("kfu", sl.NOT_LISTED, "Announced", None, now=now)[0] == sl.AVAILABLE


def test_identifier_lookup_maps_only_announced_and_deleted():
    assert sl.listing_state_from_identifier_lookup("Announced") == sl.NOT_LISTED
    assert sl.listing_state_from_identifier_lookup("Deleted") == sl.DELETED
    assert sl.listing_state_from_identifier_lookup("Closed") is None


# ---------------------------------------------------------------- the database reconcile
def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = Session(engine)
    source = Source(source_key="furas", source_name_ar="furas", organization_name="furas", base_url="https://example.test",
                    opportunities_url="https://example.test", priority=1, polling_frequency_minutes=60, enabled=True,
                    extraction_method="test", notes="", missing_confirmation_threshold=3)
    db.add(source)
    db.flush()
    return engine, db, source


def _master_with_record(db, source, *, master_status, record_state, raw_status, key):
    master = Opportunity(canonical_id=f"AH-{key}", title_ar=f"title {key}", normalized_title=f"title {key}", status=master_status, primary_publication_platform="furas", location_description="الأحساء", created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
                         first_seen_at=datetime.now(timezone.utc), last_seen_at=datetime.now(timezone.utc),
                         last_updated_at=datetime.now(timezone.utc))
    db.add(master)
    db.flush()
    now = datetime.now(timezone.utc)
    record = SourceOpportunity(source_id=source.id, source_opportunity_id=key, master_opportunity_id=master.id,
                               source_title=f"title {key}", normalized_source_title=f"title {key}", source_url="https://example.test",
                               raw_status=raw_status, canonical_status=record_state, raw_dates={"deadline": "2026-11-13"},
                               raw_data_json={"attributes": {"STATUS": raw_status, "LASTRFPSELLDATE": 1794528000000}},
                               standardized_data_json={}, first_seen_at=now, last_seen_at=now, content_hash="x", parser_version="t")
    db.add(record)
    db.flush()
    return master, record


def test_reconcile_keeps_not_listed_and_deleted_masters_and_is_idempotent():
    from app.service import reconcile_status_lifecycle
    _engine, db, source = _db()
    not_listed, _ = _master_with_record(db, source, master_status=sl.NOT_LISTED, record_state=sl.NOT_LISTED,
                                        raw_status="Announced", key="nl")
    deleted, _ = _master_with_record(db, source, master_status=sl.DELETED, record_state=sl.DELETED,
                                     raw_status="Announced", key="del")
    available, _ = _master_with_record(db, source, master_status=sl.AVAILABLE, record_state=sl.AVAILABLE,
                                       raw_status="Announced", key="av")
    db.commit()
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    first = reconcile_status_lifecycle(db, now)
    db.commit()
    assert db.get(Opportunity, not_listed.id).status == sl.NOT_LISTED
    assert db.get(Opportunity, deleted.id).status == sl.DELETED
    assert db.get(Opportunity, available.id).status == sl.AVAILABLE
    assert first["updated_master_statuses"] == 0
    second = reconcile_status_lifecycle(db, now)
    assert second == {"updated_source_statuses": 0, "updated_master_statuses": 0, "reviews_created": 0}


def test_reconcile_does_not_publish_a_master_whose_record_is_not_listed():
    from app.service import reconcile_status_lifecycle
    _engine, db, source = _db()
    master, record = _master_with_record(db, source, master_status=sl.NOT_LISTED, record_state=sl.NOT_LISTED,
                                         raw_status="Announced", key="pub")
    db.commit()
    reconcile_status_lifecycle(db, datetime(2026, 12, 2, tzinfo=timezone.utc))
    db.commit()
    assert db.scalar(select(SourceOpportunity.canonical_status).where(SourceOpportunity.id == record.id)) == sl.NOT_LISTED
    assert db.get(Opportunity, master.id).status == sl.NOT_LISTED


# ---------------------------------------------------------------- serial source syncs
def test_a_batch_of_sources_runs_one_at_a_time_and_each_gets_its_turn(monkeypatch):
    from app.sync_serial import SerialSyncGate
    monkeypatch.delenv("REDIS_URL", raising=False)
    active = {"now": 0, "max": 0}
    order = []
    counter_lock = threading.Lock()

    async def one_source(key):
        async with SerialSyncGate(key):
            with counter_lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
                order.append(key)
            await asyncio.sleep(0.05)
            with counter_lock:
                active["now"] -= 1
        return key

    async def batch():
        return await asyncio.gather(*(one_source(k) for k in ["invest-saudi", "furas", "alahsa-opportunities", "ncp", "kfu", "ahda"]))

    results = asyncio.run(batch())
    assert sorted(results) == sorted(["invest-saudi", "furas", "alahsa-opportunities", "ncp", "kfu", "ahda"])
    assert active["max"] == 1                          # never two writers at once
    assert len(order) == 6                             # every source got its turn and finished


def test_the_turn_is_released_even_when_a_sync_fails(monkeypatch):
    from app.sync_serial import SerialSyncGate
    monkeypatch.delenv("REDIS_URL", raising=False)

    async def failing():
        async with SerialSyncGate("furas"):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        asyncio.run(failing())

    async def next_one():
        async with SerialSyncGate("kfu"):
            return "ok"

    assert asyncio.run(next_one()) == "ok"


def test_review_step_refuses_only_while_another_sync_is_writing():
    from app.autonomous_review_resolution import apply_ledger
    _engine, db, source = _db()
    now = datetime.now(timezone.utc)
    own = SyncJob(source_id=source.id, started_at=now, status="RUNNING", job_state="RUNNING", queued_at=now)
    waiting = SyncJob(source_id=source.id, started_at=now, status="QUEUED", job_state="QUEUED", queued_at=now)
    db.add_all([own, waiting])
    db.flush()
    # queued jobs wait for their turn: the post-sync step commits
    assert apply_ledger(db, [], expected_versions={}, allow_active_job_id=own.id, commit=False)["resolved"] == 0
    other = SyncJob(source_id=source.id, started_at=now, status="RUNNING", job_state="RUNNING", queued_at=now)
    db.add(other)
    db.flush()
    with pytest.raises(RuntimeError, match="Natural source synchronization is active"):
        apply_ledger(db, [], expected_versions={}, allow_active_job_id=own.id, commit=False)


# ---------------------------------------------------------------- scheduled scope
def _repo_enabled_source_keys() -> set[str]:
    """The keys seed_sources() creates with enabled=True (app/service.py seed_sources)."""
    from app.adapters import ADAPTERS
    from app.service import DEFAULT_SOURCES
    from app.source_scope import REPO_DISABLED_SOURCES
    return {item["source_key"] for item in DEFAULT_SOURCES
            if item["source_key"] in ADAPTERS and item["source_key"] != "taadeen-mining-bids"
            and item["source_key"] not in REPO_DISABLED_SOURCES}


def test_every_enabled_source_is_scheduled_and_no_disabled_source_is():
    """Owner decision 2026-12-08: enabled and scheduled are the same set, so nothing goes stale unsynced."""
    from app.adapters import ADAPTERS
    from app.service import DEFAULT_SOURCES
    from app.source_scope import REPO_DISABLED_SOURCES, SCHEDULED_SOURCE_KEYS, scheduled_in_scope

    enabled = _repo_enabled_source_keys()
    assert set(SCHEDULED_SOURCE_KEYS) == enabled, "enabled sources and the Beat schedule must not drift"
    for key in enabled:
        assert scheduled_in_scope(key) is True, key
    # disabled by repo decision, bootstrap-gated, or without an adapter: never scheduled
    for key in list(REPO_DISABLED_SOURCES) + ["taadeen-mining-bids"] + [
            item["source_key"] for item in DEFAULT_SOURCES if item["source_key"] not in ADAPTERS]:
        assert scheduled_in_scope(key) is False, key
    assert "nhc" in enabled and scheduled_in_scope("nhc") is True   # the gap this test closes
    assert scheduled_in_scope("not-a-source") is False


def test_enqueue_due_sources_skips_out_of_scope_sources_and_keeps_their_rows(monkeypatch):
    import app.tasks as tasks
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = __import__("sqlalchemy.orm", fromlist=["sessionmaker"]).sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        for key in ("ncp", "waha-development"):   # waha-development has no adapter, so it is never scheduled
            db.add(Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://example.test",
                          opportunities_url="https://example.test", priority=1, polling_frequency_minutes=60, enabled=True,
                          extraction_method="test", notes="", missing_confirmation_threshold=3))
        db.commit()

    class FakeRedis:
        def set(self, *a, **k):
            return True

        def eval(self, *a, **k):
            return 1

    queued = []
    monkeypatch.setattr(tasks, "SessionLocal", factory)
    monkeypatch.setattr(tasks, "redis_client", lambda: FakeRedis())
    monkeypatch.setattr(tasks, "enqueue_source", lambda key, trigger: queued.append(key) or {"status": "QUEUED"})
    monkeypatch.setattr(tasks, "emit_alert", lambda *a, **k: None)
    monkeypatch.setattr(tasks, "flag_enabled", lambda name: False)
    result = tasks.enqueue_due_sources()
    assert queued == ["ncp"]
    assert result["skipped_out_of_scope"] == ["waha-development"]
    with factory() as db:
        assert db.scalar(select(Source).where(Source.source_key == "waha-development")) is not None   # not deleted, not disabled


# ---------------------------------------------------------------- the governed correction refuses anything but its 68
def test_correction_refuses_a_plan_that_is_not_exactly_the_expected_68():
    from app.status_correction import CorrectionRefused, build_plan, revert_file
    _engine, db, source = _db()
    master, record = _master_with_record(db, source, master_status=sl.AVAILABLE, record_state=sl.AVAILABLE,
                                         raw_status="Announced", key="one")
    db.add(ChangeHistory(opportunity_id=master.id, changed_field="status", previous_value=sl.NOT_LISTED,
                         new_value=sl.AVAILABLE, source_id=None, detected_at=datetime(2026, 12, 2, 6, 52, tzinfo=timezone.utc)))
    db.commit()
    with pytest.raises(CorrectionRefused, match="expected exactly the 68"):
        build_plan(db, [master.id])
    # the revert file lists what the apply would change, before the change
    plan = {"entries": [{"master_id": master.id, "status_now": sl.AVAILABLE,
                         "records": [{"source_record_id": record.id, "canonical_now": sl.AVAILABLE}]}]}
    revert = revert_file(plan)
    assert revert["masters"] == [{"master_id": master.id, "status": sl.AVAILABLE}]
    assert revert["source_records"] == [{"source_record_id": record.id, "canonical_status": sl.AVAILABLE}]


ChangeHistory = __import__("app.models", fromlist=["ChangeHistory"]).ChangeHistory


def test_a_listing_decision_takes_precedence_over_absence_in_the_master_projection():
    # Furas says not publicly listed; invest-saudi no longer has the record: the master is not public either way,
    # and it keeps the listing decision that the identifier lookup proved.
    assert sl.aggregate_master_status([sl.NOT_LISTED, sl.REMOVED])[0] == sl.NOT_LISTED
    assert sl.aggregate_master_status([sl.DELETED, sl.REMOVED])[0] == sl.DELETED
    assert sl.aggregate_master_status([sl.AVAILABLE, sl.REMOVED])[0] == sl.AVAILABLE
    assert sl.aggregate_master_status([sl.EXPIRED, sl.REMOVED])[0] == sl.EXPIRED
