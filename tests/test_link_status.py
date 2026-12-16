"""Link status and the opportunity-link rule (owner decision, 2026-12-16)."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import link_status as ls
from app.models import AuditEvent, Base, Opportunity, Source, SourceOpportunity, SyncJob
from app.source_links import SOURCE_PAGE_LABEL, export_link_text, opportunity_link

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
PUBLISHER = "https://publisher.test/list"


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed(factory, *, records, sync_state=None):
    """records: list of (source_key, url, status, base_kwargs). Returns (master_id, [record ids])."""
    stamp = NOW - timedelta(days=30)
    with factory() as db:
        sources = {}
        for key in {r[0] for r in records}:
            sources[key] = Source(source_key=key, source_name_ar=f"مصدر {key}", organization_name="جهة",
                                  base_url="https://publisher.test", opportunities_url=PUBLISHER,
                                  technical_health="HEALTHY", coverage_status="COMPLETE_PUBLIC_SOURCE", enabled=True,
                                  priority=1)
        db.add_all(sources.values()); db.flush()
        master = Opportunity(canonical_id="L-1", title_ar="فرصة", normalized_title="فرصة", status="متاحة",
                             first_seen_at=stamp, last_seen_at=stamp, last_updated_at=stamp, created_at=stamp,
                             updated_at=stamp, location_confidence_score=0.9, location_detection_method="t",
                             location_evidence="t", data_quality_score=0.8, manual_review_required=False,
                             primary_publication_platform="t")
        db.add(master); db.flush()
        ids = []
        for index, (key, url, status, extra) in enumerate(records):
            record = SourceOpportunity(source_id=sources[key].id, master_opportunity_id=master.id,
                                       source_opportunity_id=f"r-{index}", source_title="فرصة",
                                       normalized_source_title="فرصة", source_url=url or "", content_hash=str(index) * 64,
                                       parser_version="t", first_seen_at=stamp, last_seen_at=stamp,
                                       link_status=status, link_checked_url=url if status else None, **extra)
            db.add(record); db.flush(); ids.append(record.id)
        if sync_state:
            db.add(SyncJob(source_id=sources[records[0][0]].id, started_at=NOW, status="RUNNING", job_state=sync_state,
                           pages_scanned=0, raw_count=0))
        db.commit()
        return master.id, ids


def _links(factory, master_id):
    with factory() as db:
        master = db.get(Opportunity, master_id)
        return opportunity_link(master.source_records, ls.dead_record_ids(db))


# ---------------------------------------------------------------- status classification (pure)

@pytest.mark.parametrize("code,final,expected", [
    (200, "https://x.test/opp/1", "OK"),
    (200, "https://x.test/investment-opportunities", "GENERIC"),
    (301, "https://x.test/moved/1", "REDIRECTED"),
    (404, "https://x.test/opp/1", "DEAD"),
    (410, "https://x.test/opp/1", "DEAD"),
    (403, "https://x.test/opp/1", "BLOCKED_HERE"),
    (429, "https://x.test/opp/1", "BLOCKED_HERE"),
    (503, "https://x.test/opp/1", "BLOCKED_HERE"),
])
def test_http_answers_map_to_the_status_names(code, final, expected):
    status, _moved = ls.classify_response(code, "https://x.test/opp/1", final, None)
    assert status == expected


def test_a_timeout_is_blocked_here_never_dead():
    assert ls.classify_response(None, "https://x.test/opp/1", None, "TimeoutError")[0] == "BLOCKED_HERE"


# ---------------------------------------------------------------- display rule

def test_a_dead_link_is_hidden_and_another_sources_working_link_is_used():
    factory = _factory()
    master_id, _ = _seed(factory, records=[
        ("furas", "https://furas.test/opp/1", "DEAD", {}),
        ("ahda", "https://ahda.test/opp/1", "OK", {}),
    ])
    with factory() as db:
        for record in db.scalars(select(SourceOpportunity)).all():
            if record.source.source_key == "furas":
                record.link_strike_at = NOW - timedelta(days=3)
        db.commit()
    link = _links(factory, master_id)
    assert link["url"] == "https://ahda.test/opp/1"
    assert link["label"] is None


def test_a_blocked_link_is_still_shown():
    factory = _factory()
    master_id, _ = _seed(factory, records=[("furas", "https://furas.test/opp/2", "BLOCKED_HERE", {})])
    link = _links(factory, master_id)
    assert link["url"] == "https://furas.test/opp/2" and link["label"] is None


def test_an_unchecked_link_is_still_shown():
    factory = _factory()
    master_id, _ = _seed(factory, records=[("furas", "https://furas.test/opp/3", None, {})])
    assert _links(factory, master_id)["url"] == "https://furas.test/opp/3"


def test_a_generic_listing_is_never_the_opportunity_link_and_the_fallback_is_labelled():
    factory = _factory()
    master_id, _ = _seed(factory, records=[("invest-saudi", PUBLISHER, "GENERIC", {})])
    link = _links(factory, master_id)
    assert link["label"] == SOURCE_PAGE_LABEL
    assert link["url"] == PUBLISHER
    assert export_link_text(link).startswith(f"{SOURCE_PAGE_LABEL}: ")


def test_the_publisher_page_label_is_used_when_nothing_else_works():
    factory = _factory()
    master_id, _ = _seed(factory, records=[("furas", "https://furas.test/opp/4", "DEAD", {})])
    with factory() as db:
        db.get(SourceOpportunity, db.scalars(select(SourceOpportunity.id)).first()).link_strike_at = NOW - timedelta(days=2)
        db.commit()
    link = _links(factory, master_id)
    assert link["label"] == SOURCE_PAGE_LABEL and link["url"] == PUBLISHER


def test_a_redirected_link_shows_its_final_address():
    factory = _factory()
    master_id, _ = _seed(factory, records=[("furas", "https://furas.test/old", "REDIRECTED",
                                            {"link_final_url": "https://furas.test/new"})])
    assert _links(factory, master_id)["url"] == "https://furas.test/new"


def test_ok_is_preferred_over_redirected_and_blocked():
    factory = _factory()
    master_id, _ = _seed(factory, records=[
        ("furas", "https://furas.test/blocked", "BLOCKED_HERE", {}),
        ("ahda", "https://ahda.test/ok", "OK", {}),
    ])
    assert _links(factory, master_id)["url"] == "https://ahda.test/ok"


def test_a_stored_status_for_another_url_is_not_used():
    factory = _factory()
    master_id, _ = _seed(factory, records=[("furas", "https://furas.test/new-url", "DEAD", {})])
    with factory() as db:
        record = db.scalars(select(SourceOpportunity)).one()
        record.link_checked_url = "https://furas.test/old-url"
        record.link_strike_at = NOW - timedelta(days=5)
        db.commit()
    assert _links(factory, master_id)["url"] == "https://furas.test/new-url"


# ---------------------------------------------------------------- two-strike DEAD

def _check(factory, record_id, status, at):
    with factory() as db:
        record = db.get(SourceOpportunity, record_id)
        ls.apply_check(record, status, None, at)
        db.commit()


def test_one_404_never_hides_a_link():
    factory = _factory()
    master_id, (rid,) = _seed(factory, records=[("furas", "https://furas.test/opp/5", "OK", {})])
    _check(factory, rid, "DEAD", NOW)
    assert _links(factory, master_id)["url"] == "https://furas.test/opp/5"
    with factory() as db:
        assert db.get(SourceOpportunity, rid).link_status != "DEAD"


def test_a_second_404_less_than_24_hours_later_does_not_make_it_dead():
    factory = _factory()
    master_id, (rid,) = _seed(factory, records=[("furas", "https://furas.test/opp/6", "OK", {})])
    _check(factory, rid, "DEAD", NOW)
    _check(factory, rid, "DEAD", NOW + timedelta(hours=2))
    assert _links(factory, master_id)["url"] == "https://furas.test/opp/6"


def test_a_second_404_at_least_24_hours_later_makes_it_dead_and_hides_it():
    factory = _factory()
    master_id, (rid,) = _seed(factory, records=[("furas", "https://furas.test/opp/7", "OK", {})])
    _check(factory, rid, "DEAD", NOW)
    _check(factory, rid, "DEAD", NOW + timedelta(hours=25))
    with factory() as db:
        assert db.get(SourceOpportunity, rid).link_status == "DEAD"
    assert _links(factory, master_id)["url"] != "https://furas.test/opp/7"


def test_any_working_answer_clears_the_strike():
    factory = _factory()
    _master, (rid,) = _seed(factory, records=[("furas", "https://furas.test/opp/8", "OK", {})])
    _check(factory, rid, "DEAD", NOW)
    _check(factory, rid, "OK", NOW + timedelta(hours=1))
    with factory() as db:
        record = db.get(SourceOpportunity, rid)
        assert record.link_strike_at is None and record.link_status == "OK"


# ---------------------------------------------------------------- apply: audit, idempotent, sync refusal

def _result(record_id, status, url="https://furas.test/opp/9"):
    return {"master_id": 1, "title": "t", "source_key": "furas", "source_record_id": record_id, "url": url,
            "status": status, "final_url": None, "http_status": 200, "error": None}


def test_apply_writes_one_audit_summary_and_a_second_identical_run_changes_nothing():
    factory = _factory()
    _master, (rid,) = _seed(factory, records=[("furas", "https://furas.test/opp/9", None, {})])
    with factory() as db:
        first = ls.apply_results(db, [_result(rid, "OK")], now=NOW)
        db.commit()
    with factory() as db:
        second = ls.apply_results(db, [_result(rid, "OK")], now=NOW + timedelta(hours=1))
        db.commit()
        audits = db.scalars(select(AuditEvent).where(AuditEvent.event_type == ls.EVENT)).all()
    assert first["changed_records"] == 1
    assert second["changed_records"] == 0
    assert len(audits) == 1 and audits[0].after_json["changed_records"] == 1


def test_apply_refuses_while_a_sync_is_running():
    factory = _factory()
    _master, (rid,) = _seed(factory, records=[("furas", "https://furas.test/opp/10", None, {})], sync_state="RUNNING")
    with factory() as db:
        with pytest.raises(ls.SyncRunning):
            ls.apply_results(db, [_result(rid, "OK")], now=NOW)


# ---------------------------------------------------------------- export follows the same rule

def test_export_text_uses_the_same_opportunity_link():
    factory = _factory()
    master_id, _ = _seed(factory, records=[("ahda", "https://ahda.test/ok", "OK", {})])
    assert export_link_text(_links(factory, master_id)) == "https://ahda.test/ok"


# ---------------------------------------------------------------- weekly task guards

def test_weekly_task_is_disabled_by_default(monkeypatch):
    from app import tasks
    monkeypatch.delenv("LINK_CHECK_SCHEDULE_ENABLED", raising=False)
    assert tasks.run_weekly_link_check()["status"] == "DISABLED"


def test_weekly_task_never_runs_in_dev_mode(monkeypatch):
    from app import tasks
    monkeypatch.setenv("LINK_CHECK_SCHEDULE_ENABLED", "true")
    monkeypatch.setenv("SHARAKAT_WORKER_DISABLED", "dev-mode")
    assert tasks.run_weekly_link_check()["status"] == "DISABLED"
