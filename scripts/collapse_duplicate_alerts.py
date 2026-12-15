"""Collapse the OPEN alerts that the old per-run fingerprint multiplied into one row per condition (2026-12-09).

Until 2026-12-09 an operational alert's fingerprint hashed the whole payload, job id included, so every failing
run of the same source opened another row. The identity is now (type, source_id, status, severity) only
(app/alerts.py). This command applies that identity to the rows already in the database.

Selection is by CONDITION, never by id: every group of OPEN alerts sharing (source_id, event_type, status,
severity) with more than one row. In each group the most recent OPEN row is KEPT and becomes the ongoing alert —
its payload gains the group's occurrence count, first_seen_at and last_seen_at — and the older rows are marked
RESOLVED with resolution_reason "collapsed duplicate". **No row is ever deleted**, and no alert is acknowledged
or silenced on the user's behalf: the kept row stays OPEN.

Dry-run by default, idempotent (a group of one is not selected), refused while any sync job is RUNNING/RETRYING.

  python scripts/collapse_duplicate_alerts.py            # dry-run (default)
  python scripts/collapse_duplicate_alerts.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.alerts import (OPEN, OPERATIONAL_CONDITION_TYPES, PER_ENTITY_PAYLOAD_KEYS,  # noqa: E402
                        RESOLUTION_COLLAPSED, RESOLVED)
from app.models import AlertEvent, AuditEvent, Source, SyncJob  # noqa: E402

RULE_VERSION = "collapse-duplicate-alerts-2026-12-09"
ACTOR = "SYSTEM:collapse_duplicate_alerts"
EVENT_TYPE = "ALERT_DUPLICATES_COLLAPSED"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")


class SyncRunning(RuntimeError):
    pass


def ensure_no_sync_running(db) -> None:
    running = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    if running:
        raise SyncRunning(f"Refused: {len(running)} sync job(s) RUNNING/RETRYING (ids {sorted(running)}).")


def _stamp(value) -> str | None:
    """ISO-8601 in UTC; SQLite returns naive datetimes and PostgreSQL aware ones, both stored UTC."""
    if not isinstance(value, datetime):
        return value or None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _earliest(row: AlertEvent) -> str | None:
    return (row.payload or {}).get("first_seen_at") or _stamp(row.created_at)


def _latest(row: AlertEvent) -> str | None:
    return (row.payload or {}).get("last_seen_at") or _stamp(row.created_at)


def collapsible(row: AlertEvent) -> bool:
    """Only an ONGOING CONDITION of a source collapses.

    A per-opportunity alert (OPPORTUNITY_CREATED/UPDATED, DEADLINE_CHANGED, DEADLINE_APPROACHING) and a
    per-run notice (BACKUP_*) are about one entity or one event: two of them are two different facts, not a
    repeat of one. Collapsing those by (source, type, status, severity) would close thousands of distinct
    notifications as duplicates of each other, so they are left exactly as they are.
    """
    if row.event_type not in OPERATIONAL_CONDITION_TYPES:
        return False
    payload = row.payload or {}
    return not any(payload.get(key) for key in PER_ENTITY_PAYLOAD_KEYS)


def classify(db) -> list[dict]:
    """Groups of OPEN alerts that are the same source condition seen more than once."""
    names = dict(db.execute(select(Source.id, Source.source_key)).all())
    groups: dict[tuple, list[AlertEvent]] = defaultdict(list)
    for row in db.scalars(select(AlertEvent).where(AlertEvent.status == OPEN).order_by(AlertEvent.id)).all():
        if not collapsible(row):
            continue
        groups[(row.source_id, row.event_type, (row.payload or {}).get("status"), row.severity)].append(row)
    plan = []
    for (source_id, event_type, status, severity), rows in sorted(groups.items(), key=lambda item: -len(item[1])):
        if len(rows) < 2:
            continue
        rows.sort(key=lambda row: (row.created_at or datetime.min.replace(tzinfo=timezone.utc), row.id))
        keep = rows[-1]
        occurrences = sum(int((row.payload or {}).get("occurrences") or 1) for row in rows)
        plan.append({"source_key": names.get(source_id), "source_id": source_id, "event_type": event_type,
                     "status": status, "severity": severity, "open_rows": len(rows), "keep_id": keep.id,
                     "resolve_ids": [row.id for row in rows[:-1]], "occurrences": occurrences,
                     "first_seen_at": min(filter(None, (_earliest(row) for row in rows)), default=None),
                     "last_seen_at": max(filter(None, (_latest(row) for row in rows)), default=None)})
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> dict:
    moment = now or datetime.now(timezone.utc)
    applied = {"groups": 0, "kept": 0, "resolved": 0, "skipped": 0}
    for group in plan:
        keep = db.get(AlertEvent, group["keep_id"])
        if keep is None or keep.status != OPEN:
            applied["skipped"] += 1                      # idempotent: the group changed since the dry run
            continue
        payload = dict(keep.payload or {})
        payload["occurrences"] = group["occurrences"]
        payload["first_seen_at"] = group["first_seen_at"]
        payload["last_seen_at"] = group["last_seen_at"]
        payload["collapsed_from"] = group["resolve_ids"]
        payload["collapsed_by"] = RULE_VERSION
        keep.payload = payload
        applied["kept"] += 1
        resolved = []
        for alert_id in group["resolve_ids"]:
            row = db.get(AlertEvent, alert_id)
            if row is None or row.status != OPEN:
                continue
            older = dict(row.payload or {})
            older["resolution_reason"] = RESOLUTION_COLLAPSED
            older["collapsed_into"] = keep.id
            row.payload = older
            row.status = RESOLVED
            row.resolved_at = moment
            resolved.append(row.id)
        applied["resolved"] += len(resolved)
        applied["groups"] += 1
        db.add(AuditEvent(user_id=None, event_type=EVENT_TYPE, entity_type="alert_event", entity_id=str(keep.id),
                          before_json={"open_rows": group["open_rows"]},
                          after_json={"kept_open": keep.id, "resolved": resolved,
                                      "occurrences": group["occurrences"]},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "decision_kind": "OPERATIONS",
                                            "rule_version": RULE_VERSION, "rule": "one_open_alert_per_condition",
                                            "source_key": group["source_key"], "event_type": group["event_type"]},
                          created_at=moment))
    db.flush()
    return applied


def _left_alone(db) -> dict:
    """OPEN rows this command never touches, by type: per-opportunity and per-run alerts."""
    from collections import Counter
    rows = db.scalars(select(AlertEvent).where(AlertEvent.status == OPEN)).all()
    return dict(sorted(Counter(row.event_type for row in rows if not collapsible(row)).items()))


def counts(db) -> dict:
    from sqlalchemy import func
    open_total = db.scalar(select(func.count()).select_from(AlertEvent).where(AlertEvent.status == OPEN)) or 0
    badge = db.scalar(select(func.count()).select_from(AlertEvent).where(
        AlertEvent.status == OPEN, AlertEvent.severity.in_(("HIGH", "CRITICAL")))) or 0
    rows = db.scalar(select(func.count()).select_from(AlertEvent)) or 0
    return {"alert_rows_total": int(rows), "open": int(open_total), "admin_badge_high_critical": int(badge)}


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_no_sync_running(db)
        plan = classify(db)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "groups": len(plan),
                  "open_rows_in_groups": sum(group["open_rows"] for group in plan),
                  "would_resolve": sum(len(group["resolve_ids"]) for group in plan),
                  "by_group": [{key: group[key] for key in
                                ("source_key", "event_type", "status", "severity", "open_rows", "occurrences")}
                               for group in plan],
                  "counts_before": counts(db), "left_alone": _left_alone(db)}
        if apply and plan:
            ensure_no_sync_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
            result["counts_after"] = counts(db)
        else:
            db.rollback()
            result["applied"] = {"groups": 0, "kept": 0, "resolved": 0, "skipped": 0}
    return result


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="plan only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--output", help="also write the full result as JSON to this path")
    args = parser.parse_args(argv)
    try:
        result = run(apply=args.apply)
    except SyncRunning as exc:
        raise SystemExit(str(exc))
    print(f"mode={result['mode']} groups={result['groups']} open_rows_in_groups={result['open_rows_in_groups']} "
          f"would_resolve={result['would_resolve']} applied={result['applied']}")
    for group in result["by_group"]:
        print(f"  {str(group['source_key']):28s} {group['event_type']:22s} {str(group['status']):24s} "
              f"{group['severity']:8s} open={group['open_rows']:4d} occurrences={group['occurrences']}")
    print(f"left_alone (per-opportunity / per-run alerts, untouched)={result['left_alone']}")
    print(f"counts_before={result['counts_before']}")
    if "counts_after" in result:
        print(f"counts_after={result['counts_after']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return result


if __name__ == "__main__":
    main_cli()
