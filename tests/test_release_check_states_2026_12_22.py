"""The release check always ends in a state the monitor can show: running, done, or incomplete with the reason.

A crash, a run without a result, or a run past its time limit used to leave no trace at all.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from app import release_check
from app.arabic_count import counted


@pytest.fixture
def result_path(tmp_path, monkeypatch):
    path = tmp_path / "logs" / "release-check.json"
    monkeypatch.setattr(release_check, "result_file", lambda: path)
    return path


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _wait_for_end_state(path: Path, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = release_check.load_result() or {}
        if data.get("status") in ("done", "incomplete"):
            return data
        time.sleep(0.05)
    return release_check.load_result() or {}


def test_no_result_file_says_not_run_yet(result_path):
    assert release_check.summary()["text"] == "فحص النشر: لم يُجرَ بعد"


def test_a_fresh_run_shows_in_progress(result_path):
    release_check.mark_running()
    shown = release_check.summary()
    assert shown["text"] == "الفحص قيد التنفيذ"
    assert shown["tone"] == "info"


def test_a_run_past_its_limit_becomes_incomplete_with_the_reason(result_path):
    _write(result_path, {"status": "running", "started_epoch": time.time() - release_check.RUN_LIMIT_SECONDS - 60,
                         "started_at": "x"})
    shown = release_check.summary()
    assert shown["text"] == "فحص النشر: لم يكتمل الفحص"
    assert shown["failures"] == [release_check.REASON_STALLED]


def test_a_completed_run_shows_pass_or_the_counted_failures(result_path):
    _write(result_path, {"status": "done", "ok": True, "at": "x", "failures": [], "finished_epoch": time.time()})
    assert release_check.summary()["text"] == "فحص النشر: ناجح"
    _write(result_path, {"status": "done", "ok": False, "at": "x", "failures": ["a", "b"], "finished_epoch": time.time()})
    assert release_check.summary()["text"] == "فحص النشر: فشل في " + counted(2, "بند")


def test_an_incomplete_run_shows_its_reason(result_path):
    release_check.mark_incomplete(release_check.REASON_TIMEOUT)
    shown = release_check.summary()
    assert shown["text"] == "فحص النشر: لم يكتمل الفحص"
    assert shown["failures"] == [release_check.REASON_TIMEOUT]
    assert shown["tone"] == "warning"


def test_a_result_from_before_the_states_is_still_read_as_complete(result_path):
    _write(result_path, {"ok": True, "at": "x", "failures": []})
    assert release_check.summary()["text"] == "فحص النشر: ناجح"


def test_the_guarded_command_marks_incomplete_when_the_check_crashes(result_path):
    def crashing():
        raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        release_check.run_guarded(crashing)
    data = json.loads(result_path.read_text(encoding="utf-8"))
    assert data["status"] == "incomplete"
    assert data["reason"] == release_check.REASON_CRASHED


def test_the_guarded_command_marks_incomplete_when_no_result_was_written(result_path):
    assert release_check.run_guarded(lambda: {"ok": True}) == 1
    data = json.loads(result_path.read_text(encoding="utf-8"))
    assert data["status"] == "incomplete"
    assert data["reason"] == release_check.REASON_NO_RESULT


def test_the_guarded_command_returns_zero_for_a_passing_completed_run(result_path):
    assert release_check.run_guarded(lambda: {"status": "done", "ok": True, "failures": []}) == 0


def test_a_child_that_exits_without_a_result_is_reported_with_the_reason(result_path):
    started = release_check.start_in_background(command=[sys.executable, "-c", "import sys; sys.exit(3)"])
    assert started["started"] is True
    data = _wait_for_end_state(result_path)
    assert data["status"] == "incomplete"
    assert data["reason"] == release_check.REASON_CRASHED


def test_a_child_that_hangs_is_stopped_at_the_limit_and_reported(result_path):
    release_check.start_in_background(command=[sys.executable, "-c", "import time; time.sleep(60)"], limit=2)
    data = _wait_for_end_state(result_path, timeout=40)
    assert data["status"] == "incomplete"
    assert data["reason"] == release_check.REASON_TIMEOUT


def test_a_child_that_finishes_with_a_result_stays_done(result_path):
    script = ("import json, pathlib, sys, time; p = pathlib.Path(sys.argv[1]); "
              "p.parent.mkdir(parents=True, exist_ok=True); "
              "p.write_text(json.dumps({'status': 'done', 'ok': True, 'at': 'x', 'failures': [], 'finished_epoch': time.time()}), encoding='utf-8')")
    release_check.start_in_background(command=[sys.executable, "-c", script, str(result_path)])
    data = _wait_for_end_state(result_path)
    assert data["status"] == "done"
    assert release_check.summary()["text"] == "فحص النشر: ناجح"


def test_a_command_that_cannot_start_is_reported(result_path):
    started = release_check.start_in_background(command=[str(result_path.parent / "no-such-program.exe")])
    assert started["started"] is False
    data = json.loads(result_path.read_text(encoding="utf-8"))
    assert data["status"] == "incomplete"
    assert data["reason"] == release_check.REASON_START
