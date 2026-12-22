"""Managed settings: the settings that DEV owns and live copies (code only, no runtime AI).

DEV (the runtime started with --dev, «نسخة التطوير») is where the owner edits. The files in app/managed/ are the
committed copy. A published runtime (any other start, «النسخة المنشورة») makes its managed settings equal to those
files at start, and refuses every write to them. Non-managed settings are never touched here.

Each managed setting is one file: {"setting": key, "value": canonical value}. The canonical value is the part that
matters to users: the envelope's data, the role matrix without version counters, or the plain text / JSON value.
Version counters, timestamps and the editor's id are not compared, so two identical contents give the same fingerprint.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from .audit_origin import current_origin, origin_set
from .models import SyncJob, SystemSetting
from .security import audit

MANAGED_DIR = Path(__file__).resolve().parent / "managed"
ORIGIN_LABEL = "مزامنة من نسخة التطوير"
SYNC_EVENT = "MANAGED_SETTINGS_SYNCED"
READ_ONLY_MESSAGE = "لا يمكن الحفظ في هذه النسخة."
ACTIVE_SYNC_STATES = ("RUNNING", "RETRYING")
DEV_MARKER = "dev-mode"           # set by the runtime only when started with --dev (sharakat_runtime/supervisor.py)

# (setting key, file name, kind, Arabic name). kind: "envelope" = data inside the envelope,
# "matrix" = role matrix roles only, "text" = plain text, "json" = JSON value stored as text.
SPECS = [
    ("strategy.content", "strategy-content.json", "envelope", "محتوى البيتين الاستراتيجيين (الرؤية والرسالة والركائز)"),
    ("strategy.mapping", "strategy-mapping.json", "envelope", "ربط القطاعات بالبيتين الاستراتيجيين"),
    ("strategy.approval", "strategy-approval.json", "envelope", "اعتماد كل بيت استراتيجي"),
    ("strategy.numbering", "strategy-numbering.json", "envelope", "ترقيم الركائز والأهداف لكل بيت"),
    ("visitor.why_alahsa", "visitor-why-text.json", "text", "نص «لماذا الأحساء؟»"),
    ("visitor.why_alahsa_title", "visitor-why-title.json", "text", "عنوان «لماذا الأحساء؟»"),
    ("visitor.why_alahsa_tiles", "visitor-why-tiles.json", "json", "بطاقات «لماذا الأحساء؟»"),
    ("permissions.matrix", "permissions-matrix.json", "matrix", "أسماء الأدوار ومصفوفة الصلاحيات"),
    ("ui.role_themes", "role-experiences.json", "envelope", "تجربة كل دور"),
    ("ui.role_landing", "start-pages.json", "envelope", "صفحة البداية لكل دور"),
]
KEYS = tuple(spec[0] for spec in SPECS)
_BY_KEY = {spec[0]: spec for spec in SPECS}

# Last sync outcome in this process (memory only). The database audit trail is the lasting record.
_LAST: dict = {"status": "not run", "at": None, "changed": 0}


# ------------------------------------------------------------------ mode

def runtime_mode() -> str:
    """«authoring» in DEV MODE or in development/test runs; «published» for any other start."""
    if os.getenv("SHARAKAT_WORKER_DISABLED") == DEV_MARKER:
        return "authoring"
    if os.getenv("ENVIRONMENT", os.getenv("ENV", "development")).lower() in ("development", "test"):
        return "authoring"
    return "published"


def is_published() -> bool:
    return runtime_mode() == "published"


def mode_label() -> str:
    return "النسخة المنشورة" if is_published() else "نسخة التطوير"


# ------------------------------------------------------------------ canonical values

def _stored(db, key: str) -> str | None:
    return db.scalar(select(SystemSetting.value).where(SystemSetting.key == key))


def _canonical_from_text(kind: str, raw: str | None):
    if raw is None:
        return None
    if kind == "text":
        return raw
    try:
        obj = json.loads(raw)
    except ValueError:
        return raw
    if kind == "envelope":
        return obj.get("data") if isinstance(obj, dict) else obj
    if kind == "matrix":
        roles = obj.get("roles") if isinstance(obj, dict) else None
        return {"roles": roles or {}}
    return obj  # json


def canonical_values(db) -> dict:
    """Current managed values from the database (read only)."""
    return {key: _canonical_from_text(kind, _stored(db, key)) for key, _f, kind, _n in SPECS}


def canonical_json(values: dict) -> str:
    return json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(values: dict) -> str:
    """Short stable hash of all managed values (same content gives the same fingerprint)."""
    return hashlib.sha256(canonical_json({k: values.get(k) for k in KEYS}).encode("utf-8")).hexdigest()[:12].upper()


# ------------------------------------------------------------------ files

def _file_path(name: str) -> Path:
    return MANAGED_DIR / name


def file_text(key: str, value) -> str:
    _k, _f, _kind, _n = _BY_KEY[key]
    return json.dumps({"setting": key, "value": value}, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def read_files() -> tuple[dict, list[str]]:
    """Values from app/managed/ and the list of problems (missing or unreadable files)."""
    values, problems = {}, []
    for key, name, _kind, label in SPECS:
        path = _file_path(name)
        if not path.is_file():
            problems.append(f"الملف غير موجود: {name} ({label})")
            values[key] = None
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("setting") != key:
                raise ValueError("setting mismatch")
            values[key] = data.get("value")
        except (OSError, ValueError, AttributeError):
            problems.append(f"الملف لا يمكن قراءته: {name}")
            values[key] = None
    return values, problems


def export_files(values: dict) -> list[str]:
    """Writes every managed file whose content differs. Returns the file names written."""
    MANAGED_DIR.mkdir(parents=True, exist_ok=True)
    written = []
    for key, name, _kind, _label in SPECS:
        target = _file_path(name)
        text = file_text(key, values.get(key))
        if target.is_file() and target.read_text(encoding="utf-8") == text:
            continue
        target.write_text(text, encoding="utf-8", newline="\n")
        written.append(name)
    return written


# ------------------------------------------------------------------ differences (plain Arabic)

def differences(db_values: dict, file_values: dict) -> list[dict]:
    out = []
    for key, _name, _kind, label in SPECS:
        if db_values.get(key) == file_values.get(key):
            continue
        if file_values.get(key) is None:
            note = "غير موجود في ملفات الإعدادات"
        elif db_values.get(key) is None:
            note = "غير موجود في قاعدة البيانات"
        else:
            note = "القيمة مختلفة"
        out.append({"key": key, "label": label, "note": note})
    return out


def describe_differences(items: list[dict]) -> list[str]:
    if not items:
        return ["لا يوجد أي اختلاف: الإعدادات المشتركة مطابقة لملفات app/managed."]
    return [f"- {item['label']}: {item['note']}" for item in items]


# ------------------------------------------------------------------ sync (published start)

class SyncBusy(RuntimeError):
    """A sync job is running; the managed sync is retried later."""


def _sync_running(db) -> int:
    from sqlalchemy import func
    return int(db.scalar(select(func.count(SyncJob.id)).where(SyncJob.job_state.in_(ACTIVE_SYNC_STATES))) or 0)


def _write_value(db, key: str, value, now: datetime) -> None:
    _k, _f, kind, _n = _BY_KEY[key]
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == key))
    previous = None
    if row is not None:
        try:
            previous = json.loads(row.value)
        except ValueError:
            previous = None
    prior_version = int((previous or {}).get("version") or 0) if isinstance(previous, dict) else 0
    if kind == "text":
        text = value if isinstance(value, str) else ""
    elif kind == "json":
        text = json.dumps(value, ensure_ascii=False)
    elif kind == "matrix":
        text = json.dumps({"version": prior_version + 1, "updated_at": now.isoformat(),
                           "roles": (value or {}).get("roles", {})}, ensure_ascii=False)
    else:
        text = json.dumps({"version": prior_version + 1, "updated_at": now.isoformat(), "updated_by": None,
                           "data": value}, ensure_ascii=False)
    if row is None:
        db.add(SystemSetting(key=key, value=text))
    else:
        row.value = text


def sync_from_files(db, *, now: datetime | None = None) -> dict:
    """Published runtime only: make every managed setting equal to app/managed/. Idempotent.

    Raises SyncBusy while a sync job runs. Never called in authoring mode. Caller commits.
    """
    if not is_published():
        raise RuntimeError("the managed sync runs only in the published runtime")
    now = now or datetime.now(timezone.utc)
    if _sync_running(db):
        raise SyncBusy("a sync job is running")
    files, problems = read_files()
    current = canonical_values(db)
    fp_before = fingerprint(current)
    changed = []
    for item in differences(current, files):
        key = item["key"]
        if files.get(key) is None:
            continue   # a missing file never erases a stored value
        _write_value(db, key, files[key], now)
        changed.append(key)
    after = canonical_values(db)
    fp_after = fingerprint(after)
    for key in changed:
        # One audit row per setting: origin, before and after values, and the fingerprints around the sync.
        with origin_set({"client": "sync", "route": "managed-sync", "method": "STARTUP"}):
            audit(db, SYNC_EVENT, None, "managed_setting", key,
                  before={"value": current.get(key)}, after={"value": after.get(key)},
                  metadata={**current_origin(), "origin": ORIGIN_LABEL,
                            "fingerprint_before": fp_before, "fingerprint_after": fp_after})
    result = {"status": "synced" if changed else "already equal", "changed": changed, "problems": problems,
              "fingerprint": fp_after, "at": now.isoformat()}
    _LAST.update({"status": result["status"], "at": now.isoformat(), "changed": len(changed)})
    return result


def last_sync() -> dict:
    return dict(_LAST)


# ------------------------------------------------------------------ status for pages

def status(db) -> dict:
    """Read only: mode, fingerprints and whether the database matches the files."""
    files, problems = read_files()
    db_values = canonical_values(db)
    fp_db = fingerprint(db_values)
    fp_files = fingerprint(files)
    diffs = differences(db_values, files)
    return {"mode": mode_label(), "published": is_published(), "fingerprint": fp_db,
            "fingerprint_files": fp_files, "matches_files": not diffs and not problems,
            "differences": diffs, "problems": problems}


def assert_writable(key: str | None = None) -> None:
    """Raises a 403 with the plain message when this runtime is published and the setting is managed."""
    from fastapi import HTTPException
    if is_published() and (key is None or key in _BY_KEY):
        raise HTTPException(status_code=403, detail=READ_ONLY_MESSAGE)


def read_only_flag() -> bool:
    return is_published()


def startup_sync(session_factory) -> dict:
    """Runs at application start (published runtime). A busy sync is retried by a background thread."""
    if not is_published():
        return {"status": "not published: nothing to sync"}
    with session_factory() as db:
        try:
            result = sync_from_files(db)
            db.commit()
            return result
        except SyncBusy:
            db.rollback()
            _LAST.update({"status": "busy: retrying", "at": datetime.now(timezone.utc).isoformat()})
            return {"status": "busy", "changed": []}


def start_retry_thread(session_factory, *, attempts: int = 60, delay_seconds: int = 60) -> None:
    """Retries the managed sync every minute while a sync job is running (at most `attempts` times)."""
    import threading
    import time

    def run():
        for _ in range(attempts):
            time.sleep(delay_seconds)
            if startup_sync(session_factory).get("status") != "busy":
                return

    threading.Thread(target=run, name="managed-sync-retry", daemon=True).start()
