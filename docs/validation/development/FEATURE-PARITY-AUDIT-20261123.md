# Feature Parity Audit: Last Accepted Baseline vs Current Main (2026-11-23)

- Root: `C:\Users\MCC\OneDrive - iValue\Desktop\Sharakat-Data-Base`.
- Mode: read-only.
- Environment: Windows 11, native runtime (no Docker). The local database is the stale `data-share` restore, not
  production.

## Step 0: safety
- **Before the audit:** the platform had been fully stopped at the user's request.
- **For this audit:** PostgreSQL, Garnet and the API (uvicorn) were started directly with the runtime's own
  helpers. The supervisor, the Celery worker, Celery beat and migrations were **not** started. PIDs were written
  to the runtime `run` folder, so `Stop Platform.bat` cleans them up.
- **Processes verified by count:**

  | Process | Count |
  |---|---|
  | Celery worker | 0 |
  | Celery beat | 0 |
  | supervisor | 0 |
  | uvicorn | 2 |
  | Garnet | 1 |
  | postgres | 7 |

  The two uvicorn entries are the venv launcher plus its interpreter, which together are one API process.
- **API startup writes:** the API's startup hook runs `init_db()`, `seed_sources()` and the bootstrap-admin
  upsert. Comparing `pg_stat_user_tables` before and after start showed **0** inserts, 0 updates and 0 deletes.
- **Note:** `/health/ready` returns 503 (`worker: error`). This is expected because the worker is stopped
  deliberately.

---

## BASELINE_COMMIT / CURRENT_COMMIT
- Baseline: `6b4bb75` ("18/11/2026 V", main project consolidation).
- Current: `b48438f4e1ded91549562f812634c3e77886deee` (`main`, clean apart from untracked validation reports).

## COMMITS_SINCE_BASELINE
| Commit | Author | Date | Subject |
|---|---|---|---|
| 4aac627 | yazan01 | 2026-11-22 15:07 +0300 | restructure application architecture |
| 841f9e2 | yazan01 | 2026-11-22 15:09 +0300 | restructure application architecture 2 |
| e1536a5 | yazan01 | 2026-11-22 15:25 +0300 | restructure application architecture 3 |
| b48438f | yazan01 | 2026-11-23 10:06 +0300 | restructure application architecture 4 |

## DELETED_FILES
Excluding `transfer/portable-package-*` (16 packages), `tmp/*` and `__pycache__` / `.local` (about 28,700
generated files):

- **Docker:** `Dockerfile`, `frontend.Dockerfile`, `.dockerignore`, `.env.local.example`.
- **Compose files:**
  - `docker-compose.yml`, `docker-compose.local.yml`, `docker-compose.portable.yml`
  - `docker-compose.furas-national-live.yml`, `docker-compose.furas-national-one-shot.yml`,
    `docker-compose.furas-snapshot-recovery.yml`
  - `docker-compose.lifecycle-patch.yml`, `docker-compose.lifecycle-patch-rollback.yml`
- **Release Dockerfiles:**
  - `release/document-collection-phase2-20261118/{api,worker}.Dockerfile`
  - `release/furas-first-real-booklet-20261118/{api,frontend}/Dockerfile`
  - `release/kfu-collector-20261116/worker/Dockerfile`
  - `release/opportunity-documents-mvp-20261116/{api,frontend}/Dockerfile`
- **Old PowerShell tooling:** `Prepare Transfer.ps1`, `Setup Platform.ps1`, `scripts/start-platform.ps1`,
  `scripts/stop-platform.ps1`, `scripts/status-platform.ps1`, `scripts/local-platform.ps1`,
  `scripts/check-new-pc.ps1`, `scripts/install-local-requirements.ps1`, `scripts/verify-installation.ps1`,
  `scripts/portable-crypto.ps1`, `scripts/test-portable-crypto.ps1`, `scripts/portable-host-check.ps1`,
  `scripts/_temp_portable_transfer_validation.ps1`.
- **Docs and temp files:** `docs/runbooks/local-windows.md`; `tmp-duplicate-audit.json`,
  `tmpmap-preview-diagnostic.json`, `tmpmap-preview-functional-results.json`.

**No file under `app/`, `migrations/versions/*.py`, `tests/` or `app/static/` was deleted.**

## FUNCTIONAL_CHANGES_SINCE_BASELINE
Diffs below ignore CR at end of line (`--ignore-cr-at-eol`). Files touched only by CRLF conversion are not
listed.

**Application code (`app/`):**

| File | Change |
|---|---|
| `app/main.py` | `/static` and `/` resolved from the module location (`app/paths.py`) instead of the CWD-relative `app/static`. New startup guard: `ENVIRONMENT=local_user` requires `SECRET_KEY`. New optional `MAX_REQUEST_BODY_BYTES` check returns 413 (replaces nginx `client_max_body_size 2m`; the native runtime sets 2 MiB). `BACKUP_DIR` default changed from `/backups` to the relative `backups`. |
| `app/paths.py` | **NEW**: package-relative `STATIC_DIR` / `INDEX_HTML`. |
| `app/celery_app.py` | Default `REDIS_URL` changed from `redis://redis:6379/0` to `redis://127.0.0.1:6379/0`. New `CELERY_DISABLE_QUEUE_EXPIRY`: when set (native runtime with Garnet), control and event queue expiry is disabled. |
| `app/tasks.py` | Same `REDIS_URL` default change in `redis_client()`. |
| `app/backups.py` | `BACKUP_DIR` default changed from `/backups` to the relative `backups`. |
| `app/export_storage.py` | Windows branch `_windows_private_root()`. On NT it skips the POSIX owner/0700 checks; it requires a non-reparse-point directory inside the per-user temp dir. |

**Migrations:**

| File | Change |
|---|---|
| `0022_status_lifecycle.py` | `add_column` / `create_index` made idempotent (inspector-guarded). |
| `0024_national_geographic_foundation.py` | Early return if its tables/columns already exist. |
| `0025_source_geographic_coverage.py` | Early return if its tables/columns already exist. |
| `0028_document_collection_engine.py` | Early return if `document_collection_runs` exists. |

The guards support clean installs that build the current schema first. On a database that already contains the
objects, upgrade becomes a no-op instead of failing. Revision IDs and the chain are unchanged.

**Scripts:**

| File | Change |
|---|---|
| `scripts/local_database_setup.py` | Default SQLite path changed from `/source-data/al-ahsa-live.db` to `<repo>/data/al-ahsa-live.db`; `BACKUP_DIR` default changed to `backups`. |
| `scripts/verify_production_stack.py` | Default `API_BASE_URL` changed from `http://api:8000` to `http://127.0.0.1:8000`. |
| `scripts/native/{bootstrap.ps1,bootstrap.sh,smoke_test.py}` | **NEW.** |

**Runtime and deployment:**

| File | Change |
|---|---|
| `sharakat_runtime/*` | **NEW** native runtime (about 2,700 lines): installer, supervisor, PostgreSQL 16 and Garnet/Redis management, backup, restore, transfer, verify, autostart, server mode. |
| `deploy/systemd/*.service`, `sharakat.target` | **NEW** Linux server units. |
| `deploy/nginx.conf` | Rewritten for the optional reverse-proxy server mode. |

**Tests:**

| File | Change |
|---|---|
| `tests/test_dashboard_video_hero.py` | Whole module **skipped** (the video hero was removed in `80680e2`, before the baseline). |
| `tests/test_export_storage.py` | 0700 mode assertion skipped on Windows. |
| `tests/test_ingestion.py` | One fixture deadline changed to 2099-12-31, because the shared 2026-11-17 date has passed. |
| `tests/test_opportunity_documents.py` | Skips instead of failing when `DOCUMENTS_TEST_DATABASE_URL` is unset. |
| `tests/test_native_runtime.py` | **NEW**, 29 tests. |

**Config:**

| File | Change |
|---|---|
| `requirements.txt` | Adds `pytest-asyncio>=1.0,<2.0`. `Pillow` moved from `>=10,<13` to `>=13,<14`. |
| `pytest.ini` | **NEW**: `testpaths`, `pythonpath=.`, excludes `transfer` and `tmp`. |
| `.env.example` | Docker-only keys removed (`COMPOSE_NETWORK_SUBNET`, `POSTGRES_*`, `REDIS_PASSWORD`). `FORWARDED_ALLOW_IPS` changed to `127.0.0.1`; server paths added for `BACKUP_DIR` and `ATTACHMENT_DIR`. |
| `.github/workflows/ci.yml` | Extended. |

**Runtime behaviour changes (not visible in `app/`):**
- **Worker pool:** the Windows worker runs `--pool=threads` (`sharakat_runtime/services.py:36-40`). Celery's hard
  `task_time_limit` (`SOURCE_JOB_TIMEOUT_SECONDS`, 1800 s) is **not enforced**; stuck jobs rely on
  `recover_stale_jobs`. The baseline used Linux prefork, where the limit was enforced.
- **Broker:** Garnet instead of Redis on Windows.
- **Worker name:** now `sharakat-worker@%h`. The queues are unchanged: `source_sync,maintenance,notifications`.
- **Frontend serving:** uvicorn serves the frontend directly instead of the nginx container. The security headers
  are identical because they are set by the API middleware (`app/main.py:817-821`): `nosniff`,
  `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`, and the same CSP. nginx's SPA
  fallback (`try_files … /index.html`) is gone, so an unknown path now returns 404 JSON. All views are
  `/?view=…`, so nothing in-app is affected.
- **XLSX export timeout:** nginx's 240 s `proxy_read_timeout` for `/api/export.xlsx` no longer applies (uvicorn
  is direct).

## ROUTE_PARITY
**IDENTICAL.** Both trees were imported against a throwaway SQLite database and their FastAPI routes listed,
together with the dependency and auth-parameter references. The outputs were byte-identical:

- 84 routes, plus the `/static` mount and the `/docs` / `/openapi.json` / `/redoc` mounts.
- Every `/api/admin/*` route references the same `x_admin_token` / session check as at the baseline.
- `app/security.py` is unchanged.

## CELERY_TASK_AND_BEAT_PARITY
**IDENTICAL.**

Tasks (15):
- `app.tasks.*` (10): `check_deadlines`, `dispatch_alert_emails`, `enqueue_due_sources`,
  `reconcile_status_lifecycle`, `recover_stale_jobs`, `run_daily_data_quality`, `run_database_backup`,
  `run_weekly_data_quality`, `sync_source_task`, `worker_heartbeat`.
- `app.document_collection.tasks.*` (5): `collect_allowlisted_batch`, `collect_source_opportunity`,
  `refresh_candidate`, `retry_verification`, `summarize_run`.

Beat schedule (9 entries, all enabled unless `PORTABLE_TRANSFER_TEST_MODE`):

| Task | Interval | Queue |
|---|---|---|
| `enqueue_due_sources` | 60 s | maintenance |
| `recover_stale_jobs` | 300 s | maintenance |
| `dispatch_alert_emails` | 60 s | notifications |
| `worker_heartbeat` | 60 s | maintenance |
| `check_deadlines` | 86400 s | maintenance |
| `run_daily_data_quality` | 86400 s | maintenance |
| `run_weekly_data_quality` | 604800 s | maintenance |
| `reconcile_status_lifecycle` | 3600 s | maintenance |
| `run_database_backup` | 86400 s | maintenance |

No document-collection task is in beat.

## FRONTEND_ASSET_PARITY
- **IDENTICAL.** `git diff --ignore-cr-at-eol 6b4bb75 HEAD -- app/static` is empty (79 files).
- **SHA-256 (working tree, CRLF):**

  | File | Hash |
  |---|---|
  | `index.html` | `f562b57f…db6b1a` |
  | `app.js` | `90ecab8f…adb1a` |
  | `styles.css` | `ac4210c3…e8a070` |
  | `ui-theme.css` | `0ddac8b3…e3de` |
  | `ui-interactions.js` | `ab6a73e9…2b3e` |
  | `data-dashboard.js` | `bbc7845b…cb06` |
  | `data-dashboard.css` | `be9e45fa…d2bf` |
  | `national-geography.js` | `0aacc952…9b25` |
  | `hero-map/runtime.js` | `d800dfa7…6174` |
  | `hero-map/hero.css` | `3cd1dfdc…322d` |

- **Views** (`data-view`): overview, data-dashboard (map and charts), opportunities, review, sources, activity,
  admin, alerts. There is no separate "reports", "map" or "data-quality" view at the baseline either; reports
  are the exports plus the admin validation report.
- **Fonts:** `fonts/AhdaText-Regular.ttf` and `fonts/AhdaText-Bold.ttf`, referenced as `Ahda Text` in
  `styles.css`, `ui-theme.css` and `hero.css`.
- **Map:**
  - Vendored libraries: Leaflet 1.9.4, markercluster 1.5.3, leaflet-heat 0.2.0.
  - `data-dashboard.js` uses Stadia `alidade_smooth`, clustering, heat mode and a map loading indicator.
  - The referrer policy is set in `hero-map/runtime.js` (2 places) and `app.js` (`referrerpolicy="no-referrer"`
    on document links).
- **Dashboard video:** removed. There is no `<video>` element and no reference to it anywhere. The orphan files
  `media/ahsa-investment-hero.webm` and `media/ahsa-investment-hero-poster.webp` are still in `app/static`, as at
  the baseline.

## EXPORT_CONTRACT_PARITY
- **XLSX:** `app/excel_export.py` is unchanged. There are **32** headers, identical at baseline and HEAD:
  اسم الفرصة … حالة الموقع الجغرافي. The write-only (low-memory) builder is present.
- **CSV:** `export_csv` has **32** headers. It uses the same Arabic set in a different order (نوع الأصل أو
  الموقع is column 13), as at the baseline; `main.py` did not touch it.
- **Live, anonymous, read-only:**
  - `/api/export.csv`: 200, `text/csv; charset=utf-8`, 32 columns, 567 lines (566 rows plus the header), Arabic
    header intact, no BOM.
  - `/api/export.xlsx`: 200, sheets `الفرص الاستثمارية` and `معلومات التقرير`, 32 header columns, Arabic text
    intact, 572 rows (including the title block).
- **Temp cleanup:** the export temp root `%TEMP%\alahsa-xlsx-exports` was empty afterwards; the app removed its
  own output. The audit wrote nothing to disk.

## FEATURE_FLAG_DEFAULTS
Code defaults are unchanged; every flag is parsed as `false` unless set to `1`, `true`, `yes` or `on`.

| Flag | Code default | Native `platform.env` | Effective |
|---|---|---|---|
| DOCUMENT_COLLECTION_ENGINE_ENABLED | false | not set | OFF |
| DOCUMENT_COLLECTION_MANUAL_ENABLED | false | not set | OFF |
| DOCUMENT_COLLECTION_SCHEDULED_ENABLED | false | not set | OFF |
| DOCUMENT_COLLECTION_STAGING_ENABLED | false | not set | OFF |
| DOCUMENT_COLLECTION_AUTO_APPROVAL_ENABLED | false | not set | OFF |
| DOCUMENT_COLLECTION_AUTO_PUBLICATION_ENABLED | false | not set | OFF |
| FURAS_NATIONAL_ENUMERATION_ENABLED | false | not set | OFF |
| FURAS_NATIONAL_REMOVAL_RECONCILIATION_ENABLED | false | not set | OFF |
| RCU_SCHEDULED_SYNC_ENABLED | false | `false` (as in baseline `docker-compose.local.yml`) | OFF |
| NATIONAL_UI_ENABLED / NATIONAL_MAP_ENABLED / NATIONAL_DASHBOARD_ENABLED | false | `true` (as in baseline `docker-compose.local.yml`) | **effectively OFF**: gated on a verified geographic reference, of which this DB has none (see DATA_DEPENDENT_GAPS) |

## MIGRATION_0028_DIFF_SUMMARY
- The revision is still `0028_document_collection_engine` with `down_revision = 0027_opportunity_documents_mvp`.
- The only change is three lines at the start of `upgrade()`:
  `if sa.inspect(op.get_bind()).has_table("document_collection_runs"): return`
- Table, column and constraint definitions and `downgrade()` are unchanged.
- **Risk:** on a database where `document_collection_runs` exists but the other 0028 objects are only partially
  present, upgrade now silently skips instead of failing.
- The same guard pattern was added to 0022, 0024 and 0025.
- Live database: `0028_document_collection_engine`.

## TEST_RESULTS
How the suite was run:
- Command: `python -m pytest -q` from HEAD.
- Interpreter: the venv on the real CPython 3.12.10 (`C:\Users\MCC\AppData\Local\Programs\Python\Python312`).
- `DATABASE_URL` and all `*_TEST_DATABASE_URL` variables were unset. Tests use their own SQLite and temp
  databases, and the platform database's write counters were unchanged before and after.

**Result: 830 collected → 804 passed, 1 failed, 25 skipped (153 s).** The baseline tree collects 801; HEAD adds
29 in `test_native_runtime.py`. The reference "131 passed, 0 skipped" was evidently a targeted subset, so the
numbers aren't directly comparable.

| Test | Result | Cause |
|---|---|---|
| `test_source_tls.py::test_mwan_context_keeps_strict_tls_and_loads_only_pinned_source_issuer` | **FAILED**: `assert 52 > 52` | **Environment (Windows).** `app/tls.py`, the pinned PEM and the test are unchanged since the baseline. On Windows `ssl.create_default_context()` loads the system store, which already contains the pinned intermediate (`DigiCert Global G2 TLS RSA SHA256 2020 CA1`; confirmed `in_default_store=True`), so loading it adds no new CA. Strict TLS (`CERT_REQUIRED`, `check_hostname`) still holds. The test's assumption is Linux-only. |
| `test_dashboard_video_hero.py` (9) | SKIPPED | Test change after the baseline. Module-level skip because the feature was removed in `80680e2`. At the baseline these 9 ran against an already-removed UI. |
| `test_opportunity_documents.py` (7) + `test_opportunity_documents_migration_postgres.py` (1) | SKIPPED → NOT_RUN | Test infrastructure: they need the disposable `documents-mvp-pg-test` PostgreSQL container (Docker). |
| `test_document_collection_postgres_concurrency.py` (4) | SKIPPED → NOT_RUN | Test infrastructure: `DOCUMENT_COLLECTION_CONCURRENCY_DATABASE_URL` (disposable phase-2 database). |
| `test_furas_offline_replay.py:142` (1) | SKIPPED → NOT_RUN | Test infrastructure: `FURAS_OFFLINE_REPLAY_DATABASE_URL`. |
| `test_nationwide_expansion_safety.py:722` (1) | SKIPPED → NOT_RUN | Test infrastructure: isolated PostgreSQL advisory locks. |
| `test_source_identity_aliases.py:290, :382` (2) | SKIPPED → NOT_RUN | Test infrastructure: `FURAS_ALIAS_TEST_DATABASE_URL`. |

The 16 PostgreSQL-integration tests are **NOT_RUN**, not PASS. None of the skips are caused by code changes in
`app/`.

## RUNTIME_SMOKE_RESULTS
Anonymous GETs against `http://127.0.0.1:8080`, with the API only (no worker or beat).

**Pages:**

| Request | Status | Shape / notes |
|---|---|---|
| `/` | 200 | `dir="rtl"`, 8 nav views; Referrer-Policy `strict-origin-when-cross-origin`, CSP present, XFO `DENY` |
| `/?view=` overview, data-dashboard, opportunities, review, sources, activity, admin, alerts (plus map, reports, data-quality) | 200 | same SPA shell; views render client-side |
| `/static/app.js`, `styles.css`, `data-dashboard.js`, `fonts/AhdaText-Regular.ttf`, Leaflet / markercluster / heat | 200 | |
| `/some/unknown/path` | 404 | JSON (no SPA fallback; see changes above) |

**Health and dashboards:**

| Request | Status | Shape / notes |
|---|---|---|
| `/health`, `/health/live`, `/api/health`, `/metrics` | 200 | |
| `/health/ready` | 503 | `worker: error`, expected because the worker is stopped by design |
| `/api/dashboard` | 200 | total, unique_master_opportunities, …, sectors, recent_jobs |
| `/api/data-dashboard` | 200 | kpis, by_sector, by_status, … |
| `/api/data-dashboard/geography` | 200 | map_scope, boundary, counts, points |
| `/api/data-dashboard/geography-summary` | **404** | "المؤشرات الجغرافية الوطنية غير مفعّلة" (data-dependent, see gaps) |
| `/api/geography/catalog` | 200 | `status=NO_VERIFIED_REFERENCE`, reasons `no_verified_reference` |
| `/api/geography/filter-options` | **422** | "مرشحات الموقع الجغرافي غير متاحة" (data-dependent) |
| `/api/geography/options` | 422 | requires `level` (by design) |

**Opportunities and sources:**

| Request | Status | Shape / notes |
|---|---|---|
| `/api/filters` | 200 | sectors, statuses, owners, sources, … |
| `/api/opportunities` | 200 | `{items,total,limit,offset}`, total=566, 50 per page, 31 item fields incl. geography, sources, source_facts |
| `/api/opportunities?page=2&page_size=10` | 200 | |
| `/api/opportunities?governorate_id=501` | **422** | "المرجع الجغرافي الوطني غير جاهز" (data-dependent) |
| `/api/opportunities/17` and `/597` | 200 | the **`documents` key exists**; the value is `[]` |
| `/api/sources` | 200 | `[14]` |
| `/api/source-coverage`, `/api/source-geographic-coverage` | 200 | |
| `/api/source-limitations` | 200 | `[16]` |
| `/api/modon-locations` | 200 | `[2]` |
| `/api/ncp-project-events` | 200 | `[45]` |

**Auth, admin and document engine (anonymous):**

| Request | Status |
|---|---|
| `/api/auth/me` | **401** ✔ |
| `/api/admin/users` | **401** ✔ |
| `/api/admin/system-status`, `/review-queue`, `/data-quality/latest`, `/alerts`, `/schedules`, `/source-health`, `/duplicates` | 401 ✔ |
| `/api/admin/document-collection/capabilities`, `/candidates`, `/runs/1` | 401 ✔. No collection was triggered. |

**Exports:**

| Request | Status | Notes |
|---|---|---|
| `/api/export.csv` | 200 | 32 columns, Arabic OK |
| `/api/export.xlsx` | 200 | 32 columns, Arabic OK, temp cleaned |

**Authenticated checks: AUTH_REQUIRED_NOT_TESTED.** A local admin credential exists, but signing in inserts a
`user_sessions` row, which is a database write this audit forbids.

## FEATURE_STATUS_TABLE
| # | Feature | Status |
|---|---|---|
| 1 | Overview page + national hero | PRESENT_UNCHANGED (static assets byte-identical; `/?view=overview` 200; hero-map runtime served). National layer DATA_DEPENDENT; see #6. |
| 2 | Dashboard layout | PRESENT_UNCHANGED (`/api/dashboard` and `/api/data-dashboard` 200 with the same shape; CSS/JS identical) |
| 3 | Opportunities list (one card per row, fields, sector icons) | PRESENT_UNCHANGED (code identical; API returns 566 items with all fields). Visual rendering NOT_TESTED: browser control forbidden. |
| 4 | Opportunity details + navigation | PRESENT_UNCHANGED (`/api/opportunities/{id}` 200; frontend identical) |
| 5 | Documents section "مستندات الفرصة الاستثمارية" | PRESENT_UNCHANGED in code (`app.js`; the `documents` field is in the API) / DATA_DEPENDENT_NOT_VERIFIABLE: 0 documents in this DB (Document 1 absent) |
| 6 | National map (Leaflet/Stadia, clusters, heat, loading indicator) | PRESENT_UNCHANGED in code / DATA_DEPENDENT_NOT_VERIFIABLE: `geographic_reference_datasets` = 0, so national map and summary are disabled (`NO_VERIFIED_REFERENCE`). `/api/data-dashboard/geography` 200 (Al-Ahsa scope). |
| 7 | Region/governorate filters incl. Eastern/Al-Ahsa (501) | DATA_DEPENDENT_NOT_VERIFIABLE: `filter-options` 422 and `governorate_id=501` 422 "reference not ready"; geography code unchanged |
| 8 | Official source management / registry (14 sources, scheduling) | PRESENT_UNCHANGED (`/api/sources` = 14; admin source routes identical and 401 anonymous). Scheduling runtime PRESENT_CHANGED: native beat on Windows; see #23. |
| 9 | Data-quality monitoring | PRESENT_UNCHANGED (code, routes and beat identical; `/api/admin/data-quality/latest` 401 anonymous). Earlier `verify`: 7 gate failures, data-driven. |
| 10 | Review queues | PRESENT_UNCHANGED (routes identical, 401 anonymous). Authenticated behaviour NOT_TESTED. |
| 11 | Admin functions + RBAC | PRESENT_UNCHANGED (`security.py` unchanged; same auth references on all admin routes; anonymous 401). Authenticated role checks NOT_TESTED (see auth note). The RBAC unit tests passed. |
| 12 | Authentication (anonymous 401) | PRESENT_UNCHANGED (verified 401). PRESENT_CHANGED (minor): `local_user` now refuses to start without `SECRET_KEY`. |
| 13 | Alerts | PRESENT_UNCHANGED (routes and beat dispatch identical). Email dispatch not exercised (worker stopped by design). |
| 14 | Reports | PRESENT_UNCHANGED (exports plus `/api/admin/validation-report`, unchanged; no dedicated reports view at the baseline either) |
| 15 | CSV export | PRESENT_UNCHANGED (200, 32 columns, Arabic UTF-8) |
| 16 | XLSX export (32 columns, low memory, temp cleanup) | PRESENT_CHANGED: contract identical (32 columns, write-only builder, temp cleaned); temp-dir privacy check now has a Windows (ACL/temp-dir) branch, and the nginx 240 s timeout is gone |
| 17 | Master/Source model, merge audit/reversibility | PRESENT_UNCHANGED (`models.py` and `merge.py` unchanged; DB 587 = 566 + 21 merged, 21 lineage records) |
| 18 | Furas identity quarantine + national enumeration/removals OFF | PRESENT_UNCHANGED (`furas_identity_quarantine.py` unchanged; both flags OFF) |
| 19 | RCU scheduled sync OFF | PRESENT_UNCHANGED (OFF) |
| 20 | KFU parser 2026.11.16-kfu-2 | PRESENT_UNCHANGED (`adapters.py` unchanged; all 13 adapter versions identical) |
| 21 | Documents MVP API + publication gating | PRESENT_UNCHANGED in code (`documents.py`, models and check constraints unchanged) / NOT_TESTED end-to-end: 8 PostgreSQL tests need the Docker test database (NOT_RUN); 0 documents in the DB |
| 22 | Automated document engine (adapter, staging, URL safety, review APIs, gated tasks, flags OFF) | PRESENT_UNCHANGED (`app/document_collection` unchanged; 5 tasks registered, not in beat; review APIs 401 anonymous; all 6 flags OFF). 4 concurrency tests NOT_RUN. |
| 23 | Scheduler/beat jobs | PRESENT_CHANGED: same 9 beat entries and queues, but run natively. Windows worker uses `--pool=threads` (hard time limit not enforced), broker Garnet, Celery queue expiry disabled on Garnet. Beat and worker are not running now (Step 0). |
| 24 | One-click start/stop/restart/status scripts | PRESENT_CHANGED: same `.bat` names, now calling `scripts/native/bootstrap.ps1` (native) instead of Docker Compose. The old `scripts/*-platform.ps1` were deleted. `.command` files were added for macOS. |
| 25 | Arabic RTL, Ahda Text font, dark Bento design, mobile layout | PRESENT_UNCHANGED (code-level: `dir="rtl"`, Ahda Text TTFs served, CSS identical, `@media` rules present) |
| 26 | Dashboard video absent | PRESENT_UNCHANGED (absent; orphan `.webm`/`.webp` files remain in `app/static/media`, as at the baseline) |

## REGRESSIONS_FOUND
**No code regression in application features.** Routes, tasks, beat, adapters, the export contract, the
frontend and the security, RBAC, quarantine and document modules are identical to `6b4bb75`.

Behavioural or operational differences to accept or address:
1. **Celery hard time limit not enforced** on the Windows native worker (`--pool=threads`).
2. **Docker/Compose deployment removed.** The approved release images can't be rebuilt from HEAD.
3. **Migrations 0022/0024/0025/0028 now silently skip** when their main table exists. A partially applied schema
   would no longer fail loudly.
4. **No SPA fallback for unknown paths** (404 JSON); the nginx 240 s XLSX timeout is gone. Low impact.
5. **`test_source_tls` mwan assertion fails on Windows**, an environment issue. The test should be made
   platform-aware; no code change was made here.
6. **Security note from this session:** the native runtime passes the Garnet password on the `GarnetServer.exe`
   command line, which is visible to local process listing. A diagnostic process listing in this session printed
   part of it. Recommend rotating `REDIS_PASSWORD`, and in future, passing it via a config file.

## DATA_DEPENDENT_GAPS
- **National geography reference:** `geographic_reference_datasets` and `geographic_reference_units` have 0 rows.
  The national UI, map and dashboard, the region/governorate filters, Eastern / Al-Ahsa 501 and
  `geography-summary` therefore can't be verified.
- **Documents:** 0 `opportunity_documents`; Document 1 (SourceOpportunity 3188 → Master 597) does not exist. The
  documents section always shows empty.
- **Furas identity aliases:** 0 rows.
- **Source freshness and review gates:** the earlier `verify` reported 7 data-quality failures.

## FILES_MODIFIED
- `docs/validation/development/FEATURE-PARITY-AUDIT-20261123.md` (this report) is the only file created or
  changed in the repository by this task.
- Helper scripts and the baseline extraction (`git archive 6b4bb75`) are in the session scratchpad, outside the
  repository.
- The earlier `NEW-WORKSTATION-BASELINE-20261123.md` from the previous task is also untracked.

## DB_MUTATIONS
**NONE.**
- `pg_stat_user_tables` showed no change from API start, and none across the test run.
- No row in any timestamped table was created after the platform stop (09:58 UTC). The only later timestamp is a
  pre-existing session's `expires_at`.
- No login, no sync, no collection, no publication, no migration.

## FINAL_DECISION
**FEATURE_PARITY = PARTIAL**

- **Code-level parity is FULL:** no feature was removed or altered in `app/` or `app/static/`.
- **Parity is not FULL in practice:**
  - The national geography features and the documents section can't be shown working on this workstation's data.
  - 16 PostgreSQL integration tests can't run without their Docker test databases.
  - Scheduler/worker semantics differ on Windows (no hard task time limit).
  - The Docker-based release path no longer exists.

Runtime state left by this audit: PostgreSQL, Garnet and the API are running; the worker and beat are stopped. To
stop everything, run `Stop Platform.bat`.

---

# ADDENDUM (2026-11-23, same restrictions)

## A1. Git status and helper-file locations
`git status --porcelain`:
```
?? docs/validation/development/FEATURE-PARITY-AUDIT-20261123.md
?? docs/validation/development/NEW-WORKSTATION-BASELINE-20261123.md
```
- The first file is this report.
- The second file is the report from the previous task (New Workstation Baseline), also untracked.
- No tracked file is modified.

Files written outside the repository:

| Purpose | Path |
|---|---|
| Partial-start script (PostgreSQL + Garnet + API only) | `C:\Users\MCC\AppData\Local\Temp\claude\02f2c88d8e86853c\2cf5f4fd-a669-4d21-a871-5fecce3a4bf1\scratchpad\partial_start.py` |
| API pid file | `C:\Users\MCC\AppData\Local\Sharakat\run\api.pid` |
| Garnet pid file | `C:\Users\MCC\AppData\Local\Sharakat\run\redis.pid` |
| Other helpers (introspection, smoke, read-only DB queries, secret scan), the `git archive 6b4bb75` extraction, and pytest logs/XML | same scratchpad folder |

- All of these are **outside the repository**. The runtime home is `%LOCALAPPDATA%\Sharakat` and the scratchpad is
  in `%LOCALAPPDATA%\Temp`.
- The pid files use the runtime's own names, so `Stop Platform.bat` (`cmd_stop` → `_cleanup_orphans`) terminates
  them and stops PostgreSQL.
- `%LOCALAPPDATA%\Sharakat\run\celerybeat.pid` (11:47) is a stale file from the earlier full start. Beat is not
  running.

## A2. Garnet password exposure
- **Cause:** the native runtime starts Garnet with `--password <value>` on its command line
  (`sharakat_runtime/redis_server.py`, `Engine.command`). `procs.spawn` also writes a
  `===== <time> starting: <full command line>` header into the component log on every launch.
- **Scan:** a scanner read the password from `platform.env` and searched files without printing it; every
  8-character window was checked, in UTF-8 and UTF-16. It covered:
  - this report and `NEW-WORKSTATION-BASELINE-20261123.md`
  - the scratchpad and the runtime `logs/` and `run/` folders
  - the background-task output folder and this session's tool-result folder

  Results:

  | Location | Result |
  |---|---|
  | Reports, scratchpad, `run/`, task outputs, tool results | **0 hits** |
  | `%LOCALAPPDATA%\Sharakat\logs\redis.log` | **3 full occurrences**: the `starting:` headers at 11:41:07, 11:46:58 (installer/supervisor starts) and 13:39:50 (this audit's partial start) |

- **Redacted:** the value was replaced in place with `[REDACTED]` in `redis.log`; nothing else in the file
  changed. A re-scan found 0 hits in `logs/` and in both reports.
- **Not redacted (outside this task's file access):**
  - The process command line of the running `GarnetServer.exe` is visible to local process listings. A
    diagnostic listing earlier in this session printed a fragment of it into the conversation transcript.
  - Every future Garnet start writes the value into `redis.log` again.
- **Follow-up, not done now:**
  1. Rotate `REDIS_PASSWORD` in `platform.env`, then restart.
  2. Change the runtime to pass the password via a Garnet config file or environment instead of argv, and stop
     logging full command lines (or mask secrets in `procs.spawn`).

## A3. Header parity: baseline nginx (`6b4bb75:deploy/nginx.conf`) vs HEAD (uvicorn direct)
Header values were checked live on `/`, `/static/app.js`, `/api/opportunities`, `/health/ready`, a 404 and a 413.

**Security headers:**

| Item | Baseline nginx | HEAD | Status |
|---|---|---|---|
| `X-Content-Type-Options` | `nosniff` (always) | `nosniff`, set by the API middleware on every response returned through `call_next` | MATCH |
| `Referrer-Policy` | `strict-origin-when-cross-origin` (always) | same | MATCH |
| `X-Frame-Options` | `DENY` (always) | same | MATCH |
| `Content-Security-Policy` | `default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'` | identical string | MATCH |
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains` only when `X-Forwarded-Proto: https`, otherwise empty | only when `ENVIRONMENT` is production or staging; never on a workstation (`local_user`) | CHANGED (workstation behaviour unchanged: http, no HSTS) |
| Headers on 413 / 429 early-return responses | added with `always` | **none**: the middleware returns 413 (body limit) and 429 (rate limit) before setting headers. Verified on a live 413. | **MISSING** |

**Caching:**

| Item | Baseline nginx | HEAD | Status |
|---|---|---|---|
| Frontend cache control (`/`, static) | `expires -1` → `Expires` in the past + `Cache-Control: no-cache`, so the browser always revalidates | no `Cache-Control`/`Expires`; Starlette sends `ETag` + `Last-Modified` only, so browsers may apply heuristic caching and serve a stale UI after an update | **MISSING** |

**Compression:**

| Item | Baseline nginx | HEAD | Status |
|---|---|---|---|
| Compression | no `gzip` directive in the site config (image default leaves gzip off) | none (no GZipMiddleware; `Accept-Encoding: gzip` gives an uncompressed response) | MATCH (off in both) |

**Request limits and proxy behaviour:**

| Item | Baseline nginx | HEAD | Status |
|---|---|---|---|
| `client_max_body_size` | `2m`, enforced on the actual body | `MAX_REQUEST_BODY_BYTES=2097152`, checked against the **declared** `Content-Length` only (413 verified with a 3 MB body). A chunked body without `Content-Length` is not limited. | CHANGED |
| `proxy_read_timeout` for `/api/export.xlsx` | 240 s | no upstream timeout; uvicorn has no request timeout | **MISSING** |
| `proxy_read_timeout` for `/api/*` | nginx default 60 s | none | **MISSING** |
| `X-Request-ID` | nginx `$request_id` forwarded; the API echoes it | API generates a UUID when absent and echoes it | MATCH (functionally) |
| `X-Forwarded-For` / `X-Forwarded-Proto` | set by nginx; API trusted the nginx subnet | not applicable; uvicorn runs with `--no-proxy-headers` (or with an explicit allow-list in server proxy mode) | CHANGED (by design) |
| SPA fallback (`try_files $uri $uri/ /index.html`) | unknown paths served `index.html` | 404 JSON | **MISSING** (no in-app impact: all views use `/?view=`) |

**Other:**

| Item | Baseline nginx | HEAD | Status |
|---|---|---|---|
| `/health/live`, `/health/ready` | proxied | served directly | MATCH |
| `Vary: Origin` | added by the API through nginx | present | MATCH |

## A4. Readiness 503: exact failing check
- `GET /health/ready` returns `{"status":"not_ready","checks":{"database":"ok","redis":"ok","worker":"error"}}`.
- The failing check is `worker`. `app/main.py:1261` sets `worker="error"` when Garnet has no key matching
  `worker:heartbeat:*`.
- That key is written with a 120 s TTL by the worker's ready/refresh thread (`app/celery_app.py:20`) and by the
  `worker_heartbeat` beat task (`app/tasks.py:401`).
- The Celery worker and beat were deliberately not started (Step 0), so the key expired.
- `database` and `redis` both pass. This is an expected consequence of the audit setup, not a defect.

## A5. Database-dependent tests: NOT_RUN (16), never counted as PASS
Every one of these was skipped by its own guard because its isolated PostgreSQL database URL is not configured.
These databases were Docker containers on the old workstation.

**`test_opportunity_documents.py`** (7), needs `DOCUMENTS_TEST_DATABASE_URL` (disposable `documents-mvp-pg-test`):
1. `test_api_exposes_only_exact_approved_documents_grouped_by_source`
2. `test_document_publication_constraints_and_source_scoped_deduplication`
3. `test_api_returns_only_latest_approved_document_version`
4. `test_url_validation_rejects_unsafe_and_unassociated_destinations`
5. `test_source_page_fallback_and_rights_gate_hide_direct_urls`
6. `test_mode_d_candidate_keeps_unknown_currency_hidden_and_page_only`
7. `test_furas_3188_booklet_mode_d_is_exact_and_page_only_in_disposable_api`

**Migration round-trip** (1), needs `DOCUMENTS_TEST_DATABASE_URL`:
8. `test_opportunity_documents_migration_postgres.py::test_0027_upgrade_preserves_legacy_rows_enforces_gates_and_downgrades`.
   This upgrades to head (`0028`), downgrades to `0026` and re-upgrades. It is the only test that exercises 0028
   upgrade/downgrade, and therefore the new 0028 early-return guard.

**`test_document_collection_postgres_concurrency.py`** (4), needs `DOCUMENT_COLLECTION_CONCURRENCY_DATABASE_URL`:
9. `test_two_concurrent_celery_invocations_serialize_then_replay_idempotently`
10. `test_postgres_staging_interruption_resumes_without_partial_candidate_or_lost_history`
11. `test_postgres_refresh_versions_candidate_and_rediscovery_preserves_published_document`
12. `test_concurrent_candidate_approval_is_idempotent_and_never_publishes`

**Offline replay** (1), needs `FURAS_OFFLINE_REPLAY_DATABASE_URL`:
13. `test_furas_offline_replay.py::test_concurrent_replay_of_same_known_furas_record_is_write_idempotent`

**Nationwide expansion** (1), needs isolated PostgreSQL advisory locks:
14. `test_nationwide_expansion_safety.py::test_postgres_prevents_concurrent_owners_of_same_resume_scope`

**`test_source_identity_aliases.py`** (2), needs `FURAS_ALIAS_TEST_DATABASE_URL`:
15. `test_all_75_approved_aliases_apply_resolve_and_rollback_in_isolated_postgres`
16. `test_concurrent_application_has_one_mapping_and_one_application_audit`

Remaining skips: 9 × `test_dashboard_video_hero.py`, whose feature was intentionally removed (module-level skip
added after the baseline). Totals: **804 passed, 1 failed (Windows TLS environment), 16 NOT_RUN
(database-dependent), 9 SKIPPED (removed feature).**

## A6. Windows thread pool: which tasks rely on time limits, and what bounds them now
In Celery, `task_time_limit` and `task_soft_time_limit` are implemented with signals and need the prefork pool.
The native Windows worker runs `--pool=threads` (`sharakat_runtime/services.py:36-40`), so **neither the hard nor
the soft limit is enforced for any task**. No code catches `SoftTimeLimitExceeded` either.

Tasks that relied on the limits:

| Task | Limit relied on (prefork) | What bounds it in native mode now |
|---|---|---|
| `app.tasks.sync_source_task` (queue `source_sync`, retries 4) | global `task_time_limit` 1800 s / soft 1740 s (`SOURCE_JOB_*`) | Per-request httpx timeouts of **35 s (connect 15 s)** (`app/service.py:1250`, `:1500/1520`). Nothing bounds the total runtime of the task. The Redis source lock `source-sync:{id}` expires after **2400 s** (`sync_lock_ttl` = 1800 + 600); the task then keeps running without its lock, and a second sync of the same source can start. |
| `app.tasks.run_database_backup` | global 1800 s | `subprocess.run(pg_dump, timeout=BACKUP_TIMEOUT_SECONDS=7200)` (`app/backups.py:21`) |
| `app.tasks.run_daily_data_quality`, `run_weekly_data_quality` | global 1800 s | none (DB queries only; no `statement_timeout` configured) |
| `app.tasks.reconcile_status_lifecycle`, `check_deadlines`, `enqueue_due_sources`, `recover_stale_jobs`, `dispatch_alert_emails` | global 1800 s | none in the task. Alert e-mail uses the SMTP client's socket timeout, if configured. |
| `app.tasks.worker_heartbeat` | global 1800 s | single Redis SET (trivially bounded) |
| `app.document_collection.tasks.collect_source_opportunity` | soft 180 / hard 210 s | verifier HTTPS timeout per connection, clamped to 1–20 s (default 8 s, `verifier.py:105`); total not bounded. **Gated OFF** by `DOCUMENT_COLLECTION_*` flags. |
| `…collect_allowlisted_batch` | soft 900 / hard 960 s | same; **gated OFF** |
| `…refresh_candidate`, `…retry_verification` | soft 180 / hard 210 s | same; **gated OFF** |
| `…summarize_run` | global 1800 s | none (DB only); gated by flags |

**The stale-job backstop does not cover a hung task.** `services.py` says stuck jobs are "reclaimed by the
existing recover_stale_jobs schedule". However, `recover_stale_jobs` (`app/tasks.py:323`) skips any job whose
Celery task ID is still in the worker's `active`, `reserved` or `scheduled` lists. It also skips any job whose
source lock still exists. A thread that is hung but alive stays `active`, so `recover_stale_jobs` **will not
reclaim it**. It only recovers jobs whose task is gone, for example after a worker crash or restart.

Effective native bounds are therefore:
- the HTTP timeout per request;
- the `pg_dump` timeout;
- a manual or supervisor worker restart.

**Follow-ups, not done:**
- decide whether to accept this risk, or add in-task deadline checks or a watchdog;
- set `statement_timeout` for data-quality runs;
- align the source-lock TTL with real bounds.

## FILES_MODIFIED (updated)
- **In the repository:** only this report (A1).
- **Outside the repository:**
  - `%LOCALAPPDATA%\Sharakat\logs\redis.log`: in-place redaction of the 3 password occurrences (A2), as
    instructed by the addendum.
  - The scratchpad helper files.
  - The two pid files.

## DB_MUTATIONS (re-confirmed)
**NONE.** The addendum used only GETs and one rejected POST (413 before any handler, so no session or row was
created), read-only file reads, and `git` reads.
