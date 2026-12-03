"""`recover-stale-jobs --database-url` runs the recovery pass against an explicit database without printing it."""
import subprocess
from types import SimpleNamespace

from sharakat_runtime import cli


SECRET_URL = "postgresql://127.0.0.1:5999/disposable_copy"


def test_recover_stale_jobs_accepts_database_url_and_passes_it_to_the_recovery_process(monkeypatch, capsys):
    calls = []

    def fake_run(command, env=None, cwd=None):
        calls.append({"command": command, "database_url": env["DATABASE_URL"]})
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(cli, "load", lambda layout: None)
    monkeypatch.setattr(cli, "resolve_layout", lambda: None)
    monkeypatch.setattr(cli, "app_environment", lambda settings: {"DATABASE_URL": "postgresql://installed/unused"})
    monkeypatch.setattr(subprocess, "run", fake_run)

    args = cli.build_parser().parse_args(["recover-stale-jobs", "--database-url", SECRET_URL])
    assert cli.cmd_recover_stale_jobs(args) == 0
    assert calls[0]["command"][-3:] == ["-m", "app.sync_guard", "--recover"]
    assert calls[0]["database_url"] == SECRET_URL
    output = capsys.readouterr().out
    assert SECRET_URL not in output and "disposable_copy" not in output


def test_recover_stale_jobs_without_override_keeps_the_installed_database(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "load", lambda layout: None)
    monkeypatch.setattr(cli, "resolve_layout", lambda: None)
    monkeypatch.setattr(cli, "app_environment", lambda settings: {"DATABASE_URL": "postgresql://installed/db"})
    monkeypatch.setattr(subprocess, "run", lambda command, env=None, cwd=None: calls.append(env["DATABASE_URL"]) or subprocess.CompletedProcess(command, 0))
    cli.cmd_recover_stale_jobs(SimpleNamespace(database_url=None))
    assert calls == ["postgresql://installed/db"]


def test_recover_stale_jobs_rejects_non_database_urls(monkeypatch):
    monkeypatch.setattr(cli, "load", lambda layout: None)
    monkeypatch.setattr(cli, "resolve_layout", lambda: None)
    monkeypatch.setattr(cli, "app_environment", lambda settings: {})
    try:
        cli.cmd_recover_stale_jobs(SimpleNamespace(database_url="http://example.test/x"))
    except SystemExit as exc:
        assert "--database-url must be" in str(exc)
    else:
        raise AssertionError("expected SystemExit")
