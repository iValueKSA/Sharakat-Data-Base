# New Workstation Baseline and Runtime Readiness Assessment — 2026-11-23

Workstation: Windows user `MCC`. Mode: read-only investigation. No secret values appear in this report.

## Headline findings

1. **The Docker deployment model no longer exists in the source.** Commit `4aac627` ("restructure application
   architecture", 2026-11-22) deleted `Dockerfile`, `frontend.Dockerfile`, `.dockerignore`, `.env.local.example`,
   all eight `docker-compose*.yml` files, the `release/**/Dockerfile`s and the old PowerShell start/stop/status
   scripts. Commits `841f9e2`–`b48438f` replaced them with a **native runtime** (`sharakat_runtime/`,
   `scripts/native/bootstrap.ps1|sh`, `sharakat.sh`) that runs PostgreSQL 16, Garnet (Redis protocol), uvicorn,
   Celery worker and Celery beat directly on the host. Docker, WSL2 and Compose are not installed on this
   workstation and are not needed by the current source.
2. **A native runtime is present and running** at `http://localhost:8080`, with runtime home
   `C:\Users\MCC\AppData\Local\Sharakat`. Its database was restored earlier in this session (before this task)
   from `data-share/al-ahsa-platform-20261123.dump`, at the user's request. See "Disclosure" below.
3. **The live data differs from the last accepted state on the old workstation.** Alembic is at `0028` (not
   `0027`), there are **0** `opportunity_documents` (Document 1 does not exist) and **0** Furas identity aliases.
4. **The running scheduler is writing to the live database.** Fourteen source sync jobs ran between 08:47 and
   09:52 UTC today. `source_opportunities` grew from 3,230 right after the restore to 3,314.

## Disclosure: actions earlier in this session (before this task)

These happened in earlier requests of the same session, before this read-only task was issued. They are not
mutations made by this task:

- The platform was started with `scripts/native/bootstrap.ps1 start`.
- A `pg_dump` backup of the then-current native database was taken:
  `C:\Users\MCC\AppData\Local\Sharakat\backups\20261123T084422Z-9660f14e.dump`. That database held 6 masters,
  2,136 source opportunities and 1 user.
- With the user's explicit confirmation, the `public` schema was emptied and
  `data-share/al-ahsa-platform-20261123.dump` was restored. That dump's SHA-256 matched `data-share/README.md`
  (`b38722ab…896c`). The platform was then restarted, which applied migrations (`AUTO_MIGRATE=true`).
- The installer wrote `Local Admin Credentials.txt` to the project root. The file is gitignored.

---

## OFFICIAL_PROJECT_ROOT
`C:\Users\MCC\OneDrive - iValue\Desktop\Sharakat-Data-Base`. It exists and is the git top-level directory.

## TOOLING_STATUS
| Item | Result |
|---|---|
| Windows | Windows 11 Pro 10.0.26200 (build 26200) |
| Docker Desktop | **NOT INSTALLED**: no `docker` CLI on PATH, no `Docker Desktop.exe` under Program Files, no process |
| WSL2 | **NOT INSTALLED** ("The Windows Subsystem for Linux is not installed") |
| `docker compose version` | Not runnable (no Docker) |
| git | 2.56.1.windows.1 (`core.autocrlf=true`) |
| Python (real) | `C:\Users\MCC\AppData\Local\Programs\Python\Python312\python.exe` (3.12.10). The `WindowsApps\python.exe` / `python3.exe` entries are Store aliases. |
| Platform venv | `C:\Users\MCC\AppData\Local\Sharakat\venv\Scripts\python.exe` (3.12.10, based on the interpreter above) |
| Native PostgreSQL | `C:\Users\MCC\AppData\Local\Sharakat\runtime\postgresql\bin` (PostgreSQL 16) |
| Redis protocol server | Garnet (native runtime) |

## GIT_STATE
- Branch: `main`.
- HEAD: `b48438f4e1ded91549562f812634c3e77886deee`, "restructure application architecture 4",
  2026-11-23 10:06:10 +0300.
- Working tree: **clean**. `git status --porcelain` is empty; the only ignored item is
  `Local Admin Credentials.txt`.
- Remote: `origin` = `https://github.com/iValueKSA/Sharakat-Data-Base.git` (fetch and push, no embedded
  credentials).
- Last 10 commits:
  ```
  b48438f 2026-11-23 10:06 restructure application architecture 4
  e1536a5 2026-11-22 15:25 restructure application architecture 3
  841f9e2 2026-11-22 15:09 restructure application architecture 2
  4aac627 2026-11-22 15:07 restructure application architecture
  6b4bb75 2026-11-18 15:34 18/11/2026 V
  4be09c5 2026-11-17 10:01 15/11/2026 v
  4c4515e 2026-11-15 10:51 Merge pull request #1 from yazan01/main
  80680e2 2026-11-15 10:23 v2
  0e011ca 2026-11-05 12:30 Beta v
  71463ae 2026-11-05 12:02 Delete line from text.txt
  ```
- **Consolidation present: YES.** It is commit `6b4bb75` ("18/11/2026 V", 161 files changed), which added
  `docs/validation/development/MAIN-PROJECT-CONSOLIDATION-20261118.md` and the document-collection engine.
  HEAD is four commits past it:
  - `4aac627` removed the Docker/Compose stack plus 28,976 files, mostly `transfer/portable-package-*`, `tmp/*`
    and `__pycache__`.
  - `841f9e2`–`b48438f` added the native runtime and edited `app/main.py`, `app/celery_app.py`, `.env.example`
    and migrations 0022, 0024, 0025 and 0028.

## CONSOLIDATED_CONTENT_STATUS
| Item | Status | SHA-256 (working tree, CRLF) |
|---|---|---|
| `migrations/versions/0027_opportunity_documents_mvp.py` | present; down_revision `0026_source_identity_aliases` | `7d701afb…127ff` |
| `migrations/versions/0028_document_collection_engine.py` | present; **down_revision = `0027_opportunity_documents_mvp`** ✔. Modified after consolidation: `upgrade()` now returns early if `document_collection_runs` already exists. | `04d68c74…e4c` |
| `app/documents.py` | present | `75c0ed83…6204` |
| `app/document_collection/` (`__init__`, classification, config, contracts, engine, registry, tasks, verifier, `adapters/`) | present | e.g. engine `57de33d9…80f5` |
| Furas document adapter `app/document_collection/adapters/furas.py` | present | — |
| Tests: `test_document_collection_{api,engine,postgres_concurrency,tasks,verifier}.py`, `test_furas_offline_replay.py`, `test_furas_capture_manifest.py`, `test_furas_identity_quarantine.py`, `test_kfu_document_provenance.py`, `test_opportunity_documents*.py` | present | — |
| `tests/test_nationwide_expansion_safety.py` | present | `0bfbec2d…204a` |
| KFU parser version | `app/adapters.py:715` `parser_version="2026.11.16-kfu-2"` ✔ | — |
| `docs/validation/development/MAIN-PROJECT-CONSOLIDATION-20261118.md` | present | `1e1bdbd2…c85` |
| `docs/validation/development/document-collection-engine-phase2-20261118/` | present: `PHASE2-HARDENING-REPORT-20261118.md`, `PHASE2-DEPLOYMENT-ROLLBACK-PLAN-20261118.md`, `phase2-candidate-review-register.csv`, `phase2-opportunity-outcomes.csv`, 5 JSON allowlist/metric files, `phase2-release-manifest.sha256`, `run-1` … `run-8` | — |

## PHASE2_MANIFEST_VERIFICATION
The manifest has 28 entries: 22 repository files, 2 release Dockerfiles and 4 image references.

| Result | Count | Detail |
|---|---|---|
| Byte-exact match | 2 | `app/models.py`, `tests/test_furas_offline_replay.py` |
| Hash differs only by line endings | 16 | `app/documents.py`, the 10 `app/document_collection/**` files, and 5 `tests/test_document_collection_*.py` files. They are unchanged since `6b4bb75` and their committed blobs match the manifest. The working tree has CRLF (`core.autocrlf=true`) and the manifest hashed LF. Checked: `engine.py` with CR stripped equals the manifest hash `68010550…8a49`. |
| Real content change after consolidation (matched the manifest at `6b4bb75`) | 2 | `app/main.py` (restructure edits); `migrations/versions/0028_document_collection_engine.py` (early return in `upgrade()` if the table exists) |
| Real content change, did not match the manifest even at `6b4bb75` | 2 | `.env.example`; `app/celery_app.py` (now: default `REDIS_URL` set to `127.0.0.1`, new `CELERY_DISABLE_QUEUE_EXPIRY` for Garnet) |
| Missing | 2 files + 4 images | `release/document-collection-phase2-20261118/{api,worker}.Dockerfile` (deleted in `4aac627`); images `opportunity-documents-mvp-api:phase2-20261118-candidate`, `opportunity-documents-mvp-worker:phase2-20261118-candidate`, `opportunity-documents-mvp-api:furas-booklet-20261118`, `alahsa-local-worker` (no Docker on this machine) |

## ONEDRIVE_PLACEHOLDER_RISK
- 2,397 items scanned, including the `.git` folder. **0** have the cloud-only attributes
  (Offline / RecallOnOpen / RecallOnDataAccess). **0** are pinned ("Always keep on this device" is not set).
  - Risk: OneDrive may still dehydrate files later. Mark the folder "Always keep on this device".
- Paths: the root is 57 characters and the longest file path, including `.git`, is 232 characters. No path is
  over 240 characters.
- No file names contain non-ASCII characters.
- The root path contains spaces (`OneDrive - iValue`). The native runtime quotes it correctly, since it started
  successfully from this root. Docker bind mounts no longer apply.
- The runtime state (database, logs, backups, venv) is in `%LOCALAPPDATA%\Sharakat`, outside OneDrive. The
  database files are therefore not exposed to OneDrive sync.
- Large binary in the repo: `data-share/al-ahsa-platform-20261123.dump` (13.4 MB, committed). OneDrive syncs it.

## HARDCODED_OLD_PATHS
There are 151 occurrences in 61 files. None are edited. Breakdown:

**Executable tooling, which fails on this workstation:**
- `scripts/capture_opportunity_type_taxonomy_before.cjs:3`
- `scripts/capture_sector_taxonomy_chart.cjs:3`
- `scripts/verify_asset_facility_type_ui.cjs:3`
- `scripts/verify_deadline_card_single_row.cjs:1`
- `scripts/verify_deadline_distribution_live.cjs:1`
- `scripts/verify_investment_model_ui.cjs:3`
- `scripts/verify_location_geographic_ui.cjs:3`
- `scripts/verify_opportunity_type_taxonomy_ui.cjs:3`
- `scripts/verify_sector_controlled_relaxation_live.cjs:1`
- `scripts/verify_sector_dashboard_strategic_categories_live.cjs:1`
- `scripts/verify_sector_status_consolidation_live.cjs:1`
- `scripts/verify_sector_taxonomy_ui.cjs:1`
- `docs/validation/data/deadline-timeline-date-semantics/playwright-date-check.mjs:4`
- `docs/validation/data/quantitative-commercial-fields/playwright-quantitative-check.mjs:5`

All of these call `require('C:/Users/QusaiAbdElhalim/.cache/codex-runtimes/.../node_modules/playwright')`.

**Governance doc that names the working location:**
- `docs/development/SINGLE-SOURCE-OF-TRUTH.md:9`: old root
  `C:\Users\QusaiAbdElhalim\OneDrive - iValue\Desktop\الشراكات - الأحساء\Sharakat-Data-Base`
- `docs/development/SINGLE-SOURCE-OF-TRUTH.md:15`: `C:\Users\QusaiAbdElhalim\.codex\worktrees\opportunity-documents-mvp\Sharakat-Data-Base`

**Historical evidence (reports, JSON evidence, regression logs):** the remaining 47 files under
`docs/validation/**`. Examples:
- `docs/validation/data/quantitative-commercial-fields/full-regression-results.txt:9,17`, a
  `docker run --mount source=C:/Sharakat Data Base`
- `docs/validation/deployment/local-workspace-migration/*.md`
- `docs/validation/development/MAIN-PROJECT-CONSOLIDATION-20261118.md` (3 lines)

These record past runs and do not drive tooling.

No old path appears in `app/`, `sharakat_runtime/`, `scripts/native/`, `migrations/`, the `.bat`/`.command`
launchers or `deploy/`.

## COMPOSE_FILES_AND_PROJECT_NAME
**NONE.** The repository contains no `docker-compose*.yml`, `compose.y*ml` or Dockerfile. The project name
`alahsa-local` has nothing to resolve from. The native runtime has no compose-project concept.

## REQUIRED_ENV_VARIABLES
Compose requirements do not apply because no compose files exist. The tables below cover the native runtime
instead, from `sharakat_runtime/config.py`. Values are not shown.

- Env templates: `.env.example` (36 variable names; modified after consolidation).
- Env files in the repo: none (`.env` and `.env.*` are absent).
- Runtime env file: `C:\Users\MCC\AppData\Local\Sharakat\config\platform.env`. It is present, outside the repo,
  and was generated by the installer.

**Generated secrets, all required:**

| Name | Required | Present |
|---|---|---|
| POSTGRES_PASSWORD | REQUIRED (generated) | PRESENT |
| POSTGRES_SUPERUSER_PASSWORD | REQUIRED (generated) | PRESENT |
| REDIS_PASSWORD | REQUIRED (generated) | PRESENT |
| SECRET_KEY | REQUIRED (generated) | PRESENT |
| BOOTSTRAP_ADMIN_PASSWORD | REQUIRED (generated) | PRESENT |

**Settings with a code default, all optional:**

| Name | Required | Present |
|---|---|---|
| BOOTSTRAP_ADMIN_EMAIL | OPTIONAL (default) | PRESENT |
| UI_PORT | OPTIONAL (default 8080) | PRESENT |
| POSTGRES_PORT | OPTIONAL (default 54329) | PRESENT |
| REDIS_PORT | OPTIONAL (default 63790) | PRESENT |
| NATIONAL_UI_ENABLED | OPTIONAL (default) | PRESENT |
| NATIONAL_DASHBOARD_ENABLED | OPTIONAL (default) | PRESENT |
| NATIONAL_MAP_ENABLED | OPTIONAL (default) | PRESENT |
| RCU_SCHEDULED_SYNC_ENABLED | OPTIONAL (default) | PRESENT |
| WORKER_CONCURRENCY | OPTIONAL (default) | PRESENT |
| AUTO_MIGRATE | OPTIONAL (default) | PRESENT |

**Pass-through settings, all optional and all MISSING from `platform.env`, so app defaults apply:**

- `SMTP_*` and `ALERT_RECIPIENTS`
- `DEADLINE_ALERT_DAYS`
- `SOURCE_JOB_*` and `SOURCE_QUEUE_STALE_SECONDS`
- `BACKUP_RETAIN_*`
- `DB_POOL_*` and `SLOW_QUERY_SECONDS`
- `FURAS_NATIONAL_ENUMERATION_ENABLED` and `FURAS_NATIONAL_REMOVAL_RECONCILIATION_ENABLED`
- `DOCUMENT_COLLECTION_{ENGINE,MANUAL,SCHEDULED,STAGING,AUTO_APPROVAL,AUTO_PUBLICATION}_ENABLED`
- `LOCATION_ACCEPTANCE_THRESHOLD` and `DQ_RUN_RETENTION_*`
- `PORTABLE_TRANSFER_TEST_MODE`

The old pending blocker ("Compose deployment environment values missing") no longer applies to the current
source. That blocker belongs to the Docker model, which has been removed.

## COMPOSE_CONFIG_QUIET_RESULT
**NOT RUNNABLE:** there is no Docker CLI and no compose file. `--services` and `--volumes` cannot be run.

Native runtime equivalent: `python -m sharakat_runtime status`, which is read-only (reads the state file and
GETs `/health/ready`). It reported:

- postgres running; redis running (garnet); migrations done
- api, worker and scheduler running
- health/ready: database ok, redis ok, worker ok

## BIND_MOUNT_AND_RELOAD_RISK
- There are no bind mounts. The native runtime executes **directly from the official root**:
  `PROJECT_ROOT = sharakat_runtime/..`, and the uvicorn and Celery working directory is the repo.
- uvicorn is started **without `--reload`** (`sharakat_runtime/services.py:19`). A source edit therefore does
  not affect the running API until the next restart.
- Risk: the next `Start`/`Restart` (or a crash restart by the supervisor) runs whatever is in the working tree
  at that moment. `AUTO_MIGRATE=true` also applies any new migration automatically on start. There is no
  separation between the edit tree and the runtime.

## DOCKER_RUNTIME_PRESENT
**NOT_PRESENT.** There is no Docker engine, so there are no containers, images, volumes or networks, and no
`alahsa-local` project.

The runtime that is present is **native** (see TOOLING_STATUS and the status output above).

## LIVE_IMAGES_VS_APPROVED
**NOT_APPLICABLE.** There are no images. The approved digests (`1eab3bfe…`, `e07c53b4…`, `b8191dd0…`) cannot be
compared, and the current source cannot build them because the Dockerfiles were deleted.

## ROLLBACK_TAG_PRESENT
**NO.** `alahsa-local-worker:rollback-kfu-before-20261116T114603Z` does not exist; there is no Docker on this
machine.

## PRODUCTION_DATABASE_PRESENT
- The old Docker production volume is **NOT_PRESENT**.
- A native PostgreSQL 16 database is present:
  - Cluster: `C:\Users\MCC\AppData\Local\Sharakat\pgdata`, port 54329, loopback only.
  - Contents: restored from `data-share/al-ahsa-platform-20261123.dump`.
  - The dump's newest sync job before today's activity is 2026-11-23 06:29 UTC.

## LIVE_ALEMBIC_REVISION
`0028_document_collection_engine`. This differs from the last accepted `0027_opportunity_documents_mvp`. The
`document_collection_runs`, `document_collection_candidates` and `document_verification_events` tables exist.

## LIVE_BASELINE_COUNTS
Taken at about 09:55 UTC with read-only SELECTs (`BEGIN READ ONLY … ROLLBACK`).

| Metric | Value |
|---|---|
| Registered sources | 14 |
| MasterOpportunity total / non-merged / merged | 587 / 566 / 21 |
| SourceOpportunity | 3,314 (3,230 right after the restore; max id 3344) |
| Furas identity aliases (`source_identity_aliases`) | 0 (table total 0) |
| `opportunity_documents`, any status | **0** |
| Published (`APPROVED`) documents | **0**. The last accepted state had 1. |

Source syncs run by the scheduler since the restore (UTC, today):

- **SUCCESS:** furas, invest-saudi, nhc, rcu-investment-opportunities
- **INCOMPLETE_COLLECTION_WARNING:** pif
- **FAILED:** alahsa-opportunities (×3), ahda, kfu, modon, ncp, mwan, rcjy-investment-opportunities

## DOCUMENT_1_STATE
**NOT PRESENT.** There is no `opportunity_documents` row with id 1. SourceOpportunity 3188 exists and links to
Master 597, which exists, but no document is attached.

## SECURITY_SMOKE
| Request | Status |
|---|---|
| `GET http://localhost:8080/` | 200 |
| `GET http://127.0.0.1:8080/` | 200 |
| anonymous `GET /api/auth/me` | **401** ✔ |
| anonymous `GET /api/admin/users` | **401** ✔ |

From the earlier `verify` run in this session:

- PostgreSQL (54329), Redis (63790) and the UI (8080) were not reachable on the LAN IP. The platform is bound
  to loopback.
- `read_only_data_quality` FAILED with 123 pass, 4 warning and 7 fail. The failures are stale-source freshness
  (10 sources) and one open review (id 1217).

## STARTUP_SCRIPT_COMPATIBILITY
| Script | Resolves project from | Works from the new root |
|---|---|---|
| `Start Platform.bat` / `Stop Platform.bat` / `Restart Platform.bat` / `Platform Status.bat` / `Verify Installation.bat` | `%~dp0` → `scripts\native\bootstrap.ps1` → `$ProjectRoot = $PSScriptRoot\..\..` | **YES.** Start was proven earlier in this session. |
| `Open Platform.bat` | fixed URL `http://localhost:8080` | YES |
| `Setup Platform.bat`, `Install Platform Requirements.bat`, `Check New PC.bat`, `Prepare Transfer.bat`, `Create Desktop Shortcuts.bat` | `%~dp0` | Not run; they are relative to the script location. |
| `*.command`, `sharakat.sh` | script directory | macOS/Linux only |

Notes:
- The old `scripts/start-platform.ps1`, `stop-platform.ps1`, `status-platform.ps1` and `local-platform.ps1`
  were deleted in `4aac627`.
- The runtime home is per-user (`%LOCALAPPDATA%\Sharakat`, or the `SHARAKAT_HOME` override). It is not tied to
  the project path.
- Only `python -m sharakat_runtime status`, which is read-only, was run for this task.

## FILES_MODIFIED
- `docs/validation/development/NEW-WORKSTATION-BASELINE-20261123.md` (this report) is the only file created or
  changed in the repository by this task.
- Helper scripts were written only to the session scratchpad, outside the repository.

## PRODUCTION_MUTATIONS
- **By this task: NONE.** It ran only read-only SELECTs, GETs and status.
- **By the running platform during this task:** the native Celery beat/worker kept running scheduled source
  syncs, which write to the live database. This task did not trigger them.
- **Earlier in this session, before this task:** a database backup, a wipe and restore from the `data-share`
  dump, and a platform start with auto-migration. See "Disclosure" above.

## WORKSTATION_CLASSIFICATION
**C_RUNTIME_PRESENT_BUT_DIVERGENT**

A runtime is present and healthy, but it diverges from the last accepted state in four ways:
- It is native, not the `alahsa-local` Docker Compose stack.
- Alembic is at 0028, not 0027.
- 0 published documents instead of 1.
- 0 Furas identity aliases.

The source on `main` has also moved away from the Docker model that the approved images and the pending
"Compose environment" task assume.

## BLOCKERS
1. **The deployment model changed.** The approved release artefacts (Docker images, compose project,
   rollback tag) cannot be reproduced or compared on this workstation or from the current source. A decision
   is needed: either the native runtime replaces Docker, or the Docker stack is restored from `6b4bb75`.
2. **Live data provenance is unclear.** The dump in `data-share/` has no Document 1 and no Furas identity
   aliases. It was already at, or migrated to, 0028. It is not the accepted production baseline, and the
   accepted baseline (the Docker volume on the old machine) is not available here.
3. **The scheduler is mutating the restored database**, and most source syncs are failing (8 of 14 FAILED).
4. Twelve `scripts/*.cjs` and two `docs/**/*.mjs` Playwright helpers hard-code `C:/Users/QusaiAbdElhalim/...`.
   `docs/development/SINGLE-SOURCE-OF-TRUTH.md` still names the old root.
5. `read_only_data_quality` gate: 7 FAIL.

## RECOMMENDED_NEXT_STEP
Before the "Finalize Main Project Runtime Configuration and Automated Document Engine Release Readiness" task,
the project owner should:

1. **Decide the target runtime:** the native runtime now on `main`, or the Docker/Compose stack from `6b4bb75`.
2. **Decide the authoritative data baseline:** the `data-share` dump, or a fresh `pg_dump` exported from the
   old workstation's `alahsa-local` volume at 0027 with Document 1.
3. If the scheduled syncs should not mutate the baseline in the meantime, stop the platform with
   `Stop Platform.bat`. This is an owner action; this task did not do it.

Then update `SINGLE-SOURCE-OF-TRUTH.md` and the hard-coded Playwright paths in a separate, approved change.
