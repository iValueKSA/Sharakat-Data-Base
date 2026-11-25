# KFU document adapter — dev staging run (2026-11-25)

Branch `feature/documents-kfu`. This was a manual, staging-only run of `app.document_collection.runner --source kfu --limit 20`.
The collection flags were set in that one process only, and `platform.env` was unchanged. Automatic publication
stayed off, and the KFU adapter is review-only (`auto_publication_allowed = False`). Raw evidence (run output,
per-opportunity CSV, counts) is kept outside the repository, in
`%LOCALAPPDATA%\Sharakat\evidence\documents-kfu-20261125\`.

Pre-run backup (platform backup): `20261125T080342Z-2e7bbaca.dump`, 14,558,317 bytes,
SHA-256 `9811b3e6fa08d14a2451bb8451a743524d3915a6fc03472676aac4fd63d21850`.

## Opportunity level (3 eligible KFU records; only records with a non-merged Master are eligible)

| Record | Outcome |
|---|---|
| 2773 | Official page confirmed; notice identified; 1 booklet staged and sent to review |
| 2774 | `IDENTITY_MISMATCH_ON_REFRESH`: no notice panel on the live page carries this provider ID (after one retry); nothing staged |
| 2928 | Official page confirmed; notice identified; no booklet or contract link in its panel; nothing staged |

## Document level

* 1 candidate:
  * type: booklet (`TERMS_AND_CONDITIONS_BOOKLET`), confirmed by the composite check: link scoped to this notice panel
    only, real PDF (`%PDF-`), and the first-page phrase found in the real file;
  * investor access level: `DIRECT_DOWNLOAD`;
  * purchase to participate: **required** (`PURCHASE_REQUIRED_FOR_PARTICIPATION`, in person at the university's
    procurement office);
  * status: `READY_FOR_APPROVAL`; sent to review; **not published**.
* Price: raw amount 300 next to "قيمة الكراسة", but the currency was written as a bare "ريال", so it is **not
  verified** (`CURRENCY_NOT_EXPLICIT`) and no price is published.
* Draft contracts: 0 found.

## HTTP attempt level

5 attempts in total: official page and PDF fetches, including the identity retry. 0 temporary failures, 0 404s.

## Unchanged

* `opportunity_documents`: 50 before and after (no publication).
* opportunities 587, source_opportunities 3,317, duplicate candidates 47, users 2, source_sync_jobs 664.

Changed only by the run: document_collection_candidates +1, document_collection_runs +1,
document_verification_events +5, audit_events +1.

## Still to verify from the Saudi server

* The full KFU notice list as served inside Saudi Arabia, and whether record 2774's notice still exists or was
  retitled.
* Repeat runs for stability.
* Explicit currency wording on other notices.
