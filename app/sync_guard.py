"""Keeps a sync from hanging the platform, on every entry path, even when the sync body blocks.

- run_guarded runs the sync body in its own thread with its own event loop, and starts a watchdog thread. The
  watchdog writes the heartbeat every SYNC_HEARTBEAT_SECONDS and enforces the wall-clock limit
  (SYNC_JOB_WALL_LIMIT_SECONDS). Neither depends on the event loop or on the sync's transaction, so a body that
  blocks the loop cannot stop them.
- At the limit the watchdog marks the job FAILED/TIMED_OUT, sets the cancellation flag that the body observes at
  its checkpoints (checkpoint()), and releases the serial turn. Python cannot kill a thread: a body blocked inside
  one call cannot stop until that call returns. Its late writes are refused by the job's compare-and-set. This is
  the documented limit of cooperative cancellation.
- Heartbeat and timeout-write failures are logged (sharakat.sync_guard), never swallowed silently.
- abandon_stale_jobs / mark_stale_jobs abandon RUNNING/RETRYING jobs whose heartbeat is stale (database only).
- The review step (autonomous_review_resolution.apply_ledger) counts only jobs with a fresh heartbeat as active.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text

from .models import Source, SyncJob, SystemEvent
from .sync_lifecycle import transition_sync_job
from .sync_serial import stale_after_seconds

logger = logging.getLogger("sharakat.sync_guard")
# Heartbeat beats are evidence: one INFO line per beat, on stderr (the supervisor writes it to api.log).
logger.setLevel(logging.INFO)
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger.addHandler(_handler)
    logger.propagate = False
ACTIVE_JOB_STATES = ("RUNNING", "RETRYING")
LOCK_WAIT = "5s"   # a heartbeat or a timeout write never waits longer than this for a row lock

_thread_state = threading.local()
_ACTIVE: set[str] = set()
_ACTIVE_LOCK = threading.Lock()


class SyncCancelled(RuntimeError):
    """The watchdog ended this sync at its wall-clock limit; the body stops at its next checkpoint."""


def checkpoint() -> None:
    """Called by the sync body between units of work. Raises SyncCancelled once the watchdog has ended the run."""
    event = getattr(_thread_state, "cancelled", None)
    if event is not None and event.is_set():
        raise SyncCancelled("sync ended by the wall-clock limit")


def is_active(source_key: str) -> bool:
    with _ACTIVE_LOCK:
        return source_key in _ACTIVE


def _utc(value):
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _short_lock_wait(db) -> None:
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'"))


def _heartbeat_select(source_id: int):
    """The running jobs of a source, locked without waiting: a row the sync body holds is skipped, not waited for.

    The next beat (one interval later) tries again. On PostgreSQL this is FOR UPDATE SKIP LOCKED.
    """
    return select(SyncJob).where(SyncJob.source_id == source_id, SyncJob.job_state == "RUNNING").with_for_update(
        skip_locked=True)


def touch_heartbeat(source_key: str, *, now: datetime | None = None) -> int:
    """Write the heartbeat of this source's running job. Returns the number of jobs touched.

    The heartbeat never contends with the sync body for the job row: a busy row is skipped and logged, and
    the beat is retried at the next interval.
    """
    from .database import SessionLocal
    now = now or datetime.now(timezone.utc)
    with SessionLocal() as db:
        source_id = db.scalar(select(Source.id).where(Source.source_key == source_key))
        if source_id is None:
            return 0
        jobs = db.scalars(_heartbeat_select(source_id)).all()
        if not jobs:
            busy = db.scalar(select(func.count(SyncJob.id)).where(
                SyncJob.source_id == source_id, SyncJob.job_state == "RUNNING"))
            if busy:
                logger.warning("heartbeat skipped source=%s: the job row is busy; the next beat retries", source_key)
            db.rollback()
            return 0
        for job in jobs:
            job.heartbeat_at = now
        db.commit()
        for job in jobs:
            logger.info("heartbeat job_id=%s source=%s beat_at=%s", job.id, source_key, now.isoformat())
        return len(jobs)


def mark_timed_out(source_key: str, *, limit_seconds: int, now: datetime | None = None) -> list[int]:
    """End the running job(s) of a source that exceeded the wall-clock limit. Returns the job ids ended."""
    from .database import SessionLocal
    now = now or datetime.now(timezone.utc)
    ended = []
    with SessionLocal() as db:
        _short_lock_wait(db)
        source_id = db.scalar(select(Source.id).where(Source.source_key == source_key))
        for job in db.scalars(select(SyncJob).where(SyncJob.source_id == source_id,
                                                    SyncJob.job_state.in_(ACTIVE_JOB_STATES))).all():
            if transition_sync_job(db, job, target_state="FAILED", target_status="FAILED", finished_at=now,
                                   allowed_from=set(ACTIVE_JOB_STATES),
                                   values={"error_message": f"TIMED_OUT: the sync exceeded the wall-clock limit of {limit_seconds} s"}):
                db.add(SystemEvent(event_type="SYNC_JOB_TIMED_OUT", created_at=now,
                                   payload={"job_id": job.id, "source_key": source_key, "limit_seconds": limit_seconds}))
                ended.append(job.id)
        db.commit()
    return ended


def _watchdog(source_key, *, limit, interval, stop, cancelled, settle, outcome, release_turn):
    """Own thread: heartbeat every interval; at the limit cancel, mark TIMED_OUT, release the turn. Never silent."""
    started = time.monotonic()
    deadline = started + limit
    next_beat = started + interval
    try:
        while not stop.is_set():
            now = time.monotonic()
            if now >= deadline:
                cancelled.set()
                outcome["timed_out"] = True
                for attempt in range(1, 13):
                    try:
                        mark_timed_out(source_key, limit_seconds=limit)
                        break
                    except Exception as error:  # noqa: BLE001 - logged; the turn is released regardless
                        logger.error("could not mark %s TIMED_OUT (attempt %d): %s: %s", source_key, attempt,
                                     type(error).__name__, str(error)[:200])
                        stop.wait(5)
                logger.warning("sync of %s reached the wall-clock limit of %s s; ended as TIMED_OUT", source_key, limit)
                return
            if now >= next_beat:
                try:
                    touch_heartbeat(source_key)
                except Exception as error:  # noqa: BLE001 - never silent
                    logger.error("heartbeat write failed for %s: %s: %s", source_key, type(error).__name__,
                                 str(error)[:200])
                next_beat = now + interval
            stop.wait(timeout=max(0.05, min(next_beat, deadline) - time.monotonic()))
    finally:
        release_turn()
        settle.set()


async def run_guarded(source_key: str, body, *, gate, limit: int, interval: int) -> dict:
    """Run one sync body under the watchdog. `body` is a zero-argument callable returning the sync coroutine.

    The body runs in its own thread with its own event loop; the watchdog runs in another thread. The serial turn
    (`gate`) is released by whichever finishes first, exactly once.
    """
    with _ACTIVE_LOCK:
        _ACTIVE.add(source_key)

    stop = threading.Event()
    cancelled = threading.Event()
    settle = threading.Event()
    outcome: dict = {"timed_out": False}

    def release_turn():
        gate.release_once()
        with _ACTIVE_LOCK:
            _ACTIVE.discard(source_key)

    def run_body():
        _thread_state.cancelled = cancelled
        try:
            outcome["value"] = asyncio.run(body())
        except BaseException as error:  # noqa: BLE001 - re-raised in the caller
            outcome["error"] = error
        finally:
            stop.set()
            release_turn()
            settle.set()

    body_thread = threading.Thread(target=run_body, name=f"sync-body-{source_key}", daemon=True)
    watchdog = threading.Thread(
        target=_watchdog, name=f"sync-watchdog-{source_key}", daemon=True,
        kwargs=dict(source_key=source_key, limit=limit, interval=max(1, interval), stop=stop, cancelled=cancelled,
                    settle=settle, outcome=outcome, release_turn=release_turn))
    body_thread.start()
    watchdog.start()
    await asyncio.to_thread(settle.wait)
    if outcome.get("timed_out") and "value" not in outcome:
        return {"status": "FAILED", "source_key": source_key, "error": "TIMED_OUT", "limit_seconds": limit}
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def abandon_stale_jobs(db, *, now: datetime | None = None, stale_after: int | None = None,
                       exclude_job_id: int | None = None) -> list[int]:
    """Abandon RUNNING/RETRYING jobs whose heartbeat is older than the threshold, using the caller's session.

    Database only, no worker inspection. The caller commits. Each abandonment is logged and recorded as an event.
    """
    now = now or datetime.now(timezone.utc)
    threshold = stale_after if stale_after is not None else stale_after_seconds()
    cutoff = now - timedelta(seconds=threshold)
    abandoned = []
    for job in db.scalars(select(SyncJob).where(SyncJob.job_state.in_(ACTIVE_JOB_STATES))).all():
        if exclude_job_id is not None and job.id == exclude_job_id:
            continue
        last = _utc(job.heartbeat_at or job.started_at)
        if last is not None and last >= cutoff:
            continue
        silent_for = int((now - last).total_seconds()) if last else None
        if transition_sync_job(db, job, target_state="ABANDONED", target_status="ABANDONED", finished_at=now,
                               allowed_from=set(ACTIVE_JOB_STATES),
                               values={"error_message": f"STALE_HEARTBEAT: no heartbeat for {silent_for} s; abandoned without worker inspection"}):
            db.add(SystemEvent(event_type="SYNC_JOB_STALE_ABANDONED", created_at=now,
                               payload={"job_id": job.id, "source_id": job.source_id, "silent_seconds": silent_for}))
            logger.warning("sync job %s abandoned: no heartbeat for %s s", job.id, silent_for)
            abandoned.append(job.id)
    return abandoned


def mark_stale_jobs(*, now: datetime | None = None, stale_after: int | None = None) -> list[int]:
    """Abandon stale jobs in their own session (operator command, scheduled recovery, API startup, sync entry)."""
    from .database import SessionLocal
    with SessionLocal() as db:
        abandoned = abandon_stale_jobs(db, now=now, stale_after=stale_after)
        db.commit()
    return abandoned


def fresh_active_jobs(db, *, exclude_job_id: int | None = None, now: datetime | None = None,
                      stale_after: int | None = None) -> int:
    """How many other jobs are actively writing (RUNNING/RETRYING with a fresh heartbeat)."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=stale_after if stale_after is not None else stale_after_seconds())
    rows = db.scalars(select(SyncJob).where(SyncJob.job_state.in_(ACTIVE_JOB_STATES))).all()
    count = 0
    for job in rows:
        if exclude_job_id is not None and job.id == exclude_job_id:
            continue
        last = _utc(job.heartbeat_at or job.started_at)
        if last is not None and last >= cutoff:
            count += 1
    return count


def main(argv=None) -> int:
    import argparse
    import json
    parser = argparse.ArgumentParser(prog="python -m app.sync_guard")
    parser.add_argument("--recover", action="store_true", help="abandon stale jobs (database only)")
    args = parser.parse_args(argv)
    if args.recover:
        print(json.dumps({"abandoned_job_ids": mark_stale_jobs()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
