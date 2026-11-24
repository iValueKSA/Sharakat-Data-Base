"""Shared 404 policy for official-source refreshes (document refresh and the scheduled sync).

A 404 is not definitive on first sight: the verifier re-requests once after a delay, and only a
404 that persists is recorded as NOT_FOUND. Withdrawal evidence is applied after a run, once per
run, and never from a run whose persistent-404 rate is above the configured limit.
"""
from __future__ import annotations

import os

DEFAULT_RETRY_DELAY_SECONDS = 45.0
DEFAULT_SUSPICIOUS_RATE = 0.10
DEFAULT_GUARD_MIN_SAMPLE = 10
DEFAULT_IDENTITY_RETRY_DELAY_SECONDS = 45.0
PERSISTENT_RECORD_STATUSES = frozenset({"NOT_FOUND", "IDENTITY_MISMATCH_ON_REFRESH"})


def _float_setting(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def retry_delay_seconds() -> float:
    return min(max(_float_setting("SHARAKAT_DOCUMENT_NOT_FOUND_RETRY_DELAY_SECONDS", DEFAULT_RETRY_DELAY_SECONDS), 0.0), 300.0)


def suspicious_rate_limit() -> float:
    return min(max(_float_setting("SHARAKAT_DOCUMENT_PERSISTENT_404_RATE_LIMIT", DEFAULT_SUSPICIOUS_RATE), 0.0), 1.0)


def identity_retry_delay_seconds() -> float:
    return min(max(_float_setting("SHARAKAT_DOCUMENT_IDENTITY_RETRY_DELAY_SECONDS", DEFAULT_IDENTITY_RETRY_DELAY_SECONDS), 0.0), 300.0)


def guard_min_sample() -> int:
    return int(min(max(_float_setting("SHARAKAT_DOCUMENT_PERSISTENT_404_MIN_SAMPLE", DEFAULT_GUARD_MIN_SAMPLE), 1), 10_000))


class RunGuard:
    """Counts record-level persistent 404s for one run; marks the run suspicious above the limit."""

    def __init__(self, *, rate_limit: float | None = None, min_sample: int | None = None):
        self.rate_limit = suspicious_rate_limit() if rate_limit is None else rate_limit
        self.min_sample = guard_min_sample() if min_sample is None else min_sample
        self.processed = 0
        self.persistent_404 = 0

    def observe(self, record_status: str | None) -> None:
        self.processed += 1
        if record_status in PERSISTENT_RECORD_STATUSES:
            self.persistent_404 += 1

    @property
    def rate(self) -> float:
        return self.persistent_404 / self.processed if self.processed else 0.0

    @property
    def suspicious(self) -> bool:
        return self.processed >= self.min_sample and self.rate > self.rate_limit
