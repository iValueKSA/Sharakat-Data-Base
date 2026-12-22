"""Polite back-off for scheduled syncs of a source that keeps refusing or failing (2026-12-22).

The scheduler (app/tasks.py enqueue_due_sources, every minute) asks this module whether a source is due.
- Up to BACKOFF_AFTER_FAILURES consecutive failed runs: the source keeps its own polling frequency (as before).
- From the next failure on, the gap between scheduled attempts doubles, up to MAX_GAP_MINUTES (one day).
- A source whose latest run was BLOCKED (the site refused us: 401, 403, 429 or robots.txt) waits one day.
- One success resets the back-off at once.
Celery's own in-task retries (app/tasks.py retry_delay) are unchanged: they only cover short transient errors
(timeouts, connection resets, 429, 5xx), and never retry a refusal or a layout change.
Nothing here bypasses a block or a challenge: a blocked source is only asked less often.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .source_status import TERMINAL_STATES, as_aware, run_result

BACKOFF_AFTER_FAILURES = 3
MAX_GAP_MINUTES = 24 * 60
HISTORY_LIMIT = 12
FAILURE_RESULTS = {"FAILED", "BLOCKED"}


def consecutive_failures(results_newest_first: list[str]) -> int:
    """Failed or blocked runs at the head of the history, up to the first run that was not a failure."""
    count = 0
    for result in results_newest_first:
        if result not in FAILURE_RESULTS:
            break
        count += 1
    return count


def gap_minutes(polling_minutes: int | None, failures: int, latest_result: str | None) -> int:
    """Minutes that must pass between two scheduled attempts of this source."""
    base = max(15, int(polling_minutes or 60))
    if latest_result == "BLOCKED":
        return MAX_GAP_MINUTES
    if failures < BACKOFF_AFTER_FAILURES:
        return base
    return min(MAX_GAP_MINUTES, base * (2 ** (failures - BACKOFF_AFTER_FAILURES + 1)))


def is_due(last_attempted: datetime | None, polling_minutes: int | None, jobs_newest_first, now: datetime) -> bool:
    """True when the scheduler may enqueue this source now. `jobs_newest_first` are the source's recent runs."""
    finished = [job for job in jobs_newest_first if job.job_state in TERMINAL_STATES][:HISTORY_LIMIT]
    results = [run_result(job) for job in finished]
    failures = consecutive_failures(results)
    latest = results[0] if results else None
    gap = gap_minutes(polling_minutes, failures, latest)
    if last_attempted is None:
        return True
    return (as_aware(now) - as_aware(last_attempted)) >= timedelta(minutes=gap)


def describe(polling_minutes: int | None, jobs_newest_first) -> dict:
    """The current back-off, for the technical team and tests."""
    finished = [job for job in jobs_newest_first if job.job_state in TERMINAL_STATES][:HISTORY_LIMIT]
    results = [run_result(job) for job in finished]
    failures = consecutive_failures(results)
    return {"consecutive_failures": failures, "gap_minutes": gap_minutes(polling_minutes, failures, results[0] if results else None),
            "backing_off": failures >= BACKOFF_AFTER_FAILURES or (bool(results) and results[0] == "BLOCKED")}


