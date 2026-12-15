"""One ongoing alert per condition (app/alerts.py) and scripts/collapse_duplicate_alerts.py.

Owner decision 2026-12-09: the identity of an operational alert is (type, source_id, status, severity). A repeat
counts an occurrence on the open row, a recovery resolves it, and the collapse command never deletes a row.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import alerts
from app.models import AlertEvent, AuditEvent, Base, Source, SyncJob
from scripts import collapse_duplicate_alerts as cmd

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)


def _utc(value):
    """SQLite gives back naive datetimes; everything stored is UTC."""
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    with maker.begin() as db:
        for key in ("alahsa-opportunities", "modon"):
            db.add(Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://x.test",
                          opportunities_url="https://x.test/list", enabled=True, missing_confirmation_threshold=3))
    yield maker
    engine.dispose()


def _source(db, key="alahsa-opportunities") -> int:
    return db.scalar(select(Source.id).where(Source.source_key == key))


def _failure(job_id: int, consecutive: int = 3, status: str = "FAILED") -> dict:
    return {"source_key": "alahsa-opportunities", "status": status, "consecutive_failures": consecutive,
            "job_id": job_id}


# ---------------------------------------------------------------- identity and occurrences

def test_the_identity_is_the_condition_not_the_run():
    first = alerts.alert_fingerprint("SOURCE_FAILED", "HIGH", 3, _failure(791))
    again = alerts.alert_fingerprint("SOURCE_FAILED", "HIGH", 3, _failure(812, consecutive=9))
    assert first == again, "a later failing run of the same source is the same alert"
    assert first != alerts.alert_fingerprint("SOURCE_FAILED", "HIGH", 3, _failure(791, status="BLOCKED"))
    assert first != alerts.alert_fingerprint("SOURCE_FAILED", "CRITICAL", 3, _failure(791))
    assert first != alerts.alert_fingerprint("SOURCE_FAILED", "HIGH", 4, _failure(791))
    assert first != alerts.alert_fingerprint("SOURCE_WARNING", "HIGH", 3, _failure(791))


def test_a_repeated_failure_is_one_open_row_with_a_growing_occurrence_count(factory):
    with factory.begin() as db:
        source_id = _source(db)
        opened = alerts.record_alert(db, "SOURCE_FAILED", "HIGH", _failure(791), source_id, now=NOW)
        second = alerts.record_alert(db, "SOURCE_FAILED", "HIGH", _failure(812, consecutive=4), source_id,
                                     now=NOW + timedelta(hours=1))
        third = alerts.record_alert(db, "SOURCE_FAILED", "HIGH", _failure(830, consecutive=5), source_id,
                                    now=NOW + timedelta(hours=2))
    assert [opened["action"], second["action"], third["action"]] == ["opened", "occurrence", "occurrence"]
    with factory() as db:
        rows = db.scalars(select(AlertEvent)).all()
        assert len(rows) == 1 and rows[0].status == "OPEN"
        payload = rows[0].payload
        assert payload["occurrences"] == 3
        assert payload["first_seen_at"] == NOW.isoformat()
        assert payload["last_seen_at"] == (NOW + timedelta(hours=2)).isoformat()
        assert payload["latest"] == {"consecutive_failures": 5, "job_id": 830}      # newest run's facts, kept
        assert _utc(rows[0].created_at) == NOW, "created_at means 'became OPEN' and must not move on an occurrence"


def test_recovery_resolves_the_open_alerts_of_that_source_only(factory):
    with factory.begin() as db:
        source_id, other_id = _source(db), _source(db, "modon")
        alerts.record_alert(db, "SOURCE_FAILED", "HIGH", _failure(791), source_id, now=NOW)
        alerts.record_alert(db, "COLLECTION_INCOMPLETE", "WARNING",
                            {"source_key": "alahsa-opportunities", "status": "INCOMPLETE_COLLECTION_WARNING"},
                            source_id, now=NOW)
        alerts.record_alert(db, "SOURCE_FAILED", "HIGH", {"source_key": "modon", "status": "FAILED"}, other_id, now=NOW)
        alerts.record_alert(db, "DEADLINE_APPROACHING", "HIGH", {"opportunity_id": 5}, source_id, now=NOW)

        resolved = alerts.resolve_source_alerts_on_recovery(db, source_id, now=NOW + timedelta(hours=3))

    assert len(resolved) == 2
    with factory() as db:
        states = {(row.event_type, row.source_id): (row.status, (row.payload or {}).get("resolution_reason"))
                  for row in db.scalars(select(AlertEvent)).all()}
        assert states[("SOURCE_FAILED", 1)] == ("RESOLVED", "recovered")
        assert states[("COLLECTION_INCOMPLETE", 1)] == ("RESOLVED", "recovered")
        assert states[("SOURCE_FAILED", 2)][0] == "OPEN", "another source's alert is untouched"
        assert states[("DEADLINE_APPROACHING", 1)][0] == "OPEN", "a deadline alert is not a fetch failure"
        assert db.scalar(select(func.count()).select_from(AlertEvent)) == 4, "nothing is deleted"


def test_the_same_condition_coming_back_reopens_the_row_and_counts_as_new(factory):
    with factory.begin() as db:
        source_id = _source(db)
        alerts.record_alert(db, "SOURCE_FAILED", "HIGH", _failure(791), source_id, now=NOW)
        alerts.resolve_source_alerts_on_recovery(db, source_id, now=NOW + timedelta(hours=1))
        again = alerts.record_alert(db, "SOURCE_FAILED", "HIGH", _failure(900), source_id, now=NOW + timedelta(hours=2))
    assert again["action"] == "reopened"
    with factory() as db:
        row = db.scalar(select(AlertEvent))
        assert row.status == "OPEN" and row.resolved_at is None
        assert _utc(row.created_at) == NOW + timedelta(hours=2), "a reopen is new for the reader"
        assert row.payload["occurrences"] == 2 and row.payload["previous_resolution"] == "recovered"
        assert db.scalar(select(func.count()).select_from(AlertEvent)) == 1


# ---------------------------------------------------------------- the collapse command

def _legacy_duplicates(factory, count: int = 5) -> int:
    """The pre-2026-12-09 shape: one OPEN row per failing run, each with its own job id in the fingerprint."""
    with factory.begin() as db:
        source_id = _source(db)
        for index in range(count):
            db.add(AlertEvent(fingerprint=f"legacy-{index}", event_type="SOURCE_FAILED", severity="HIGH",
                              source_id=source_id, payload=_failure(700 + index), status="OPEN",
                              created_at=NOW + timedelta(hours=index)))
        db.add(AlertEvent(fingerprint="other", event_type="SOURCE_FAILED", severity="CRITICAL", source_id=source_id,
                          payload={"source_key": "alahsa-opportunities", "status": "NO_SUCCESSFUL_SYNC_24H"},
                          status="OPEN", created_at=NOW))
        return source_id


def test_dry_run_groups_by_condition_and_writes_nothing(factory):
    _legacy_duplicates(factory)
    result = cmd.run(apply=False, session_factory=factory)

    assert result["groups"] == 1 and result["open_rows_in_groups"] == 5 and result["would_resolve"] == 4
    assert result["by_group"][0]["event_type"] == "SOURCE_FAILED"
    assert result["by_group"][0]["status"] == "FAILED" and result["by_group"][0]["occurrences"] == 5
    assert result["counts_before"] == {"alert_rows_total": 6, "open": 6, "admin_badge_high_critical": 6}
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AlertEvent).where(AlertEvent.status == "OPEN")) == 6
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == 0


def test_apply_keeps_the_newest_open_resolves_the_rest_and_deletes_nothing(factory):
    _legacy_duplicates(factory)
    result = cmd.run(apply=True, session_factory=factory)

    assert result["applied"] == {"groups": 1, "kept": 1, "resolved": 4, "skipped": 0}
    assert result["counts_after"]["alert_rows_total"] == 6, "no row is ever deleted"
    assert result["counts_after"]["open"] == 2 and result["counts_after"]["admin_badge_high_critical"] == 2
    with factory() as db:
        kept = db.scalar(select(AlertEvent).where(AlertEvent.fingerprint == "legacy-4"))
        assert kept.status == "OPEN" and kept.payload["occurrences"] == 5
        assert kept.payload["first_seen_at"] == NOW.isoformat()
        assert kept.payload["collapsed_from"] == [1, 2, 3, 4]
        older = db.scalars(select(AlertEvent).where(AlertEvent.fingerprint.like("legacy-%"),
                                                    AlertEvent.id != kept.id)).all()
        assert {row.status for row in older} == {"RESOLVED"}
        assert {(row.payload or {}).get("resolution_reason") for row in older} == {"collapsed duplicate"}
        assert all(row.resolved_at is not None for row in older)
        audit = db.scalars(select(AuditEvent)).all()
        assert len(audit) == 1 and audit[0].request_metadata["rule_version"] == cmd.RULE_VERSION

    second = cmd.run(apply=True, session_factory=factory)
    assert second["groups"] == 0 and second["applied"]["resolved"] == 0, "idempotent"
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AlertEvent)) == 6
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == 1


def test_collapse_refuses_while_a_sync_is_running(factory):
    source_id = _legacy_duplicates(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=source_id, started_at=NOW, status="RUNNING", job_state="RUNNING", queued_at=NOW))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=True, session_factory=factory)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AlertEvent).where(AlertEvent.status == "OPEN")) == 6


def test_per_opportunity_alerts_are_never_collapsed_into_one(factory):
    """Two opportunity notifications are two facts, not one condition seen twice."""
    with factory.begin() as db:
        source_id = _source(db)
        for opportunity_id in range(1, 6):
            db.add(AlertEvent(fingerprint=f"opp-{opportunity_id}", event_type="OPPORTUNITY_UPDATED",
                              severity="INFO", source_id=source_id,
                              payload={"source_key": "alahsa-opportunities", "opportunity_id": opportunity_id},
                              status="OPEN", created_at=NOW + timedelta(minutes=opportunity_id)))
        for opportunity_id in range(1, 4):
            db.add(AlertEvent(fingerprint=f"dl-{opportunity_id}", event_type="DEADLINE_APPROACHING",
                              severity="HIGH", source_id=source_id,
                              payload={"source_key": "alahsa-opportunities", "opportunity_id": opportunity_id},
                              status="OPEN", created_at=NOW))
        db.add(AlertEvent(fingerprint="backup-1", event_type="BACKUP_SUCCEEDED", severity="INFO", source_id=None,
                          payload={"path": "a"}, status="OPEN", created_at=NOW))
        db.add(AlertEvent(fingerprint="backup-2", event_type="BACKUP_SUCCEEDED", severity="INFO", source_id=None,
                          payload={"path": "b"}, status="OPEN", created_at=NOW + timedelta(hours=1)))

    result = cmd.run(apply=True, session_factory=factory)

    assert result["groups"] == 0, "nothing here is a repeated source condition"
    assert result["left_alone"] == {"BACKUP_SUCCEEDED": 2, "DEADLINE_APPROACHING": 3, "OPPORTUNITY_UPDATED": 5}
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AlertEvent).where(AlertEvent.status == "OPEN")) == 10


def test_an_alert_that_names_one_entity_keeps_its_own_identity():
    """Routing a per-opportunity alert through record_alert must not merge two opportunities into one row."""
    first = alerts.alert_fingerprint("OPPORTUNITY_UPDATED", "INFO", 3, {"opportunity_id": 11})
    second = alerts.alert_fingerprint("OPPORTUNITY_UPDATED", "INFO", 3, {"opportunity_id": 12})
    assert first != second
    assert first != alerts.alert_fingerprint("OPPORTUNITY_UPDATED", "INFO", 3, {})
