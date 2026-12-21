"""No implicit schema changes (V2), import guard, BACKUP_DIR and transfer folder outside the repo."""
from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.models import Base
from app.schema_guard import SchemaRevisionError, code_heads, verify_schema_revision
from sharakat_runtime import config, home

ROOT = Path(__file__).resolve().parents[1]


def _engine(tmp_path, name="schema.db"):
    engine = create_engine(f"sqlite:///{(tmp_path / name).as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)          # conftest stamps the code head on create_all
    return engine


# ---------------------------------------------------------------- startup revision guard
def test_code_has_a_single_head():
    assert len(code_heads()) == 1


def test_guard_accepts_the_code_head(tmp_path):
    assert verify_schema_revision(_engine(tmp_path)) == code_heads()[0]


def test_guard_refuses_a_database_without_alembic_version(tmp_path):
    engine = _engine(tmp_path)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))
    with pytest.raises(SchemaRevisionError, match="no alembic_version table.*sharakat_runtime migrate"):
        verify_schema_revision(engine)


def test_guard_refuses_an_empty_database(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    with pytest.raises(SchemaRevisionError, match="no alembic_version table"):
        verify_schema_revision(engine)


def test_guard_refuses_a_revision_mismatch(tmp_path):
    engine = _engine(tmp_path)
    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num='0029_booklet_coverage_phase1'"))
    with pytest.raises(SchemaRevisionError, match=r"0029_booklet_coverage_phase1.*does not match.*sharakat_runtime migrate"):
        verify_schema_revision(engine)


def _start_app(monkeypatch, engine):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    with TestClient(main.app) as client:
        return client.get("/health/live").status_code


@pytest.mark.parametrize("break_schema", [
    "DROP TABLE alembic_version",
    "UPDATE alembic_version SET version_num='0029_booklet_coverage_phase1'",
])
def test_api_startup_refuses_unless_the_schema_is_at_head(tmp_path, monkeypatch, break_schema):
    engine = _engine(tmp_path)
    with engine.begin() as connection:
        connection.execute(text(break_schema))
    tables_before = set(Base.metadata.tables) & set(_table_names(engine))
    with pytest.raises(SchemaRevisionError, match="sharakat_runtime migrate"):
        _start_app(monkeypatch, engine)
    assert set(_table_names(engine)) >= tables_before          # nothing dropped, and
    assert _alembic_rows(engine) == ([] if "DROP" in break_schema else ["0029_booklet_coverage_phase1"])  # not "fixed"


def test_api_startup_refuses_an_empty_database_and_creates_nothing(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}", connect_args={"check_same_thread": False})
    with pytest.raises(SchemaRevisionError):
        _start_app(monkeypatch, engine)
    assert _table_names(engine) == []                          # no create_all on startup


def test_api_starts_when_the_schema_is_at_head(tmp_path, monkeypatch):
    assert _start_app(monkeypatch, _engine(tmp_path)) == 200


def _table_names(engine):
    from sqlalchemy import inspect
    return sorted(inspect(engine).get_table_names())


def _alembic_rows(engine):
    from sqlalchemy import inspect
    if not inspect(engine).has_table("alembic_version"):
        return []
    with engine.connect() as connection:
        return [row[0] for row in connection.execute(text("SELECT version_num FROM alembic_version"))]


# ---------------------------------------------------------------- static: no create_all in production code
PRODUCTION_DIRS = ("app", "sharakat_runtime")


def test_no_create_all_or_init_db_in_production_code():
    offenders = []
    for directory in PRODUCTION_DIRS:
        for path in (ROOT / directory).rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            for match in re.finditer(r"create_all\(|\binit_db\b", source):
                line = source[:match.start()].count("\n") + 1
                code = source.splitlines()[line - 1].split("#", 1)[0]
                if match.group(0) in code:
                    offenders.append(f"{path.relative_to(ROOT)}:{line}")
    assert offenders == []


def test_lifespan_checks_the_revision_and_never_creates_schema():
    tree = ast.parse((ROOT / "app" / "main.py").read_text(encoding="utf-8"))
    lifespan = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.AsyncFunctionDef) and node.name == "lifespan")
    calls = {getattr(node.func, "id", getattr(node.func, "attr", "")) for node in ast.walk(lifespan)
             if isinstance(node, ast.Call)}
    assert "verify_schema_revision" in calls
    assert not calls & {"init_db", "create_all"}
    # The revision check runs before anything writes (source seeding, bootstrap admin).
    order = [getattr(node.func, "id", getattr(node.func, "attr", "")) for node in ast.walk(lifespan)
             if isinstance(node, ast.Call)]
    assert order.index("verify_schema_revision") < order.index("seed_sources")


# ---------------------------------------------------------------- --import-sqlite only into an empty database
def _install_args(**overrides):
    values = {"import_sqlite": "legacy.db", "restore": None, "fresh": False}
    values.update(overrides)
    return argparse.Namespace(**values)


def test_import_sqlite_refuses_a_database_with_rows(tmp_path, monkeypatch):
    from sharakat_runtime import cli, postgres
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    monkeypatch.setattr(postgres, "tables_with_rows", lambda s: ["master_opportunities", "users"])
    monkeypatch.setattr(postgres, "database_is_empty", lambda s: False)
    with pytest.raises(SystemExit, match="Refusing --import-sqlite.*2 table"):
        cli._load_initial_data(_install_args(), settings, tmp_path)


def test_import_sqlite_refuses_an_existing_schema_without_rows(tmp_path, monkeypatch):
    from sharakat_runtime import cli, postgres
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    monkeypatch.setattr(postgres, "tables_with_rows", lambda s: [])
    monkeypatch.setattr(postgres, "database_is_empty", lambda s: False)
    with pytest.raises(SystemExit, match="Refusing --import-sqlite.*already has a schema"):
        cli._load_initial_data(_install_args(), settings, tmp_path)


def test_import_sqlite_proceeds_only_for_an_empty_database(tmp_path, monkeypatch):
    from sharakat_runtime import cli, postgres
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    monkeypatch.setattr(postgres, "tables_with_rows", lambda s: [])
    monkeypatch.setattr(postgres, "database_is_empty", lambda s: True)
    # Past the guard: it now looks for the named file (which does not exist here).
    with pytest.raises(SystemExit, match="SQLite database not found"):
        cli._load_initial_data(_install_args(import_sqlite=str(tmp_path / "missing.db")), settings, tmp_path)


# ---------------------------------------------------------------- BACKUP_DIR fails closed
def test_backup_uses_the_runtime_folder_when_backup_dir_is_unset(monkeypatch, tmp_path):
    """BACKUP_DIR unset: the runtime's own backup folder (absolute, outside the repository), never a relative one."""
    from sharakat_runtime import home
    from app import backups
    runtime_home = home.Layout(tmp_path / "home")
    monkeypatch.setattr(home, "layout", lambda: runtime_home)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://db-user@127.0.0.1:1/db")
    monkeypatch.delenv("BACKUP_DIR", raising=False)
    seen = {}

    def capture(args, **kwargs):
        seen["file"] = args[args.index("--file") + 1]
        raise RuntimeError("stop here: only the target folder is checked")
    monkeypatch.setattr(backups.subprocess, "run", capture)
    with pytest.raises(RuntimeError, match="stop here"):
        backups.backup_postgres()
    assert Path(seen["file"]).parent == runtime_home.backups_dir
    assert ROOT.resolve() not in Path(seen["file"]).resolve().parents


def test_system_status_reads_the_runtime_folder_when_backup_dir_is_unset(monkeypatch, tmp_path):
    from sharakat_runtime import home
    from app import main
    runtime_home = home.Layout(tmp_path / "home")
    monkeypatch.setattr(home, "layout", lambda: runtime_home)
    monkeypatch.setattr(main, "admin_auth", lambda token: None)
    monkeypatch.delenv("BACKUP_DIR", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    result = main.system_status(None)
    assert result.get("backup_error") is None
    assert result["last_backup"] is None   # the runtime folder is empty in this test


def test_no_relative_backup_dir_default_in_code():
    pattern = re.compile(r"getenv\(\s*[\"']BACKUP_DIR[\"']\s*,\s*[\"'][^\"']+[\"']")
    offenders = [str(path.relative_to(ROOT)) for directory in ("app", "sharakat_runtime", "scripts")
                 for path in (ROOT / directory).rglob("*.py") if pattern.search(path.read_text(encoding="utf-8"))]
    assert offenders == []


def test_native_runtime_sets_backup_dir_outside_the_repo(tmp_path):
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    env = config.app_environment(settings)
    backup_dir = Path(env["BACKUP_DIR"]).resolve()
    assert backup_dir == settings.layout.backups_dir.resolve()
    assert ROOT.resolve() not in backup_dir.parents


# ---------------------------------------------------------------- transfer folder outside the repo
def test_transfer_dir_defaults_to_the_runtime_home(tmp_path):
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    path = config.transfer_dir(settings)
    assert path == (tmp_path / "home" / "transfer").resolve()
    assert ROOT.resolve() not in path.parents


def test_transfer_dir_honours_an_outside_override(tmp_path):
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    settings.values["TRANSFER_DIR"] = str(tmp_path / "elsewhere")
    assert config.transfer_dir(settings) == (tmp_path / "elsewhere").resolve()


@pytest.mark.parametrize("inside", ["transfer", ".", "docs/transfer"])
def test_transfer_dir_inside_the_repo_is_refused(tmp_path, inside):
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    settings.values["TRANSFER_DIR"] = str(ROOT / inside)
    with pytest.raises(RuntimeError, match="inside the project folder"):
        config.transfer_dir(settings)


def test_runtime_home_inside_the_repo_cannot_hold_transfers(tmp_path):
    settings = config.Settings({}, home.Layout(ROOT / ".sharakat"))
    with pytest.raises(RuntimeError, match="inside the project folder"):
        config.transfer_dir(settings)


def test_cli_never_builds_transfer_paths_under_the_project():
    source = (ROOT / "sharakat_runtime" / "cli.py").read_text(encoding="utf-8")
    assert 'PROJECT_ROOT / "transfer"' not in source
    assert "transfer_dir(settings)" in source


# ---------------------------------------------------------------- guard success is logged
def test_guard_logs_one_info_line_with_the_revision(tmp_path, caplog):
    import logging
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        revision = verify_schema_revision(_engine(tmp_path))
    lines = [r.getMessage() for r in caplog.records if r.name == "uvicorn.error" and "Schema guard passed" in r.getMessage()]
    assert lines == [f"Schema guard passed: database revision {revision} equals the code head"]


# ---------------------------------------------------------------- ATTACHMENT_DIR fails closed
def test_system_status_reports_missing_attachment_dir(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "admin_auth", lambda token: None)
    monkeypatch.delenv("ATTACHMENT_DIR", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    result = main.system_status(None)
    assert result["attachments_size_bytes"] is None and result["attachment_error"] == "ATTACHMENT_DIR is not set"


def test_no_relative_attachment_dir_default_in_code():
    pattern = re.compile(r"getenv\(\s*[\"']ATTACHMENT_DIR[\"']\s*,\s*[\"'][^\"']+[\"']")
    offenders = [str(path.relative_to(ROOT)) for directory in ("app", "sharakat_runtime", "scripts")
                 for path in (ROOT / directory).rglob("*.py") if pattern.search(path.read_text(encoding="utf-8"))]
    assert offenders == []


def test_native_runtime_sets_attachment_dir_outside_the_repo(tmp_path):
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    attachment_dir = Path(config.app_environment(settings)["ATTACHMENT_DIR"]).resolve()
    assert attachment_dir == settings.layout.attachments_dir.resolve()
    assert ROOT.resolve() not in attachment_dir.parents
