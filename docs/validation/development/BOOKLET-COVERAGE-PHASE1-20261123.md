# Investment Booklet Coverage — Phase 1 (Development) — 2026-11-23

- Root: `C:\Users\MCC\OneDrive - iValue\Desktop\Sharakat-Data-Base`.
- Environment: native **dev mode** only (PostgreSQL + Garnet + API). The worker and beat were never started.
- Application database: the stale `data-share` development copy, not production.
- Disposable test databases: from `NATIVE-DEV-HARDENING-20261123.md`.
- No secret values appear in this report or the CSV.

## BRANCH / COMMITS
`feature/booklet-coverage-phase1`, created from `chore/native-dev-hardening` @ `bb90af8`. **Not pushed and not
merged.** The author is `MCC`, applied per commit.

| Commit | Content |
|---|---|
| *(code commit)* | feat: booklet coverage phase 1: access levels, strict auto-publication, refresh, runner, UI |
| *(report commit)* | docs: this report + `booklet-coverage-phase1-dev-run.csv` |

## FILES_MODIFIED
**New:**

| File | Purpose |
|---|---|
| `app/document_collection/access.py` | investor access level derivation and price rules (pure functions) |
| `app/document_collection/publication.py` | strict gates G1–G7, reason codes, auto-publication, audited unpublish |
| `app/document_collection/runner.py` | controlled in-process batch runner (CLI) |
| `migrations/versions/0029_booklet_coverage_phase1.py` | additive migration (new nullable columns + one new table) |
| `tests/test_booklet_coverage.py` | 43 tests |
| `docs/validation/development/booklet-coverage-phase1-dev-run.csv` | per-opportunity dev-run CSV |

**Modified, application:**

| File | Change |
|---|---|
| `app/models.py` | document columns `investor_access_level`, `file_content_type`, `file_size_bytes`, `published_by`, `source_candidate_id`, `revoked_at`, `revoked_reason`; candidate columns `review_reason_codes`, `auto_publish_status`; new `OpportunityDocumentVerification` |
| `app/document_collection/engine.py` | published-document refresh with change detection to review; withdrawal tracking; run `deadline` and `on_record`; SQLite-safe time arithmetic |
| `app/document_collection/verifier.py` | records file size, Office signatures, HTTP attempt counter, percent-encodes non-ASCII paths (fixes a crash on Arabic filenames) |
| `app/document_collection/adapters/furas.py` | identity via the page's own settings JSON; structural booklet-type evidence; a filename is never booklet evidence; booklet-price label before or after its amount, plus the structured `opportunity_booklet_price`; explicit-currency rule |
| `app/document_collection/config.py` | `AutoPublishPolicy`, `DOCUMENT_REFRESH_SCHEDULE_ENABLED` |
| `app/document_collection/tasks.py` | `refresh_published_documents` (flag-gated) |
| `app/celery_app.py` | beat entry registered only when the flag is on |
| `app/documents.py` | public payload: investor level, file facts, newest verification; SQL level expression |
| `app/main.py` | `booklet` list filter and list badge data; candidate reason codes plus `reason_code` filter; `POST /api/admin/documents/{id}/unpublish` |

**Modified, frontend and runtime:**
- `app/static/app.js`, `app/static/index.html`, `app/static/ui-theme.css`: the three detail states, the filter and the badges.
- `sharakat_runtime/cli.py`: `collect-documents` command.
- `sharakat_runtime/config.py`: pass-through of the new flags.

**Modified, tests:**

| File | Change |
|---|---|
| `tests/test_document_collection_postgres_concurrency.py` | self-contained (see TEST_RESULTS) |
| `tests/test_furas_offline_replay.py` | self-contained (see TEST_RESULTS) |
| `tests/test_opportunity_documents_migration_postgres.py` | head is now 0029; the 0029 downgrade is asserted |
| `tests/test_document_collection_verifier.py` | +1 test (Arabic URL + file size) |

## ACCESS_LEVEL_MODEL
Each published booklet resolves to exactly one investor-facing level, derived by
`access.derive_investor_access_level()`. The fine-grained fields are kept and never collapsed: `access_status`,
`rights_status`, `link_verification_status`, `authentication_required`, `payment_required_for_document` and
`participation_requirement`.

| Level | Requires |
|---|---|
| `DIRECT_DOWNLOAD` | `DIRECT_LINK_APPROVED` + `PUBLIC_DIRECT_DOWNLOAD` + `VERIFIED_PUBLIC` + no login + no document payment, **and** persisted file evidence: verifier outcome `CONFIRMED_DOCUMENT`, a real signature (`%PDF-`, OOXML or OLE2, never HTML/login/listing), document content type, final status 200/206, HTTPS final URL, and **known size** (from `Content-Range` or `Content-Length`) |
| `PURCHASE_REQUIRED` | verified official page link (`SOURCE_PAGE_LINK_ONLY` + `VERIFIED_SOURCE_PAGE`) **and** official purchase evidence: a purchase action observed on the page with `PURCHASE_REQUIRED_FOR_PARTICIPATION`, or `PAYMENT_REQUIRED_FOR_DOCUMENT` with confirmed payment |
| `OFFICIAL_PAGE_ONLY` | verified official page link and booklet existence verified, with no public file and no purchase evidence |

- **Not investor-visible:** login required, restricted/unavailable, unknown/unverified. These go to review with
  reason codes.
- **Price:** public only when `access.publishable_price()` returns `VERIFIED`, which requires (a) the amount
  matched to a source-specific **booklet-price** label (the page label "سعر الكراسة" or the structured
  `opportunity_booklet_price` equal to the GIS `RFPPRICE`) and (b) an explicitly verified currency (`SAR`, `ر.س`,
  `ريال سعودي`; a bare `ريال` does not count). Otherwise NULL. The raw amount is kept privately in
  `source_provenance_json.raw_price` and is never serialized. A test asserts that a nearby "الضمان البنكي" (bank
  guarantee) amount is never read as the price.
- **Verification state:** `last_verified_at` and `last_verification_result` are recorded per document in the new
  `opportunity_document_verifications` table. The API shows the newest of the row's own date and the refresh date.

## AUTO_PUBLISH_GATES_AND_REASON_CODES
A candidate auto-publishes only if **all** gates pass. Every gate is evaluated each time, and all failing reasons
are recorded on the candidate (`review_reason_codes`, machine-readable).

| Gate | Checks | Reason codes |
|---|---|---|
| G1 SOURCE_RECORD | record exists; recognized adapter; namespace and provider ID match; identity resolves `EXACT` to this record (quarantine / alias conflict fail closed); current non-merged Master; exact Master association; opportunity scope. No Master create/merge/reassign. | `SOURCE_RECORD_MISSING`, `SOURCE_NOT_RECOGNIZED`, `SOURCE_NAMESPACE_MISMATCH`, `PROVIDER_ID_MISMATCH`, `SOURCE_IDENTITY_UNRESOLVED_OR_QUARANTINED`, `MASTER_MISSING_OR_MERGED`, `MASTER_ASSOCIATION_MISMATCH`, `NOT_OPPORTUNITY_SCOPED` |
| G2 BOOKLET_TYPE | booklet category **and** structural evidence (`SOURCE_FIELD:RFPPRICE` ≥ 1, `SOURCE_FIELD:opportunity_booklet_price` ≥ 1, `PAGE_SECTION`, `PAGE_LABEL:سعر الكراسة`); a direct file must also sit inside a booklet section. A title or filename alone never qualifies. | `NOT_A_BOOKLET`, `BOOKLET_TYPE_NOT_STRUCTURALLY_VERIFIED`, `BOOKLET_LINK_NOT_IN_BOOKLET_SECTION` |
| G3 URL | HTTPS; safe URL (no credentials or secret query keys); exact host on the adapter allowlist and the source's official host tree; every redirect hop on the allowlist; official page equals the stored record URL | `URL_MISSING`, `URL_NOT_HTTPS`, `URL_UNSAFE`, `URL_HOST_NOT_ALLOWLISTED`, `REDIRECT_OUTSIDE_ALLOWLIST`, `OFFICIAL_PAGE_MISMATCH` |
| G4 ACCESS | candidate `READY_FOR_APPROVAL`; verified; investor level derived with persisted evidence | `CANDIDATE_NOT_READY`, `TEMPORARILY_UNREACHABLE`, `NOT_VERIFIED`, `ACCESS_LEVEL_UNVERIFIED`, `ACCESS_LOGIN_REQUIRED`, `ACCESS_RESTRICTED`, `DIRECT_DOWNLOAD_EVIDENCE_INCOMPLETE` (+ `DIRECT_DOWNLOAD_NOT_CONFIRMED`, `DIRECT_DOWNLOAD_SIGNATURE_UNVERIFIED`, `DIRECT_DOWNLOAD_CONTENT_TYPE_UNVERIFIED`, `DIRECT_DOWNLOAD_FINAL_STATUS_UNVERIFIED`, `DIRECT_DOWNLOAD_SIZE_UNKNOWN`, `DIRECT_DOWNLOAD_NOT_HTTPS`) |
| G5 RIGHTS | link allowed (`DIRECT_LINK_APPROVED` / `SOURCE_PAGE_LINK_ONLY`) and the Documents MVP gate `validate_document_candidate(..., APPROVED)` passes | `RIGHTS_NOT_LINK_ALLOWED`, `MVP_PUBLICATION_GATE_BLOCKED` |
| G6 DEDUPE | still `PENDING`; no APPROVED booklet for the record; no document (any status, incl. REVOKED) with the same dedupe key; no competing booklet candidate | `ALREADY_REVIEWED`, `ALREADY_PUBLISHED_FOR_SOURCE_RECORD`, `DEDUPE_KEY_EXISTS`, `DUPLICATE_BOOKLET_CANDIDATE` |
| G7 POLICY | `DOCUMENT_AUTO_PUBLISH_ENABLED`; source in `DOCUMENT_AUTO_PUBLISH_SOURCES`; run cap | `AUTO_PUBLISH_DISABLED`, `SOURCE_NOT_ALLOWLISTED`, `RUN_CAP_REACHED` |
| Refresh (C) | — | `PUBLISHED_DOCUMENT_CHANGED`, `SUSPECTED_WITHDRAWN` |

**Publication path:**
- The candidate row is locked, then the source record row (decisions are serialized per record), and the gates
  are re-evaluated inside the same transaction.
- Exactly one `opportunity_documents` row is created, with dedupe key = candidate identity key, version 1,
  `published_by=system:document-auto-publisher` and `source_candidate_id`. An `opportunity_document_verifications`
  row is created with it.
- Writes: an `AuditEvent DOCUMENT_AUTO_PUBLISHED` (`user_id=NULL`, actor `system:document-auto-publisher`, with
  all gate results and key evidence) and an `AUTO_PUBLISHED` verification event.
- An existing published row is never written.

**Reversal:** `POST /api/admin/documents/{id}/unpublish` (admin or admin token only; analysts get 403; anonymous
callers 401). It sets `REVOKED`, `revoked_at` and `revoked_reason`, writes an audit `DOCUMENT_UNPUBLISHED`, and
**never hard-deletes**. A revoked booklet is never re-published automatically (`DEDUPE_KEY_EXISTS`).

**Kill switch:** the policy is re-read from the environment for every decision, so setting
`DOCUMENT_AUTO_PUBLISH_ENABLED=false` stops the next decision. Published rows are untouched (tested
byte-for-byte).

## FLAGS_AND_DEFAULTS
| Flag | Default | Effect |
|---|---|---|
| `DOCUMENT_AUTO_PUBLISH_ENABLED` | `false` | master switch / kill switch |
| `DOCUMENT_AUTO_PUBLISH_SOURCES` | empty | explicit source allowlist |
| `DOCUMENT_AUTO_PUBLISH_MAX_PER_RUN` | empty → **0** (nothing publishes) | hard cap per run; clamped to a ceiling of 200 |
| `DOCUMENT_REFRESH_SCHEDULE_ENABLED` | `false` | registers the beat entry `daily-document-refresh` (default beat schedule unchanged) |
| `DOCUMENT_COLLECTION_ENGINE/MANUAL/STAGING_ENABLED` | `false` (existing) | required by the runner, as by the existing Celery tasks |
| `DOCUMENT_COLLECTION_SCHEDULED_ENABLED` | `false` (existing) | also required by the scheduled refresh task |

All of these are passed through from `platform.env` by the native runtime.

## REFRESH_AND_WITHDRAWAL_BEHAVIOR
- **Re-verification:** rediscovering a published booklet updates only the `opportunity_document_verifications`
  row: `last_verified_at`, `last_verification_result=VERIFIED_UNCHANGED`, failures reset. **The published row is
  byte-identical afterwards** (tested; the pre-existing PostgreSQL test asserts the same).
- **Change detection:** a semantic snapshot hash is compared with the stored baseline (the publication's candidate
  hash; legacy rows take their first observation as the baseline). On change:
  - the verification state becomes `CHANGED_PENDING_REVIEW`;
  - a **new candidate version** is staged with reason `PUBLISHED_DOCUMENT_CHANGED` (`HELD_FOR_REVIEW`, verification
    `CHANGED`);
  - G6 then blocks it from auto-publishing.
  - Nothing is overwritten automatically.
- **Failures:**
  - A timeout or temporary failure records only `last_attempt_at` and `last_verification_result`. There's no
    state change, no downgrade and no unpublish.
  - A single official 404/410 increments `definitive_failure_count` and nothing else.
  - Only ≥ 3 definitive failures spanning ≥ 24 h mark `SUSPECTED_WITHDRAWN`, with a verification event and audit
    `DOCUMENT_SUSPECTED_WITHDRAWN` (`automatic_unpublish: false`) for review.
  - A later successful verification restores `ACTIVE`.
- **Schedule:** task `refresh_published_documents` and beat entry `daily-document-refresh` (86400 s, queue
  `document_collection`). The entry is registered only with `DOCUMENT_REFRESH_SCHEDULE_ENABLED=true`, and the task
  also requires the scheduled and manual collection flags. **Not enabled.**

## BATCH_RUNNER_USAGE
```
scripts\native\bootstrap.ps1 collect-documents --source furas --limit 50 [--offset 0] [--dry-run]
scripts\native\bootstrap.ps1 collect-documents --source furas --ids 74,75,78 [--dry-run]
scripts\native\bootstrap.ps1 collect-documents --resume <session-id>
  options: --request-timeout 8 (1..20 s)  --rate-interval 2 (s between requests per host)
           --deadline-seconds 1800 (whole run)  --csv <path>  --quiet
```
(Linux/macOS: `bash sharakat.sh collect-documents …`. Directly: `python -m app.document_collection.runner …`.)

- **No worker needed:** it runs in-process against PostgreSQL (dev mode is enough) and processes **existing**
  SourceOpportunity IDs only. There is no enumeration path.
- **Bounds:**
  - per-request timeout and per-host rate gate (the existing verifier);
  - a total run deadline checked before every record (engine `deadline`), which works on Windows without Celery
    time limits;
  - the existing per-host circuit breaker (5 failures → 120 s).
- **Resumable:** a session checkpoint is kept in `system_events` (`DOCUMENT_COLLECTION_RUNNER_SESSION`); engine
  runs end `PARTIAL` with the remaining IDs.
- **Idempotent and safe to re-run:** concurrency-safe through the engine's PostgreSQL advisory source lock per
  chunk of 25.
- **Dry run** stages candidates and evaluates every gate *as if* auto-publication were enabled for that one
  source, but **never publishes**. It reports `WOULD_AUTO_PUBLISH_DRY_RUN`.
- **Counters, all separate:** opportunities processed, document references found, candidates staged / updated /
  unchanged, auto-published, would-publish (dry), sent to review (+ by reason), duplicates prevented, temporary
  failures, permanent failures, HTTP attempts.

## FRONTEND_CHANGES
Existing static HTML/CSS/JS; no framework.

**Opportunity detail — "مستندات الفرصة الاستثمارية":**

| Level | Badge | Content | Button |
|---|---|---|---|
| `DIRECT_DOWNLOAD` | تحميل مباشر | file type (PDF/Office/Word) and size | "تحميل الكراسة" → official file, `target=_blank rel="noopener noreferrer"` |
| `PURCHASE_REQUIRED` | تتطلب الشراء | "يلزم شراء الكراسة للتقديم على المنافسة"; price only when amount **and** currency are verified | "شراء الكراسة من المصدر الرسمي" → official page (the observed purchase action URL stays private until separately verified) |
| `OFFICIAL_PAGE_ONLY` | صفحة رسمية | "رابط تحميل الكراسة غير متاح حاليًا" | "عرض الفرصة لدى المصدر الرسمي" |

- Every card shows source attribution ("المصدر: …") and "آخر تحقق: <date>".
- The section stays hidden when nothing is published.
- Non-booklet or legacy rows keep the previous renderer.

**List:**
- **Filter:** select `#bookletFilter`, with "فرص لها كراسة" and the sub-options تحميل مباشر / تتطلب الشراء /
  صفحة رسمية.
- **API:** `GET /api/opportunities?booklet=any|direct|purchase|page`; any other value returns 422. The total
  count honours the filter. The filter is also wired into URL sync, reset and the active-filter chips.
- **Badge** on the card title: "كراسة متاحة للتحميل" (direct, emerald) or "كراسة للشراء" (purchase, amber). The
  one-card-per-row grid is unchanged.
- **Styling:** RTL, Ahda Text and the dark Bento palette (existing CSS variables).
- **Export contract unchanged:** 32 columns; the export links don't add the new filter.

**Visual check (browser pane, dev mode):**

| Check | Result |
|---|---|
| Filter counts | any 26 = purchase 18 + page 8, direct 0 at check time (31 after the rerun) |
| URL restore and chip | `booklet=purchase` restores to the select, shows the chip and "عرض 1–18 من 18 فرصة" |
| Badges | "كراسة للشراء" rendered on the cards |
| Detail 78 | purchase state renders |
| Detail 230 | page-only state renders |
| No-booklet detail | section hidden |
| Mobile (375 px) | 26 cards, no horizontal overflow |
| Console | no script errors (only the expected anonymous 401s from admin calls) |

## TEST_RESULTS
**Unit and integration, SQLite** (`tests/test_booklet_coverage.py`, 43 tests, all pass), covering:
- access-level derivation for every level and restricted / login / unknown;
- price and currency rules (explicit-currency matrix; bid security is never a booklet price);
- file size parsing;
- every gate's pass path and each failure reason:
  - G7: disabled / not allowlisted / cap;
  - the run cap across candidates;
  - G1: merged Master, provider mismatch, quarantined / alias-conflict identity;
  - G2: no structural evidence;
  - G3: host, http, redirect;
  - G4: missing size, login;
  - G5;
  - G6: published / competing candidate;
- kill switch mid-run without touching published rows; idempotent decisions; dry run never publishes;
- change to a published document goes to review without overwrite; unchanged refresh updates verification only;
- no unpublish or downgrade on a single timeout or single 404; 404s inside the window don't mark withdrawn; ≥ 3
  404s over ≥ 24 h mark `SUSPECTED_WITHDRAWN` without unpublishing;
- unpublish: role-gated, audited, no delete, never automatically republished;
- runner: flags required; dry → real → rerun idempotency; deadline stop + resume; engine deadline leaves a
  resumable `PARTIAL` run;
- the live Furas page shape (identity through the settings JSON, filename-only link not a booklet, purchase level,
  price hidden without currency); wrong identity rejected; placeholder 0.02 prices are not booklet evidence;
- API: filters + counts + badges, detail payload, anonymous 401 on review/approve/unpublish, admin-only unpublish;
- frontend static checks for the three render states, filter, badges, `noopener`, one-card-per-row and RTL;
- beat entry present only with its flag; refresh task disabled by default.

Plus the verifier test file: 19 tests pass, including the new Arabic-filename / file-size test.

**PostgreSQL integration on the disposable DBs (the former 16 NOT_RUN): 16/16 PASS.** The four previously
data-dependent tests are now **self-contained** and pass without the production snapshot or Document 1:

| Test | Was | Now |
|---|---|---|
| `test_two_concurrent_celery_invocations_serialize_then_replay_idempotently` | FAIL (needed Document 1) | **PASS** |
| `test_postgres_refresh_versions_candidate_and_rediscovery_preserves_published_document` | FAIL (needed Document 1 / provider `01-26-017001-42008`) | **PASS** |
| `test_concurrent_candidate_approval_is_idempotent_and_never_publishes` | FAIL / skip (needed a snapshot candidate) | **PASS** |
| `test_concurrent_replay_of_same_known_furas_record_is_write_idempotent` | FAIL (snapshot newer than the capture) | **PASS** |

How they were made self-contained:
- **Concurrency module:** after its existing exact-host/database guard, the fixture rebuilds the disposable schema
  and seeds one `furas` source plus **one synthetic published booklet** (`01-26-SYNTH-PUB-1`). That booklet plays
  the role production Document 1 used to. The approval test stages its own ready candidate instead of skipping.
- **Offline replay:** after `validate_isolated_database_url()`, the test rebuilds the disposable schema and seeds
  the first **in-scope (Al-Ahsa source-filtered) record from the saved capture itself** as the Master-linked
  "known" record.
- **No assertion was weakened.** The original count, hash and zero-write assertions are unchanged.
- The migration round-trip test now asserts head `0029_booklet_coverage_phase1` and the 0029 downgrade (no new
  columns or table; legacy rows intact).

**Full suite**, on stable PostgreSQL with the disposable-DB variables set: **894 collected → 884 passed, 1
failed, 9 skipped, 0 not run (209 s).**
- Failed: only `test_source_tls::test_mwan_context_keeps_strict_tls_and_loads_only_pinned_source_issuer`, the
  known Windows certificate-store issue (out of scope).
- Skipped: the 9 tests for the intentionally removed dashboard video hero.
- An earlier full run was invalidated because I restarted PostgreSQL (for the dev migration) while it ran. That
  produced 1 connection error, which went away on the rerun.

## DEV_RUN_DRY (counters)
Flags for the dry runs: collection on, **auto-publish off**; the dry run simulates the policy for `furas` only.
Each run's rate interval was 2 s per host.

**Sample note.** The first 50 eligible Furas records by ID are almost all temporary rentals (44 `TempRental`, 5
`TemporaryRental`, 1 `Investment`). Their booklet-price field is a placeholder (< 1), and they publish no booklet.
To exercise the booklet path, the dry/real/rerun sequence was run on **the first 50 `Investment`-type eligible
Furas records** (IDs 30 … 3178, in `booklet-coverage-phase1-dev-run.csv`). The temporary-rental results are
reported here too.

| Run | Processed | Refs found | Staged | Would publish | No booklet | Temp. fail | Perm. fail | HTTP attempts |
|---|---|---|---|---|---|---|---|---|
| First 50 by ID, 12 s timeout | 50 | 0 | 0 | 0 | — | 50 | 0 | **5** |
| First 50 by ID, 20 s timeout, adapter fixed | 50 | 65 | 65 | 0 | 42 | 0 | 8 | 117 |
| **50 Investment records**, 20 s, final dry run | 50 | 92 | 92 | **30** (21 PURCHASE_REQUIRED, 9 OFFICIAL_PAGE_ONLY) | 7 | 1 | 12 | 112 |

- **First run:** Furas did not send response headers within 12 s, and the circuit breaker opened after 5
  failures, protecting the source.
- **Second run:** the 8 permanent failures were 6 official 404s and 2 processing errors.
- **Diagnosis between runs:**
  1. Furas pages are about 1.6 MB and take 15–28 s, so the timeout was raised to the verifier maximum of 20 s.
     This was confirmed with one diagnostic request.
  2. Pages are now client-rendered. The adapter's visible-text identity check failed, so it now also accepts the
     exact `path.currentPath` in the page's own settings JSON.
  3. A verifier crash on raw Arabic filenames was fixed.
  4. A booklet-named *filename* on a generic "تحميل" link is no longer treated as booklet evidence, as the policy
     requires.
- **Diagnostic fetches:** two pages were fetched for this analysis into the session scratchpad and **deleted**
  afterwards. Nothing was hosted or mirrored.

## DEV_RUN_REAL (counters)
Flags, dev only: `DOCUMENT_AUTO_PUBLISH_ENABLED=true`, `SOURCES=furas`, `MAX_PER_RUN=50`. Same 50 IDs.

| Counter | Value |
|---|---|
| Opportunities processed | 50 |
| Document references found | 80 |
| Candidates staged (new) | 0 (80 unchanged from the dry run) |
| **Auto-published** | **26**: 18 PURCHASE_REQUIRED, 8 OFFICIAL_PAGE_ONLY |
| Sent to review | 0 booklet candidates (see REVIEW_QUEUE_BY_REASON) |
| Duplicates prevented | 0 |
| Temporary failures | 8 (Furas timeouts; nothing was published or changed for them) |
| Permanent failures | 9 |
| HTTP attempts | 104 |

The run completed in 1,210 s, inside the 2,700 s deadline. No Furas national enumeration, no new IDs, no
quarantine change, no RCU.

## DEV_RUN_IDEMPOTENCY
Same 50 IDs, same flags.

**Results:**

| Counter | Value |
|---|---|
| Processed | 50 |
| Refs found | 84 |
| Staged | 2 |
| Unchanged | 60 |
| **Duplicates prevented** | **22** (published booklets re-verified, not duplicated) |
| Auto-published | 5 |
| Temp. fail | 4 |
| Perm. fail | 12 |
| HTTP attempts | 107 |

**What the 5 new publications are:** catch-up of records that had timed out in the real run (source records 135,
2778, 2845, 2927, 3178). None of them was published before.

**Database checks after the rerun:**
- 0 source records with more than one APPROVED booklet;
- 0 repeated dedupe keys;
- all 31 publications carry exactly one `DOCUMENT_AUTO_PUBLISHED` audit with the system actor (31/31);
- Masters 587 (21 merged) and SourceOpportunities 3,314 are unchanged.

## ACCESS_LEVEL_DISTRIBUTION
Final published booklets in the dev DB: **31**.

| Level | Count |
|---|---|
| DIRECT_DOWNLOAD | **0** |
| PURCHASE_REQUIRED | **22** |
| OFFICIAL_PAGE_ONLY | **9** |

- Price status for all 31: `CURRENCY_NOT_VERIFIED`. The amount is matched to the booklet label/field, but no page
  states the currency explicitly, so **no price is displayed**.
- **Why there is no direct download:** live Furas pages expose the booklet file only as a generic "تحميل" link.
  Its filename may say "كراسة الشروط…", but it isn't inside a booklet-labelled section. Under the strict rule
  (never from a title or filename alone) such a file goes to review, and the investor sees the highest *verified*
  level instead (purchase / page).

## REVIEW_QUEUE_BY_REASON
**Booklet candidates held by the gates: 0.** Every booklet candidate that reached the gates passed them, or
caught up on the rerun.

**Pending review candidates (129), none of them booklets:**

| Category | Count | Note |
|---|---|---|
| `UNKNOWN_DOCUMENT_TYPE` attachments (generic "تحميل" links) | 97 (94 `NEEDS_REVIEW`, 3 `TEMPORARILY_UNREACHABLE`) | **31 carry `filename_type_hint=TERMS_AND_CONDITIONS_BOOKLET`**: the candidates a reviewer could promote to DIRECT_DOWNLOAD |
| `DRAFT_CONTRACT` | 32 (31 `READY_FOR_APPROVAL`, 1 `TEMPORARILY_UNREACHABLE`) | not booklets; never auto-published |

**Records that never reached the gates (current state of the 50):**

| Reason | Records |
|---|---|
| `Cross-opportunity attachment does not belong to the exact SourceOpportunity` | 10 |
| Page doesn't name this exact opportunity | 1 |
| Still timing out | 1 |
| No booklet reference on the page | 7 |

## EXAMPLE_OPPORTUNITY_IDS (Master IDs for visual check)
| Level | Example Masters | Note |
|---|---|---|
| PURCHASE_REQUIRED | **78**, 193, 195 | 78 is source record 74, provider `06-26-189921-64005` |
| OFFICIAL_PAGE_ONLY | **230**, 96, 98, 99 | 230 is source record 223, provider `06-26-183737-49010` |
| DIRECT_DOWNLOAD | none in dev data | covered by tests only |
| No booklet (section hidden) | 17 | |

Direct links: `http://localhost:8080/?view=opportunities&booklet=purchase` (or `…&booklet=page`), then
"عرض التفاصيل".

## APP_DB_CHANGES (dev only)
- **Backup taken first:** `%LOCALAPPDATA%\Sharakat\backups\20261123T120314Z-99c84fd8.dump` (13.7 MB).
- **Migration:** `0028 → 0029_booklet_coverage_phase1`, run explicitly. It's additive: nullable columns plus one
  new table. Dev mode itself never migrates.

| Table | Before | After |
|---|---|---|
| `opportunity_documents` | 0 | **31** (all APPROVED, `published_by=system:document-auto-publisher`) |
| `opportunity_document_verifications` | (absent) | 31 |
| `document_collection_candidates` | 0 | 160 (31 APPROVED by the auto-publisher, 129 PENDING review) |
| `document_collection_runs` | 0 | 12 |
| `document_verification_events` | 0 | 781 |
| `audit_events` | 3,780 | 4,069 (+289: candidate staging and auto-publication audits) |
| `system_events` | 9,456 | 9,462 (+6: runner session checkpoints) |
| `opportunities` / `source_opportunities` / `sources` | 587 / 3,314 / 14 | **unchanged** (no Master create/merge/reassign, no new IDs) |

## FLAGS_RESTORED_OFF
**Yes.** After the idempotency run, `platform.env` has:
- `DOCUMENT_AUTO_PUBLISH_ENABLED=false`;
- `DOCUMENT_COLLECTION_ENGINE/MANUAL/STAGING_ENABLED=false`;
- `DOCUMENT_AUTO_PUBLISH_SOURCES` and `…_MAX_PER_RUN` removed (code defaults: empty / 0).

`DOCUMENT_REFRESH_SCHEDULE_ENABLED` and `DOCUMENT_COLLECTION_SCHEDULED_ENABLED` were never set. All other
`platform.env` keys are unchanged.

The running API never saw the flags: it was started before they were set, and the runner is a separate process.
Dev mode is left running (PostgreSQL, Garnet, API) for visual review. The worker and beat were never started.

## REMAINING_BLOCKERS
1. **No live DIRECT_DOWNLOAD coverage.** Furas exposes booklet files only as generic "تحميل" links outside a
   booklet-labelled section, so the strict type gate (correctly) sends them to review. 31 such files carry a
   booklet filename hint. Options for phase 2:
   - human review and promotion;
   - a Furas-specific structured signal, if one exists, that ties an attachment to the booklet.

   Policy relaxation is the owner's decision.
2. **Cross-opportunity attachments (10/50 records).** Those pages link an attachment whose route names a
   different opportunity ID, so the existing guard rejects the whole record. This needs investigation: it could
   be a provider-ID format mismatch, such as `25-09-1976186` style references, or shared attachments. The guard
   was not relaxed.
3. **Prices are never displayed:** no explicit currency on Furas pages. Displaying SAR would need an explicit
   currency marker or a documented source rule, which is an owner decision.
4. **Furas is slow:** 15–28 s per page, and timeouts persist (4–8 per 50-record run). The runner's per-request
   maximum of 20 s and the circuit breaker keep it bounded, but a full 436-record pass takes about 3 hours at a
   2 s rate interval.
5. **Placeholder prices:** temporary rentals (359 of 436 eligible Furas records) show a placeholder booklet price
   (< 1) and no booklet; they're correctly excluded.
6. **Refresh gap for identity failures on published documents:**
   - **What happened:** in the rerun, published record 2831 (Master 13, OFFICIAL_PAGE_ONLY) was served a page that
     did not name the opportunity. The publication was correctly left untouched.
   - **The gap:** that identity failure, after a successful fetch, is recorded only as a record failure event. It
     does not update the document's `opportunity_document_verifications` row, which still says
     `VERIFIED_AT_PUBLICATION`. Only fetch-level outcomes (temporary / 404 / login) update that row today.
   - **Follow-up:** record it as `last_verification_result=IDENTITY_NOT_CORROBORATED`.
7. **Out of scope (unchanged):** the MWAN TLS test on Windows; the worker threads pool / time limits; the open
   items from the hardening report. Branch not pushed or merged.

## FINAL_DECISION
**BOOKLET_COVERAGE_PHASE1 = PARTIAL**

**Validated in dev:**
- the access-level model and price rules;
- the strict gates with reason codes;
- audited and reversible auto-publication with a working kill switch and cap;
- refresh / change-to-review / withdrawal behaviour;
- the deadline-bounded, resumable, idempotent runner;
- the API filter and payload, and the three frontend states;
- all tests (only the known MWAN failure);
- 31 real Furas booklets published in dev with no duplicates on rerun.

**Why PARTIAL rather than DEV_VALIDATED:**
- the investor-facing **DIRECT_DOWNLOAD** level could not be demonstrated on live Furas data (0 of 31);
- 10 of the 50 sampled records are blocked by the cross-opportunity guard and need source investigation before
  coverage can be called complete.
