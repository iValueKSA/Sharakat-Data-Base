"""A fresh install (empty database -> `alembic upgrade head`) must reach head without replaying the migrations.

Replaying 0014 onward on a schema built from the models fails with DuplicateTable/DuplicateColumn, so migrations/env.py
builds the head schema from the models, adds the reference rows and stamps head. Existing databases never take that path.
The check runs on a throwaway SQLite file: the PostgreSQL-only parts (pg_trgm, gin index) are skipped there.
The partial-target path (legacy import to 0016) is PostgreSQL-only (its migrations use ALTER COLUMN) and was checked on PostgreSQL.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[1]


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    env.update(DATABASE_URL=url, PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)


@pytest.fixture
def empty_url(tmp_path):
    return f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}"


def test_fresh_empty_database_upgrades_to_head_with_reference_rows(empty_url):
    result = _alembic(empty_url, "upgrade", "head")
    assert result.returncode == 0, (result.stderr or result.stdout)[-800:]
    engine = create_engine(empty_url)
    with engine.connect() as connection:
        versions = [row[0] for row in connection.execute(text("SELECT version_num FROM alembic_version"))]
        assert versions == ["0038_source_link_status"]
        assert connection.execute(text("SELECT COUNT(*) FROM asset_facility_types")).scalar_one() == 9
        assert connection.execute(text("SELECT COUNT(*) FROM asset_facility_type_aliases")).scalar_one() == 8
    tables = set(inspect(engine).get_table_names())
    assert {"opportunity_authority_sector", "source_review_items", "investor_accounts", "investor_favourites"} <= tables
    columns = {c["name"] for c in inspect(engine).get_columns("source_opportunities")}
    assert {"link_status", "link_checked_at", "link_checked_url", "link_final_url", "link_strike_at"} <= columns
    engine.dispose()
    # Head is stamped and already current: a second upgrade is a no-op that succeeds.
    assert _alembic(empty_url, "upgrade", "head").returncode == 0


def test_current_on_an_empty_database_creates_nothing_and_reports_no_revision(tmp_path):
    path = tmp_path / "empty_current.db"
    url = f"sqlite:///{path.as_posix()}"
    result = _alembic(url, "current")
    assert result.returncode == 0, (result.stderr or result.stdout)[-800:]
    assert "0038" not in result.stdout and "(head)" not in result.stdout
    import sqlite3
    with sqlite3.connect(path) as conn:
        tables = sorted(row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    assert tables == [], tables


@pytest.mark.parametrize("command", [("heads",), ("history",), ("check",)])
def test_other_read_only_commands_on_an_empty_database_create_nothing(tmp_path, command):
    path = tmp_path / "empty_readonly.db"
    _alembic(f"sqlite:///{path.as_posix()}", *command)
    import sqlite3
    with sqlite3.connect(path) as conn:
        tables = sorted(row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    assert tables == [], tables


def test_a_stamped_database_never_takes_the_fresh_branch(tmp_path):
    """The fresh branch runs only when the database has no tables at all. A database with an alembic_version row
    (every live database) always has that table, so it is never 'empty': an upgrade to head must be a no-op for it,
    and must not create the model tables."""
    import sqlite3
    path = tmp_path / "stamped.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        conn.execute("INSERT INTO alembic_version (version_num) VALUES ('0038_source_link_status')")
    result = _alembic(f"sqlite:///{path.as_posix()}", "upgrade", "head")
    assert result.returncode == 0, (result.stderr or result.stdout)[-800:]
    with sqlite3.connect(path) as conn:
        tables = sorted(row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"))
        versions = [row[0] for row in conn.execute("SELECT version_num FROM alembic_version")]
    assert tables == ["alembic_version"]
    assert versions == ["0038_source_link_status"]

