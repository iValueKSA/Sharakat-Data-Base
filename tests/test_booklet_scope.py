"""Booklet collection scope (2026-12-10): one condition for the manual command and the post-sync run.

Selected only when the Master is AVAILABLE, the Furas record states RFPPRICE (0 included), it is not a rental,
there is no approved booklet and no candidate, and no persistent 404 was recorded. Capped per run.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.document_collection import booklet_scope as scope
from app.document_collection.runner import missing_booklet_targets
from app.models import (AuditEvent, Base, DocumentCandidate, DocumentCollectionRun, Opportunity, OpportunityDocument,
                        Source, SourceOpportunity)

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


@pytest.fixture()
def factory(monkeypatch):
    monkeypatch.delenv(scope.RUN_CAP_ENV, raising=False)
    monkeypatch.delenv(scope.TIME_BUDGET_ENV, raising=False)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as db:
        db.add(Source(source_key="furas", source_name_ar="فرص", organization_name="فرص", base_url="https://furas.test",
                      opportunities_url="https://furas.test/l", priority=1))
        db.commit()
    yield session_factory
    engine.dispose()


def _master(db, key: str, *, status: str = "متاحة") -> Opportunity:
    master = Opportunity(canonical_id=f"AH-S-{key}", title_ar="فرصة", normalized_title=f"t{key}",
                         primary_publication_platform="furas", city="الأحساء", status=status, sector="صناعي",
                         activity="تجاري", first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                         created_at=NOW, updated_at=NOW)
    db.add(master)
    db.flush()
    return master


def _record(db, key: str, raw: dict, *, status: str = "متاحة", url: str | None = None) -> SourceOpportunity:
    master = _master(db, key, status=status)
    record = SourceOpportunity(
        source_id=db.scalar(select(Source.id)), master_opportunity_id=master.id, source_opportunity_id=f"F-{key}",
        source_title="فرصة", normalized_source_title=f"t{key}", source_url=url or f"https://furas.test/op/{key}",
        raw_dates={}, raw_data_json=raw, standardized_data_json={"fields": {}}, first_seen_at=NOW, last_seen_at=NOW,
        content_hash=key.ljust(64, "e"), parser_version="fixture")
    db.add(record)
    db.flush()
    return record


def _seed(db):
    """Returns the ids of the records by their role, so each test can say what it expects."""
    ids = {}
    ids["priced"] = _record(db, "priced", {"RFPPRICE": "500"}).id
    ids["zero"] = _record(db, "zero", {"RFPPRICE": 0}).id
    ids["unpriced"] = _record(db, "unpriced", {"OTHER": "x"}).id
    ids["empty"] = _record(db, "empty", {"RFPPRICE": ""}).id
    ids["rental"] = _record(db, "rental", {"RFPPRICE": "12", "OPPORTUNITYTYPE": "TemporaryRental"}).id
    ids["unavailable"] = _record(db, "unavail", {"RFPPRICE": "500"}, status="حالة غير معروفة").id
    ids["has_404"] = _record(db, "gone", {"RFPPRICE": "500"}).id
    db.add(AuditEvent(user_id=None, event_type=scope.NOT_FOUND_EVENT, entity_type="source_opportunity",
                      entity_id=str(ids["has_404"]), before_json={}, after_json={}, request_metadata={}, created_at=NOW))
    ids["has_candidate"] = _record(db, "cand", {"RFPPRICE": "500"}).id
    run = DocumentCollectionRun(source_id=db.scalar(select(Source.id)), source_key="furas", started_at=NOW, status="COMPLETED")
    db.add(run)
    db.flush()
    db.add(DocumentCandidate(
        run_id=run.id, source_id=db.scalar(select(Source.id)), source_opportunity_id=ids["has_candidate"],
        opportunity_id=db.get(SourceOpportunity, ids["has_candidate"]).master_opportunity_id,
        provider_opportunity_id="F-cand", identity_key="kcand", original_title="x", document_type="UNKNOWN_DOCUMENT_TYPE",
        document_category="UNKNOWN_DOCUMENT_TYPE", source_opportunity_url="https://furas.test/op/cand",
        url="https://furas.test/op/cand", verification_status="NEEDS_REVIEW", review_status="PENDING",
        access_status="PUBLIC_SOURCE_PAGE", rights_status="SOURCE_PAGE_LINK_ONLY",
        link_verification_status="VERIFIED_SOURCE_PAGE", evidence_json={}, missing_evidence_json=[],
        provenance_json={}, source_payload_sha256="a" * 64, parser_version="f", collector_version="f",
        last_seen_at=NOW, created_at=NOW, updated_at=NOW))
    ids["approved_booklet"] = _record(db, "approved", {"RFPPRICE": "500"}).id
    master = db.get(SourceOpportunity, ids["approved_booklet"]).master_opportunity_id
    db.add(OpportunityDocument(
        opportunity_id=master, source_id=db.scalar(select(Source.id)),
        source_opportunity_id=ids["approved_booklet"], source_opportunity_url="https://furas.test/op/approved",
        url="https://furas.test/files/k.pdf", title="k", document_type="TERMS_AND_SPECIFICATIONS_BOOKLET",
        document_category="TERMS_AND_CONDITIONS_BOOKLET", publication_status="APPROVED",
        rights_status="DIRECT_LINK_APPROVED", access_status="PUBLIC_DIRECT_DOWNLOAD",
        investor_access_level="DIRECT_DOWNLOAD", link_verification_status="VERIFIED_PUBLIC",
        authentication_required=False, payment_required_for_document=False,
        participation_requirement="PURCHASE_NOT_REQUIRED_CONFIRMED", first_seen_at=NOW, created_at=NOW, updated_at=NOW))
    ids["ok_a"] = _record(db, "oka", {"RFPPRICE": "1000"}).id
    ids["ok_b"] = _record(db, "okb", {"RFPPRICE": "0"}).id
    db.commit()
    return ids


def test_only_available_priced_records_without_booklet_candidate_or_404_are_selected(factory):
    with factory() as db:
        ids = _seed(db)
        selected = scope.scoped_targets(db, "furas")
    assert selected == [ids["priced"], ids["zero"], ids["ok_a"], ids["ok_b"]]


def test_rentals_and_unpriced_records_are_never_selected(factory):
    with factory() as db:
        ids = _seed(db)
        selected = set(scope.scoped_targets(db, "furas"))
    for role in ("rental", "unpriced", "empty", "unavailable", "has_404", "has_candidate", "approved_booklet"):
        assert ids[role] not in selected, role


def test_the_run_cap_is_respected_and_never_above_the_allowlist(factory, monkeypatch):
    with factory() as db:
        ids = _seed(db)
        assert scope.scoped_targets(db, "furas", cap=2) == [ids["priced"], ids["zero"]]
        monkeypatch.setenv(scope.RUN_CAP_ENV, "999")
        assert scope.run_cap() == 25
        monkeypatch.setenv(scope.RUN_CAP_ENV, "0")
        assert scope.run_cap() == 1
        monkeypatch.setenv(scope.RUN_CAP_ENV, "not-a-number")
        assert scope.run_cap() == 25


def test_default_cap_and_time_budget(factory):
    assert scope.run_cap() == 25
    assert scope.time_budget_seconds() == 600.0


def test_a_persistent_404_is_recorded_once_and_never_retried(factory):
    with factory() as db:
        ids = _seed(db)
        before = set(scope.scoped_targets(db, "furas"))
        added = scope.record_not_found(db, [ids["priced"]], run_id="run-1")
        again = scope.record_not_found(db, [ids["priced"]], run_id="run-2")
        db.commit()
        after = scope.scoped_targets(db, "furas")
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == scope.NOT_FOUND_EVENT,
                                                    AuditEvent.entity_id == str(ids["priced"]))).all()
    assert ids["priced"] in before and ids["priced"] not in after
    assert added == 1 and again == 0 and len(events) == 1


def test_the_manual_command_and_the_post_sync_run_use_the_same_condition(factory, monkeypatch):
    from app import tasks
    from app.document_collection import tasks as collection_tasks

    monkeypatch.setenv("DOCUMENT_COLLECTION_ENGINE_ENABLED", "true")
    monkeypatch.setenv("DOCUMENT_COLLECTION_MANUAL_ENABLED", "true")
    monkeypatch.setenv("DOCUMENT_COLLECTION_STAGING_ENABLED", "true")
    monkeypatch.setenv("DOCUMENT_COLLECTION_SCHEDULED_ENABLED", "true")
    sent = []
    monkeypatch.setattr(collection_tasks.collect_allowlisted_batch, "delay", lambda ids: sent.append(list(ids)))
    monkeypatch.setattr(tasks, "SessionLocal", factory)
    with factory() as db:
        ids = _seed(db)
        manual = missing_booklet_targets(db, "furas")
    result = tasks.enqueue_booklet_collection("furas")
    assert manual == [ids["priced"], ids["zero"], ids["ok_a"], ids["ok_b"]]
    assert sent == [manual] and result["status"] != "DISABLED"


def test_post_sync_does_nothing_while_the_scheduled_flag_is_off(factory, monkeypatch):
    from app import tasks
    monkeypatch.setenv("DOCUMENT_COLLECTION_SCHEDULED_ENABLED", "false")
    assert tasks.enqueue_booklet_collection("furas")["status"] == "DISABLED"


def _event(db, record_id: int, when: datetime):
    db.add(AuditEvent(user_id=None, event_type=scope.NOT_FOUND_EVENT, entity_type="source_opportunity",
                      entity_id=str(record_id), before_json={}, after_json={}, request_metadata={}, created_at=when))


def test_a_recorded_404_expires_after_the_recheck_window_and_the_record_is_eligible_again(factory, monkeypatch):
    monkeypatch.delenv(scope.RECHECK_DAYS_ENV, raising=False)
    assert scope.recheck_days() == 30
    with factory() as db:
        ids = _seed(db)
        _event(db, ids["priced"], NOW.replace(day=5))              # 5 days before NOW: still excluded
        _event(db, ids["zero"], datetime(2026, 11, 1, tzinfo=timezone.utc))   # 39 days before NOW: expired
        db.commit()
        selected = scope.scoped_targets(db, "furas", now=NOW)
    assert ids["priced"] not in selected
    assert ids["zero"] in selected


def test_the_recheck_window_is_a_setting(factory, monkeypatch):
    monkeypatch.setenv(scope.RECHECK_DAYS_ENV, "7")
    assert scope.recheck_days() == 7
    monkeypatch.setenv(scope.RECHECK_DAYS_ENV, "9999")
    assert scope.recheck_days() == 365
    monkeypatch.setenv(scope.RECHECK_DAYS_ENV, "x")
    assert scope.recheck_days() == 30


def test_a_master_with_two_records_is_selected_once_and_the_404_sibling_is_skipped(factory):
    """Owner (2026-12-10): masters 693 and 695 each have two Furas records for one OBJECTID."""
    with factory() as db:
        master = _master(db, "two")
        live = SourceOpportunity(
            source_id=db.scalar(select(Source.id)), master_opportunity_id=master.id, source_opportunity_id="OLD",
            source_title="x", normalized_source_title="x", source_url="https://furas.test/op/old", raw_dates={},
            raw_data_json={"RFPPRICE": "500", "OBJECTID": 1}, standardized_data_json={"fields": {}},
            first_seen_at=NOW, last_seen_at=datetime(2026, 11, 29, tzinfo=timezone.utc), content_hash="o" * 64,
            parser_version="f")
        newer = SourceOpportunity(
            source_id=db.scalar(select(Source.id)), master_opportunity_id=master.id, source_opportunity_id="NEW",
            source_title="x", normalized_source_title="x", source_url="https://furas.test/op/new", raw_dates={},
            raw_data_json={"RFPPRICE": "500", "OBJECTID": 1}, standardized_data_json={"fields": {}},
            first_seen_at=NOW, last_seen_at=datetime(2026, 12, 9, tzinfo=timezone.utc), content_hash="n" * 64,
            parser_version="f")
        db.add_all([live, newer]); db.flush()
        db.commit()
        only_one = scope.scoped_targets(db, "furas", now=NOW)
        assert [i for i in only_one if i in (live.id, newer.id)] == [newer.id], "one record per master: most recently seen"
        _event(db, newer.id, NOW)
        db.commit()
        after_404 = scope.scoped_targets(db, "furas", now=NOW)
    assert live.id in after_404 and newer.id not in after_404


def test_when_both_records_of_a_master_return_404_neither_is_selected(factory):
    with factory() as db:
        master = _master(db, "dead")
        records = [SourceOpportunity(
            source_id=db.scalar(select(Source.id)), master_opportunity_id=master.id, source_opportunity_id=f"D{n}",
            source_title="x", normalized_source_title="x", source_url=f"https://furas.test/op/d{n}", raw_dates={},
            raw_data_json={"RFPPRICE": "500"}, standardized_data_json={"fields": {}}, first_seen_at=NOW,
            last_seen_at=NOW, content_hash=f"d{n}".ljust(64, "d"), parser_version="f") for n in (1, 2)]
        db.add_all(records); db.flush()
        for record in records:
            _event(db, record.id, NOW)
        db.commit()
        selected = scope.scoped_targets(db, "furas", now=NOW)
    assert not set(selected) & {r.id for r in records}


# --- live check for multi-record Masters (2026-12-10 owner decision 3) -----------------------------------------
@pytest.fixture(autouse=True)
def live_pages(monkeypatch):
    """Offline stand-in for the read-only page check: URLs map to statuses; unknown URLs answer 200."""
    answers: dict[str, object] = {}
    calls: list[str] = []

    def fake(url):
        calls.append(url)
        return answers.get(url, 200)
    monkeypatch.setattr(scope, "page_status", fake)
    return answers, calls


def _two_records(db, key, urls):
    master = _master(db, key)
    records = []
    for n, (url, seen) in enumerate(urls):
        records.append(SourceOpportunity(
            source_id=db.scalar(select(Source.id)), master_opportunity_id=master.id, source_opportunity_id=f"{key}{n}",
            source_title="x", normalized_source_title="x", source_url=url, raw_dates={},
            raw_data_json={"RFPPRICE": "500", "OBJECTID": 7}, standardized_data_json={"fields": {}},
            first_seen_at=NOW, last_seen_at=seen, content_hash=f"{key}{n}".ljust(64, "e"), parser_version="f"))
    db.add_all(records); db.flush()
    return records


def test_multi_record_master_uses_the_newest_record_whose_page_answers_200(factory, live_pages):
    answers, calls = live_pages
    with factory() as db:
        old, new = _two_records(db, "lv", [("https://furas.test/op/lv-old", datetime(2026, 11, 29, tzinfo=timezone.utc)),
                                            ("https://furas.test/op/lv-new", datetime(2026, 12, 9, tzinfo=timezone.utc))])
        answers["https://furas.test/op/lv-new"] = 404          # newest record is dead
        db.commit()
        selected = scope.scoped_targets(db, "furas", now=NOW)
    assert old.id in selected and new.id not in selected
    assert "https://furas.test/op/lv-new" in calls and "https://furas.test/op/lv-old" in calls


def test_multi_record_master_with_no_live_page_is_skipped_this_run(factory, live_pages):
    answers, _calls = live_pages
    with factory() as db:
        records = _two_records(db, "tm", [("https://furas.test/op/tm-a", NOW), ("https://furas.test/op/tm-b", NOW)])
        answers["https://furas.test/op/tm-a"] = "TimeoutError"   # not a 404, not verified
        answers["https://furas.test/op/tm-b"] = 404
        db.commit()
        selected = scope.scoped_targets(db, "furas", now=NOW)
    assert not set(selected) & {r.id for r in records}


def test_single_record_master_makes_no_network_call(factory, live_pages):
    _answers, calls = live_pages
    with factory() as db:
        record = _record(db, "solo", {"RFPPRICE": "500"}, url="https://furas.test/op/solo")
        db.commit()
        selected = scope.scoped_targets(db, "furas", now=NOW)
    assert record.id in selected and "https://furas.test/op/solo" not in calls


def test_pick_live_record_returns_first_200_or_none():
    fake = {"a": 404, "b": "TimeoutError", "c": 200, "d": 200}
    assert scope.pick_live_record([(1, "a"), (2, "c"), (3, "d")], status_of=fake.get) == 2
    assert scope.pick_live_record([(1, "a"), (2, "b")], status_of=fake.get) is None
    assert scope.pick_live_record([(1, None), (2, "c")], status_of=fake.get) == 2


def test_a_sibling_404_seen_by_the_live_check_is_reported_for_recording(factory, live_pages):
    """The newer record answers 404 on the live check: it is reported so the apply path records it."""
    answers, _calls = live_pages
    with factory() as db:
        old, new = _two_records(db, "obs", [("https://furas.test/op/obs-old", datetime(2026, 11, 29, tzinfo=timezone.utc)),
                                             ("https://furas.test/op/obs-new", datetime(2026, 12, 9, tzinfo=timezone.utc))])
        answers["https://furas.test/op/obs-new"] = 404
        db.commit()
        observed: list = []
        selected = scope.scoped_targets(db, "furas", now=NOW, observed_404=observed)
    assert old.id in selected and new.id not in selected
    assert observed == [new.id]


def test_sibling_404_plan_lists_the_dead_record_once_when_a_working_sibling_exists(factory, live_pages):
    answers, _calls = live_pages
    with factory() as db:
        old, new = _two_records(db, "pub", [("https://furas.test/op/pub-old", datetime(2026, 11, 29, tzinfo=timezone.utc)),
                                             ("https://furas.test/op/pub-new", datetime(2026, 12, 9, tzinfo=timezone.utc))])
        answers["https://furas.test/op/pub-new"] = 404
        db.commit()
        plan = scope.sibling_404_plan(db, "furas", now=NOW)
        assert [item["source_opportunity_id"] for item in plan] == [new.id]
        assert plan[0]["working_sibling_ids"] == [old.id]
        scope.record_not_found(db, [item["source_opportunity_id"] for item in plan], run_id="t")
        db.commit()
        assert scope.sibling_404_plan(db, "furas", now=NOW) == [], "idempotent: the 404 is already recorded"


def test_sibling_404_plan_skips_masters_where_no_record_works(factory, live_pages):
    answers, _calls = live_pages
    with factory() as db:
        records = _two_records(db, "allbad", [("https://furas.test/op/ab-1", NOW), ("https://furas.test/op/ab-2", NOW)])
        answers["https://furas.test/op/ab-1"] = 404
        answers["https://furas.test/op/ab-2"] = 404
        db.commit()
        assert scope.sibling_404_plan(db, "furas", now=NOW) == []
