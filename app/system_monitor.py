"""«مراقبة النظام» (phase 4D, system_monitor_view, for the تقني experience).

Every figure comes from the platform's own records; nothing here runs a shell command, calls git, or reads a secret.
Secrets, environment values, file paths and IP addresses never leave this module: the page shows sizes, times and
plain Arabic sentences only. Deterministic code only; no runtime AI.

Thresholds (named here, documented in docs/runbooks/system-monitor-2026-12-20.md):
  DISK_MIN_FREE_PERCENT        free disk below this → attention (equal to it is fine)
  BACKUP_MAX_AGE_HOURS         last successful backup older than this → attention (equal to it is fine)
  SOURCE_MIN_WINDOW_MINUTES    a source's expected window is at least this long …
  SOURCE_WINDOW_MULTIPLIER     … or this many times its polling frequency, whichever is longer
  SOURCES_WINDOW_DAYS          the source rows count runs in this many days
"""
from __future__ import annotations

import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text

from .arabic_count import counted
from . import source_status

DISK_MIN_FREE_PERCENT = 10.0
BACKUP_MAX_AGE_HOURS = 36
SOURCE_MIN_WINDOW_MINUTES = 60
SOURCE_WINDOW_MULTIPLIER = 2
SOURCES_WINDOW_DAYS = 30
SECURITY_LOG_LIMIT = 20
PAGE_REFRESH_SECONDS = 60
SAUDI_TZ = ZoneInfo("Asia/Riyadh")

SUCCESS_JOB_STATES = {"COMPLETED", "COMPLETED_WITH_WARNINGS"}
TERMINAL_JOB_STATES = {"ABANDONED", "FAILED", "COMPLETED", "COMPLETED_WITH_WARNINGS", "CANCELLED",
                       "SKIPPED_ALREADY_RUNNING"}
ACTIVE_JOB_STATES = {"RUNNING", "RETRYING"}
SECURITY_EVENT_TYPES = ("LOGIN_FAILED", "PERMISSIONS_MATRIX_SAVED", "ROLE_THEMES_UPDATED", "ROLE_LANDING_UPDATED",
                        "USER_ROLE_CHANGED", "USER_DELETED", "USER_DISABLED")
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
PROJECT_ROOT = Path(__file__).resolve().parents[1]
BLOCKED_NOTE = {"modon": "لا يفتح من خارج السعودية"}
FALLBACK_BLOCKED_NOTE = "محجوب من الموقع المصدر"


# ---------- pure rules (unit-tested at the boundaries)

def source_window_minutes(polling_minutes: int | None) -> int:
    return source_status.window_minutes(polling_minutes)


def is_late(last_success: datetime | None, polling_minutes: int | None, now: datetime) -> bool:
    """Late when there is no successful run, or the last one is older than the source's window (exactly the window is on time)."""
    if last_success is None:
        return True
    return source_status.as_aware(now) - source_status.as_aware(last_success) > timedelta(minutes=source_window_minutes(polling_minutes))


def strip_status(facts: dict) -> dict:
    """The status strip from fixed checks. `facts` keys: database_ok, worker_running (True/False/None), late_sources
    and failing_sources (lists of names), disk_free_percent (float/None), backup_age_hours (float/None).
    Only «متأخر» and «يفشل» sources are counted here."""
    reasons: list[str] = []
    if not facts.get("database_ok"):
        reasons.append("قاعدة البيانات لا تستجيب")
    worker = facts.get("worker_running")
    if worker is None:
        reasons.append("لا يمكن التحقق من العامل الخلفي")
    elif worker is False:
        reasons.append("العامل الخلفي متوقف")
    late = facts.get("late_sources") or []
    if late:
        reasons.append(f"مصادر متأخرة: {len(late)}")
    failing = facts.get("failing_sources") or []
    if failing:
        reasons.append(f"مصادر تفشل: {len(failing)}")
    free = facts.get("disk_free_percent")
    if free is None:
        reasons.append("لا يمكن قياس المساحة الحرة على القرص")
    elif free < DISK_MIN_FREE_PERCENT:
        reasons.append("المساحة الحرة على القرص منخفضة")
    age = facts.get("backup_age_hours")
    if age is None:
        reasons.append("لا توجد نسخة احتياطية مسجلة")
    elif age > BACKUP_MAX_AGE_HOURS:
        reasons.append(f"آخر نسخة احتياطية أقدم من {BACKUP_MAX_AGE_HOURS} ساعة")
    if reasons:
        return {"ok": False, "tone": "warning", "text": "يحتاج انتباه: " + " · ".join(reasons), "reasons": reasons}
    return {"ok": True, "tone": "success", "text": "النظام يعمل بشكل طبيعي", "reasons": []}


def success_line(successes: int, total: int) -> str:
    """«نسبة النجاح 89% (31 من 35)»: numbers only. With no attempt in the window, a plain sentence instead."""
    if total <= 0:
        return f"لا توجد محاولات خلال {SOURCES_WINDOW_DAYS} يوماً"
    percent = int(successes * 100 / total + 0.5)  # half up, so 88.5 shows as 89
    return f"نسبة النجاح {percent}% ({successes} من {total})"


def success_value(successes: int, total: int) -> str:
    """The value half of the success row: «89% (31 من 35)», or the plain sentence when nothing was tried."""
    if total <= 0:
        return f"لا توجد محاولات خلال {SOURCES_WINDOW_DAYS} يوماً"
    percent = int(successes * 100 / total + 0.5)
    return f"{percent}% ({successes} من {total})"


TASK_LABELS = {
    "enqueue-due-sources-every-minute": "مزامنة المصادر المستحقة",
    "recover-stale-jobs-every-five-minutes": "استعادة المهام العالقة",
    "dispatch-alert-emails-every-minute": "إرسال رسائل التنبيه",
    "worker-heartbeat-every-minute": "نبضة العامل الخلفي",
    "daily-deadline-check": "فحص مواعيد الإغلاق",
    "daily-data-quality-gates": "فحوص جودة البيانات اليومية",
    "weekly-data-quality-gates": "فحوص جودة البيانات الأسبوعية",
    "hourly-status-lifecycle-reconcile": "مراجعة حالات الفرص كل ساعة",
    "daily-postgres-backup": "النسخة الاحتياطية اليومية",
    "weekly-link-check": "فحص روابط المصادر الأسبوعي",
    "daily-document-refresh": "تحديث الوثائق المنشورة اليومي",
}


def next_occurrence(schedule, now: datetime) -> datetime | None:
    """The next time a calendar schedule fires, in UTC (the scheduler runs in UTC: no timezone is configured).
    Reads the schedule's own fields (minute, hour, day, month, weekday; Celery's weekday 0 is Sunday)."""
    current = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    start = current.date()
    for offset in range(0, 400):
        day = start + timedelta(days=offset)
        if day.month not in schedule.month_of_year or day.day not in schedule.day_of_month:
            continue
        if (day.weekday() + 1) % 7 not in schedule.day_of_week:
            continue
        for hour in sorted(schedule.hour):
            for minute in sorted(schedule.minute):
                when = datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)
                if when > current:
                    return when
    return None


def scheduled_tasks(entries: dict, now: datetime) -> list[dict]:
    """One row per scheduled task. The next run is shown only when the schedule itself makes it computable (a calendar
    schedule). A fixed-interval schedule does not say when it last ran, so its next run is «غير محدد», never guessed."""
    from celery.schedules import crontab
    rows = []
    for key, entry in entries.items():
        schedule = entry.get("schedule")
        fires = next_occurrence(schedule, now) if isinstance(schedule, crontab) else None
        next_run = saudi_text(fires) if fires else "غير محدد"
        rows.append({"key": key, "label": TASK_LABELS.get(key, "مهمة مجدولة"), "next_run": next_run})
    return rows


def size_text(size_bytes: int | None) -> str:
    if size_bytes is None:
        return "غير متاح"
    if size_bytes >= 1024 ** 3:
        return f"{size_bytes / 1024 ** 3:.1f} غيغابايت".replace(".", ",")
    if size_bytes >= 1024 ** 2:
        return f"{size_bytes / 1024 ** 2:.1f} ميغابايت".replace(".", ",")
    return f"{max(size_bytes, 0) / 1024:.0f} كيلوبايت"


def saudi_text(value: datetime | None) -> str:
    if value is None:
        return "لا يوجد"
    local = (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(SAUDI_TZ)
    return local.strftime("%Y/%m/%d · %H:%M")


def age_hours(when: datetime | None, now: datetime) -> float | None:
    if when is None:
        return None
    aware = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    return (now - aware).total_seconds() / 3600


# ---------- probes (read the platform's records; injectable for tests)

def default_redis_facts() -> dict:
    """Worker and scheduler liveness from Redis keys the platform already writes. None when Redis is not configured."""
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return {"worker_running": None, "scheduler_running": None}
    try:
        import redis
        client = redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
        worker = next(client.scan_iter(match="worker:heartbeat:*", count=1), None) is not None
        scheduler = client.get("scheduler:last_tick") is not None
        return {"worker_running": worker, "scheduler_running": scheduler}
    except Exception:
        return {"worker_running": None, "scheduler_running": None}


def configured_task_entries() -> dict:
    try:
        from .celery_app import celery_app
        return dict(celery_app.conf.beat_schedule or {})
    except Exception:
        return {}


def default_disk_free_percent() -> float | None:
    try:
        usage = shutil.disk_usage(PROJECT_ROOT)
        return round(usage.free * 100 / usage.total, 1)
    except OSError:
        return None


def latest_backup(directory: str | None) -> dict | None:
    """The newest SUCCESS record in the backup folder (scheduled or taken before an upgrade). None when there is none."""
    from .backups import list_backup_records
    records = list_backup_records(directory)
    return records[0] if records else None


def build_record() -> dict:
    """The version recorded once at start (app/build_info.py). Memory only: never a file, a command or git."""
    from . import build_info
    return build_info.recorded()


# ---------- the page

def _sources(db, now: datetime, *, show_details: bool = False) -> list[dict]:
    """One row per source (enabled and disabled), problems first. Facts come from each source's own runs."""
    from .models import Source, SourceReviewItem, SyncJob
    from .source_scope import SCOPED_BY_DESIGN
    from . import source_backoff
    since = now - timedelta(days=SOURCES_WINDOW_DAYS)
    rows = []
    for source in db.scalars(select(Source).order_by(Source.priority, Source.id)).all():
        jobs = db.scalars(select(SyncJob).where(SyncJob.source_id == source.id, SyncJob.started_at >= since)
                          .order_by(SyncJob.started_at.desc(), SyncJob.id.desc())).all()
        open_reviews = db.scalar(select(func.count()).select_from(SourceReviewItem).where(
            SourceReviewItem.source_id == source.id, SourceReviewItem.status.in_(("PENDING", "OPEN")))) or 0
        facts = source_status.assess(jobs, enabled=bool(source.enabled), polling_minutes=source.polling_frequency_minutes,
                                     open_reviews=int(open_reviews), now=now)
        latest = facts["latest"]
        backoff = source_backoff.describe(source.polling_frequency_minutes, jobs) if source.enabled else None
        row = {"key": source.source_key, "name": source.source_name_ar,
               "description": SCOPED_BY_DESIGN.get(source.source_key) or source.source_name_ar,
               "state": facts["state"], "state_rank": source_status.STATE_RANK[facts["state"]],
               "reason": _reason_for(source.source_key, facts["reason"]), "note": facts["note"] or "",
               "late": facts["late"], "failing": facts["failing"],
               "success_text": success_line(facts["successes_in_window"], facts["attempts_in_window"]),
               "success_label": "نسبة النجاح",
               "success_value": success_value(facts["successes_in_window"], facts["attempts_in_window"]),
               "successes": facts["successes_in_window"], "total": facts["attempts_in_window"],
               "last_success": saudi_text(facts["last_success"]) if facts["last_success"] else "لا يوجد نجاح خلال 30 يوماً",
               "last_run": saudi_text(facts["last_attempt"]) if facts["last_attempt"] else "لا توجد محاولة خلال 30 يوماً",
               "read": facts["read"], "matched": facts["matched"],
               "read_text": (f"قُرئ من الموقع {facts['read']} · منها في الأحساء {facts['matched']}"
                             if facts["read"] is not None else ""),
               "run_duration": run_duration_text(latest),
               "backing_off": bool(backoff and backoff["backing_off"]),
               "retry_gap": (f"التالية بعد {minutes_text(backoff['gap_minutes'])}" if backoff and backoff["backing_off"] else "")}
        if show_details:
            technical = source_status.technical_details(latest) if latest and facts["state"] in ("يفشل", "يحتاج مراجعة") else None
            if technical is not None:
                technical["latest_run_note"] = (latest.metrics_json or {}).get("latest_run_note") or None
            row["technical"] = technical
        rows.append(row)
    rows.sort(key=lambda row: (row["state_rank"], row["name"]))
    return rows


def _reason_for(source_key: str, reason: str | None) -> str | None:
    """A refusal names the known cause when there is one (MODON answers only from inside Saudi Arabia)."""
    if reason == source_status.BLOCKED_REASON and source_key in BLOCKED_NOTE:
        return f"محجوب: {BLOCKED_NOTE[source_key]}"
    return reason


def run_duration_text(job) -> str:
    """«دقيقة واحدة و31 ثانية» for the latest finished run; empty when it is not known."""
    if job is None or job.finished_at is None or job.started_at is None:
        return ""
    seconds = max(0, int((source_status.as_aware(job.finished_at) - source_status.as_aware(job.started_at)).total_seconds()))
    minutes, rest = divmod(seconds, 60)
    if not minutes:
        return counted(rest, "ثانية")
    if not rest:
        return counted(minutes, "دقيقة")
    return f"{counted(minutes, 'دقيقة')} و{counted(rest, 'ثانية')}"


def minutes_text(minutes: int) -> str:
    if minutes >= 60 and minutes % 60 == 0:
        return counted(minutes // 60, "ساعة")
    return counted(minutes, "دقيقة")


def _security(db) -> list[dict]:
    from .models import AuditEvent, User
    events = db.scalars(select(AuditEvent).where(AuditEvent.event_type.in_(SECURITY_EVENT_TYPES))
                        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(SECURITY_LOG_LIMIT)).all()
    names = {}

    def name_of(user_id):
        if user_id is None:
            return None
        if user_id not in names:
            user = db.get(User, user_id)
            names[user_id] = user.display_name if user else None
        return names[user_id]

    lines: list[dict] = []
    failed: dict[str, dict] = {}
    for event in events:
        if event.event_type == "LOGIN_FAILED":
            account = name_of(int(event.entity_id)) if (event.entity_id or "").isdigit() else None
            label = account or "حساب غير معروف"
            entry = failed.setdefault(label, {"count": 0, "last": event.created_at})
            entry["count"] += 1
            continue
        actor = name_of(event.user_id)
        target = name_of(int(event.entity_id)) if (event.entity_id or "").isdigit() else None
        sentence = {
            "PERMISSIONS_MATRIX_SAVED": "تم تغيير جدول الصلاحيات",
            "ROLE_THEMES_UPDATED": "تم تغيير مظهر الأدوار",
            "ROLE_LANDING_UPDATED": "تم تغيير الصفحة الأولى للأدوار",
            "USER_ROLE_CHANGED": f"تم تغيير دور حساب «{target or 'غير معروف'}»",
            "USER_DELETED": f"تم حذف حساب «{target or 'غير معروف'}»",
            "USER_DISABLED": f"تم إيقاف حساب «{target or 'غير معروف'}»",
        }[event.event_type]
        if actor:
            sentence += f" · بواسطة «{actor}»"
        lines.append({"at": saudi_text(event.created_at), "text": sentence, "when": event.created_at})
    for label, entry in failed.items():
        lines.append({"at": saudi_text(entry["last"]), "when": entry["last"],
                      "text": f"{counted(entry['count'], 'محاولة', adj=('فاشلة', 'فاشلتان', 'فاشلة'))} دخول لحساب «{label}»"})
    lines.sort(key=lambda row: row["when"], reverse=True)
    return [{"at": row["at"], "text": row["text"]} for row in lines]


def _storage(db) -> dict:
    database_size = None
    try:
        if db.bind.dialect.name == "postgresql":
            database_size = db.scalar(select(func.pg_database_size(func.current_database())))
    except Exception:
        database_size = None
    attachments = os.getenv("ATTACHMENT_DIR", "").strip()
    attachment_size = None
    if attachments and Path(attachments).exists():
        try:
            attachment_size = sum(p.stat().st_size for p in Path(attachments).rglob("*") if p.is_file())
        except OSError:
            attachment_size = None
    return {"database": size_text(database_size), "attachments": size_text(attachment_size),
            "attachments_known": bool(attachments)}


def build(db, now: datetime | None = None, *, redis_facts=None, disk_free=None, backup_dir=None,
          task_entries=None, show_details: bool = False) -> dict:
    """The whole page, one dict. Probes are injectable for tests; the defaults read the platform's own records."""
    now = now or datetime.now(timezone.utc)
    redis_facts = redis_facts if redis_facts is not None else default_redis_facts()
    free = disk_free if disk_free is not None else default_disk_free_percent()
    from .backups import default_backup_dir
    backup_dir = backup_dir if backup_dir is not None else (default_backup_dir() or None)
    entries = task_entries if task_entries is not None else configured_task_entries()
    try:
        db.execute(text("SELECT 1"))
        database_ok = True
    except Exception:
        database_ok = False
    sources = _sources(db, now, show_details=show_details)
    late = [row["name"] for row in sources if row["late"]]
    failing = [row["name"] for row in sources if row["failing"]]
    backup = latest_backup(backup_dir)
    backup_completed = datetime.fromisoformat(backup["completed_at"]) if backup else None
    backup_hours = age_hours(backup_completed, now) if backup else None
    strip = strip_status({"database_ok": database_ok, "worker_running": redis_facts.get("worker_running"),
                          "late_sources": late, "failing_sources": failing, "disk_free_percent": free, "backup_age_hours": backup_hours})
    record = build_record()
    commit = record.get("commit") if COMMIT_PATTERN.match(str(record.get("commit") or "")) else None
    revision = record.get("alembic")
    recorded_at = record.get("recorded_at")
    return {
        "checked_at": saudi_text(now),
        "refresh_seconds": PAGE_REFRESH_SECONDS,
        "strip": strip,
        "cards": {
            "version": {"commit": commit or "غير معروف", "revision": revision or "غير معروف",
                        "recorded_at": saudi_text(datetime.fromisoformat(recorded_at)) if recorded_at else "غير معروف"},
            "backup": {"when": saudi_text(backup_completed) if backup else "لا توجد نسخة مسجلة",
                       "size": size_text(backup.get("size_bytes")) if backup else "—"},
            "tasks": {"running": redis_facts.get("scheduler_running"),
                      "count": len(entries), "items": scheduled_tasks(entries, now)},
        },
        "sources": sources,
        "storage": {**_storage(db), "free_percent": free},
        "security": _security(db),
        "managed": _managed(db),
        "release": _release(),
    }


def _managed(db) -> dict:
    """Mode and settings fingerprint (read only). The same fingerprint on DEV and live means identical managed settings."""
    from . import managed_settings
    try:
        state = managed_settings.status(db)
    except Exception:  # noqa: BLE001 - the page shows the unknown state instead of failing
        return {"mode": managed_settings.mode_label(), "fingerprint": "غير معروف", "matches": None}
    return {"mode": state["mode"], "fingerprint": state["fingerprint"], "matches": state["matches_files"],
            "published": state["published"]}


def _release() -> dict:
    from . import release_check
    return release_check.summary()


def _alembic_revisions(db) -> list[str]:
    """Used once at start (app/main.py lifespan), never per request."""
    try:
        rows = db.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
        return sorted(str(v) for v in rows)
    except Exception:
        return []
