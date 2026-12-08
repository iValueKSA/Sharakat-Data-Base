# Deployment (staging / production, no Docker)

This runbook covers a Linux fleet managed directly with systemd units and nginx. The units and the HTTPS proxy
configuration are in [`deploy/`](../../deploy). For a single server on any OS (Windows Server, Linux or macOS),
including HTTPS, start at boot and external databases, use the native runtime's server mode instead; see
[server.md](server.md). For a workstation, see [native-runtime.md](native-runtime.md).

## Topology

| Component | Runs as | Notes |
|---|---|---|
| HTTPS edge | nginx ([`deploy/nginx.conf`](../../deploy/nginx.conf)) | The only public listener (80 redirects to 443). Serves `app/static` and proxies everything else to the API. |
| API + UI | `sharakat-api.service` (uvicorn on `127.0.0.1:8000`) | Trusts `X-Forwarded-*` only from `FORWARDED_ALLOW_IPS` (the proxy, `127.0.0.1`). |
| Worker | `sharakat-worker.service` (Celery, `source_sync,maintenance,notifications`) | Runs the daily `pg_dump` backup, so it needs `postgresql-client-16`. |
| Scheduler | `sharakat-beat.service` (Celery Beat) | Exactly one per environment. |
| Migrations | `sharakat-migrate.service` (manual one-shot: [`deploy/migrate.sh`](../../deploy/migrate.sh)) | Never automatic: no unit requires it and `sharakat.target` doesn't pull it in. It takes a verified `pg_dump` backup, then runs `alembic upgrade head`. |
| PostgreSQL 16 | Managed service or a dedicated host | Private network only. |
| Redis 7 | Managed service or a dedicated host | Private network only, with authentication (and TLS where available). |

`sharakat.target` starts and stops the platform as a whole. It never runs migrations.

## Server layout

```
/opt/sharakat/releases/<version>/   one directory per release (git tag or archive), read-only
/opt/sharakat/current -> releases/<version>   symlink switched on release and rollback
/opt/sharakat/venv/                 Python 3.12 virtual environment (rebuilt when requirements.txt changes)
/etc/sharakat/platform.env          secrets and settings: root:sharakat, mode 0640, written by the secret manager
/var/lib/sharakat/                  BACKUP_DIR, ATTACHMENT_DIR and run/ (Beat schedule), owned by sharakat
```

## First-time server setup

1. Install packages: `python3.12 python3.12-venv nginx postgresql-client-16` (Debian/Ubuntu via the PGDG
   repository for the client), plus `certbot` if certificates come from ACME.
2. Create the service account and directories:
   `useradd --system --home /var/lib/sharakat sharakat` and
   `install -d -o sharakat -g sharakat /var/lib/sharakat/{backups,attachments,run}`.
3. Write `/etc/sharakat/platform.env` from the secret manager. Variable names are listed in
   [`.env.example`](../../.env.example). Required values:
   * `ENVIRONMENT=production` (or `staging`)
   * PostgreSQL `DATABASE_URL`
   * authenticated `REDIS_URL`
   * `SECRET_KEY`
   * HTTPS `PUBLIC_BASE_URL`
   * exact `CORS_ORIGINS`
   * `FORWARDED_ALLOW_IPS=127.0.0.1`
   * `BACKUP_DIR=/var/lib/sharakat/backups`
   * `SYNC_REMOVAL_RECONCILIATION_ENABLED`: **an explicit release decision**. `true` lets confirmed
     repeated misses (guarded by the population-drop and second-scan checks) mark records removed from
     source; `false` records misses only. Unset means `true` in the application. Native workstations
     always run with `false`. Record the chosen value in the release log. Since 2026-12-08 the hourly
     status-lifecycle task honours it too: with `false` the miss counter changes no status.
   * `POST_SYNC_AUTO_RESOLUTION`: `strict` (default) or `off`. After a successful sync, `strict` closes only
     review items the master already settles plus the condition-based stale-review rules
     (`app/stale_review_rules.py`); `off` closes nothing. The blanket "keep current" never runs automatically.
   * `FURAS_AUTO_PROMOTION`: `gated` (default) or `off`. After each successful, complete Furas sync, `gated`
     promotes that sync's Al-Ahsa rows behind the duplicate gate: a row becomes a new opportunity only with no
     reference match (raw or normalized), no same normalized title and no cross-source candidate scoring ≥ 0.75;
     a certain match is linked and anything else opens a review item (`FURAS_PROMOTION_MATCH_REVIEW`). One audit
     event per created, linked or queued row. `off` leaves promotion to the manual `promote-furas` command, which
     runs the same gate (`--dry-run` first, then `--apply --plan … --backup-id …`).
   * `ATTACHMENT_DIR=/var/lib/sharakat/attachments`
   * the bootstrap admin
   * SMTP settings

   Protected environments refuse to start with SQLite, without Redis or `SECRET_KEY`, with wildcard CORS or
   trusted proxies, or with a non-HTTPS public URL.
4. Copy `deploy/systemd/*` to `/etc/systemd/system/`, then run `systemctl daemon-reload` and
   `systemctl enable sharakat.target`.
5. Copy `deploy/nginx.conf` to `/etc/nginx/conf.d/sharakat.conf`, set `server_name` and the certificate paths,
   then run `nginx -t && systemctl reload nginx`. Keep certificate private keys out of the repository.
   Certificates come either from a managed load balancer or from automated ACME renewal.

## Release

1. Confirm that staging has been validated with this exact release, and that a recent backup has been verified
   by a restore ([database-restore.md](database-restore.md)).
2. Put the release in `/opt/sharakat/releases/<version>`. Use a tagged git checkout or an archive with a
   recorded SHA-256, never an unpinned branch. If `requirements.txt` changed, run
   `/opt/sharakat/venv/bin/pip install -r requirements.txt`.
3. Switch the symlink: `ln -sfn releases/<version> /opt/sharakat/current`.
4. Run the migration explicitly. It is the only way the schema changes; nothing migrates on start.
   1. Preview, which changes nothing:
      `sudo -u sharakat sh -c 'set -a; . /etc/sharakat/platform.env; set +a; /opt/sharakat/current/deploy/migrate.sh --dry-run'`.
      It prints the masked database URL, the current and target revisions and the backup path.
   2. If the release has a migration, stop the worker and Beat first (`systemctl stop sharakat-worker sharakat-beat`)
      so nothing writes during it.
   3. Run it: `systemctl start sharakat-migrate.service`, then `journalctl -u sharakat-migrate -n 50`.
      The order is always:
      1. `pg_dump --format=custom` to `$BACKUP_DIR/db-<UTC timestamp>-<current revision>.dump`;
      2. verify it (non-empty, `pg_restore --list` succeeds, SHA-256 written next to it);
      3. only then `alembic upgrade head`.

      If the backup or its verification fails, nothing is migrated. Stop the rollout if it fails or reports more
      than one Alembic head.
   4. Record the backup path, its SHA-256 and the before/after revisions in the deployment log.
5. Restart the services: `systemctl restart sharakat-api sharakat-worker sharakat-beat`. The worker finishes
   its running jobs first (up to 2 minutes).
6. Smoke check:
   * `/health/live` and `/health/ready` through the HTTPS URL
   * login, dashboard, sources and opportunities
   * CSV and XLSX exports

   Don't trigger every source adapter as a deployment test.
7. Check the worker and Beat heartbeats, queue depth, source schedules and the latest backup manifest. Trigger a
   single controlled source sync only when the release plan approves it.
8. Record the release version and archive SHA-256, the migration revision and pre-migration backup, the smoke
   results and the operator in the deployment log.

## Rollback

Point `current` back to the previous release, then restart `sharakat-api`, `sharakat-worker` and `sharakat-beat`.
Never downgrade the database automatically. If the new migration isn't backward compatible with the old
release, ship a forward fix instead (see [rollback.md](rollback.md)).

## Operations

* Status: `systemctl status 'sharakat-*'`
* Logs: `journalctl -u sharakat-api -u sharakat-worker -u sharakat-beat -f`
* Read-only stack check (staging): `sudo -u sharakat env $(cat /etc/sharakat/platform.env | xargs) /opt/sharakat/venv/bin/python scripts/verify_production_stack.py`,
  run from `/opt/sharakat/current` (see [staging.md](staging.md)).

## Repository guard

Data, large files and secrets must never reach GitHub. [`scripts/repo_guard.py`](../../scripts/repo_guard.py)
enforces this in three places. It uses only the Python standard library.

* **Pre-push hook** ([`.githooks/pre-push`](../../.githooks/pre-push)). Enable it once per clone with
  `git config core.hooksPath .githooks`. It checks every commit being pushed and refuses the push on any finding.
  It finds Python through `REPO_GUARD_PYTHON`, then `python3`, `python`, and `py -3`.
* **CI** (`repo-guard` job in [`ci.yml`](../../.github/workflows/ci.yml)): the commits of each pull request and
  push, plus the entire history on pushes to `main` and on the weekly schedule.
* **On demand**: `python scripts/repo_guard.py --all-history` (all branches), `--range A..B`, or `--staged`.

It fails on:

* forbidden paths: database dumps and backups, SQLite files, logs, env files (except `*.example`), `.cache/`,
  `.local/`, `tmp/`, `transfer/`, validation data exports under `docs/validation/`, downloaded source bundles,
  `release/**/*.sql`, and GeoJSON;
* blobs over 1 MB;
* secrets: private keys, AWS/GitHub/Slack tokens, URLs with inline credentials, and literal
  password/secret/token/API-key assignments.

Findings print the path, rule and line. A value is shown as at most its first 4 characters followed by `***`.

Exceptions live in [`.repo-guard-allow.yml`](../../.repo-guard-allow.yml):

* exact paths for large files and approved path exceptions (for example an approved GeoJSON);
* `path` + `fingerprint` for a secret-pattern exception. The fingerprint is printed with the finding; it is a hash
  of the line, never the value.

Every entry needs a one-line `reason`. **A change to the allowlist requires review**, like any other change that
lets data past a security control. Never allowlist a real credential: rotate it instead.

GitHub secret scanning and push protection must stay enabled on the repository. The guard complements them; it
does not replace them.
