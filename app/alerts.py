"""Operational alert identity, occurrence counting and recovery (owner decision 2026-12-09).

One ongoing alert per condition, not one row per failing run. The identity of an operational alert is

    (event_type, source_id, status, severity)

and nothing else. Volatile facts — the job id, the consecutive-failure count, timestamps — describe the latest
occurrence, not a different alert, so they live in the payload and never in the fingerprint.

A repeat of an OPEN alert updates that row in place: `occurrences`, `first_seen_at`, `last_seen_at` and
`latest` (the volatile payload of the newest occurrence) are kept inside the existing payload JSON, so this needs
no schema change and no migration. `created_at` means "became OPEN": it is left alone while an alert stays open
and is refreshed when a resolved alert reopens, which is what makes it a usable cursor for "a new important
alert arrived" (app/main.py /api/admin/alerts/stream).

Recovery closes what it fixes: the first successful sync of a source resolves that source's open
fetch/collection alerts with `resolution_reason = "recovered"`. Nothing is ever deleted.

Per-opportunity alerts (OPPORTUNITY_CREATED, DEADLINE_CHANGED, DEADLINE_APPROACHING) keep their own identity —
the opportunity and the changed value — because each one is about a different opportunity, not a repeat of the
same condition. This module is for the operational ones.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import select

from .models import AlertEvent

# The only payload field that is part of an alert's identity: the condition the alert is about
# (FAILED, BLOCKED, NO_SUCCESSFUL_SYNC_24H, UNEXPECTED_ZERO_RECORDS …).
IDENTITY_PAYLOAD_FIELD = "status"
# Facts about the latest occurrence. They are kept, under "latest", but never identify the alert.
VOLATILE_PAYLOAD_FIELDS = ("job_id", "consecutive_failures", "consecutive_unsuccessful_runs", "previous_count",
                           "error_type", "run_id", "sample_ids", "gate_keys")
# A successful sync of the source resolves these: they all say "this source is not delivering right now".
# An ONGOING CONDITION of a source: one row per condition, counted by occurrences. Everything else — the
# per-opportunity alerts (OPPORTUNITY_CREATED/UPDATED, DEADLINE_CHANGED, DEADLINE_APPROACHING) and the
# per-run operational notices (BACKUP_*) — is about one entity or one event and keeps its own identity:
# two of them are two different facts, never a repeat, and they are never merged into one another.
OPERATIONAL_CONDITION_TYPES = ("SOURCE_FAILED", "SOURCE_WARNING", "COLLECTION_INCOMPLETE", "PARSER_BROKEN",
                               "WORKER_OFFLINE", "SOURCE_BLOCKED", "BLOCKED", "DATA_QUALITY_FAILURE")
# A payload key that names one entity marks a per-entity alert, whatever its type.
PER_ENTITY_PAYLOAD_KEYS = ("opportunity_id", "canonical_id", "document_id", "backup_id", "master_id")

RECOVERY_RESOLVED_TYPES = ("SOURCE_FAILED", "SOURCE_WARNING", "COLLECTION_INCOMPLETE", "PARSER_BROKEN",
                           "WORKER_OFFLINE")
RESOLUTION_RECOVERED = "recovered"
RESOLUTION_COLLAPSED = "collapsed duplicate"
OPEN = "OPEN"
RESOLVED = "RESOLVED"


def alert_fingerprint(event_type: str, severity: str, source_id: int | None, payload: dict | None) -> str:
    """The identity of an operational alert: type, source, condition and severity. Nothing volatile."""
    identity = {"type": event_type, "source_id": source_id, "severity": severity,
                "status": (payload or {}).get(IDENTITY_PAYLOAD_FIELD)}
    # A payload that names one entity is about that entity, not about an ongoing condition of the source: it
    # keeps its own identity, so two of them never merge into one row. Today every per-opportunity alert is
    # written by its own path (app/service.py _alert, DEADLINE_APPROACHING in app/tasks.py); this keeps the rule
    # true if one of them is ever routed through here.
    for key in PER_ENTITY_PAYLOAD_KEYS:
        value = (payload or {}).get(key)
        if value:
            identity[key] = value
    return hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _latest_facts(payload: dict | None) -> dict:
    return {key: (payload or {})[key] for key in VOLATILE_PAYLOAD_FIELDS if key in (payload or {})}


def _stamp(moment: datetime | None) -> str | None:
    """ISO-8601 in UTC. SQLite returns naive datetimes and PostgreSQL aware ones: both are stored UTC."""
    if moment is None:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).isoformat()


def record_alert(db, event_type: str, severity: str, payload: dict, source_id: int | None = None,
                 *, now: datetime | None = None) -> dict:
    """Open, reopen or count one more occurrence of an operational alert. Returns what happened.

    action is "opened" (a fingerprint that was never open), "reopened" (a resolved or acknowledged alert whose
    condition came back) or "occurrence" (the same open alert, seen again). Only "opened" and "reopened" are new
    for a reader: an occurrence must never ring a bell or raise the badge twice.
    """
    moment = now or datetime.now(timezone.utc)
    fingerprint = alert_fingerprint(event_type, severity, source_id, payload)
    existing = db.scalar(select(AlertEvent).where(AlertEvent.fingerprint == fingerprint))
    if existing is None:
        stored = dict(payload or {})
        stored.update({"occurrences": 1, "first_seen_at": _stamp(moment), "last_seen_at": _stamp(moment),
                       "latest": _latest_facts(payload)})
        row = AlertEvent(fingerprint=fingerprint, event_type=event_type, severity=severity, source_id=source_id,
                         payload=stored, status=OPEN, created_at=moment)
        db.add(row)
        db.flush()
        return {"action": "opened", "alert_id": row.id, "fingerprint": fingerprint, "occurrences": 1}

    stored = dict(existing.payload or {})
    occurrences = int(stored.get("occurrences") or 1) + 1
    stored.update({key: value for key, value in (payload or {}).items() if key not in VOLATILE_PAYLOAD_FIELDS})
    stored["occurrences"] = occurrences
    stored.setdefault("first_seen_at", _stamp(existing.created_at))
    stored["last_seen_at"] = _stamp(moment)
    stored["latest"] = _latest_facts(payload)
    reopened = existing.status != OPEN
    if reopened:
        stored["reopened_at"] = _stamp(moment)
        stored["previous_resolution"] = stored.get("resolution_reason")
        stored.pop("resolution_reason", None)
        existing.status = OPEN
        existing.resolved_at = None
        existing.acknowledged_at = None
        existing.acknowledged_by = None
        existing.created_at = moment          # "became OPEN": this is what the new-alert cursor reads
    existing.payload = stored
    db.flush()
    return {"action": "reopened" if reopened else "occurrence", "alert_id": existing.id,
            "fingerprint": fingerprint, "occurrences": occurrences}


def resolve_source_alerts_on_recovery(db, source_id: int, *, now: datetime | None = None,
                                      reason: str = RESOLUTION_RECOVERED) -> list[int]:
    """The source delivered again: close its open fetch/collection alerts. Rows are kept, never deleted."""
    if source_id is None:
        return []
    moment = now or datetime.now(timezone.utc)
    rows = db.scalars(select(AlertEvent).where(AlertEvent.source_id == source_id, AlertEvent.status == OPEN,
                                               AlertEvent.event_type.in_(RECOVERY_RESOLVED_TYPES))).all()
    resolved = []
    for row in rows:
        payload = dict(row.payload or {})
        payload["resolution_reason"] = reason
        payload["resolved_occurrences"] = int(payload.get("occurrences") or 1)
        row.payload = payload
        row.status = RESOLVED
        row.resolved_at = moment
        resolved.append(row.id)
    if resolved:
        db.flush()
    return resolved
