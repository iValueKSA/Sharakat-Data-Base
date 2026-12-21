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

import json
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text

from .arabic_count import counted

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
    return max(SOURCE_MIN_WINDOW_MINUTES, SOURCE_WINDOW_MULTIPLIER * int(polling_minutes or 0))


def is_late(last_success: datetime | None, polling_minutes: int | None, now: datetime) -> bool:
    """A source is late when its last successful sync is older than its window (exactly the window is still on time)."""
    if last_success is None:
        return True
    last = last_success if last_success.tzinfo else last_success.replace(tzinfo=timezone.utc)
    return now - last > timedelta(minutes=source_window_minutes(polling_minutes))


def strip_status(facts: dict) -> dict:
    """The status strip from fixed checks. `facts` keys: database_ok, worker_running (True/False/None), late_sources
    (list of names), disk_free_percent (float/None), backup_age_hours (float/None)."""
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
        reasons.append(f"متأخرة في المزامنة: {counted(len(late), 'مصدر')}")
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


def source_state(latest_status: str | None, latest_job_state: str | None, sync_status: str | None,
                 open_reviews: int, success_recent: bool) -> str:
    """One plain state per source: محجوب, بانتظار المراجعة, يعمل, متوقف."""
    if latest_status == "BLOCKED" or sync_status == "BLOCKED":
        return "محجوب"
    if open_reviews > 0:
        return "بانتظار المراجعة"
    if latest_job_state in ACTIVE_JOB_STATES:
        return "يعمل"
    if success_recent:
        return "يعمل"
    return "متوقف"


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

def _sources(db, now: datetime) -> list[dict]:
    from .models import Source, SourceReviewItem, SyncJob
    since = now - timedelta(days=SOURCES_WINDOW_DAYS)
    rows = []
    for source in db.scalars(select(Source).where(Source.enabled.is_(True)).order_by(Source.priority, Source.id)).all():
        jobs = db.scalars(select(SyncJob).where(SyncJob.source_id == source.id, SyncJob.started_at >= since)
                          .order_by(SyncJob.started_at.desc(), SyncJob.id.desc())).all()
        terminal = [j for j in jobs if j.job_state in TERMINAL_JOB_STATES]
        successes = [j for j in terminal if j.job_state in SUCCESS_JOB_STATES and j.status != "BLOCKED"]
        latest = jobs[0] if jobs else None
        open_reviews = db.scalar(select(func.count()).select_from(SourceReviewItem).where(
            SourceReviewItem.source_id == source.id, SourceReviewItem.status.in_(("PENDING", "OPEN")))) or 0
        last_success = source.last_successful_sync
        state = source_state(latest.status if latest else None, latest.job_state if latest else None,
                             source.sync_status, int(open_reviews),
                             success_recent=not is_late(last_success, source.polling_frequency_minutes, now))
        note = ""
        if state == "محجوب":
            note = BLOCKED_NOTE.get(source.source_key, FALLBACK_BLOCKED_NOTE)
        rows.append({"key": source.source_key, "name": source.source_name_ar, "state": state, "note": note,
                     "success_text": success_line(len(successes), len(terminal)),
                     "success_label": "نسبة النجاح",
                     "success_value": success_value(len(successes), len(terminal)),
                     "last_run": saudi_text(latest.started_at if latest else None),
                     "successes": len(successes), "total": len(terminal),
                     "late": is_late(last_success, source.polling_frequency_minutes, now)})
    return rows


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
          task_entries=None) -> dict:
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
    sources = _sources(db, now)
    late = [row["name"] for row in sources if row["late"]]
    backup = latest_backup(backup_dir)
    backup_completed = datetime.fromisoformat(backup["completed_at"]) if backup else None
    backup_hours = age_hours(backup_completed, now) if backup else None
    strip = strip_status({"database_ok": database_ok, "worker_running": redis_facts.get("worker_running"),
                          "late_sources": late, "disk_free_percent": free, "backup_age_hours": backup_hours})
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
