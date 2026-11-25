"""Startup guard: the database schema must be exactly the code's Alembic head.

The application never creates or alters schema on its own. Schema changes come
only from the explicit, backup-gated migration step:

    python -m sharakat_runtime migrate        (native runtime)
    deploy/migrate.sh                         (Linux systemd deployment)
"""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from sqlalchemy import inspect, text

# uvicorn configures "uvicorn.error" at INFO (it carries "Application startup complete");
# the app itself configures no logging, so this is the logger that reaches api.log.
logger = logging.getLogger("uvicorn.error")

MIGRATE_HINT = "run: python -m sharakat_runtime migrate (Linux systemd deployment: deploy/migrate.sh)"


class SchemaRevisionError(RuntimeError):
    """The database is not at the code's migration head; the API refuses to start."""


@lru_cache(maxsize=1)
def code_heads() -> tuple[str, ...]:
    """Head revision(s) of the migration scripts shipped with this code (no database access)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    return tuple(sorted(ScriptDirectory.from_config(config).get_heads()))


def database_revisions(bind) -> list[str] | None:
    """Revisions recorded in alembic_version; None when the table does not exist."""
    with bind.connect() as connection:
        if not inspect(connection).has_table("alembic_version"):
            return None
        return sorted(str(v) for v in connection.execute(text("SELECT version_num FROM alembic_version")).scalars())


def verify_schema_revision(bind) -> str:
    """Return the revision, or raise SchemaRevisionError if it is missing or not the code head."""
    expected = list(code_heads())
    current = database_revisions(bind)
    if current is None:
        raise SchemaRevisionError(
            "The database has no alembic_version table: its schema is not managed by migrations "
            f"(empty, or created outside Alembic). Refusing to start; {MIGRATE_HINT}.")
    if current != expected:
        raise SchemaRevisionError(
            f"Database schema revision {current or '[none]'} does not match the code head {expected}. "
            f"Refusing to start; {MIGRATE_HINT}.")
    logger.info("Schema guard passed: database revision %s equals the code head", current[0])
    return current[0]
