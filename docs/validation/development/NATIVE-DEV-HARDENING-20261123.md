# Native Dev Environment Hardening (2026-11-23)

- Root: `C:\Users\MCC\OneDrive - iValue\Desktop\Sharakat-Data-Base`.
- Input: `FEATURE-PARITY-AUDIT-20261123.md` (including its addendum).
- Workstation: Windows 11, native runtime, Garnet 2.2.13, PostgreSQL 16.
- No secret value appears in this report.

## BRANCH / COMMITS
Branch `chore/native-dev-hardening`, created from `main` @ `b48438f`. **Not pushed and not merged.** The author for
every commit is `MCC`, applied per commit with the user's approval (the global git config was not changed).

| Commit | Content |
|---|---|
| `fa933ab` | docs: add the new-workstation baseline and feature parity audit reports (both re-scanned for all 5 `platform.env` secrets first: 0 hits) |
| `de4ac09` | feat(runtime): dev start mode, Garnet secret off argv, frontend no-cache parity (code, tests, runbook) |
| *(this report)* | docs: native dev hardening report |

## FILES_MODIFIED
**In the repository:**

| File | Change |
|---|---|
| `sharakat_runtime/supervisor.py` | dev mode (`MODE_DEV`): only the API child; no worker, beat or migrations; mode in state file; sets `SHARAKAT_WORKER_DISABLED=dev-mode` for the API |
| `sharakat_runtime/cli.py` | `start --dev`, `restart --dev`, `supervise --dev`; `status` prints the mode; `start` reports mode mismatches |
| `sharakat_runtime/redis_server.py` | Garnet password moved to `<home>/config/garnet-auth.conf` (owner-only), passed via `--config-import-path` |
| `sharakat_runtime/procs.py` | `redact_args()` / `redact_text()`; all `starting:` and command log lines are masked |
| `app/main.py` | `/health/ready` reports `worker: disabled_dev_mode` and `mode: dev` only in dev mode (ignored in staging/production); frontend `Cache-Control: no-cache` + `Expires` |
| `Start Platform (Dev).bat` | **new** launcher (`bootstrap.ps1 start --dev`) |
| `tests/test_native_runtime.py` | +9 tests: dev mode, default unchanged, readiness, launchers, redaction, Garnet config |
| `tests/test_frontend_cache_headers.py` | **new**, 7 tests |
| `docs/runbooks/native-runtime.md` | dev mode and Garnet config / rotation notes |
| `docs/validation/development/NATIVE-DEV-HARDENING-20261123.md` | this report |

**Outside the repository:**
- `%LOCALAPPDATA%\Sharakat\config\platform.env`: `REDIS_PASSWORD` rotated.
- `%LOCALAPPDATA%\Sharakat\config\garnet-auth.conf`: new file.
- `%LOCALAPPDATA%\Sharakat\config\test-databases.env`: new; holds the test role's password.
- Disposable test role and databases on the local cluster (see TEST_DB_SETUP).
- The scratchpad `partial_start.py` was **deleted** (replaced by dev mode). The other helper scripts remain in the
  session scratchpad.

## DEV_START_MODE
**Usage:**
- Windows: `Start Platform (Dev).bat`, or `scripts\native\bootstrap.ps1 start --dev` (also `restart --dev`).
- Linux/macOS: `bash sharakat.sh start --dev`.
- `Stop Platform.bat` / `stop` and `status` work for both modes.

**Behaviour:**
- Starts PostgreSQL → Garnet → API only.
- The supervisor still restarts the API if it crashes. There is no worker or beat to restart.
- Migrations are skipped, so dev mode never writes to the app database by itself.

**Live verification** (started with the real launcher path, `bootstrap.ps1 start --dev --no-browser`):

`status` output:
```
Platform: RUNNING (running; dev mode)
  postgres    running
  redis       running (garnet)
  migrations  skipped (dev mode)
  worker      disabled (dev mode)
  scheduler   disabled (dev mode)
  api         running
  health/ready: {'status': 'ready', 'checks': {'database': 'ok', 'redis': 'ok', 'worker': 'disabled_dev_mode'}, 'mode': 'dev', 'note': 'Celery worker and scheduler are intentionally not running (dev mode).'}
```

Processes (counted, no command lines shown):

| Process | Count |
|---|---|
| supervisor | 2 (venv launcher + interpreter) |
| uvicorn API | 2 (launcher + interpreter) |
| Garnet | 1 |
| postgres | 7 |
| **Celery worker** | **0** |
| **Celery beat** | **0** |

## DEFAULT_START_UNCHANGED
**Yes, verified by tests and the code diff, not by a live default start.** A live default start would launch the
worker and beat, which this task forbids.

- `test_default_mode_still_spawns_api_worker_and_beat_without_the_dev_marker` asserts that default mode spawns
  `api`, `worker` and `scheduler` with no dev marker in their environment, and records `mode: default`.
- `test_dev_launcher_starts_dev_mode_and_default_launcher_is_unchanged`: `Start Platform.bat` is byte-unchanged
  and still calls `start` without `--dev`.
- In default mode `/health/ready` still returns 503 when no worker heartbeat exists. Only the explicit dev
  marker changes the worker check, and never in staging or production
  (`test_readiness_reports_the_worker_as_intentionally_disabled_only_in_dev_mode`).

## GARNET_SECRET_CMDLINE
Checked from the live process command line; only presence was recorded.

| | `--password` flag | `REDIS_PASSWORD` value present | `--config-import-path` |
|---|---|---|---|
| Before (Garnet started by the old code) | **present** | **present** | absent |
| After (dev start with the new code and the rotated password) | absent | **absent** | present |

- `<home>\config\garnet-auth.conf` holds `AuthenticationMode` and `Password`. Its ACL is owner-only
  (`DESKTOP-JB3F1SO\MCC:(F)`, inheritance removed), like `platform.env`.
- A throwaway Garnet probe (port 63799, dummy password) confirmed that a config-file-only password is enforced:
  the correct password authenticates; no password and a wrong password are rejected.

## GARNET_SECRET_IN_LOGS
| | `redis.log` and other runtime logs |
|---|---|
| Before | 3 full occurrences in `redis.log` `starting:` lines. They were redacted in place during the parity-audit addendum. |
| After restart | **0 hits** for the new password across `logs\`, `run\` and the reports. The new `starting:` line reads `GarnetServer.exe --config-import-path <path> --bind 127.0.0.1 --port 63790 --lua --aof --recover --checkpointdir …`. |

`procs.redact_args` masks the following in every logged command line (`spawn`, `run`, `run_logged`):
- values after `--password`, `--requirepass`, `--masterauth`, `--pass`, `-a` and `--auth-password`;
- `user:secret@` in URLs;
- `password=`, `token=` and `secret=`-style assignments.

These are covered by `test_redact_args_masks_flag_values_urls_and_assignments` and by
`test_spawn_and_run_logs_never_contain_secrets`, which exercises real spawns.

## REDIS_PASSWORD_ROTATED + API_RECONNECT
- **Rotated: YES.** A new 43-character URL-safe value was generated locally with the runtime's own
  `config._secret()`. It was written atomically to `platform.env` (owner-only ACL) and to `garnet-auth.conf`
  together, while the platform was stopped.
- The value was never printed or committed. The other `platform.env` keys are unchanged.
- **API reconnect: YES.** After the dev start, `/health/ready` reports `redis: ok`: the API authenticated to Garnet
  with the rotated password from `REDIS_URL`.
- The old password fragment that a diagnostic listing printed into the conversation transcript is now void.

## FRONTEND_CACHE_HEADERS
| | Baseline nginx (`6b4bb75:deploy/nginx.conf`) | HEAD before | Now |
|---|---|---|---|
| `/`, `/static/*` (HTML/JS/CSS) | `location / { expires -1; … }` → `Expires: <now − 1 s>` + `Cache-Control: no-cache` on 200/201/204/206/301/302/303/304/307/308 | none (ETag/Last-Modified only) | **`Cache-Control: no-cache`, `Expires: <now − 1 s>`** on the same status set (also on 304) |
| `/api/*`, `/health/*` | not added (proxied) | none | none (unchanged) |
| 404 for a missing static file | not added (status not in the set) | none | none |

Live check: `/`, `/static/app.js` and `/static/styles.css` return `cache-control: no-cache` with `expires` one
second before `date`, and a conditional 304 keeps both headers. `/api/health` and `/health/ready` have neither.
Covered by `tests/test_frontend_cache_headers.py`, 7 tests, all passing.

## TEST_DB_SETUP
Everything is on the local PostgreSQL 16 cluster (127.0.0.1:54329), separate from the application database
`sharakat_local` and role `sharakat`. The app database was never connected to for writing.

**Role:** `documents_test`, `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE`. The name is required by the documents
test guard. Its password was generated locally and stored only in `%LOCALAPPDATA%\Sharakat\config\test-databases.env`
(owner-only ACL).

**Databases**, all owned by `documents_test`, `pg_trgm` created by the superuser:

| Database | Used by | Initial state |
|---|---|---|
| `documents_mvp_test` | 7 documents tests + migration round-trip | test fixtures drop/recreate the schema themselves |
| `document_collection_phase2_test` | 4 concurrency tests | restore of `data-share/al-ahsa-platform-20261123.dump` + `alembic upgrade head` (0028) |
| `furas_replay` | offline replay | same snapshot restore + upgrade to head |
| `furas_checkpoint_test` | advisory-lock test | empty (locks only) |
| `furas_alias_test` | 2 alias tests | empty current schema (`create_all`), reset before every run (the guard requires 0 sources) |

**How the guards are satisfied:**
- The test guards require specific hostnames (`documents-mvp-pg-test`, `doccollection-pilot-pg16-20261118`,
  `furas-replay-db`). The URLs keep those hostnames and add libpq `hostaddr=127.0.0.1&port=54329`, so the
  connection goes to the local cluster without editing the hosts file.
- Each URL was verified with `SELECT current_database(), current_user, inet_server_port()`.
- **`DATABASE_URL` was set only inside the pytest subprocess**, to the disposable documents database. Two
  constraints require this: the documents fixture requires `DATABASE_URL == DOCUMENTS_TEST_DATABASE_URL`, and
  `migrations/env.py` takes its URL from `DATABASE_URL`. If it were unset, the round-trip test would migrate the
  repo's legacy SQLite file instead.
- The runner asserts that no URL names `sharakat_local` or role `sharakat`.

**Left in place:** the role and the 5 disposable databases remain on the cluster for re-runs. To remove them, drop
the 5 databases and the role as the superuser, and delete `test-databases.env`.

## NOT_RUN_16_RESULTS
Final clean run: all databases reset or re-restored first, the tests selected by node ID. **12 passed, 4 failed.**

| # | Test | Result | Notes |
|---|---|---|---|
| 1 | `test_opportunity_documents::test_api_exposes_only_exact_approved_documents_grouped_by_source` | **PASSED** | |
| 2 | `…::test_document_publication_constraints_and_source_scoped_deduplication` | **PASSED** | |
| 3 | `…::test_api_returns_only_latest_approved_document_version` | **PASSED** | |
| 4 | `…::test_url_validation_rejects_unsafe_and_unassociated_destinations` | **PASSED** | |
| 5 | `…::test_source_page_fallback_and_rights_gate_hide_direct_urls` | **PASSED** | |
| 6 | `…::test_mode_d_candidate_keeps_unknown_currency_hidden_and_page_only` | **PASSED** | |
| 7 | `…::test_furas_3188_booklet_mode_d_is_exact_and_page_only_in_disposable_api` | **PASSED** | |
| 8 | `test_opportunity_documents_migration_postgres::test_0027_upgrade_preserves_legacy_rows_enforces_gates_and_downgrades` | **PASSED** | 0026 → head (0028) → 0026 → head round-trip |
| 9 | `test_document_collection_postgres_concurrency::test_two_concurrent_celery_invocations_serialize_then_replay_idempotently` | **FAILED (data-dependent)** | All serialization and idempotent-replay assertions pass. Only the last line fails: `count(OpportunityDocument) == 1` gives 0, because the test assumes the accepted snapshot containing **Document 1**. |
| 10 | `…::test_postgres_staging_interruption_resumes_without_partial_candidate_or_lost_history` | **PASSED** | |
| 11 | `…::test_postgres_refresh_versions_candidate_and_rediscovery_preserves_published_document` | **FAILED (data-dependent)** | Needs `OpportunityDocument id=1` on provider record `01-26-017001-42008` (SourceOpportunity 3188 → Master 597); absent in the `data-share` snapshot |
| 12 | `…::test_concurrent_candidate_approval_is_idempotent_and_never_publishes` | **FAILED (data-dependent)** | Concurrent approval gives `APPROVED` with exactly one audit and **no publication**. Only the final `count(OpportunityDocument) == 1` fails (Document 1 absent). |
| 13 | `test_furas_offline_replay::test_concurrent_replay_of_same_known_furas_record_is_write_idempotent` | **FAILED (data-dependent, see note)** | The duplicate concurrent replay wrote one `INSERT system_events` (`SYSTEM_REEVALUATION` of review 1218). That review was created seconds earlier by the test's own setup step, which reconciles the 2026-11-23 snapshot record to the 2026-11-05 capture and found a `full_description` conflict. The replay, review and service code is unchanged since `6b4bb75`; the test expects a snapshot that matches the capture. |
| 14 | `test_nationwide_expansion_safety::test_postgres_prevents_concurrent_owners_of_same_resume_scope` | **PASSED** | |
| 15 | `test_source_identity_aliases::test_all_75_approved_aliases_apply_resolve_and_rollback_in_isolated_postgres` | **PASSED** | |
| 16 | `…::test_concurrent_application_has_one_mapping_and_one_application_audit` | **PASSED** | |

No test was marked PASS without running. Tests 9, 11, 12 and 13 need the accepted production snapshot (with
Document 1, and matching the Furas capture), which this workstation does not have. No synthetic Document 1 was
fabricated to force them green.

## MIGRATION_0028_ROUNDTRIP
**PASSED.** `test_0027_upgrade_preserves_legacy_rows_enforces_gates_and_downgrades` ran against the disposable
`documents_mvp_test`:
- seed at 0026;
- `upgrade head`: version `0028_document_collection_engine` asserted;
- `downgrade 0026_source_identity_aliases`;
- `upgrade head` again: `0028` asserted;
- the legacy rows and publication gates are enforced throughout.

This exercises the 0028 early-return guard on a clean upgrade path.

Separately, both snapshot databases upgraded cleanly to `0028` with `alembic upgrade head`.

## FULL_SUITE_RESULT
The full suite ran with the disposable-database variables set, so the 16 are included.

**846 collected → 832 passed, 5 failed, 9 skipped (138 s).**
- 846 = 830 previous + 16 new (9 runtime + 7 cache-header).
- **Failed (5):** tests 9, 11, 12 and 13 above (data-dependent), plus
  `test_source_tls::test_mwan_context_keeps_strict_tls_and_loads_only_pinned_source_issuer` (the known Windows
  certificate-store environment issue; out of scope).
- **Skipped (9):** `test_dashboard_video_hero.py` (feature removed).
- **NOT_RUN:** none.

## SECRET_LEAK_RESCAN
**0 hits.** Scanned for every 8-character window of all 6 secrets (`POSTGRES_PASSWORD`,
`POSTGRES_SUPERUSER_PASSWORD`, `REDIS_PASSWORD` (rotated), `SECRET_KEY`, `BOOTSTRAP_ADMIN_PASSWORD`, and the test
role password), in UTF-8 and UTF-16, across 2,419 files:
- `%LOCALAPPDATA%\Sharakat\logs` and `run`;
- the session scratchpad and background-task outputs;
- the repo's `docs/`, `tests/`, `sharakat_runtime/`, `app/`, `scripts/` and `Start Platform (Dev).bat`.

The two committed reports were scanned before their commit, and the code commit's files were scanned before
commit.

## APP_DB_MUTATIONS
**NONE during this task.** The application database `sharakat_local` was compared before the test work and after
the full suite:

| | Inserts | Updates | Deletes | Rows | Tables | Alembic |
|---|---|---|---|---|---|---|
| Before | 68,937 | 7,645 | 0 | 68,937 | 42 | `0028_document_collection_engine` |
| After | 68,937 | 7,645 | 0 | 68,937 | 42 | `0028_document_collection_engine` |

- Dev mode ran no migrations.
- No rows were created since the dev start (11:06:15 UTC). The only later timestamp is a pre-existing session's
  `expires_at`.

**Pre-task observation:** the counter rose by 4 inserts between the parity-audit addendum and this task's
baseline. These are `audit_events` 3777–3780 at 10:52 and 10:54 UTC, written by **user 1** via
`POST /api/admin/review-workbench/field_conflict/1211/recommendation-shown`. That is a signed-in browser session
viewing a review (one event row plus one `ADMIN_ACTION` row per view). The audit only sent anonymous requests;
this was user activity in the UI.

## REMAINING_BLOCKERS
1. **Accepted production snapshot unavailable.** Tests 9, 11, 12 and 13 need the old workstation's accepted data
   (Document 1 on SourceOpportunity 3188 → Master 597, and Furas records matching the 2026-11-05 capture). A
   fresh `pg_dump` of that database would let them run as designed.
2. **Linux/macOS `redis-server` still takes `--requirepass` on argv.** Only Garnet (the Windows engine) was changed
   in this task. The logged command line is now redacted, but the process command line still shows the value.
   Recommend the same config-file approach.
3. **Out of scope by instruction and still open:**
   - the migration "skip if table exists" guards;
   - MWAN TLS on Windows;
   - the worker threads pool, time limits and stale-job recovery;
   - 413/429 headers, request timeouts, the chunked-upload limit and the SPA 404 fallback.
4. **Branch not pushed or merged:** review and merge are the owner's decision.
5. **Leftover test resources:** the disposable test role and databases remain on the local cluster. They are
   harmless and can be dropped any time (see TEST_DB_SETUP).

Runtime state at the end of this task: **dev mode** is running (PostgreSQL, Garnet, API). The worker and beat are
not running. To stop everything, run `Stop Platform.bat`.
