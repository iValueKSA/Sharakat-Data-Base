"""Failed start: one plain status page (503) and the database backup records.

- Every reason the published start can stop (backup refused, upgrade failed after a verified backup, unknown
  revision, several heads, a sync job still running, heads unreadable) serves ONLY the static status page on the
  platform port: 503 for every path and method, the plain message, no app, no data, no API.
- The supervisor state records the failure (status failed, the message), not an empty value.
- The start-time backup is recorded exactly like a scheduled backup (same record format, times, size, checksum,
  origin «نسخة قبل التحديث»), the monitor reads it, and both kinds are listed newest first.
- When BACKUP_DIR is unset, the runtime's own backup folder is used.
"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from app import backups, system_monitor
from sharakat_runtime import auto_migrate, home, migrate, supervisor
from sharakat_runtime.config import load_or_create


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def layout(tmp_path):
    lay = home.Layout(tmp_path / "home")
    settings, _ = load_or_create(lay)
    settings.values["UI_PORT"] = str(_free_port())
    lay.run_dir.mkdir(parents=True, exist_ok=True)
    lay.logs_dir.mkdir(parents=True, exist_ok=True)
    return lay


@pytest.fixture
def published(monkeypatch):
    monkeypatch.setattr(auto_migrate, "is_authoring", lambda environ=None: False)
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 0)
    monkeypatch.setattr(auto_migrate, "_audit", lambda *args, **kwargs: True)
    monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["new2"])
    monkeypatch.setattr(migrate, "current_revisions", lambda settings: ["old1"])
    monkeypatch.setattr(auto_migrate, "_known_revisions", lambda settings: {"old1", "new2"})


def _stop_message(layout, monkeypatch, scenario, tmp_path) -> str:
    """Runs the published start up to the failure and returns the plain message it stops with."""
    settings, _ = load_or_create(layout)
    if scenario == "backup refused":
        def refuse(*args, **kwargs):
            raise migrate.MigrationError("Backup failed (pg_dump)")
        monkeypatch.setattr(migrate, "run_migration", refuse)
    elif scenario == "upgrade failed after a verified backup":
        taken = tmp_path / "db-taken.dump"
        taken.write_bytes(b"backup")

        def fail_after_backup(*args, **kwargs):
            error = migrate.MigrationError("alembic upgrade failed")
            error.backup_path = taken
            raise error
        monkeypatch.setattr(migrate, "run_migration", fail_after_backup)
    elif scenario == "unknown revision":
        monkeypatch.setattr(migrate, "current_revisions", lambda settings: ["future9"])
    elif scenario == "several heads":
        monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["a1", "b2"])
    elif scenario == "sync job still running":
        monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 1)
    elif scenario == "heads unreadable":
        def unreadable(settings):
            raise migrate.MigrationError("alembic heads failed")
        monkeypatch.setattr(migrate, "head_revisions", unreadable)
    with pytest.raises(auto_migrate.MigrationStop) as caught:
        auto_migrate.run_published(settings, None, wait_seconds=0, poll_seconds=0, sleep=lambda s: None)
    return str(caught.value)


def _supervisor(layout) -> supervisor.Supervisor:
    sup = supervisor.Supervisor(layout)
    sup.log = lambda message: None
    sup.settings.values["UI_PORT"] = str(_free_port())   # the supervisor loads its own settings
    return sup


def _request(port: int, path: str, method: str = "GET"):
    data = b"{}" if method == "POST" else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=data)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


def _serve_until_answering(sup, layout, message: str):
    port = int(sup.settings.values["UI_PORT"])
    thread = threading.Thread(target=sup._serve_status_page, args=(message,), daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            _request(port, "/")
            break
        except OSError:
            time.sleep(0.1)
    return port, thread


SCENARIOS = ["backup refused", "upgrade failed after a verified backup", "unknown revision", "several heads",
             "sync job still running", "heads unreadable"]


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_each_failure_serves_only_the_plain_page_with_503(scenario, layout, published, tmp_path, monkeypatch):
    message = _stop_message(layout, monkeypatch, scenario, tmp_path)
    assert message and "تعذّر" in message
    sup = _supervisor(layout)
    port, thread = _serve_until_answering(sup, layout, message)
    try:
        status, body = _request(port, "/")
        assert status == 503
        assert "المنصة غير متاحة الآن" in body
        assert message.replace("<", "").replace(">", "") in body
        assert body.startswith("<!DOCTYPE html>")
    finally:
        layout.stop_request.write_text("stop", encoding="utf-8")
        thread.join(10)
        assert not thread.is_alive()


def test_no_api_is_reachable_while_the_page_is_served(layout, published, tmp_path, monkeypatch):
    message = _stop_message(layout, monkeypatch, "several heads", tmp_path)
    sup = _supervisor(layout)
    port, thread = _serve_until_answering(sup, layout, message)
    try:
        for path, method in [("/api/runtime-mode", "GET"), ("/api/strategy", "GET"), ("/api/admin/permissions", "GET"),
                             ("/api/strategy/numbering", "POST"), ("/anything", "GET")]:
            status, body = _request(port, path, method)
            assert status == 503, path
            assert body.startswith("<!DOCTYPE html>"), path
            assert '"published"' not in body and '"items"' not in body and "application/json" not in body, path
    finally:
        layout.stop_request.write_text("stop", encoding="utf-8")
        thread.join(10)


def test_stop_request_ends_the_page(layout, published, tmp_path, monkeypatch):
    message = _stop_message(layout, monkeypatch, "backup refused", tmp_path)
    sup = _supervisor(layout)
    port, thread = _serve_until_answering(sup, layout, message)
    assert _request(port, "/")[0] == 503
    layout.stop_request.write_text("stop", encoding="utf-8")
    thread.join(10)
    assert not thread.is_alive()
    with pytest.raises(OSError):
        _request(port, "/")
    assert not layout.stop_request.exists()


def test_supervisor_state_records_the_failure_and_the_message(layout, published, tmp_path, monkeypatch):
    sup = _supervisor(layout)
    stop = auto_migrate.MigrationStop("تعذّر تحديث قاعدة البيانات، تم أخذ نسخة احتياطية في 2026-12-21 19:00. راجع دليل الرجوع.")
    def failing_start():
        raise stop
    monkeypatch.setattr(sup, "_start_all", failing_start)
    monkeypatch.setattr(sup, "_stop_all", lambda: None)
    monkeypatch.setattr(sup, "_serve_status_page", lambda message, on_ready=None: on_ready and on_ready())
    assert sup.run() == 1
    state = json.loads(layout.state_file.read_text(encoding="utf-8"))
    assert state["status"] == "failed"
    assert state["message"] == str(stop)


def test_state_becomes_failed_only_once_the_page_is_answering(layout, published, tmp_path, monkeypatch):
    sup = _supervisor(layout)
    stop = auto_migrate.MigrationStop("تعذّر تحديث قاعدة البيانات، تم أخذ نسخة احتياطية في 2026-12-21 19:00. راجع دليل الرجوع.")

    def failing_start():
        raise stop
    monkeypatch.setattr(sup, "_start_all", failing_start)
    monkeypatch.setattr(sup, "_stop_all", lambda: None)
    seen_before_page = {}
    real_serve = sup._serve_status_page

    def serve_and_check(message, on_ready=None):
        seen_before_page["state"] = json.loads(layout.state_file.read_text(encoding="utf-8")).get("status") \
            if layout.state_file.exists() else None
        real_serve(message, on_ready=on_ready)
    monkeypatch.setattr(sup, "_serve_status_page", serve_and_check)
    thread = threading.Thread(target=sup.run, daemon=True)
    thread.start()
    port = int(sup.settings.values["UI_PORT"])
    deadline = time.monotonic() + 10
    state_failed = False
    while time.monotonic() < deadline:
        if layout.state_file.exists() and json.loads(layout.state_file.read_text(encoding="utf-8")).get("status") == "failed":
            state_failed = True
            break
        time.sleep(0.05)
    assert state_failed
    assert _request(port, "/")[0] == 503     # the page answers as soon as the state says failed
    assert seen_before_page.get("state") != "failed"
    layout.stop_request.write_text("stop", encoding="utf-8")
    thread.join(10)
    assert not thread.is_alive()


def test_unknown_start_failure_still_reports_failed_state(layout, monkeypatch):
    sup = _supervisor(layout)
    def failing_start():
        raise RuntimeError("database refused")
    monkeypatch.setattr(sup, "_start_all", failing_start)
    monkeypatch.setattr(sup, "_stop_all", lambda: None)
    thread, errors = _run_supervisor_in_background(sup)
    state = _wait_for_failed_state(layout)
    try:
        assert not errors
        assert state["status"] == "failed"
        assert "database refused" in state["message"]
    finally:
        layout.stop_request.write_text("stop", encoding="utf-8")
        thread.join(10)


# ---------------------------------------------------------------- backup records

def _fake_pg_tools(monkeypatch):
    """pg_dump writes the file given after -f / --file; pg_restore --list prints a listing."""
    from subprocess import CompletedProcess

    def fake_run(args, **kwargs):
        args = [str(a) for a in args]
        if any(a.endswith("pg_restore") or a.endswith("pg_restore.exe") for a in args) or "--list" in args:
            return CompletedProcess(args, 0, stdout="; listing\n", stderr="")
        if "--file" in args:
            target = args[args.index("--file") + 1]
        else:
            target = args[args.index("-f") + 1]
        from pathlib import Path
        Path(target).write_bytes(b"custom-format dump bytes")
        return CompletedProcess(args, 0, stdout="", stderr="")
    return fake_run


def test_start_time_backup_record_has_the_scheduled_format_and_origin(layout, monkeypatch):
    settings, _ = load_or_create(layout)
    monkeypatch.setattr(migrate.procs, "run", _fake_pg_tools(monkeypatch))
    target = layout.backups_dir / "db-20261221T120000Z-0033_source_review_items.dump"
    layout.backups_dir.mkdir(parents=True, exist_ok=True)
    migrate.take_verified_backup(settings, None, target, log=lambda message: None)
    record = json.loads(target.with_suffix(".json").read_text(encoding="utf-8"))
    scheduled_keys = set(backups.backup_record(backup_id="x", started_at="s", completed_at="c", size_bytes=1,
                                               storage_location="p", sha256="h", origin=backups.SCHEDULED_ORIGIN))
    assert scheduled_keys <= set(record)
    assert record["status"] == "SUCCESS"
    assert record["origin"] == "نسخة قبل التحديث"
    assert record["backup_id"] == target.stem
    assert record["storage_location"] == str(target)
    assert record["size_bytes"] == target.stat().st_size
    assert len(record["sha256"]) == 64
    assert record["started_at"] <= record["completed_at"]


def test_monitor_shows_the_start_time_backup(layout, monkeypatch):
    settings, _ = load_or_create(layout)
    monkeypatch.setattr(migrate.procs, "run", _fake_pg_tools(monkeypatch))
    layout.backups_dir.mkdir(parents=True, exist_ok=True)
    target = layout.backups_dir / "db-20261221T120000Z-0033_source_review_items.dump"
    migrate.take_verified_backup(settings, None, target, log=lambda message: None)
    shown = system_monitor.latest_backup(str(layout.backups_dir))
    assert shown is not None
    assert shown["origin"] == "نسخة قبل التحديث"
    assert shown["backup_id"] == target.stem


def test_scheduled_and_start_time_records_are_listed_newest_first(layout, monkeypatch):
    folder = layout.backups_dir
    folder.mkdir(parents=True, exist_ok=True)
    base = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)

    def write(name, when, origin):
        stamp = when.isoformat(timespec="seconds")
        record = backups.backup_record(backup_id=name, started_at=stamp, completed_at=stamp, size_bytes=10,
                                       storage_location=str(folder / f"{name}.dump"), sha256="ab" * 32, origin=origin)
        (folder / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    write("20261220T090000Z-aaaa", base, backups.SCHEDULED_ORIGIN)
    write("db-20261221T080000Z-0033", base + timedelta(days=1), backups.START_ORIGIN)
    write("20261221T060000Z-bbbb", base + timedelta(days=1, hours=-2), backups.SCHEDULED_ORIGIN)
    (folder / "broken.json").write_text("{not json", encoding="utf-8")
    failed = backups.backup_record(backup_id="failed", started_at="x", completed_at="x", size_bytes=0,
                                   storage_location="x", sha256="x", origin=backups.SCHEDULED_ORIGIN)
    failed["status"] = "FAILED"
    (folder / "failed.json").write_text(json.dumps(failed), encoding="utf-8")

    listed = backups.list_backup_records(str(folder))
    assert [r["backup_id"] for r in listed] == ["db-20261221T080000Z-0033", "20261221T060000Z-bbbb", "20261220T090000Z-aaaa"]
    assert [r["origin"] for r in listed] == ["نسخة قبل التحديث", "نسخة مجدولة", "نسخة مجدولة"]
    assert system_monitor.latest_backup(str(folder))["backup_id"] == "db-20261221T080000Z-0033"


def test_scheduled_backup_writes_the_shared_record(layout, monkeypatch):
    monkeypatch.setenv("BACKUP_DIR", str(layout.backups_dir))
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://db-user@127.0.0.1:5432/db")
    monkeypatch.setattr(backups.subprocess, "run", _fake_pg_tools(monkeypatch))
    record = backups.backup_postgres()
    assert record["origin"] == "نسخة مجدولة"
    assert record["status"] == "SUCCESS"
    assert set(record) == set(backups.backup_record(backup_id="x", started_at="s", completed_at="c", size_bytes=1,
                                                    storage_location="p", sha256="h", origin="o"))


def test_default_backup_folder_is_the_runtime_folder_when_backup_dir_is_unset(layout, monkeypatch):
    monkeypatch.delenv("BACKUP_DIR", raising=False)
    monkeypatch.setattr(home, "layout", lambda: layout)
    assert backups.default_backup_dir() == str(layout.backups_dir)
    assert system_monitor.latest_backup(backups.default_backup_dir()) is None


def test_explicit_backup_dir_wins_over_the_default(layout, monkeypatch, tmp_path):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setattr(home, "layout", lambda: layout)
    assert backups.default_backup_dir() == str(tmp_path / "elsewhere")


def _run_supervisor_in_background(sup):
    """Runs sup.run() in a thread; returns (thread, errors) so an exception escaping run() is visible."""
    errors = []

    def target():
        try:
            sup.run()
        except BaseException as exc:   # noqa: BLE001 - the test reports what escaped
            errors.append(exc)
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, errors


def _wait_for_failed_state(layout, timeout=10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if layout.state_file.exists():
            state = json.loads(layout.state_file.read_text(encoding="utf-8"))
            if state.get("status") == "failed":
                return state
        time.sleep(0.05)
    return {}


def test_the_page_is_still_served_when_stopping_the_children_fails(layout, published, tmp_path, monkeypatch):
    """Regression: the migration-stop branch must still serve the page when stopping the children raises.
    Before the fix the exception escaped the except block, so no page was bound and the start simply died."""
    message = _stop_message(layout, monkeypatch, "several heads", tmp_path)
    sup = _supervisor(layout)
    monkeypatch.setattr(sup, "_start_all", lambda: (_ for _ in ()).throw(auto_migrate.MigrationStop(message)))

    def failing_stop():
        raise RuntimeError("redis shutdown failed")
    monkeypatch.setattr(sup, "_stop_all", failing_stop)
    thread, errors = _run_supervisor_in_background(sup)
    port = int(sup.settings.values["UI_PORT"])
    state = _wait_for_failed_state(layout)
    try:
        assert not errors, f"run() let an exception escape: {errors!r}"
        assert state, "the state never reported failed"
        status, body = _request(port, "/")
        assert status == 503
        assert message.replace("<", "").replace(">", "") in body
    finally:
        layout.stop_request.write_text("stop", encoding="utf-8")
        thread.join(10)


def test_a_generic_start_failure_also_serves_the_plain_page(layout, monkeypatch):
    """Every failure branch serves the status page. The page carries a plain message; the technical detail stays in the state."""
    sup = _supervisor(layout)

    def failing_start():
        raise RuntimeError("database refused")
    monkeypatch.setattr(sup, "_start_all", failing_start)
    monkeypatch.setattr(sup, "_stop_all", lambda: None)
    thread, errors = _run_supervisor_in_background(sup)
    port = int(sup.settings.values["UI_PORT"])
    state = _wait_for_failed_state(layout)
    try:
        assert not errors, f"run() let an exception escape: {errors!r}"
        assert state.get("status") == "failed"
        assert "database refused" in state.get("message", "")
        status, body = _request(port, "/")
        assert status == 503
        assert "تعذّر تشغيل المنصة" in body
        assert "database refused" not in body
        assert "RuntimeError" not in body
    finally:
        layout.stop_request.write_text("stop", encoding="utf-8")
        thread.join(10)
