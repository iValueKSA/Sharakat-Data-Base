"""A sync cannot hang the platform: explicit HTTP timeouts, a wall-clock limit that releases the serial turn, heartbeats,
stale-job recovery without worker inspection, and a review step that ignores stale jobs."""
from __future__ import annotations

import asyncio
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app import sync_guard, sync_serial
from app.models import Base, Source, SyncJob

ROOT = Path(__file__).resolve().parents[1]


def _factory():
    from sqlalchemy.pool import StaticPool
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(Source(source_key="invest-saudi", source_name_ar="x", organization_name="x", base_url="https://e.test",
                      opportunities_url="https://e.test", priority=1, polling_frequency_minutes=60, enabled=True,
                      extraction_method="t", notes="", missing_confirmation_threshold=3))
        db.commit()
    return factory


def _job(factory, *, state, heartbeat):
    with factory() as db:
        source = db.scalar(select(Source).where(Source.source_key == "invest-saudi"))
        job = SyncJob(source_id=source.id, started_at=heartbeat, queued_at=heartbeat, status=state, job_state=state,
                      heartbeat_at=heartbeat)
        db.add(job)
        db.commit()
        return job.id


# ---------------------------------------------------------------- explicit HTTP timeouts
def test_every_sync_http_client_uses_the_shared_bounded_timeout():
    from app.http_timeouts import SOURCE_HTTP_TIMEOUT, URLLIB_TIMEOUT_SECONDS
    assert SOURCE_HTTP_TIMEOUT.connect == 15 and SOURCE_HTTP_TIMEOUT.read == 35
    assert SOURCE_HTTP_TIMEOUT.write == 30 and SOURCE_HTTP_TIMEOUT.pool == 30
    service = (ROOT / "app" / "service.py").read_text(encoding="utf-8")
    assert "httpx.Timeout(35" not in service and service.count("SOURCE_HTTP_TIMEOUT") >= 3
    assert URLLIB_TIMEOUT_SECONDS == 35
    assert "timeout=90" not in (ROOT / "app" / "furas_listing.py").read_text(encoding="utf-8")


def test_a_request_that_never_answers_fails_within_the_read_timeout():
    """A real TCP peer that accepts the connection and never sends a byte: the client gives up at the read timeout."""
    import socket
    import threading
    from app.http_timeouts import SOURCE_HTTP_TIMEOUT

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = listener.getsockname()[1]
    held = []

    def accept_and_stay_silent():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            held.append(conn)          # never answer, never close

    threading.Thread(target=accept_and_stay_silent, daemon=True).start()
    try:
        # the production shape, shortened for the test: same bounded read/connect behaviour
        timeout = httpx.Timeout(1.0, connect=1.0, write=1.0, pool=1.0)
        started = __import__("time").monotonic()
        with httpx.Client(timeout=timeout) as client:
            with pytest.raises(httpx.TimeoutException):
                client.get(f"http://127.0.0.1:{port}/")
        assert __import__("time").monotonic() - started < 10
    finally:
        listener.close()
        for conn in held:
            conn.close()
    assert SOURCE_HTTP_TIMEOUT.read == 35                   # the production value stays bounded


# ---------------------------------------------------------------- wall-clock limit releases the turn
def test_a_hanging_sync_ends_by_the_wall_clock_limit_and_releases_the_turn(monkeypatch):
    from app import service
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "1")
    factory = _factory()
    import app.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    job_id = _job(factory, state="RUNNING", heartbeat=datetime.now(timezone.utc))

    async def hanging_sync(source_key, *args, **kwargs):
        await asyncio.sleep(10_000)          # an adapter that never answers

    calls = []

    async def fast_sync(source_key, *args, **kwargs):
        calls.append(source_key)
        return {"status": "OK", "source_key": source_key}

    monkeypatch.setattr(service, "_sync_source_unlocked", hanging_sync)
    result = asyncio.run(service.sync_source("invest-saudi"))
    assert result["status"] == "FAILED" and result["error"] == "TIMED_OUT"
    with factory() as db:
        job = db.get(SyncJob, job_id)
        assert job.job_state == "FAILED" and job.status == "FAILED"
        assert job.error_message.startswith("TIMED_OUT")
        assert job.finished_at is not None

    # the serial turn was released: the next sync gets it at once
    monkeypatch.setattr(service, "_sync_source_unlocked", fast_sync)
    assert asyncio.run(service.sync_source("invest-saudi"))["status"] == "OK"
    assert calls == ["invest-saudi"]


def test_serial_key_expiry_is_aligned_with_the_wall_clock_limit(monkeypatch):
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "1200")
    assert sync_serial._expiry_seconds() == 1200 + 120
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "60")
    assert sync_serial._expiry_seconds() == 60 + 120


# ---------------------------------------------------------------- heartbeats and stale jobs
def test_a_heartbeat_is_written_for_the_running_job(monkeypatch):
    import app.database as database
    factory = _factory()
    monkeypatch.setattr(database, "SessionLocal", factory)
    job_id = _job(factory, state="RUNNING", heartbeat=datetime(2026, 1, 1, tzinfo=timezone.utc))
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    assert sync_guard.touch_heartbeat("invest-saudi", now=now) == 1
    with factory() as db:
        assert db.get(SyncJob, job_id).heartbeat_at.replace(tzinfo=timezone.utc) == now


def test_a_killed_job_becomes_stale_and_stops_blocking_others(monkeypatch):
    import app.database as database
    factory = _factory()
    monkeypatch.setattr(database, "SessionLocal", factory)
    now = datetime(2026, 12, 2, 23, 30, tzinfo=timezone.utc)
    stale_id = _job(factory, state="RUNNING", heartbeat=now - timedelta(hours=4))     # the job 705 case
    fresh_id = _job(factory, state="RUNNING", heartbeat=now - timedelta(seconds=30))
    abandoned = sync_guard.mark_stale_jobs(now=now, stale_after=900)
    assert abandoned == [stale_id]
    with factory() as db:
        stale = db.get(SyncJob, stale_id)
        assert stale.job_state == "ABANDONED" and "STALE_HEARTBEAT" in stale.error_message
        assert db.get(SyncJob, fresh_id).job_state == "RUNNING"       # a live job is never touched


def test_mark_timed_out_ends_only_the_active_job_of_that_source(monkeypatch):
    import app.database as database
    factory = _factory()
    monkeypatch.setattr(database, "SessionLocal", factory)
    now = datetime.now(timezone.utc)
    job_id = _job(factory, state="RUNNING", heartbeat=now)
    assert sync_guard.mark_timed_out("invest-saudi", limit_seconds=1200, now=now) == [job_id]
    with factory() as db:
        assert db.get(SyncJob, job_id).job_state == "FAILED"


def test_recovery_needs_no_worker_inspection(monkeypatch):
    """The recovery task runs the database pass before any broker inspection, so a silent broker cannot stop it."""
    src = (ROOT / "app" / "tasks.py").read_text(encoding="utf-8")
    body = src[src.index("def recover_stale_jobs():"):]
    assert body.index("mark_stale_jobs()") < body.index("control.inspect(")


# ---------------------------------------------------------------- the review step
def test_review_step_proceeds_when_the_only_other_job_is_stale(monkeypatch):
    from app.autonomous_review_resolution import apply_ledger
    factory = _factory()
    now = datetime.now(timezone.utc)
    with factory() as db:
        source = db.scalar(select(Source).where(Source.source_key == "invest-saudi"))
        own = SyncJob(source_id=source.id, started_at=now, queued_at=now, status="RUNNING", job_state="RUNNING", heartbeat_at=now)
        stale = SyncJob(source_id=source.id, started_at=now - timedelta(hours=3), queued_at=now, status="RUNNING",
                        job_state="RUNNING", heartbeat_at=now - timedelta(hours=3))
        db.add_all([own, stale])
        db.commit()
        own_id = own.id
        assert apply_ledger(db, [], expected_versions={}, allow_active_job_id=own_id, commit=False)["resolved"] == 0


def test_review_step_still_refuses_while_another_job_is_writing():
    from app.autonomous_review_resolution import apply_ledger
    factory = _factory()
    now = datetime.now(timezone.utc)
    with factory() as db:
        source = db.scalar(select(Source).where(Source.source_key == "invest-saudi"))
        own = SyncJob(source_id=source.id, started_at=now, queued_at=now, status="RUNNING", job_state="RUNNING", heartbeat_at=now)
        other = SyncJob(source_id=source.id, started_at=now, queued_at=now, status="RUNNING", job_state="RUNNING", heartbeat_at=now)
        db.add_all([own, other])
        db.commit()
        own_id = own.id
        with pytest.raises(RuntimeError, match="Natural source synchronization is active"):
            apply_ledger(db, [], expected_versions={}, allow_active_job_id=own_id, commit=False)


def test_the_runtime_has_an_operator_command_for_stale_jobs():
    cli = (ROOT / "sharakat_runtime" / "cli.py").read_text(encoding="utf-8")
    assert "recover-stale-jobs" in cli and "app.sync_guard" in cli and "--recover" in cli
    assert re.search(r"SYNC_JOB_WALL_LIMIT_SECONDS", (ROOT / "app" / "sync_serial.py").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- self-healing on every path (suspended processes)
def _as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def test_a_frozen_job_is_abandoned_by_the_next_sync_attempt_and_does_not_block_it(monkeypatch):
    """A suspended or dead process leaves a RUNNING job with a frozen heartbeat; the next sync attempt abandons it."""
    from app import service
    import app.database as database
    monkeypatch.delenv("REDIS_URL", raising=False)
    factory = _factory()
    monkeypatch.setattr(database, "SessionLocal", factory)
    frozen = _job(factory, state="RUNNING", heartbeat=datetime.now(timezone.utc) - timedelta(hours=1))

    async def fast_sync(source_key, *args, **kwargs):
        return {"status": "OK", "source_key": source_key}

    monkeypatch.setattr(service, "_sync_source_unlocked", fast_sync)
    assert asyncio.run(service.sync_source("invest-saudi"))["status"] == "OK"
    with factory() as db:
        assert db.get(SyncJob, frozen).job_state == "ABANDONED"


def test_the_review_step_abandons_a_frozen_job_before_counting(monkeypatch):
    from app.autonomous_review_resolution import apply_ledger
    factory = _factory()
    now = datetime.now(timezone.utc)
    with factory() as db:
        source = db.scalar(select(Source).where(Source.source_key == "invest-saudi"))
        frozen = SyncJob(source_id=source.id, started_at=now - timedelta(hours=2), queued_at=now, status="RUNNING",
                         job_state="RUNNING", heartbeat_at=now - timedelta(hours=2))
        own = SyncJob(source_id=source.id, started_at=now, queued_at=now, status="RUNNING", job_state="RUNNING", heartbeat_at=now)
        db.add_all([frozen, own])
        db.commit()
        frozen_id, own_id = frozen.id, own.id
        assert apply_ledger(db, [], expected_versions={}, allow_active_job_id=own_id, commit=False)["resolved"] == 0
        assert db.get(SyncJob, frozen_id).job_state == "ABANDONED"
        assert db.get(SyncJob, own_id).job_state == "RUNNING"


def test_the_api_startup_runs_the_stale_sweep():
    src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    body = src[src.index("async def lifespan(app:FastAPI):"):]
    body = body[:body.index("    yield")]
    assert "mark_stale_jobs" in body


@pytest.mark.parametrize("entry", ["service", "worker_task", "admin_route"])
def test_a_sync_started_through_each_entry_point_writes_heartbeats(monkeypatch, entry):
    from app import service
    import app.database as database
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("SYNC_HEARTBEAT_SECONDS", "1")
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "30")
    monkeypatch.setenv("ENVIRONMENT", "development")
    factory = _factory()
    monkeypatch.setattr(database, "SessionLocal", factory)
    start = datetime.now(timezone.utc)
    job_id = _job(factory, state="RUNNING", heartbeat=start)

    async def slow_sync(source_key, *args, **kwargs):
        await asyncio.sleep(2.5)
        return {"status": "OK", "source_key": source_key}

    monkeypatch.setattr(service, "_sync_source_unlocked", slow_sync)
    if entry == "service":
        run = lambda: asyncio.run(service.sync_source("invest-saudi"))
    elif entry == "worker_task":
        import app.tasks as tasks

        class _NoRedis:                       # the worker's own Redis locks are not under test here
            def exists(self, *a, **k): return 0
            def get(self, *a, **k): return None
            def set(self, *a, **k): return True
            def delete(self, *a, **k): return 1
            def eval(self, *a, **k): return 0

        monkeypatch.setattr(tasks, "SessionLocal", factory)
        monkeypatch.setattr(tasks, "redis_client", lambda: _NoRedis())
        run = lambda: tasks.sync_source_task("invest-saudi", "manual", None, None, None)
    else:
        import app.main as main
        monkeypatch.setattr(main, "admin_auth", lambda token: None)
        run = lambda: asyncio.run(main.trigger_sync("invest-saudi", x_admin_token=None))
    run()
    with factory() as db:
        assert _as_utc(db.get(SyncJob, job_id).heartbeat_at) > start


def test_the_wall_clock_limit_ends_a_sync_that_keeps_heartbeating_but_never_finishes(monkeypatch):
    from app import service
    import app.database as database
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("SYNC_HEARTBEAT_SECONDS", "1")
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "2")
    factory = _factory()
    monkeypatch.setattr(database, "SessionLocal", factory)
    start = datetime.now(timezone.utc)
    job_id = _job(factory, state="RUNNING", heartbeat=start)

    async def never_finishes(source_key, *args, **kwargs):
        while True:
            await asyncio.sleep(0.2)

    monkeypatch.setattr(service, "_sync_source_unlocked", never_finishes)
    result = asyncio.run(service.sync_source("invest-saudi"))
    assert result["error"] == "TIMED_OUT"
    with factory() as db:
        job = db.get(SyncJob, job_id)
        assert job.job_state == "FAILED"
        assert _as_utc(job.heartbeat_at) > start          # it was heartbeating right up to the limit


# ---------------------------------------------------------------- the body blocks the event loop (real load)
def _file_factory(tmp_path):
    """A file database: the watchdog thread and the test thread may both use it (an in-memory one is per thread)."""
    engine = create_engine(f"sqlite:///{tmp_path / 'sync.db'}", connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(Source(source_key="invest-saudi", source_name_ar="x", organization_name="x", base_url="https://e.test",
                      opportunities_url="https://e.test", priority=1, polling_frequency_minutes=60, enabled=True,
                      extraction_method="t", notes="", missing_confirmation_threshold=3))
        db.commit()
    return factory


def test_heartbeats_keep_advancing_while_the_sync_body_blocks_the_event_loop(monkeypatch, tmp_path):
    """The live-proof failure: synchronous work inside the sync body starved the loop-bound heartbeat."""
    from app import service
    import app.database as database
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("SYNC_HEARTBEAT_SECONDS", "1")
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "30")
    factory = _file_factory(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", factory)
    start = datetime.now(timezone.utc)
    job_id = _job(factory, state="RUNNING", heartbeat=start)

    async def blocking_body(source_key, *args, **kwargs):
        import time as _t
        _t.sleep(3.5)                       # the event loop is blocked for 3.5 s
        return {"status": "OK", "source_key": source_key}

    monkeypatch.setattr(service, "_sync_source_unlocked", blocking_body)
    assert asyncio.run(service.sync_source("invest-saudi"))["status"] == "OK"
    with factory() as db:
        assert (_as_utc(db.get(SyncJob, job_id).heartbeat_at) - start).total_seconds() >= 2.0


def test_the_watchdog_fires_at_the_limit_even_when_the_body_blocks(monkeypatch, tmp_path):
    """No timing bound: the body waits on an event the test controls, so it can only end through the watchdog.
    The result must be TIMED_OUT while the body is still blocked (the body never got to finish)."""
    from app import service
    import app.database as database
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("SYNC_HEARTBEAT_SECONDS", "1")
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "1")
    factory = _file_factory(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", factory)
    job_id = _job(factory, state="RUNNING", heartbeat=datetime.now(timezone.utc))
    release = threading.Event()
    body_finished = threading.Event()

    async def blocking_body(source_key, *args, **kwargs):
        release.wait(timeout=60)           # blocks the body's event loop until the test releases it
        body_finished.set()
        return {"status": "OK", "source_key": source_key}

    monkeypatch.setattr(service, "_sync_source_unlocked", blocking_body)
    try:
        result = asyncio.run(asyncio.wait_for(service.sync_source("invest-saudi"), timeout=60))
        assert result["error"] == "TIMED_OUT"
        assert not body_finished.is_set()   # the watchdog ended it, not the body
    finally:
        release.set()
    with factory() as db:
        job = db.get(SyncJob, job_id)
        assert job.job_state == "FAILED" and job.error_message.startswith("TIMED_OUT")


def test_the_watchdog_releases_the_serial_turn_while_the_body_is_still_blocked(monkeypatch, tmp_path):
    """No timing bound: the first body stays blocked on an event for the whole test. The second sync must still get the
    serial turn (the 60 s ceiling only stops a real hang from stalling the run)."""
    from app import service
    import app.database as database
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("SYNC_HEARTBEAT_SECONDS", "1")
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "1")
    factory = _file_factory(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", factory)
    release = threading.Event()

    async def blocking_body(source_key, *args, **kwargs):
        release.wait(timeout=60)           # the first body stays blocked for the whole test
        return {"status": "OK", "source_key": source_key}

    monkeypatch.setattr(service, "_sync_source_unlocked", blocking_body)
    try:
        assert asyncio.run(asyncio.wait_for(service.sync_source("invest-saudi"), timeout=60))["error"] == "TIMED_OUT"

        async def fast_sync(source_key, *args, **kwargs):
            return {"status": "OK", "source_key": source_key}

        monkeypatch.setattr(service, "_sync_source_unlocked", fast_sync)
        assert asyncio.run(asyncio.wait_for(service.sync_source("invest-saudi"), timeout=60))["status"] == "OK"
        assert not release.is_set()         # the first body was still blocked when the turn was taken again
        assert not sync_guard.is_active("invest-saudi")
    finally:
        release.set()


def test_a_heartbeat_failure_is_logged_not_silent(monkeypatch, tmp_path, caplog):
    from app import service
    import app.database as database
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("SYNC_HEARTBEAT_SECONDS", "1")
    monkeypatch.setenv("SYNC_JOB_WALL_LIMIT_SECONDS", "30")
    factory = _file_factory(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", factory)
    _job(factory, state="RUNNING", heartbeat=datetime.now(timezone.utc))

    def broken_heartbeat(source_key, **kwargs):
        raise RuntimeError("heartbeat store unavailable")

    monkeypatch.setattr(sync_guard, "touch_heartbeat", broken_heartbeat)

    async def slow_sync(source_key, *args, **kwargs):
        import time as _t
        _t.sleep(2.5)
        return {"status": "OK", "source_key": source_key}

    monkeypatch.setattr(service, "_sync_source_unlocked", slow_sync)
    with caplog.at_level("ERROR", logger="sharakat.sync_guard"):
        assert asyncio.run(service.sync_source("invest-saudi"))["status"] == "OK"
    assert any("heartbeat write failed" in record.getMessage() for record in caplog.records)


def test_every_heartbeat_beat_leaves_one_info_line_with_the_job_id(monkeypatch, tmp_path, caplog):
    import app.database as database
    factory = _file_factory(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", factory)
    job_id = _job(factory, state="RUNNING", heartbeat=datetime.now(timezone.utc))
    with caplog.at_level("INFO", logger="sharakat.sync_guard"):
        assert sync_guard.touch_heartbeat("invest-saudi") == 1
        assert sync_guard.touch_heartbeat("invest-saudi") == 1
    lines = [r.getMessage() for r in caplog.records if "heartbeat job_id=" in r.getMessage()]
    assert len(lines) == 2
    assert all(f"heartbeat job_id={job_id} source=invest-saudi" in line for line in lines)
