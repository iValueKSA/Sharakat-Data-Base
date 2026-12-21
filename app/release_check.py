"""The release-check state and result, read by «مراقبة النظام».

Every run ends in a state the monitor can show, never silence:
- «الفحص قيد التنفيذ» while it runs;
- «فحص النشر: ناجح» or «فحص النشر: فشل في N بنود» when it completes;
- «فحص النشر: لم يكتمل الفحص» with the plain reason when it crashes, times out, or ends without a result.

The file lives in the platform's logs folder, outside the repository. Reading it writes nothing.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

RUN_LIMIT_SECONDS = 40 * 60          # a run longer than this is stopped and reported as incomplete
REASON_CRASHED = "توقف الفحص بخطأ قبل أن يكتمل. راجع سجل الفحص في مجلد السجلات."
REASON_NO_RESULT = "انتهى الفحص دون نتيجة. راجع سجل الفحص في مجلد السجلات."
REASON_TIMEOUT = "انتهت المدة المسموحة للفحص قبل أن يكتمل، فأُوقف."
REASON_STALLED = "توقف الفحص قبل أن يكتمل، ولم تصل منه أي نتيجة."
REASON_START = "تعذّر بدء الفحص. راجع سجل الفحص في مجلد السجلات."
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def result_file() -> Path:
    try:
        from sharakat_runtime.home import layout
        return layout().logs_dir / "release-check.json"
    except Exception:  # noqa: BLE001 - the page still works without the runtime layout
        return Path(tempfile.gettempdir()) / "sharakat-release-check.json"


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


def load_result() -> dict | None:
    path = result_file()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_state(payload: dict) -> None:
    """Atomic write, so the monitor never reads half a file."""
    path = result_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(1, 6):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.1 * attempt)


def mark_running(started: float | None = None) -> None:
    started = started or time.time()
    write_state({"status": "running", "started_epoch": started, "started_at": _iso(started), "at": _iso(started),
                 "ok": None, "checks": [], "failures": [], "skipped": []})


def mark_incomplete(reason: str, started: float | None = None) -> None:
    previous = load_result() or {}
    started = started or float(previous.get("started_epoch") or time.time())
    write_state({"status": "incomplete", "reason": reason, "started_epoch": started, "started_at": _iso(started),
                 "at": _iso(time.time()), "ok": False, "checks": [], "failures": [reason], "skipped": []})


def run_guarded(check) -> int:
    """Used by the verify-release command. `check` returns the report dict; the command's exit code is returned.
    A crash or a run without a finished result still leaves the incomplete state with its reason."""
    started = time.time()
    mark_running(started)
    try:
        report = check()
    except BaseException:
        mark_incomplete(REASON_CRASHED, started)
        raise
    if isinstance(report, dict) and report.get("status") == "done":
        return 0 if report.get("ok") else 1
    mark_incomplete(REASON_NO_RESULT, started)
    return 1


def start_in_background(*, command: list[str] | None = None, limit: float = RUN_LIMIT_SECONDS) -> dict:
    """Starts the check and returns at once. A waiter thread ends the state for it: the check writes «done»
    itself; if it does not, the waiter writes «incomplete» with the reason (crash, no result, or time limit)."""
    command = command or [sys.executable, "-m", "sharakat_runtime", "verify-release", "--auto"]
    started = time.time()
    mark_running(started)
    log_path = result_file().with_name("release-check.log")
    try:
        log = open(log_path, "w", encoding="utf-8", errors="replace")
        proc = subprocess.Popen(command, cwd=str(PROJECT_ROOT), stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT)
    except OSError:
        mark_incomplete(REASON_START, started)
        return {"started": False, "text": "تعذّر بدء الفحص. راجع سجل الفحص في مجلد السجلات."}

    def waiter() -> None:
        try:
            try:
                code = proc.wait(timeout=limit)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=60)
                mark_incomplete(REASON_TIMEOUT, started)
                return
        finally:
            log.close()
        last = load_result() or {}
        if last.get("status") == "done" and float(last.get("finished_epoch") or 0) >= started:
            return
        mark_incomplete(REASON_CRASHED if code != 0 else REASON_NO_RESULT, started)

    threading.Thread(target=waiter, name="release-check-waiter", daemon=True).start()
    return {"started": True, "text": "بدأ الفحص. تحدّث الصفحة بعد دقيقتين."}


def summary() -> dict:
    """Plain Arabic summary for the monitor page."""
    from .arabic_count import counted
    data = load_result()
    if not data:
        return {"ok": None, "text": "فحص النشر: لم يُجرَ بعد", "tone": "info", "at": None, "failures": []}
    status = data.get("status") or "done"     # results written before the states existed were complete runs
    if status == "running":
        started = float(data.get("started_epoch") or 0)
        if time.time() - started < RUN_LIMIT_SECONDS:
            return {"ok": None, "text": "الفحص قيد التنفيذ", "tone": "info", "at": data.get("started_at"), "failures": []}
        status, data = "incomplete", {**data, "reason": REASON_STALLED}
    if status == "incomplete":
        return {"ok": False, "text": "فحص النشر: لم يكتمل الفحص", "tone": "warning", "at": data.get("at"),
                "failures": [str(data.get("reason") or REASON_NO_RESULT)]}
    failures = [str(item) for item in data.get("failures", [])]
    if data.get("ok"):
        text, tone = "فحص النشر: ناجح", "success"
    else:
        text, tone = f"فحص النشر: فشل في {counted(len(failures), 'بند')}", "warning"
    return {"ok": bool(data.get("ok")), "text": text, "tone": tone, "at": data.get("at"), "failures": failures[:20],
            "skipped": [str(item) for item in data.get("skipped", [])][:20]}
