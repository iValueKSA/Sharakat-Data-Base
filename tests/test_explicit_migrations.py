"""Explicit, backup-gated migrations (V2) and a fail-closed DATABASE_URL (V6)."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from sharakat_runtime import config, home, procs

ROOT = Path(__file__).resolve().parents[1]


def _settings(tmp_path):
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    return settings


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- AUTO_MIGRATE
def test_auto_migrate_defaults_to_false(tmp_path):
    assert config.DEFAULTS["AUTO_MIGRATE"] == "false"
    assert _settings(tmp_path).flag("AUTO_MIGRATE") is False


def _start_default_mode(tmp_path, monkeypatch, auto_migrate):
    from sharakat_runtime import migrate, postgres, redis_server, supervisor
    settings = _settings(tmp_path)
    if auto_migrate is None:
        settings.values.pop("AUTO_MIGRATE", None)          # unset: falls back to DEFAULTS
    else:
        settings.values["AUTO_MIGRATE"] = auto_migrate
    ran, migrations, spawned = [], [], []
    monkeypatch.setattr(postgres, "locate", lambda s: tmp_path)
    for name in ("init_cluster", "start", "ensure_database"):
        monkeypatch.setattr(postgres, name, lambda *a, **k: None)
    monkeypatch.setattr(redis_server, "resolve", lambda *a, **k: redis_server.Engine("redis", Path("redis-server"), {}))
    monkeypatch.setattr(redis_server, "port_in_use", lambda port: False)
    monkeypatch.setattr(redis_server, "ping", lambda s: True)
    monkeypatch.setattr(procs, "run", lambda args, **k: ran.append([str(a) for a in args]))
    monkeypatch.setattr(migrate, "run_migration",
                        lambda *a, **k: migrations.append(a) or {"status": "migrated", "backup_path": "b.dump"})
    from sharakat_runtime import auto_migrate
    # Published start: the backup-gated migration at start (sharakat_runtime/auto_migrate.py), recorded here.
    monkeypatch.setattr(auto_migrate, "run_published",
                        lambda *a, **k: migrations.append("published-start") or {"status": "migrated", "backup_path": "b.dump"})
    sup = supervisor.Supervisor(settings.layout)
    sup.settings = settings
    monkeypatch.setattr(sup, "_spawn", lambda child: spawned.append(child.name))
    monkeypatch.setattr(sup, "_wait_http", lambda path, timeout: None)
    sup._start_all()
    state = json.loads(settings.layout.state_file.read_text(encoding="utf-8"))
    log = (settings.layout.logs_dir / "supervisor.log")
    return ran, migrations, spawned, state, log.read_text(encoding="utf-8") if log.exists() else ""


@pytest.mark.parametrize("value", [None, "false", "0", ""])
def test_published_start_runs_the_backup_gated_migration_before_serving(tmp_path, monkeypatch, value):
    """2026-12-21: a published start migrates by itself (backup first). AUTO_MIGRATE no longer decides this."""
    ran, migrations, spawned, state, _ = _start_default_mode(tmp_path, monkeypatch, value)
    assert spawned == ["api", "worker", "scheduler"]
    assert migrations == ["published-start"]
    assert not any("alembic" in " ".join(args) for args in ran)
    assert state["components"]["migrations"].startswith("migrated")


def test_explicit_auto_migrate_true_warns_and_uses_the_backup_gated_path(tmp_path, monkeypatch):
    ran, migrations, spawned, state, log = _start_default_mode(tmp_path, monkeypatch, "true")
    assert len(migrations) == 1                             # migrate.run_migration, not a bare alembic call
    assert not any("alembic" in " ".join(args) for args in ran)
    assert "WARNING: AUTO_MIGRATE=true" in log
    assert "AUTO_MIGRATE=true" in state["components"]["migrations"]


def test_no_launcher_or_unit_enables_auto_migrate():
    offenders = []
    for path in [*ROOT.glob("*.bat"), *ROOT.glob("*.sh"), *(ROOT / "scripts" / "native").glob("*"),
                 *(ROOT / "deploy").rglob("*")]:
        if path.is_file() and re.search(r"AUTO_MIGRATE\s*=\s*(1|true|yes|on)", path.read_text(encoding="utf-8", errors="replace"), re.I):
            offenders.append(path.name)
    assert offenders == []


# ---------------------------------------------------------------- migrate command
class FakeTools:
    """Stands in for pg_dump / pg_restore / alembic via procs.run; records the order."""

    def __init__(self, dump_rc=0, dump_bytes=b"PGDMP-fake", list_rc=0, list_out="; Archive\n1; TABLE x\n", alembic_rc=0):
        self.calls, self.envs = [], []
        self.dump_rc, self.dump_bytes, self.list_rc, self.list_out, self.alembic_rc = (
            dump_rc, dump_bytes, list_rc, list_out, alembic_rc)

    def __call__(self, args, env=None, **kwargs):
        args = [str(a) for a in args]
        self.envs.append(env or {})
        tool = Path(args[0]).stem if "alembic" not in args else "alembic"
        self.calls.append((tool, args))
        if tool == "pg_dump":
            target = Path(args[args.index("-f") + 1])
            if self.dump_bytes is not None:
                target.write_bytes(self.dump_bytes)
            return SimpleNamespace(returncode=self.dump_rc, stdout="", stderr="")
        if tool == "pg_restore":
            return SimpleNamespace(returncode=self.list_rc, stdout=self.list_out, stderr="")
        return SimpleNamespace(returncode=self.alembic_rc, stdout="", stderr="")

    @property
    def tools(self):
        return [tool for tool, _ in self.calls]


def _migrate_env(tmp_path, monkeypatch, tools, current=(["0029_x"], ["0030_y"]), heads=("0030_y",)):
    from sharakat_runtime import migrate
    settings = _settings(tmp_path)
    revisions = iter(current)
    monkeypatch.setattr(migrate, "head_revisions", lambda s: list(heads))
    monkeypatch.setattr(migrate, "current_revisions", lambda s: next(revisions))
    monkeypatch.setattr(procs, "run", tools)
    return migrate, settings


def test_migrate_runs_upgrade_only_after_a_verified_backup(tmp_path, monkeypatch):
    tools = FakeTools()
    migrate, settings = _migrate_env(tmp_path, monkeypatch, tools)
    messages = []
    summary = migrate.run_migration(settings, None, messages.append)
    assert tools.tools == ["pg_dump", "pg_restore", "alembic"]           # backup -> verify -> upgrade
    assert tools.calls[1][1][1:3] == ["--list", summary["backup_path"]]
    backup = Path(summary["backup_path"])
    assert backup.parent == settings.layout.backups_dir and backup.name.startswith("db-") and backup.name.endswith("-0029_x.dump")
    record = json.loads(backup.with_suffix(".json").read_text(encoding="utf-8"))
    assert record["sha256"] == summary["backup_sha256"] and len(record["sha256"]) == 64
    assert summary["status"] == "migrated" and summary["after"] == "0030_y"
    assert any(m.startswith("Before: 0029_x") for m in messages) and any(m.startswith("After:  0030_y") for m in messages)


@pytest.mark.parametrize("tools, reason", [
    (FakeTools(dump_rc=1), "pg_dump"),
    (FakeTools(dump_bytes=b""), "empty"),
    (FakeTools(list_rc=1), "pg_restore --list"),
    (FakeTools(list_out=""), "pg_restore --list"),
])
def test_migrate_refuses_when_the_backup_or_its_verification_fails(tmp_path, monkeypatch, tools, reason):
    migrate, settings = _migrate_env(tmp_path, monkeypatch, tools)
    with pytest.raises(migrate.MigrationError, match=re.escape(reason)):
        migrate.run_migration(settings, None, lambda m: None)
    assert "alembic" not in tools.tools


def test_migrate_dry_run_changes_nothing(tmp_path, monkeypatch):
    tools = FakeTools()
    migrate, settings = _migrate_env(tmp_path, monkeypatch, tools)
    messages = []
    summary = migrate.run_migration(settings, None, messages.append, dry_run=True)
    assert tools.calls == []
    assert summary["status"] == "dry-run" and summary["current"] == "0029_x" and summary["target"] == "0030_y"
    assert not Path(summary["backup_path"]).exists()
    assert any("Backup would be:" in m for m in messages)


def test_migrate_skips_backup_when_already_at_head(tmp_path, monkeypatch):
    tools = FakeTools()
    migrate, settings = _migrate_env(tmp_path, monkeypatch, tools, current=(["0030_y"],))
    assert migrate.run_migration(settings, None, lambda m: None)["status"] == "up-to-date"
    assert tools.calls == []


def test_migrate_refuses_multiple_heads(tmp_path, monkeypatch):
    tools = FakeTools()
    migrate, settings = _migrate_env(tmp_path, monkeypatch, tools, heads=("a", "b"))
    with pytest.raises(migrate.MigrationError, match="heads"):
        migrate.run_migration(settings, None, lambda m: None)
    assert tools.calls == []


def test_migrate_never_prints_or_passes_the_password_on_the_command_line(tmp_path, monkeypatch):
    tools = FakeTools()
    migrate, settings = _migrate_env(tmp_path, monkeypatch, tools)
    password = settings.get("POSTGRES_PASSWORD")
    messages = []
    summary = migrate.run_migration(settings, None, messages.append)
    assert password not in json.dumps(summary) and all(password not in m for m in messages)
    assert "***" in summary["database"]
    assert all(password not in " ".join(args) for _, args in tools.calls)
    assert tools.envs[0]["PGPASSWORD"] == password                     # via environment only


def test_mask_url_hides_only_the_password():
    from sharakat_runtime.migrate import mask_url
    assert mask_url("postgresql+psycopg://user:s3cr%40t@db.example:5432/app") == "postgresql+psycopg://user:***@db.example:5432/app"
    assert mask_url("sqlite:////tmp/x.db") == "sqlite:////tmp/x.db"


def test_migrate_command_is_available_with_dry_run():
    from sharakat_runtime import cli
    parser = cli.build_parser()
    assert parser.parse_args(["migrate", "--dry-run"]).dry_run is True
    assert parser.parse_args(["migrate"]).dry_run is False


# ---------------------------------------------------------------- fail-closed DATABASE_URL
def _env_without_database_url():
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def test_app_database_refuses_to_start_without_database_url():
    result = subprocess.run([sys.executable, "-c", "import app.database"], cwd=ROOT, env=_env_without_database_url(),
                            capture_output=True, text=True, timeout=120)
    assert result.returncode != 0
    assert "DATABASE_URL is not set" in result.stderr


def test_alembic_refuses_to_run_without_database_url():
    result = subprocess.run([sys.executable, "-m", "alembic", "current"], cwd=ROOT, env=_env_without_database_url(),
                            capture_output=True, text=True, timeout=120)
    assert result.returncode != 0
    assert "DATABASE_URL is not set" in result.stderr


FALLBACK_PATTERNS = [
    re.compile(r"al-ahsa-live\.db"),
    re.compile(r"(getenv|environ\.get)\(\s*[\"']DATABASE_URL[\"']\s*,\s*[\"'][^\"']+[\"']"),
    re.compile(r"^\s*sqlalchemy\.url\s*=\s*\S", re.M),
]


def test_no_repo_path_or_implicit_database_fallback_in_runtime_code():
    files = [*(ROOT / "app").rglob("*.py"), *(ROOT / "migrations").glob("*.py"), ROOT / "alembic.ini",
             ROOT / "scripts" / "local_database_setup.py", *(ROOT / "sharakat_runtime").glob("*.py")]
    offenders = [f"{path.relative_to(ROOT)}: {pattern.pattern}"
                 for path in files for pattern in FALLBACK_PATTERNS
                 if pattern.search(path.read_text(encoding="utf-8"))]
    assert offenders == []


def test_runtime_environment_sets_database_url_and_no_sqlite_path(tmp_path):
    env = config.app_environment(_settings(tmp_path))
    assert env["DATABASE_URL"].startswith("postgresql+psycopg://")
    assert "LOCAL_SQLITE_PATH" not in env


def test_legacy_sqlite_import_needs_an_explicit_path(monkeypatch):
    from sharakat_runtime import cli
    assert cli.build_parser().parse_args(["install", "--import-sqlite", "x.db"]).import_sqlite == "x.db"
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["install", "--import-sqlite"])
    setup = _load_module("local_database_setup_under_test", ROOT / "scripts" / "local_database_setup.py")
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/sharakat_local")
    monkeypatch.setenv("LOCAL_EXPECTED_DATABASE", "sharakat_local")
    monkeypatch.delenv("LOCAL_SQLITE_PATH", raising=False)
    with pytest.raises(RuntimeError, match="LOCAL_SQLITE_PATH is not set"):
        setup.import_local_data()


# ---------------------------------------------------------------- conftest guard
def test_conftest_guard_rejects_a_database_inside_the_repo(tmp_path, monkeypatch):
    conftest = _load_module("conftest_under_test", ROOT / "tests" / "conftest.py")
    inside = conftest.sqlite_path_inside_repo
    assert inside("sqlite:///./data/anything.db", cwd=ROOT) == (ROOT / "data" / "anything.db").resolve()
    assert inside(f"sqlite:///{(ROOT / 'x.db').as_posix()}") is not None
    assert inside(f"sqlite:///{(tmp_path / 'x.db').as_posix()}") is None
    assert inside("sqlite:///:memory:") is None
    assert inside("postgresql+psycopg://u:p@localhost/db") is None
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(ROOT / 'data' / 'al-ahsa-live.db').as_posix()}")
    with pytest.raises(pytest.UsageError, match="inside the repository"):
        conftest.pytest_configure(None)


def test_this_session_database_is_outside_the_repo():
    conftest = _load_module("conftest_session_check", ROOT / "tests" / "conftest.py")
    assert os.environ.get("DATABASE_URL")
    assert conftest.sqlite_path_inside_repo(os.environ["DATABASE_URL"]) is None


# ---------------------------------------------------------------- systemd units
UNITS = ROOT / "deploy" / "systemd"


@pytest.mark.parametrize("unit", ["sharakat-api.service", "sharakat-worker.service", "sharakat-beat.service"])
def test_services_do_not_depend_on_the_migrate_unit(unit):
    text = (UNITS / unit).read_text(encoding="utf-8")
    for line in text.splitlines():
        if re.match(r"\s*(Requires|After|Wants|BindsTo|Requisite|PartOf)\s*=", line):
            assert "sharakat-migrate" not in line, line


def test_migrate_unit_is_manual_and_backup_gated():
    unit = (UNITS / "sharakat-migrate.service").read_text(encoding="utf-8")
    target = (UNITS / "sharakat.target").read_text(encoding="utf-8")
    assert "Type=oneshot" in unit
    assert not re.search(r"^\s*\[Install\]\s*$", unit, re.M)   # never enabled, never started at boot
    assert not any("sharakat-migrate" in line for line in target.splitlines() if line.startswith("Wants="))
    assert "deploy/migrate.sh" in unit and "alembic upgrade" not in unit
    script = (ROOT / "deploy" / "migrate.sh").read_text(encoding="utf-8")
    order = [script.index("if ! pg_dump --format=custom"), script.index("if ! pg_restore --list"),
             script.index('if ! "$PY" -m alembic upgrade head')]
    assert order == sorted(order)
    assert "PGPASSWORD" in script and "--dbname" not in script   # credentials via environment only


# ---------------------------------------------------------------- retention keeps pre-migration backups
def test_daily_backup_retention_never_prunes_pre_migration_backups(tmp_path, monkeypatch):
    from app.backups import apply_retention
    monkeypatch.setenv("BACKUP_RETAIN_DAILY", "1")
    monkeypatch.setenv("BACKUP_RETAIN_WEEKLY", "0")
    monkeypatch.setenv("BACKUP_RETAIN_MONTHLY", "0")
    daily = ["20261120T010000Z-aaaa1111.dump", "20261121T010000Z-bbbb2222.dump"]
    premigration = ["db-20261101T000000Z-0028_x.dump", "db-20261115T000000Z-0029_y.dump"]
    for name in daily + premigration:
        (tmp_path / name).write_bytes(b"x")
        (tmp_path / name).with_suffix(".json").write_text("{}", encoding="utf-8")
    apply_retention(tmp_path)
    left = sorted(p.name for p in tmp_path.glob("*.dump"))
    assert left == sorted(premigration + ["20261121T010000Z-bbbb2222.dump"])   # own policy unchanged
    assert all((tmp_path / name).with_suffix(".json").exists() for name in premigration)


def test_head_revisions_run_alembic_in_the_platform_environment(tmp_path, monkeypatch):
    """Revision modules import app.database, so heads are read with DATABASE_URL from platform.env."""
    from sharakat_runtime import migrate
    seen = {}

    def fake_run(args, env=None, **kwargs):
        seen["args"], seen["env"] = [str(a) for a in args], env
        return SimpleNamespace(returncode=0, stdout="0030_booklet_coverage_phase1b (head)\n", stderr="")

    monkeypatch.setattr(procs, "run", fake_run)
    assert migrate.head_revisions(_settings(tmp_path)) == ["0030_booklet_coverage_phase1b"]
    assert seen["args"][-2:] == ["alembic", "heads"] or seen["args"][-1] == "heads"
    assert seen["env"]["DATABASE_URL"].startswith("postgresql+psycopg://")
