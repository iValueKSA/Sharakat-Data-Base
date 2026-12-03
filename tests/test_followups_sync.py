"""Follow-ups (b) and (c): a failed job always stores a reason; the heartbeat never waits for the job row."""
from __future__ import annotations

import httpx
from sqlalchemy.dialects import postgresql

from app import sync_guard
from app.service import failure_reason


def test_failure_reason_is_never_empty_for_a_timeout_with_no_message():
    # ncp's failed job stored an empty reason: a timeout often has an empty message.
    reason = failure_reason(httpx.ConnectTimeout(""))
    assert reason == "ConnectTimeout"
    assert failure_reason(httpx.ReadTimeout("")) == "ReadTimeout"


def test_failure_reason_keeps_the_message_when_there_is_one():
    assert failure_reason(ValueError("boom")) == "ValueError: boom"
    assert failure_reason(TimeoutError("  \n ")) == "TimeoutError"


def test_heartbeat_locks_the_job_row_without_waiting_on_postgresql():
    compiled = str(sync_guard._heartbeat_select(7).compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE SKIP LOCKED" in compiled
    assert "source_sync_jobs" in compiled
