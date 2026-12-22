"""Sync jobs left behind when their worker stops or crashes, and the Redis lock that belongs to them.

Two ways a job is recovered, and no others:
(a) the runtime stopped its own worker and confirmed that its whole process tree is gone: the jobs whose worker_id
    names one of those processes are marked interrupted at once;
(b) the job's heartbeat has not advanced while it was watched for WATCH_INTERVALS heartbeat intervals (the
    runtime observes it at the start, before the sync-busy check). A live worker keeps advancing its heartbeat,
    so it is respected, on this machine or elsewhere.
A machine name alone never makes a job dead: a separate worker service on the same server keeps its jobs.

The per-source Redis lock (source-sync:<source id>) is released only if it still holds the token stored in the
job (metrics_json["lock_token"]). It is compare-and-delete in one Redis call, so another job's lock is never removed.
Every recovery is audited (SystemEvent) and idempotent: a job already ended is skipped, a second run changes nothing.

Command line (used by the runtime; prints one JSON line):
    python -m app.sync_recovery snapshot
    python -m app.sync_recovery interrupt-worker --host <name> --pids 1,2,3
    python -m app.sync_recovery recover --expect '{"12": "<heartbeat>"}'
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
from datetime import datetime, timezone

from sqlalchemy import select

from .models import SyncJob, SystemEvent
from .sync_lifecycle import transition_sync_job
from .sync_serial import heartbeat_seconds

ACTIVE_STATES = ("RUNNING", "RETRYING")
WATCH_INTERVALS = 3                       # a silent heartbeat for this many intervals means the worker is gone
LOCK_PREFIX = "source-sync:"
RELEASE_IF_OWNER = ("if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) "
                    "else return 0 end")
INTERRUPTED = "INTERRUPTED_BY_STOP: the worker was stopped during this run; the source runs again on its schedule"
SILENT = "NO_HEARTBEAT: the worker stopped sending heartbeats; recovered at start; the source runs again on its schedule"


def watch_seconds() -> int:
    return WATCH_INTERVALS * heartbeat_seconds()


def beat_of(job: SyncJob) -> str | None:
    value = job.heartbeat_at or job.started_at
    return value.isoformat() if value else None


def snapshot(db) -> dict[str, str | None]:
    """Heartbeat of every active job, keyed by job id (text, so it survives a JSON round trip)."""
    rows = db.scalars(select(SyncJob).where(SyncJob.job_state.in_(ACTIVE_STATES))).all()
    return {str(job.id): beat_of(job) for job in rows}


def _end(db, job: SyncJob, *, reason: str, event: str, now: datetime, extra: dict) -> dict | None:
    token = (job.metrics_json or {}).get("lock_token")
    if not transition_sync_job(db, job, target_state="ABANDONED", target_status="ABANDONED", finished_at=now,
                               allowed_from=set(ACTIVE_STATES), values={"error_message": reason}):
        return None
    db.add(SystemEvent(event_type=event, created_at=now,
                       payload={"job_id": job.id, "source_id": job.source_id, "lock_token_known": bool(token), **extra}))
    return {"job_id": job.id, "source_id": job.source_id, "token": token}


def interrupt_worker_jobs(db, *, host: str, pids: list[int], now: datetime | None = None) -> list[dict]:
    """Rule (a). Ends the active jobs whose worker_id is one of the given processes on this host.

    Returns the ended jobs with the lock token each carried; the caller releases the locks after the commit.
    """
    now = now or datetime.now(timezone.utc)
    wanted = {f"{host}:{pid}" for pid in pids}
    ended = []
    for job in db.scalars(select(SyncJob).where(SyncJob.job_state.in_(ACTIVE_STATES))).all():
        if job.worker_id in wanted:
            done = _end(db, job, reason=INTERRUPTED, event="SYNC_JOB_INTERRUPTED_BY_STOP", now=now,
                        extra={"worker_id": job.worker_id})
            if done:
                ended.append(done)
    return ended


def recover_silent_jobs(db, *, expected: dict[str, str | None], now: datetime | None = None) -> list[dict]:
    """Rule (b). `expected` holds the heartbeat each job showed when it was first watched. A job is ended only if
    its heartbeat is still exactly that value: any beat since then means the worker is alive, so it is respected."""
    now = now or datetime.now(timezone.utc)
    ended = []
    for job in db.scalars(select(SyncJob).where(SyncJob.job_state.in_(ACTIVE_STATES))).all():
        key = str(job.id)
        if key in expected and expected[key] == beat_of(job):
            done = _end(db, job, reason=SILENT, event="SYNC_JOB_RECOVERED_AT_START", now=now,
                        extra={"heartbeat_seen": expected[key]})
            if done:
                ended.append(done)
    return ended


def release_lock(redis, source_id: int, token: str | None) -> bool:
    """Deletes the source's lock only if it still holds this job's token. Never another job's lock."""
    if not token or redis is None:
        return False
    return bool(redis.eval(RELEASE_IF_OWNER, 1, f"{LOCK_PREFIX}{source_id}", token))


def _release_all(redis, ended: list[dict]) -> list[dict]:
    results = []
    for item in ended:
        try:
            released = release_lock(redis, item["source_id"], item["token"])
        except Exception:   # noqa: BLE001 - Redis unreachable: the lock expires on its own; the job is already ended
            released = False
        results.append({"job_id": item["job_id"], "source_id": item["source_id"], "lock_released": released})
    return results


def _redis():
    from .tasks import redis_client
    return redis_client()


def _commit_then_release(run) -> dict:
    from .database import SessionLocal
    with SessionLocal() as db:
        ended = run(db)
        db.commit()
    return {"ended": _release_all(_safe_redis(), ended)}


def _safe_redis():
    try:
        return _redis()
    except Exception:   # noqa: BLE001 - no Redis: jobs still end; locks expire on their own
        return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="app.sync_recovery")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("snapshot")
    interrupt = commands.add_parser("interrupt-worker")
    interrupt.add_argument("--host", default=socket.gethostname())
    interrupt.add_argument("--pids", required=True)
    recover = commands.add_parser("recover")
    recover.add_argument("--expect", required=True)
    args = parser.parse_args(argv)

    if args.command == "snapshot":
        from .database import SessionLocal
        with SessionLocal() as db:
            result = {"jobs": snapshot(db), "watch_seconds": watch_seconds()}
    elif args.command == "interrupt-worker":
        pids = [int(p) for p in args.pids.split(",") if p.strip()]
        result = _commit_then_release(lambda db: interrupt_worker_jobs(db, host=args.host, pids=pids))
    else:
        expected = json.loads(args.expect)
        result = _commit_then_release(lambda db: recover_silent_jobs(db, expected=expected))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
