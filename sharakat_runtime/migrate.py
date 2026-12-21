"""Explicit, backup-gated database migrations.

Order, always: verified pg_dump backup -> `alembic upgrade head`. Nothing is
upgraded unless the backup exists, is non-empty, is readable by
`pg_restore --list`, and has a recorded SHA-256.

Used by `python -m sharakat_runtime migrate`, by `install` (which must bring a
new or restored database to the code's schema) and, only when an operator sets
AUTO_MIGRATE=true explicitly, by the supervisor.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from . import downloads, postgres, procs, services
from .config import Settings, app_environment
from .home import PROJECT_ROOT


class MigrationError(RuntimeError):
    """The migration was refused or failed. The database was not upgraded unless stated.

    `backup_path` is set only when the backup was taken and verified before the upgrade failed.
    """
    backup_path = None


def mask_url(url: str) -> str:
    """The URL with any password replaced by ***, safe to print or log."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<unparseable database URL>"
    if parts.password is None:
        return url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    netloc = f"{parts.username or ''}:***@{host}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def head_revisions(settings: Settings) -> list[str]:
    """Head revision(s) of the migration scripts in this checkout.

    Runs `alembic heads` in the platform environment, like every other alembic call:
    some revision modules import app.database, which requires DATABASE_URL. `heads`
    reads the scripts only; it does not connect to the database.
    """
    result = procs.run([services.PYTHON, "-m", "alembic", "heads"], env=app_environment(settings),
                       cwd=PROJECT_ROOT, timeout=300)
    if result.returncode != 0:
        raise MigrationError("Could not read the migration heads (alembic heads failed):\n" + (result.stderr or "")[-1500:])
    return sorted(line.split()[0] for line in (result.stdout or "").splitlines() if line.strip())


def current_revisions(settings: Settings) -> list[str]:
    """Revision(s) recorded in the database; [] for a database without alembic_version."""
    with postgres._connect_app(settings) as conn:   # noqa: SLF001 - same package
        exists = conn.execute("SELECT to_regclass('public.alembic_version') IS NOT NULL").fetchone()[0]
        if not exists:
            return []
        return sorted(row[0] for row in conn.execute("SELECT version_num FROM alembic_version").fetchall())


def backup_path(settings: Settings, revision: str, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    safe_revision = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (revision or "empty"))
    return settings.layout.backups_dir / f"db-{stamp}-{safe_revision}.dump"


def _pg_tool(pg_bin: Path | None, name: str) -> str:
    return str(postgres._tool(pg_bin, name)) if pg_bin else name   # noqa: SLF001


def take_verified_backup(settings: Settings, pg_bin: Path | None, target: Path, log=print) -> dict:
    """pg_dump (custom format) the app database to `target`, then verify it.

    Raises MigrationError if the dump fails, is empty, or pg_restore cannot list it.
    """
    params = settings.database_params()
    env = dict(os.environ, PGPASSWORD=params["password"], PGCONNECT_TIMEOUT="10")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise MigrationError(f"Backup file already exists, refusing to overwrite: {target}")
    log(f"Backing up the database to {target}")
    started = datetime.now(timezone.utc)
    dump = procs.run([_pg_tool(pg_bin, "pg_dump"), "--format=custom", "--no-owner", "--no-acl",
                      "-h", params["host"], "-p", str(params["port"]), "-U", params["user"],
                      "-d", params["dbname"], "-f", str(target)],
                     env=env, timeout=7200, log_path=settings.layout.logs_dir / "migrations.log")
    if dump.returncode != 0:
        target.unlink(missing_ok=True)   # a partial file is not a backup
        raise MigrationError("Backup failed (pg_dump); the database was NOT migrated. See logs/migrations.log")
    if not target.is_file() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        raise MigrationError("Backup file is missing or empty; the database was NOT migrated.")
    listing = procs.run([_pg_tool(pg_bin, "pg_restore"), "--list", str(target)], env=env, timeout=600)
    if listing.returncode != 0 or not (listing.stdout or "").strip():
        raise MigrationError(f"Backup verification failed (pg_restore --list) for {target}; "
                             "the database was NOT migrated.")
    from app.backups import START_ORIGIN, backup_record   # the same record format as the scheduled backup
    record = backup_record(backup_id=target.stem, started_at=started.isoformat(timespec="seconds"),
                           completed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           size_bytes=target.stat().st_size, storage_location=str(target),
                           sha256=downloads.sha256_file(target), origin=START_ORIGIN)
    record["verified_with"] = "pg_restore --list"
    target.with_suffix(".json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"Backup verified: {record['size_bytes']} bytes, sha256 {record['sha256']}")
    return record


def run_migration(settings: Settings, pg_bin: Path | None, log=print, dry_run: bool = False) -> dict:
    """Backup -> verify -> `alembic upgrade head`. Returns a summary dict.

    The database must be reachable. With dry_run nothing is written: no backup,
    no upgrade.
    """
    heads = head_revisions(settings)
    if len(heads) != 1:
        raise MigrationError(f"The migration scripts have {len(heads)} heads ({heads}); refusing to migrate.")
    target_revision = heads[0]
    before = current_revisions(settings)
    before_label = ",".join(before) or "none (empty database)"
    path = backup_path(settings, before[0] if len(before) == 1 else ("empty" if not before else "multiple"))
    summary = {"database": mask_url(settings.database_url), "current": before_label, "target": target_revision,
               "backup_path": str(path), "dry_run": dry_run}
    log(f"Database:         {summary['database']}")
    log(f"Current revision: {before_label}")
    log(f"Target revision:  {target_revision}")
    if before == [target_revision]:
        log("Already at the target revision: nothing to migrate, no backup taken.")
        summary.update(status="up-to-date", backup_path=None, after=before_label)
        return summary
    if dry_run:
        log(f"Backup would be:  {path}")
        log("Dry run: no backup taken, no migration run, nothing changed.")
        summary["status"] = "dry-run"
        return summary
    backup = take_verified_backup(settings, pg_bin, path, log)
    summary["backup_sha256"] = backup["sha256"]
    env = app_environment(settings, extra_path=[p for p in (pg_bin,) if p])
    log(f"Running alembic upgrade head ({before_label} -> {target_revision})")
    result = procs.run(services.alembic_command(), env=env, cwd=PROJECT_ROOT, timeout=3600,
                       log_path=settings.layout.logs_dir / "migrations.log")
    if result.returncode != 0:
        error = MigrationError(f"alembic upgrade failed; see logs/migrations.log. "
                               f"The pre-migration backup is {path}")
        error.backup_path = path
        raise error
    after = ",".join(current_revisions(settings)) or "none"
    log(f"Before: {before_label}")
    log(f"After:  {after}")
    log(f"Backup: {path}")
    summary.update(status="migrated", after=after)
    return summary
