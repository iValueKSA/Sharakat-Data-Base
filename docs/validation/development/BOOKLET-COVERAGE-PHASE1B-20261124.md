# Booklet Coverage Phase 1b: Development Validation Report (2026-11-24)

**Branch:** `feature/booklet-coverage-phase1b` (base `feature/booklet-coverage-phase1`, `ca90f5e`). Local commits only; nothing pushed or merged.
**Environment:** native development mode (PostgreSQL, Garnet, API). No worker or beat, no scheduled collection, no Furas national enumeration, no quarantine relaxation, no RCU, no Master create/merge/reassign, no file storage or mirroring, no login or payment bypass, no purchases.
**FINAL_DECISION: PARTIAL.** Publication, dry-run isolation, the 404 and identity policies, and the price floor are in place and verified on the 69 Investment records. The composite DIRECT path is implemented but is not exercised by any live document, because every public attachment route redirects to the listing (see REMAINING_BLOCKERS). Furas prices remain hidden because no official currency evidence exists.

## CLOSE_OUT (after the first draft of this report)

- **Stale candidates:** the 27 pending dry-run-1 candidates (15 `HELD_FOR_REVIEW`, 12 `WOULD_PUBLISH`) were not deleted. Each was set to `review_status=REJECTED`, `auto_publish_status=REJECTED_STALE`, `review_reason_codes=["STALE_BUGGY_DRY_RUN"]`, with one `DOCUMENT_CANDIDATE_STALE_REJECTED` audit event per candidate (27 events). Before: 27 PENDING with HELD or WOULD status. After: 27 REJECTED. Each stale record already had a published document and a newer candidate. Pending candidates now: 140 (unclassified attachments, awaiting composite evidence).
- **Full suite on disposable PostgreSQL databases (mandatory gate):** 914 passed, 1 failed, 9 skipped. The single failure is the known Windows MWAN TLS test (`tests/test_source_tls.py::test_mwan_context_keeps_strict_tls_and_loads_only_pinned_source_issuer`, cannot load the pinned issuer). An earlier full run showed three PostgreSQL concurrency failures that expected label-based DRAFT_CONTRACT candidates; those tests now use the same PDF-phrase stub as the engine tests (see MODIFIED_EXISTING_TESTS, item 22). Migration head test: passes at 0030.
- **pip-audit:** `pip-audit` 2.10.1 installed in a separate tooling venv (not the platform venv, not `requirements.txt`; the install landed in the sandbox-redirected path `%LOCALAPPDATA%\Packages\...\Sharakat-tooling\pip-audit-venv`). `pip-audit -r requirements.txt`: **no known vulnerabilities found** (exit 0). This audits the requirement ranges as resolved at the time of the run, not the exact versions in the platform venv.
- **Commit:** this report and its CSV are committed on `feature/booklet-coverage-phase1b`. No push.

## Commits

| Commit | Purpose |
|---|---|
| `162b733` | Pin `pypdf==7.1.1` in `requirements.txt` |
| `5516942` | Composite evidence, first-page PDF check, draft contracts, supersession, identity review, verifier retries, price floor, dual display |
| `45efd89` | Published-change detection only for the same identity (fixes 15 false flags) |
| `ddf93be` | Migration-head assertion moved to 0030 |
| `9cabd02` | Side-effect-free dry run, composite-only categories, confirmed 404 handling |
| `6e157f8` | Identity mismatch confirmed in-run; stale identity review state cleared |

Commit trailers: `162b733` and `5516942` carry the trailer used at the time (`Claude Sonnet 4.6` and `Claude Opus 5.5`); later commits use `Claude Haiku 5.5`. Earlier commits were not rewritten.

## FILES_MODIFIED

- `app/document_collection/pdf_text.py` (new): bounded first-two-page PDF phrase check in a killable child process; reads bytes from stdin; no file written; persists metadata only.
- `app/document_collection/not_found.py` (new): shared policy for 404 and identity retries, `RunGuard`, configurable thresholds. Intended for reuse by the 3-hour sync.
- `app/document_collection/engine.py`: composite reclassification, rolled-back dry-run factory, withdrawal finalization, identity retry helper, identity-aware published-change detection, supersession, guard wiring.
- `app/document_collection/runner.py`: dry run routed through the rolled-back factory; run guard; suspicious runs stop publishing; identity and 404 counters.
- `app/document_collection/verifier.py`: full bounded document read (15 MB), 30 s timeout default (cap 60 s), timeout-only retries with backoff, one delayed 404 re-request, transient and persistent counters.
- `app/document_collection/access.py`: route-scope and first-page conditions; price floor (`SHARAKAT_BOOKLET_MIN_PRICE_SAR`, default 10).
- `app/document_collection/publication.py`: G2 for booklets and draft contracts; G6 for upgrades and page-fallback twins; `supersedes_document_id` version handling.
- `app/document_collection/adapters/furas.py`: label and filename categories become non-authoritative hints; typed identity exception; page-level evidence carried for the composite check.
- `app/document_collection/contracts.py`: `IdentityNotCorroborated` exception.
- `app/documents.py`, `app/main.py`: `not_superseded_sql()` excludes rows superseded by an approved upgrade.
- `app/models.py`, `migrations/versions/0030_booklet_coverage_phase1b.py`: nullable `supersedes_document_id` (additive).
- `app/static/app.js`: direct download label `تحميل الكراسة للاطلاع`; purchase notice and official purchase/page button for direct booklets that also require purchase; draft contract card; price shown only as `سعر الكراسة: X ريال سعودي` for SAR.
- `requirements.txt`: `pypdf==7.1.1`.
- `tests/`: new `test_booklet_phase1b.py`, `test_booklet_phase1b_safety.py`, `test_booklet_identity_retry.py`, `conftest.py`; modified tests listed under MODIFIED_EXISTING_TESTS.

## COMPOSITE_RULE

An attachment is classified as a booklet (or draft contract) only when all of these hold:

- a. Route scope: the attachment URL is on `/opportunity/attachment/<same provider ID>/`.
- b. Page evidence: booklet only, a structured field, page section or label indicates a booklet exists (`SOURCE_FIELD`, `PAGE_SECTION`, `PAGE_LABEL`).
- c. PDF: the confirmed download is a real PDF (`%PDF-` signature), 200/206 status, https, size recorded, no more than 15 MB.
- d. First two pages contain the approved phrase (`كراسة الشروط والمواصفات` for booklets; `مسودة العقد`, `نموذج العقد`, `مشروع العقد` for contracts), after NFKC normalization, diacritic and tatweel removal, and a reversed-visual-order check. Scanned or encrypted PDFs, malformed PDFs, and parser timeouts produce reason codes (`PDF_TEXT_NOT_EXTRACTABLE`, `PDF_PHRASE_NOT_FOUND`, `PDF_ENCRYPTED`, `PDF_MALFORMED`, `PDF_PARSE_TIMEOUT`, `PDF_TOO_LARGE`).

A label or filename hint never sets the category by itself. A hinted attachment that fails the composite stays `UNKNOWN_DOCUMENT_TYPE` with `category_hint` and reason `CATEGORY_HINT_NOT_COMPOSITE`.

Dual display: a direct booklet that also requires purchase keeps `DIRECT_DOWNLOAD` and `participation_requirement=PURCHASE_REQUIRED_FOR_PARTICIPATION`. The UI shows both the download button and the purchase notice with the official purchase or page button.

Persisted per PDF: SHA-256, size, page count, pages checked, matched phrase, method (`pypdf-7.1.1-first-2-pages`), timestamp. The file is never stored.

## CURRENCY_POLICY

**Official Furas evidence found: NO.** All prices are therefore hidden (`CURRENCY_NOT_VERIFIED`). Pages checked on 2026-11-24 (read-only, built-in browser pane and plain GET):

- `https://furas.momah.gov.sa/ar/terms` (glossary): no `ريال`, `SAR`, `ر.س` or `الكراسة`.
- `https://furas.momah.gov.sa/ar/faq`: no currency text.
- `https://furas.momah.gov.sa/index.php/ar/opportunity/01-26-017001-27001?type=Investment` (rendered text): `شراء الكراسة 1000` and `1000 سعر الكراسة`. The amount has no currency marker.
- `01-26-017001-27002` and `06-26-183737-49004` (GET): no currency marker in the HTML. (`06-26-189921-64005` returned 404 and was not used.)
- `https://furas.momah.gov.sa/ar/list-opportunities` (GET): no currency marker.

A source-level SAR policy record was therefore not created. Enabling it requires an official statement, which does not exist on the pages above.

## PRICE_DISTRIBUTION_AND_MIN

Observed RFPPRICE values across the 443 Furas source records that carry the field:

| Range (SAR) | Count |
|---|---|
| < 1 | 338 (306 at 0.1; 16 at 0; 5 at 0.003) |
| 1 to 9.99 | 40 |
| 10 to 99 | 0 |
| 100 to 999 | 15 |
| ≥ 1000 | 50 |

Default minimum: **10 SAR**, configurable through `SHARAKAT_BOOKLET_MIN_PRICE_SAR`. This rejects every observed placeholder and leaves every observed real-looking price in place. Rejected amounts stay private with `AMOUNT_IMPLAUSIBLE_PLACEHOLDER`.

## DRAFT_CONTRACTS

Draft contracts use the same gates. A contract is published only as DIRECT, with the composite route and PDF checks, and the contract phrase. No contract attachment passed the composite in any run: every contract route redirected to the listing. **Published contracts: 0.**

## FIX_2831 and identity mismatch

- Record 2831 (document 13): in the second dry run it returned NOT_FOUND, not an identity mismatch. The phase 1 premise that its identity failure was still pending does not hold. Its row was restored from the backup (see TARGETED_RESET_EVIDENCE).
- Identity handling now: a mismatch is re-requested once after `SHARAKAT_DOCUMENT_IDENTITY_RETRY_DELAY_SECONDS` (default 45 s). A mismatch that persists is recorded as `IDENTITY_MISMATCH_ON_REFRESH` with `CHANGED_PENDING_REVIEW` and does not unpublish. `last_verified_at` is not advanced.
- Records 2852 and 3179 mismatched in the real run. Re-requested now, both pages return 200 with the provider ID in the body and the settings `currentPath` present, so both were transient. Under the new policy they would have been retried in-run and not flagged. Their flags were cleared (TARGETED_RESET_EVIDENCE).
- The identity retry code was added after the real run. No run has exercised it on dev data yet.

## TIMEOUT_RETRY

Per-request timeout default 30 s (capped at 60 s, configurable). Timeouts only are retried twice with exponential backoff (2 s, 4 s). The circuit breaker is unchanged (5 failures over 120 s). The second dry run took 1,784 s for 69 records; the real run took 1,505 s. Projected runtime for the 436 eligible Furas records: about 3 to 3.5 hours at 2 s rate interval, dominated by page fetches and retry delays.

## CROSS_OPPORTUNITY_FINDINGS (10 records; guard not relaxed)

The guard (`Cross-opportunity attachment does not belong to the exact SourceOpportunity`) still blocks all ten. Investigation was read-only: page GET from the built-in browser pane (2026-11-24) and database lookups.

| Record | Provider ID | Attachment route names | Booklet / contract attachment IDs | Classification and evidence |
|---|---|---|---|---|
| 90 | 26-09-2422346 | 06-26-189595-15001 | 262536221 / 262535856 | ATTACHMENT_ROUTE_NAMES_OTHER_OPPORTUNITY. Referenced provider not in dev DB. Page 200. |
| 97 | 26-09-2439514 | 06-26-183737-46007 | 270157778 / 270157873 | SHARED_ATTACHMENT (cross-record confirmed). Both IDs are staged as candidates under dev record 3168 (provider 06-26-183737-46007). Page 200. |
| 100 | 26-09-2439570 | 06-26-183737-49008 | 265770544 / 265770506 | ATTACHMENT_ROUTE_NAMES_OTHER_OPPORTUNITY. Page 200. |
| 103 | 26-09-2439658 | none found | none | PAGE_GONE. Page returned 404 at investigation. No attachment visible. |
| 104 | 26-09-2439662 | 06-26-183737-46017 | 265931617 / 265931534 | ATTACHMENT_ROUTE_NAMES_OTHER_OPPORTUNITY. Page 200. |
| 105 | 26-09-2439674 | 06-26-183737-46018 | 265933328 / 265933287 | ATTACHMENT_ROUTE_NAMES_OTHER_OPPORTUNITY. Page 200. |
| 138 | 26-09-2422468 | 06-26-189595-14002 | 263264191 / 262544224 | ATTACHMENT_ROUTE_NAMES_OTHER_OPPORTUNITY. Page 200. |
| 139 | 26-09-2422527 | 06-26-189595-15002 | 262549913 / 263264208 | ATTACHMENT_ROUTE_NAMES_OTHER_OPPORTUNITY. Page 200. |
| 141 | 26-09-2439653 | 06-26-183737-46015 | 265927273 / 265927255 | ATTACHMENT_ROUTE_NAMES_OTHER_OPPORTUNITY. Page 200. |
| 142 | 26-09-2439686 | 06-26-183737-46019 | 265936858 / 265936839 | ATTACHMENT_ROUTE_NAMES_OTHER_OPPORTUNITY. Page 200. |

Summary: one record (97) is a confirmed shared file. Nine show the same pattern, which cannot be separated from public evidence into shared multi-lot booklet versus wrong link on the source. No redirect class was observed, because the guard fires before any attachment fetch.

**Proposed narrow rule (not implemented):** accept a cross-route attachment only when the named provider is an exact, non-merged SourceOpportunity in the same source, its own live page lists the same attachment ID, and the candidate stays in review (never auto-published). In the dev DB only one named provider exists, so the rule would touch at most one of the ten records. Recommendation: keep the guard.

## MODIFIED_EXISTING_TESTS

Every change to a pre-existing test expectation, with justification. No test asserting a protection was weakened; where a rule was intentionally relaxed, it is listed as a deviation.

**tests/test_booklet_coverage.py**

1. `test_direct_download_requires_complete_file_evidence`: the positive fixture gained `route_scope` and `first_page_check=PHRASE_FOUND`. Justification: composite rule. The negative assertions are unchanged.
2. `test_live_furas_page_shape_yields_purchase_level_not_a_filename_booklet` renamed `..._route_scoped_attachment_is_a_booklet_with_purchase_flag`. Old: attachment `UNKNOWN_DOCUMENT_TYPE` with `filename_type_hint`. New: route-scoped booklet candidate with `category_hint`, DIRECT when the PDF phrase passes, `participation_requirement=PURCHASE_REQUIRED_FOR_PARTICIPATION` kept. Justification: categories now require composite evidence, and the filename remains a hint.
3. `test_page_without_identity_in_text_or_settings_is_rejected`: expected `PROCESSING_ERROR`, now `IDENTITY_MISMATCH_ON_REFRESH`. Justification: the 2831 path (refresh identity failure recorded for review).
4. `test_direct_link_outside_the_booklet_section_is_held` renamed `..._is_publishable_only_with_composite_evidence`. Old: held with `BOOKLET_LINK_NOT_IN_BOOKLET_SECTION`. New: publishable when the composite passes; held with `CATEGORY_HINT_NOT_COMPOSITE` when the phrase is missing. **Deviation:** the phase 1 anchor-inside-section requirement for DIRECT booklets was removed because the approved composite (a to d) does not contain it, and the live page shape has no such section. Protection kept: DIRECT still requires route, PDF and phrase.
5. `test_scanned_or_phrase_missing_direct_booklet_is_held_never_direct` renamed `..._attachment_is_never_a_composite_booklet`. Old: booklet candidate held with the PDF reason. New: attachment stays `UNKNOWN_DOCUMENT_TYPE` with `CATEGORY_HINT_NOT_COMPOSITE` and the recorded PDF status. Justification: category now composite-only. Protection kept: no DIRECT, no publication on scanned or phrase-missing PDFs.
6. `test_access_gate_incomplete_direct_evidence_and_login`: the login assertions moved from the booklet candidate's reasons to the attachment's `missing_evidence` (`DIRECT_DOWNLOAD_LOGIN_REDIRECT`, `CATEGORY_HINT_NOT_COMPOSITE`). Justification: a login-redirected attachment is no longer a booklet candidate.
7. Key rename `filename_type_hint` → `category_hint` in the live-shape test.

**tests/test_booklet_phase1b.py**

8. `test_direct_upgrade_supersedes_a_purchase_booklet_and_keeps_the_old_row`: `document_version == first + 1` replaced by `supersedes_document_id == old id`. Justification: the upgrade now comes from a different identity (attachment) than the page-fallback booklet.
9. `test_draft_contract_without_phrase_is_held` renamed `..._stays_unclassified`. Old: contract candidate held. New: no DRAFT_CONTRACT candidate; attachment `UNKNOWN_DOCUMENT_TYPE` with hint and `CATEGORY_HINT_NOT_COMPOSITE`. Justification: as in item 5.
10. `test_direct_link_outside...` (phase 1b copy) rewritten as in item 4.

**tests/test_document_collection_engine.py**

11. Autouse fixture stubbing `check_first_pages` to `PHRASE_FOUND`. Justification: the fixture serves placeholder PDF bytes; without a stub the composite cannot pass.
12. `test_furas_adapter_extracts_exact_booklet_purchase_requirement_and_price_evidence`: `len(observations) == 1` → `2`; `category == TERMS` → `UNKNOWN` with `category_hint == TERMS`. Justification: the adapter no longer classifies from the link label.
13. `test_furas_multiple_document_types_are_page_scoped_and_general_guide_is_excluded`: document-type set mapped through `category_hint`. Same justification.
14. `test_unscoped_static_pdf_link_is_not_attached_to_opportunity`: `len == 1` TERMS → `len == 2` (UNKNOWN attachment with hint plus page fallback). Same justification.
15. `test_listing_redirect_falls_back_to_official_page_and_stays_hidden`: `discovered == 1` → `2`; candidate lookup restricted to TERMS; missing-evidence check searches all candidates. Same justification.
16. `test_isolated_engine_stages_idempotently_and_never_publishes`, `test_resumable_collection_keeps_cumulative_run_metrics_after_retry`: `discovered == 1` → `2`. The adapter now emits the hinted attachment and the page fallback.
17. `test_published_document_id_one_is_preserved_and_duplicate_not_staged`: "no candidate staged" → "no booklet candidate staged". Justification: an unclassified attachment is now a candidate for review; no booklet duplicate is created.
18. `test_candidate_transaction_interruption_is_recoverable` and related: `discovered` counts as above.
19. `run.discovered_count == 1` → `2`.

**tests/test_document_collection_verifier.py**

20. Fake connection repeats its last response when exhausted (test helper only). Justification: a 404 is now re-requested once, so the fake needs a second response. Assertions unchanged.

**tests/test_opportunity_documents_migration_postgres.py**

21. Head revision assertion `0029_booklet_coverage_phase1` → `0030_booklet_coverage_phase1b`. Justification: new migration.

**tests/test_document_collection_postgres_concurrency.py**

22. Autouse fixture stubbing `check_first_pages` to `PHRASE_FOUND` (no assertions changed). Justification: three tests expected a DRAFT_CONTRACT candidate from a fixture serving placeholder PDF bytes; the composite now requires a verified phrase. Protection unchanged: the tests still require the candidate to be route-scoped and the contract classification to occur through the composite path.

## DRY_RUN_SIDE_EFFECTS

- **Dry run 1 (before fix, `9cabd02` not yet applied):** side effects. 24 candidates staged, 15 candidates updated, 15 published rows flagged `CHANGED_PENDING_REVIEW` (false positives), 15 published rows received NOT_FOUND failure counters, 1 identity mismatch. Reset (below).
- **Dry run 2 (after `9cabd02`, PostgreSQL, 69 records):** zero side effects. Fingerprint (row counts and SHA-256 of full row content) before and after was identical for `opportunity_documents` (31), `opportunity_document_verifications` (31), `document_collection_candidates` (184), `document_verification_events` (1001), `document_collection_runs` (15), `audit_events` (4212). Dry-run isolation is implemented by a transaction that is always rolled back; only the runner's log (system events) is written.
- Dry run 2 counters: processed 69; would-publish 19 (all PURCHASE_REQUIRED, price hidden); already-published preserved 30; processing errors 12 (10 cross-opportunity records, plus 30 and 91); no-booklet-reference 7; temporary failure 1.

## TRANSIENT_404_COUNT, PERSISTENT_404_COUNT, TRANSIENT_IDENTITY_MISMATCH_COUNT

| Run | Persistent 404 | Transient 404 | Persistent identity | Transient identity | Suspicious |
|---|---|---|---|---|---|
| Dry run 2 | 0 | 2 | 0 | 0 (pre-retry) | no |
| Real run | 0 | 1 | 0 | 2 (records 2852, 3179; pre-retry) | no |
| Rerun | 0 | 0 | 0 | 0 | no |

- Total transient 404 across the three runs: 3. Total persistent 404: 0 (rate 0%).
- Earlier dry run 1 counted 46 NOT_FOUND refresh events; re-checking all 28 "NOT_FOUND" records on 2026-11-24 returned 200 with the provider ID present. Those 28 are classed as transient; their cause is unexplained.
- TRANSIENT_IDENTITY_MISMATCH_COUNT: 2 (records 2852 and 3179 in the real run; re-requested now and both present). The identity retry policy has not yet been exercised in a run.

## TARGETED_RESET_EVIDENCE

**Reset 1 (30 verification rows, from backup `20261124T065611Z-8e794dc8.dump`, pre-dry-run values).**
- Changed group, documents 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 16, 17, 18, 24, 30: `CHANGED_PENDING_REVIEW` → `ACTIVE`; `last_verification_result` restored to the backup value (`TEMPORARY_FAILURE` on 1, 2, 8; `VERIFIED_UNCHANGED` on 3–7, 10, 11, 16–18, 24; `VERIFIED_AT_PUBLICATION` on 30); `definitive_failure_count` 0 → 0.
- NOT_FOUND group, documents 9, 12, 13, 15, 19, 20, 21, 22, 23, 25, 26, 27, 28, 29, 31: `ACTIVE` unchanged; `last_verification_result` NOT_FOUND → backup value; `definitive_failure_count` 1 → 0; `first_definitive_failure_at` set → NULL.
- Document 14 (record 2834) was not in this reset; its state was cleared in reset 2.

**Reset 2 (4 rows, after the trace of records 2834 and 2847; see below).** Before → after:

| Document (record) | Before (state / result) | Pre-real-run backup | After |
|---|---|---|---|
| 14 (2834) | CHANGED_PENDING_REVIEW / VERIFIED_UNCHANGED | CHANGED_PENDING_REVIEW / IDENTITY_MISMATCH_ON_REFRESH (from dry run 1) | ACTIVE / VERIFIED_UNCHANGED |
| 18 (2847) | CHANGED_PENDING_REVIEW / VERIFIED_UNCHANGED | ACTIVE / VERIFIED_UNCHANGED | ACTIVE / VERIFIED_UNCHANGED |
| 21 (2852) | CHANGED_PENDING_REVIEW / IDENTITY_MISMATCH_ON_REFRESH | ACTIVE / VERIFIED_UNCHANGED | ACTIVE / VERIFIED_UNCHANGED |
| 32 (3179) | CHANGED_PENDING_REVIEW / IDENTITY_MISMATCH_ON_REFRESH | no row (created in real run) | ACTIVE / VERIFIED_UNCHANGED |

Reset 2 changed only `verification_state` and `last_verification_result`. `last_verified_at` and `definitive_failure_count` are untouched (all 0). Documents remain APPROVED.

**Trace of records 2834 and 2847 (classification: FALSE_POSITIVE_BUG, sticky state):**
- Record 2834, run 20 (real run, 09:02 UTC): page identity not corroborated → `PUBLISHED_DOCUMENT_IDENTITY_MISMATCH` event, document 14 set to `CHANGED_PENDING_REVIEW` with `IDENTITY_MISMATCH_ON_REFRESH`. Run 23 (rerun, 09:29 UTC): page identity corroborated → `UNCHANGED_REVERIFICATION`; the published branch overwrote the result with `VERIFIED_UNCHANGED` and left `CHANGED_PENDING_REVIEW` in place.
- Record 2847: same sequence (09:05 mismatch in run 20; unchanged in run 23).
- Code path: `_persist_observation`, published branch, `if not published_changed:` set `last_verification_result` and cleared only `TEMPORARILY_UNREACHABLE` and `SUSPECTED_WITHDRAWN`. A resolved identity mismatch therefore left a stale review state.
- Fix (`6e157f8`): the identity-mismatch review is recorded only after the in-run retry persists, and a resolved identity mismatch clears its `CHANGED_PENDING_REVIEW` state on the next unchanged observation. Regression tests: `test_a_resolved_identity_mismatch_clears_its_stale_review_state`, `test_transient_identity_mismatch_is_retried_and_records_no_review_flag`, `test_persistent_identity_mismatch_is_flagged_once_after_the_retry`.

## PUBLISHED_TOTALS

**50 approved documents: 41 PURCHASE_REQUIRED / 9 OFFICIAL_PAGE_ONLY / 0 DIRECT.** Superseded rows: 0. All 50 prices hidden (`CURRENCY_NOT_VERIFIED`). 31 were published before this task; 19 by the real run (cap 100, Furas only).

## REVIEW_QUEUE_BY_REASON

Pending candidates: 167, all `UNKNOWN_DOCUMENT_TYPE` with `verification_status=NEEDS_REVIEW`:

- 140 unclassified attachments (no auto-publication status). These are hinted attachments awaiting composite evidence.
- 15 `HELD_FOR_REVIEW` with reasons `CANDIDATE_NOT_READY` (15), `ALREADY_PUBLISHED_FOR_SOURCE_RECORD` (15), `DUPLICATE_BOOKLET_CANDIDATE` (15). These are stale rows from dry run 1 and remain in the dev DB.
- 12 `WOULD_PUBLISH` from dry run 1. These are stale and misleading; they have not been published. **Cleanup decision needed.**

No review flags on published rows after the reset (all 50 verification rows ACTIVE, `VERIFIED_UNCHANGED`, except the flags listed under REMAINING_BLOCKERS).

## PYPDF

- Package: `pypdf` version `7.1.1` (pinned exact, `requirements.txt`). License: BSD-3-Clause. Install source: PyPI, into the platform venv only. No other package was installed. No PyMuPDF or native-binary packages.
- Vulnerability check: **not performed.** `pip-audit` is not installed and was not approved.
- Arabic extraction: validated only against synthetic PDFs (text, blank, malformed) and the live pipeline; no live Furas PDF was ever retrieved (all attachment routes redirect).

## FLAGS_RESTORED_OFF

Verified at the end of this task: `DOCUMENT_COLLECTION_ENGINE_ENABLED=false`, `DOCUMENT_COLLECTION_MANUAL_ENABLED=false`, `DOCUMENT_COLLECTION_STAGING_ENABLED=false`, `DOCUMENT_AUTO_PUBLISH_ENABLED=false`, `DOCUMENT_AUTO_PUBLISH_SOURCES` and `DOCUMENT_AUTO_PUBLISH_MAX_PER_RUN` unset.

## BACKUPS

- `20261123T120314Z-99c84fd8.dump`: before phase 1.
- `20261124T065611Z-8e794dc8.dump`: before dry run 2 (source of reset 1).
- `20261124T085249Z-3574e3e4.dump`: before the real run (source of the pre-real-run values in reset 2).

## DEV_RUN

| Pass | Flags | Result |
|---|---|---|
| Dry run 1 (buggy) | dry | side effects; not used for decisions after the fix |
| Dry run 2 | dry | 0 side effects; 19 would-publish |
| Real run | auto-publish ON, Furas, cap 100 | 19 published; 0 persistent 404; not suspicious |
| Rerun (idempotent) | flags ON (same as real run) | 0 new publications; 50 documents unchanged |
| Flags | — | restored OFF |

Per-record CSV: `booklet-coverage-phase1b-dev-run.csv` (69 rows).

## SCREENSHOTS

**Not produced as image files.** The built-in browser tool returns screenshots into the conversation but cannot write image files to the repository. Instead, the frontend's own `renderOpportunityDocuments` output was captured (read-only, API data) for each reachable state and saved as text in `screenshots/phase1b/`:

- `purchase-required.txt`: master 195, DIRECT-level flags absent; purchase-level card with the participation notice and the official purchase button; no price.
- `page-only.txt`: master 96, page-level card; "رابط تحميل الكراسة غير متاح حاليًا".
- `no-documents.txt`: master 1, empty.
- Direct + purchase and draft contract: **no such data exists** (0 direct, 0 contracts published), so no screenshot is possible.
- Mobile list: not captured.

## REMAINING_BLOCKERS

1. **No public direct booklet.** Every attachment route returns a 302 to the listing for both the collector and a browser request. The composite cannot pass, so DIRECT publication has never been exercised. This is an observed source behavior, not a collector bug.
2. **No official currency evidence.** All prices stay hidden until Furas publishes a currency statement or the owner decides on a documented source rule.
3. **Ten cross-opportunity records** stay blocked; the guard was not relaxed (see CROSS_OPPORTUNITY_FINDINGS).
4. **Identity retry not yet exercised** by a run on dev data.
5. **Stale dry-run staging:** 15 HELD and 12 WOULD_PUBLISH candidates from dry run 1 remain pending. Cleanup needs a decision.
6. **Full suite on disposable DBs not run in this phase.** Sixteen key PostgreSQL tests passed (`sixteen_1b_2`). The concurrency test database fails `alembic upgrade` at revision 0008 (`alembic_version` column too narrow); this predates phase 1b.
7. **No vulnerability scan for pypdf** (pip-audit not installed).
8. **Screenshots** as image files: not produced (see SCREENSHOTS).
9. The MWAN TLS failure seen in earlier suites is outside this scope and was not re-examined.

## Verification summary

- Related suites after the last code change: 116 passed (booklet coverage, booklet phase 1b, booklet phase 1b safety, booklet identity retry, document collection engine, document collection verifier, adapters).
- Broader run before the identity change: 141 passed, 8 skipped (Postgres-only cases).
- Sixteen key PostgreSQL tests: 16 passed.
- Not executed in this phase: the complete suite on disposable databases.
