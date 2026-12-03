"""Keeps a sync from hanging the platform: heartbeats, a wall-clock limit, and stale-job recovery without workers.

- A running job writes its heartbeat every SYNC_HEARTBEAT_SECONDS (with_heartbeat, around the sync body).
- A job whose heartbeat is older than SYNC_STALE_AFTER_SECONDS is stale. mark_stale_jobs abandons stale jobs using
  only the database: it does not need worker inspection, which does not answer when the broker's broadcast channel
  is unavailable. The scheduled recovery calls it when inspection is unavailable, and an operator can run it on the
  machine: `python -m sharakat_runtime recover-stale-jobs`.
- A job that exceeds the wall-clock limit is ended as FAILED with error "TIMED_OUT" (mark_timed_out). Its
  uncommitted work is rolled back when the sync is cancelled; work committed earlier (job creation, checkpoints) stays.
- The review step (autonomous_review_resolution.apply_ledger) counts only jobs with a fresh heartbeat as active.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .models import Source, SyncJob, SystemEvent
from .sync_lifecycle import transition_sync_job
from .sync_serial import heartbeat_seconds, stale_after_seconds, wall_limit_seconds

logger = logging.getLogger("sharakat.sync_guard")
ACTIVE_JOB_STATES = ("RUNNING", "RETRYING")


def _utc(value):
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def touch_heartbeat(source_key: str, *, now: datetime | None = None) -> int:
    """Write the heartbeat of this source's running job. Returns the number of jobs touched."""
    from .database import SessionLocal
    now = now or datetime.now(timezone.utc)
    with SessionLocal() as db:
        source_id = db.scalar(select(Source.id).where(Source.source_key == source_key))
        if source_id is None:
            return 0
        jobs = db.scalars(select(SyncJob).where(SyncJob.source_id == source_id, SyncJob.job_state == "RUNNING")).all()
        for job in jobs:
            job.heartbeat_at = now
        db.commit()
        return len(jobs)


async def _beat(source_key: str, stop: asyncio.Event) -> None:
    interval = max(1, heartbeat_seconds())
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
            return
        except asyncio.TimeoutError:
            await asyncio.to_thread(touch_heartbeat, source_key)


async def with_heartbeat(source_key: str, coro):
    """Run the sync body while its heartbeat is written in the background."""
    stop = asyncio.Event()
    beat = asyncio.create_task(_beat(source_key, stop))
    try:
        return await coro
    finally:
        stop.set()
        beat.cancel()


def mark_timed_out(source_key: str, *, limit_seconds: int | None = None, now: datetime | None = None) -> list[int]:
    """End the running job(s) of a source that exceeded the wall-clock limit. Returns the job ids ended."""
    from .database import SessionLocal
    now = now or datetime.now(timezone.utc)
    limit = limit_seconds if limit_seconds is not None else wall_limit_seconds()
    ended = []
    with SessionLocal() as db:
        source_id = db.scalar(select(Source.id).where(Source.source_key == source_key))
        for job in db.scalars(select(SyncJob).where(SyncJob.source_id == source_id, SyncJob.job_state.in_(ACTIVE_JOB_STATES))).all():
            if transition_sync_job(db, job, target_state="FAILED", target_status="FAILED", finished_at=now,
                                   allowed_from=set(ACTIVE_JOB_STATES),
                                   values={"error_message": f"TIMED_OUT: the sync exceeded the wall-clock limit of {limit} s"}):
                db.add(SystemEvent(event_type="SYNC_JOB_TIMED_OUT", created_at=now,
                                   payload={"job_id": job.id, "source_key": source_key, "limit_seconds": limit}))
                ended.append(job.id)
        db.commit()
    return ended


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
