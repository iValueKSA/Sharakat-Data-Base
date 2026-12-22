"""Sync jobs and a stop or crash: a stop ends only the jobs of the worker it stopped; a silent job is recovered after
the watch period; a live worker on the same machine is respected; a Redis lock is released only if it belongs to
the dead job; recovery is audited and safe to run twice; a start that must wait says so in plain words."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import sync_recovery
from app.models import Base, Source, SyncJob, SystemEvent
from sharakat_runtime import auto_migrate, procs
from sharakat_runtime import supervisor as supervisor_module

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 22, 5, 0, tzinfo=timezone.utc)
HOST = "repro-host"


@pytest.fixture(autouse=True)
def one_minute_heartbeat(monkeypatch):
    monkeypatch.setenv("SYNC_HEARTBEAT_SECONDS", "60")   # watch = 3 intervals = 180 s


def _factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(Source(source_key="invest-saudi", source_name_ar="x", organization_name="x", base_url="https://e.test",
                      opportunities_url="https://e.test", priority=1, polling_frequency_minutes=60, enabled=True,
                      extraction_method="t", notes="", missing_confirmation_threshold=3))
        db.commit()
    return factory


def _job(factory, *, worker_pid, beat, lock_id=None, state="RUNNING", host=HOST):
    with factory() as db:
        source = db.scalar(select(Source).where(Source.source_key == "invest-saudi"))
        job = SyncJob(source_id=source.id, started_at=beat, queued_at=beat, status=state, job_state=state,
                      heartbeat_at=beat, worker_id=f"{host}:{worker_pid}",
                      metrics_json={"lock_token": lock_id} if lock_id else {})
        db.add(job)
        db.commit()
        return job.id


def _beat(factory, job_id, when):
    with factory() as db:
        db.get(SyncJob, job_id).heartbeat_at = when
        db.commit()


def _state(factory, job_id):
    with factory() as db:
        job = db.get(SyncJob, job_id)
        return job.job_state, job.error_message


def _events(factory, event):
    with factory() as db:
        return db.scalars(select(SystemEvent).where(SystemEvent.event_type == event)).all()


class FakeRedis:
    """Behaves like the one compare-and-delete script the release uses."""

    def __init__(self, values=None):
        self.values = dict(values or {})

    def eval(self, script, numkeys, key, token):
        assert script == sync_recovery.RELEASE_IF_OWNER
        if self.values.get(key) == token:
            del self.values[key]
            return 1
        return 0


def _helper_for(factory, redis=None):
    """The runtime's helper, run in-process against the test database (same functions the command line calls)."""
    def helper(settings, args):
        with factory() as db:
            if args[0] == "snapshot":
                return {"jobs": sync_recovery.snapshot(db), "watch_seconds": sync_recovery.watch_seconds()}
            if args[0] == "recover":
                ended = sync_recovery.recover_silent_jobs(db, expected=json.loads(args[2]), now=NOW)
                db.commit()
                return {"ended": sync_recovery._release_all(redis, ended)}
            raise AssertionError(args)
    return helper


def _log():
    lines = []
    return lines, lines.append


def test_a_stop_ends_only_the_jobs_of_the_worker_it_stopped():
    factory = _factory()
    stopped = _job(factory, worker_pid=101, beat=NOW)
    live_service = _job(factory, worker_pid=999, beat=NOW)     # a separate worker on the same machine
    with factory() as db:
        ended = sync_recovery.interrupt_worker_jobs(db, host=HOST, pids=[101], now=NOW)
        db.commit()
    assert [item["job_id"] for item in ended] == [stopped]
    assert _state(factory, stopped)[0] == "ABANDONED"
    assert "INTERRUPTED_BY_STOP" in _state(factory, stopped)[1]
    assert _state(factory, live_service)[0] == "RUNNING"       # not this runtime's process: respected
    assert len(_events(factory, "SYNC_JOB_INTERRUPTED_BY_STOP")) == 1


def test_stop_then_immediate_start_does_not_wait_for_the_dead_job(monkeypatch):
    factory = _factory()
    job = _job(factory, worker_pid=101, beat=NOW, lock_id="job-lock-a")
    with factory() as db:
        sync_recovery.interrupt_worker_jobs(db, host=HOST, pids=[101], now=NOW)
        db.commit()
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active",
                        lambda settings: len(sync_recovery.snapshot(factory()) or {}))
    lines, log = _log()
    shown = []
    auto_migrate._wait_for_sync_jobs(None, log, wait_seconds=0, poll_seconds=0, sleep=lambda s: None,
                                     helper=_helper_for(factory), on_wait=lambda: shown.append("page") or (lambda: None),
                                     clock=lambda: 0.0)
    assert shown == []                                         # no page: nothing to wait for
    assert not any("waiting" in line for line in lines)
    assert _state(factory, job)[0] == "ABANDONED"


def test_a_crash_without_a_clean_stop_recovers_after_the_watch_period(monkeypatch):
    factory = _factory()
    job = _job(factory, worker_pid=555, beat=NOW)              # the worker died; its heartbeat stopped here
    helper = _helper_for(factory)
    watched, lines, log = {}, *_log()
    auto_migrate._watch_and_recover(None, log, watched, 0, helper)
    auto_migrate._watch_and_recover(None, log, watched, 179, helper)
    assert _state(factory, job)[0] == "RUNNING"                # still inside the watch period
    auto_migrate._watch_and_recover(None, log, watched, 180, helper)
    assert _state(factory, job)[0] == "ABANDONED"
    assert "NO_HEARTBEAT" in _state(factory, job)[1]
    assert len(_events(factory, "SYNC_JOB_RECOVERED_AT_START")) == 1
    assert any("recovered: 1" in line for line in lines)


def test_a_live_worker_service_on_the_same_machine_is_respected():
    factory = _factory()
    live = _job(factory, worker_pid=999, beat=NOW)
    helper = _helper_for(factory)
    watched, lines, log = {}, *_log()
    for tick in range(0, 600, 60):                             # ten minutes of advancing heartbeats
        _beat(factory, live, NOW + timedelta(seconds=tick))
        auto_migrate._watch_and_recover(None, log, watched, tick, helper)
    assert _state(factory, live)[0] == "RUNNING"
    assert _events(factory, "SYNC_JOB_RECOVERED_AT_START") == []


def test_a_lock_owned_by_another_job_is_never_removed():
    factory = _factory()
    _job(factory, worker_pid=555, beat=NOW, lock_id="job-lock-dead")
    redis = FakeRedis({"source-sync:1": "job-lock-other"})  # the lock now belongs to a different, live run
    helper = _helper_for(factory, redis)
    watched, _, log = {}, *_log()
    auto_migrate._watch_and_recover(None, log, watched, 0, helper)
    auto_migrate._watch_and_recover(None, log, watched, 180, helper)
    assert redis.values == {"source-sync:1": "job-lock-other"}


def test_the_lock_of_the_dead_job_is_released_when_its_token_matches():
    factory = _factory()
    _job(factory, worker_pid=555, beat=NOW, lock_id="job-lock-dead")
    redis = FakeRedis({"source-sync:1": "job-lock-dead"})
    helper = _helper_for(factory, redis)
    watched, _, log = {}, *_log()
    auto_migrate._watch_and_recover(None, log, watched, 0, helper)
    auto_migrate._watch_and_recover(None, log, watched, 180, helper)
    assert redis.values == {}


def test_a_job_without_a_stored_token_keeps_its_lock_until_it_expires():
    factory = _factory()
    _job(factory, worker_pid=101, beat=NOW)                    # started before tokens were stored
    with factory() as db:
        ended = sync_recovery.interrupt_worker_jobs(db, host=HOST, pids=[101], now=NOW)
        db.commit()
    assert ended[0]["token"] is None
    assert sync_recovery.release_lock(FakeRedis({"source-sync:1": "x"}), 1, None) is False
    assert sync_recovery.release_lock(None, 1, "x") is False


def test_recovery_is_audited_and_safe_to_run_twice():
    factory = _factory()
    _job(factory, worker_pid=101, beat=NOW, lock_id="job-lock-1")
    with factory() as db:
        first = sync_recovery.interrupt_worker_jobs(db, host=HOST, pids=[101], now=NOW)
        db.commit()
    with factory() as db:
        second = sync_recovery.interrupt_worker_jobs(db, host=HOST, pids=[101], now=NOW)
        db.commit()
    assert len(first) == 1 and second == []
    assert len(_events(factory, "SYNC_JOB_INTERRUPTED_BY_STOP")) == 1


def test_a_helper_that_cannot_run_keeps_the_plain_stop_message(monkeypatch):
    closed, shown = [], []
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 1)

    def broken_helper(settings, args):
        raise RuntimeError("database unreachable")
    # the clock: start at 0, the first check is inside the limit (the page opens), then the limit has passed
    ticks = iter([0.0, 0.0, 0.0, 1000.0, 1000.0, 1000.0])
    clock = lambda: next(ticks, 1000.0)   # noqa: E731
    with pytest.raises(auto_migrate.MigrationStop) as caught:
        auto_migrate._wait_for_sync_jobs(None, lambda m: None, wait_seconds=900, poll_seconds=0, sleep=lambda s: None,
                                         helper=broken_helper,
                                         on_wait=lambda: shown.append("page") or (lambda: closed.append(True)),
                                         clock=clock)
    assert str(caught.value) == auto_migrate.BUSY_STOP_MESSAGE
    assert shown == ["page"] and closed == [True]              # the waiting page is closed on every exit


def test_the_worker_jobs_are_not_ended_while_any_of_its_processes_is_alive(monkeypatch):
    calls = []
    monkeypatch.setattr(sync_jobs_module(), "interrupt_worker", lambda settings, pids, log=print: calls.append(pids))
    obj = supervisor_module.Supervisor.__new__(supervisor_module.Supervisor)
    obj.settings = None
    obj.log = lambda message: None
    monkeypatch.setattr(procs, "pid_alive", lambda pid: True)
    obj._end_worker_jobs([1, 2])
    assert calls == []
    monkeypatch.setattr(procs, "pid_alive", lambda pid: False)
    obj._end_worker_jobs([1, 2])
    assert calls == [[1, 2]]


def sync_jobs_module():
    from sharakat_runtime import sync_jobs
    return sync_jobs


def test_the_process_tree_of_the_worker_includes_the_worker_itself():
    assert os.getpid() in procs.descendant_pids(os.getpid())
    assert procs.descendant_pids(0) == []


def test_each_claimed_job_stores_the_token_of_the_lock_it_takes():
    text = (ROOT / "app/tasks.py").read_text(encoding="utf-8")
    assert '"metrics_json":{**(prior.metrics_json or {}),"lock_token":lock_token}' in text
