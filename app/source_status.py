"""Plain source states for «مراقبة النظام» (2026-12-22). Pure rules: no database access, no secrets.

A run (sync job) is classified from the job's own record:
  SUCCESS       finished, the site was read and the run completed
  EMPTY_SCOPE   the site was read correctly and no item matched the Al-Ahsa scope (a success, not a fault)
  NEEDS_REVIEW  the run finished with a warning that needs a person: nothing was read from the site, the page
                layout may have changed, or the collection was incomplete
  BLOCKED       the site refused the platform (robots, 401/403/429)
  FAILED        the run failed (connection, certificate, name, layout, or any other error)
  ACTIVE        the run is queued or running now
  OTHER         skipped or cancelled runs: they count neither as success nor as failure

A source's state (one of the states in STATES) comes from its latest finished run and its last successful run:
  «يعمل»            the latest finished run succeeded (or was an empty-scope success) and is within the window
  «متأخر»           no successful run within the window (or never a successful run)
  «يفشل»            the latest finished run failed or was blocked; the plain reason is given
  «يحتاج مراجعة»    the latest finished run needs a person (see NEEDS_REVIEW)
  «قيد التشغيل»     a run is queued or running now
  «بانتظار المراجعة» review items of this source are waiting for a decision
  «غير مفعّل»       the source is disabled; never counted as late

The window is the source's own schedule plus a margin: max(SOURCE_MIN_WINDOW_MINUTES, 2 × polling frequency).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

SOURCE_MIN_WINDOW_MINUTES = 60
SOURCE_WINDOW_MULTIPLIER = 2

ACTIVE_STATES = {"QUEUED", "RUNNING", "RETRYING"}
TERMINAL_STATES = {"ABANDONED", "FAILED", "COMPLETED", "COMPLETED_WITH_WARNINGS", "CANCELLED", "SKIPPED_ALREADY_RUNNING"}
NEEDS_REVIEW_STATUSES = {"PARSER_WARNING", "INCOMPLETE_COLLECTION_WARNING"}
SUCCESS_RESULTS = {"SUCCESS", "EMPTY_SCOPE"}
PROBLEM_RESULTS = {"FAILED", "BLOCKED"}

STATES = ("يفشل", "متأخر", "يحتاج مراجعة", "بانتظار المراجعة", "قيد التشغيل", "يعمل", "غير مفعّل")
# Problems first in the list (lower rank comes first).
STATE_RANK = {state: rank for rank, state in enumerate(STATES)}
PROBLEM_STATES = {"يفشل", "متأخر"}

EMPTY_SCOPE_NOTE = "لا توجد فرص في الأحساء حالياً"
BLOCKED_REASON = "محجوب من الموقع المصدر"
NEEDS_REVIEW_REASON = "لم تُقرأ أي فرصة من الموقع؛ قد يكون شكل الصفحة قد تغيّر"
FALLBACK_REASON = "لم يكتمل التحديث بسبب خطأ في الاتصال أو في قراءة الصفحة"

_HTTP_STATUS = re.compile(r"\bHTTP\s*(\d{3})\b|\b(401|403|404|429|5\d\d)\b")
_ERROR_CLASS = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)")


def window_minutes(polling_minutes: int | None) -> int:
    return max(SOURCE_MIN_WINDOW_MINUTES, SOURCE_WINDOW_MULTIPLIER * int(polling_minutes or 0))


def as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _metric(job, key: str, default=None):
    metrics = getattr(job, "metrics_json", None) or {}
    return metrics.get(key, default) if isinstance(metrics, dict) else default


def read_count(job) -> int:
    """Items read on the site. Sources that report cards_read (tbc-estithmar) count cards; others count raw records."""
    value = _metric(job, "cards_read")
    if value is None:
        value = getattr(job, "raw_count", 0)
    return int(value or 0)


def matched_count(job) -> int:
    """Items that matched the Al-Ahsa scope in that run."""
    value = _metric(job, "in_scope")
    if value is None:
        value = getattr(job, "ahsa_count", 0)
    return int(value or 0)


def run_result(job) -> str:
    state = job.job_state
    status = job.status
    if state in ACTIVE_STATES:
        return "ACTIVE"
    if status == "BLOCKED":
        return "BLOCKED"
    if state in ("FAILED", "ABANDONED") or status in ("FAILED", "ABANDONED"):
        return "FAILED"
    if state == "COMPLETED":
        return "SUCCESS"
    if state == "COMPLETED_WITH_WARNINGS":
        if status in NEEDS_REVIEW_STATUSES:
            return "NEEDS_REVIEW"
        if read_count(job) == 0:
            return "NEEDS_REVIEW"
        if matched_count(job) == 0:
            return "EMPTY_SCOPE"
        return "SUCCESS"
    return "OTHER"


def plain_failure_reason(job) -> str:
    """One short plain reason for a failed or blocked run. Never the raw message (it may hold addresses)."""
    if run_result(job) == "BLOCKED":
        return BLOCKED_REASON
    text = (job.error_message or "").lower()
    status = failure_http_status(job)
    if status in (401, 403, 429) or any(term in text for term in ("refused", "forbidden", "unauthorized", "rate limit", "too many")):
        return "الموقع رفض الطلب"
    if "certificate" in text or "ssl" in text or "tls" in text:
        return "شهادة الأمان"
    if any(term in text for term in ("name or service not known", "getaddrinfo", "nodename nor servname",
                                     "name resolution", "no address associated", "nameresolution")):
        return "العنوان غير موجود"
    if any(term in text for term in ("parser", "structure", "selector", "keyerror", "indexerror", "attributeerror")):
        return "تغيّر شكل الصفحة"
    if status is not None and status >= 500:
        return "الموقع لا يستجيب"
    if any(term in text for term in ("timeout", "timed out", "connect", "reset", "disconnected", "unavailable")):
        return "الموقع لا يستجيب"
    return FALLBACK_REASON


def failure_http_status(job) -> int | None:
    match = _HTTP_STATUS.search(job.error_message or "")
    if not match:
        return None
    return int(match.group(1) or match.group(2))


def technical_details(job) -> dict:
    """For the technical team only (sync_log_view): HTTP status, error type and the failing step. No message text."""
    text = job.error_message or ""
    klass = _ERROR_CLASS.match(text)
    return {
        "http_status": failure_http_status(job),
        "error_type": klass.group(1) if klass else None,
        "failing_step": _metric(job, "failure_stage") or None,
        "job_state": job.job_state,
    }


def _finished_at(job) -> datetime | None:
    return as_aware(job.finished_at or job.started_at)


def assess(jobs, *, enabled: bool, polling_minutes: int | None, open_reviews: int, now: datetime) -> dict:
    """The source's row facts. `jobs` are the source's runs in the window, newest first."""
    now = as_aware(now)
    window = timedelta(minutes=window_minutes(polling_minutes))
    finished = [job for job in jobs if job.job_state in TERMINAL_STATES]
    active = next((job for job in jobs if job.job_state in ACTIVE_STATES), None)
    latest = finished[0] if finished else None
    success = next((job for job in finished if run_result(job) in SUCCESS_RESULTS), None)
    result = run_result(latest) if latest else None
    reason = None
    note = None
    if not enabled:
        state = "غير مفعّل"
    elif open_reviews > 0:
        state = "بانتظار المراجعة"
    elif active is not None:
        state = "قيد التشغيل"
    elif result in PROBLEM_RESULTS:
        state = "يفشل"
        reason = plain_failure_reason(latest)
    elif result == "NEEDS_REVIEW":
        state = "يحتاج مراجعة"
        reason = NEEDS_REVIEW_REASON
    elif result in SUCCESS_RESULTS and now - _finished_at(latest) <= window:
        state = "يعمل"
        if result == "EMPTY_SCOPE":
            note = EMPTY_SCOPE_NOTE
    else:
        state = "متأخر"
    return {
        "state": state,
        "reason": reason,
        "note": note,
        "latest": latest,
        "active": active,
        "success": success,
        "last_attempt": as_aware(latest.started_at) if latest else (as_aware(active.started_at) if active else None),
        "last_success": _finished_at(success) if success else None,
        "attempts_in_window": len(finished),
        "successes_in_window": sum(1 for job in finished if run_result(job) in SUCCESS_RESULTS),
        "read": read_count(latest) if latest else None,
        "matched": matched_count(latest) if latest else None,
        "late": state == "متأخر",
        "failing": state == "يفشل",
    }
