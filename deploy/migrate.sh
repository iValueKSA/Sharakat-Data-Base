#!/bin/sh
# Explicit, backup-gated migration for the Linux (systemd) deployment.
#
#   backup (pg_dump custom format) -> verify (non-empty + pg_restore --list + sha256)
#   -> alembic upgrade head
#
# Nothing is upgraded unless the backup is verified. Run it manually as the
# sharakat user (or via `systemctl start sharakat-migrate.service`), with the
# platform environment loaded:
#
#   sudo -u sharakat sh -c 'set -a; . /etc/sharakat/platform.env; set +a; \
#       /opt/sharakat/current/deploy/migrate.sh --dry-run'
#
# Requires DATABASE_URL and BACKUP_DIR. Credentials are passed to pg_dump through
# PG* environment variables, never on the command line, and never printed.
set -eu
cd "$(dirname "$0")/.."   # release root: alembic.ini and migrations/ live here

PY="${SHARAKAT_PYTHON:-/opt/sharakat/venv/bin/python}"
DRY_RUN=0
case "${1:-}" in
    --dry-run) DRY_RUN=1 ;;
    "") ;;
    *) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

: "${DATABASE_URL:?DATABASE_URL is not set; refusing to migrate an implicit database}"
: "${BACKUP_DIR:?BACKUP_DIR is not set; a verified backup is required before migrating}"

# Split DATABASE_URL into PG* variables (shell-quoted) and a masked copy for display.
eval "$("$PY" - <<'PYEOF'
import os, shlex
from sqlalchemy.engine import make_url
url = make_url(os.environ["DATABASE_URL"])
if not url.drivername.startswith("postgresql"):
    raise SystemExit("DATABASE_URL must be a PostgreSQL URL")
for key, value in (("PGHOST", url.host or "localhost"), ("PGPORT", str(url.port or 5432)),
                   ("PGUSER", url.username or ""), ("PGPASSWORD", url.password or ""),
                   ("PGDATABASE", url.database or "")):
    print(f"export {key}={shlex.quote(value)}")
print(f"MASKED_URL={shlex.quote(url.render_as_string(hide_password=True))}")
PYEOF
)"

HEAD_COUNT="$("$PY" -m alembic heads 2>/dev/null | grep -c . || true)"
if [ "$HEAD_COUNT" -ne 1 ]; then
    echo "REFUSED: the migration scripts have $HEAD_COUNT heads; expected exactly 1." >&2
    exit 1
fi
TARGET="$("$PY" -m alembic heads 2>/dev/null | awk 'NF{print $1; exit}')"
CURRENT="$("$PY" -m alembic current 2>/dev/null | awk 'NF{print $1; exit}')"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$BACKUP_DIR/db-$STAMP-${CURRENT:-empty}.dump"

echo "Database:         $MASKED_URL"
echo "Current revision: ${CURRENT:-none (empty database)}"
echo "Target revision:  $TARGET"
if [ "$CURRENT" = "$TARGET" ]; then
    echo "Already at the target revision: nothing to migrate, no backup taken."
    exit 0
fi
if [ "$DRY_RUN" -eq 1 ]; then
    echo "Backup would be:  $BACKUP"
    echo "Dry run: no backup taken, no migration run, nothing changed."
    exit 0
fi

mkdir -p "$BACKUP_DIR"
if [ -e "$BACKUP" ]; then
    echo "REFUSED: $BACKUP already exists." >&2
    exit 1
fi
echo "Backing up the database to $BACKUP"
if ! pg_dump --format=custom --no-owner --no-acl --file="$BACKUP"; then
    rm -f "$BACKUP"
    echo "REFUSED: pg_dump failed; the database was NOT migrated." >&2
    exit 1
fi
if [ ! -s "$BACKUP" ]; then
    rm -f "$BACKUP"
    echo "REFUSED: the backup is empty; the database was NOT migrated." >&2
    exit 1
fi
if ! pg_restore --list "$BACKUP" >/dev/null; then
    echo "REFUSED: pg_restore --list cannot read $BACKUP; the database was NOT migrated." >&2
    exit 1
fi
SHA="$(sha256sum "$BACKUP" | awk '{print $1}')"
echo "$SHA  $(basename "$BACKUP")" > "$BACKUP.sha256"
echo "Backup verified: $(wc -c < "$BACKUP") bytes, sha256 $SHA"

echo "Running alembic upgrade head (${CURRENT:-empty} -> $TARGET)"
if ! "$PY" -m alembic upgrade head; then
    echo "FAILED: alembic upgrade failed. The pre-migration backup is $BACKUP" >&2
    exit 1
fi
AFTER="$("$PY" -m alembic current 2>/dev/null | awk 'NF{print $1; exit}')"
echo "Before: ${CURRENT:-empty}"
echo "After:  $AFTER"
echo "Backup: $BACKUP"
