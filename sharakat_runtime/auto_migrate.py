"""Migrations at start, published runtime only («النسخة المنشورة»).

Deploy is «git pull → restart». In authoring mode (DEV MODE) nothing here runs: DEV keeps the manual, ask-first rule.

Order, always: refuse checks → verified backup (migrate.run_migration) → `alembic upgrade head`. Then the platform
starts; the managed settings sync and the release check run inside the platform and the sync at its own start.

Refusals (nothing is changed): more than one Alembic head; the database revision unknown to this code; a sync job
still running after the wait; a backup that cannot be taken or verified. A failed upgrade after a verified backup
stops the start: the platform is not served on a half-migrated database; the backup is kept.
"""
from __future__ import annotations

import json
import json
import time
from datetime import datetime
from pathlib import Path

from . import migrate, postgres, sync_jobs
from .config import Settings
from .home import PROJECT_ROOT

SYNC_WAIT_SECONDS = 15 * 60
SYNC_POLL_SECONDS = 30
ACTIVE_JOB_STATES = ("RUNNING", "RETRYING")


class MigrationStop(RuntimeError):
    """The start must stop: the message is plain Arabic for the status page and the log."""


def _stop(message: str) -> None:
    raise MigrationStop(message)


def is_authoring(environ=None) -> bool:
    """DEV MODE marker set by the runtime (same rule as app/managed_settings.runtime_mode)."""
    import os
    env = environ if environ is not None else os.environ
    return env.get("SHARAKAT_WORKER_DISABLED") == "dev-mode"


def _wait_for_sync_jobs(settings: Settings, log, *, wait_seconds, poll_seconds, sleep, helper, on_wait, clock) -> None:
    """Before the migration: silent jobs are recovered first; only a job whose heartbeat keeps moving is waited for.
    While it waits, a plain page is shown (on_wait returns a function that closes it)."""
    started = clock()
    watched: dict = {}
    closer = None
    try:
        while _sync_jobs_active(settings):
            _watch_and_recover(settings, log, watched, clock(), helper)
            if not _sync_jobs_active(settings):
                break
            if clock() - started >= wait_seconds:
                _stop(BUSY_STOP_MESSAGE)
            if closer is None and on_wait is not None:
                closer = on_wait()
            log("A sync job is running; waiting before migrating")
            sleep(poll_seconds)
    finally:
        if closer is not None:
            closer()


def _sync_jobs_active(settings: Settings) -> int:
    with postgres._connect_app(settings) as conn:   # noqa: SLF001 - same package
        row = conn.execute("SELECT COUNT(*) FROM source_sync_jobs WHERE job_state IN ('RUNNING','RETRYING')").fetchone()
    return int(row[0] if row else 0)


WAIT_PAGE_MESSAGE = "المنصة تنتظر انتهاء مزامنة جارية. ستبدأ تلقائياً بعد انتهائها. لا حاجة لأي إجراء."
BUSY_STOP_MESSAGE = "تعذّر تحديث قاعدة البيانات: مهمة مزامنة ما زالت تعمل. أعد التشغيل بعد انتهائها. لم تُشغَّل المنصة."


def _watch_and_recover(settings: Settings, log, watched: dict, now: float, helper) -> None:
    """Rule (b) of app/sync_recovery.py: a job whose heartbeat did not move for the watch period is recovered.
    Never raises: if the helper cannot run, the start keeps waiting and stops at its limit with a plain message."""
    try:
        state = helper(settings, ["snapshot"])
    except Exception as exc:   # noqa: BLE001 - reported in the log; the start waits, then stops plainly
        log(f"could not read the running sync jobs: {exc}")
        return
    jobs = state.get("jobs", {})
    watch = int(state.get("watch_seconds", 180))
    for job_id in list(watched):
        if job_id not in jobs:
            del watched[job_id]
    expected = {}
    for job_id, beat in jobs.items():
        seen = watched.get(job_id)
        if seen is None or seen[0] != beat:
            watched[job_id] = (beat, now)
        elif now - seen[1] >= watch:
            expected[job_id] = beat
    if not expected:
        return
    try:
        result = helper(settings, ["recover", "--expect", json.dumps(expected)])
        log(f"sync jobs with no heartbeat recovered: {len(result.get('ended', []))}")
    except Exception as exc:   # noqa: BLE001
        log(f"could not recover the silent sync jobs: {exc}")


def _known_revisions(settings: Settings) -> set[str]:
    """Every revision the code knows. Read in a child process with the platform's environment: the migration
    scripts import the application, which needs DATABASE_URL, and this process does not carry it."""
    import subprocess
    from .config import app_environment
    from . import services
    code = ("import json\n"
            "from alembic.config import Config\n"
            "from alembic.script import ScriptDirectory\n"
            "script = ScriptDirectory.from_config(Config('alembic.ini'))\n"
            "print(json.dumps(sorted(rev.revision for rev in script.walk_revisions())))\n")
    result = subprocess.run([services.PYTHON, "-c", code], cwd=str(PROJECT_ROOT), env=app_environment(settings),
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if result.returncode != 0:
        _stop("تعذّر قراءة تحديثات المخطط من الكود. لم تُشغَّل المنصة. راجع سجل التشغيل.")
    return set(json.loads(result.stdout.strip().splitlines()[-1]))


def _audit(settings: Settings, event: str, details: dict) -> bool:
    """Best-effort row in the audit log (no user, no secrets). Returns whether it was written."""
    try:
        with postgres._connect_app(settings) as conn:   # noqa: SLF001
            conn.execute(
                "INSERT INTO audit_events (user_id, event_type, entity_type, entity_id, before_json, after_json, "
                "request_metadata, created_at) VALUES (NULL, %s, 'database', 'alembic', NULL, %s::json, %s::json, now())",
                (event, json.dumps(details, ensure_ascii=False),
                 json.dumps({"origin": "تشغيل النسخة المنشورة", "client": "startup", "route": "auto_migrate"})))
        return True
    except Exception:  # noqa: BLE001 - the audit write must not hide the real failure
        return False


def run_published(settings: Settings, pg_bin, log=print, *, wait_seconds: int = SYNC_WAIT_SECONDS,
                  poll_seconds: int = SYNC_POLL_SECONDS, sleep=time.sleep, helper=None, on_wait=None,
                  clock=time.monotonic) -> dict:
    """Returns a summary. Raises MigrationStop with the plain message when the start must stop."""
    if is_authoring():
        return {"status": "skipped: نسخة التطوير لا تُحدَّث تلقائياً"}
    try:
        heads = migrate.head_revisions(settings)
    except migrate.MigrationError as error:
        _stop("تعذّر تحديث قاعدة البيانات: تعذّر قراءة تحديثات المخطط من الكود. لم تُشغَّل المنصة. راجع السجل.")
    if len(heads) != 1:
        _stop(f"تعذّر تحديث قاعدة البيانات: الكود فيه {len(heads)} تحديثات للمخطط بدلاً من واحد. لم تُشغَّل المنصة.")
    _wait_for_sync_jobs(settings, log, wait_seconds=wait_seconds, poll_seconds=poll_seconds, sleep=sleep,
                        helper=helper or sync_jobs.run_helper, on_wait=on_wait, clock=clock)
    current = migrate.current_revisions(settings)
    known = _known_revisions(settings)
    unknown = [rev for rev in current if rev not in known]
    if unknown:
        _stop("تعذّر تحديث قاعدة البيانات: قاعدة البيانات في تحديث غير معروف لهذا الكود. "
              "لم تُعدَّل قاعدة البيانات، ولم تُشغَّل المنصة.")
    if current == heads:
        return {"status": "up-to-date", "backup_path": None}
    path = migrate.backup_path(settings, current[0] if len(current) == 1 else ("empty" if not current else "multiple"))
    try:
        summary = migrate.run_migration(settings, pg_bin, log)
    except migrate.MigrationError as error:
        taken = Path(error.backup_path) if error.backup_path else None
        if taken is None or not taken.is_file():   # no verified backup: the database was not touched
            _audit(settings, "AUTO_MIGRATE_REFUSED", {"reason": "backup", "detail": str(error)[:300]})
            _stop("تعذّر أخذ نسخة احتياطية، لم تُعدَّل قاعدة البيانات. لم تُشغَّل المنصة. راجع السجل.")
        _audit(settings, "AUTO_MIGRATE_FAILED", {"backup": taken.name, "detail": str(error)[:300]})
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        _stop(f"تعذّر تحديث قاعدة البيانات، تم أخذ نسخة احتياطية في {stamp}. راجع دليل الرجوع.")
    _audit(settings, "AUTO_MIGRATED", {"before": ",".join(current) or "none", "after": summary.get("after"),
                                       "backup": path.name})
    return {"status": summary.get("status"), "backup_path": str(path), "after": summary.get("after")}


def status_page(message: str) -> bytes:
    """The minimal page shown when the start stops: static, plain Arabic, no data, no secrets, nothing under 14px."""
    safe = message.replace("<", "").replace(">", "")
    return ("<!DOCTYPE html><html lang=\"ar\" dir=\"rtl\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            "<title>رصد - المنصة غير متاحة</title></head>"
            "<body style=\"margin:0;font-family:Tahoma,Arial,sans-serif;background:#0F1224;color:#C5CDDB;"
            "padding:32px;line-height:1.9;font-size:16px\">"
            "<main style=\"max-width:680px;margin:0 auto\">"
            "<h1 style=\"color:#F8FAFC;font-size:28px;margin:0 0 16px\">المنصة غير متاحة الآن</h1>"
            f"<p style=\"font-size:18px;margin:0\">{safe}</p>"
            "</main></body></html>").encode("utf-8")
