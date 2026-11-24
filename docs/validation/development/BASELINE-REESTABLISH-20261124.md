# Baseline Re-establishment on This Workstation — 2026-11-24

**Branch:** `feature/baseline-reestablish` (from `7b1d502`). Local only; no push.
**Scope:** read-only inventory (Part A), read-only geography and alias review (Parts B, C, D), sync readiness (Part E). **No data was written.** No source sync, no collection, no publication, no Furas national enumeration or removal, no quarantine change, no Master create/merge/reassign, no geography load, no alias application, no secrets printed.
**FINAL_DECISION: BASELINE_NOT_RESTORED — ONLY_PARTIAL_REBUILD_POSSIBLE.** The current database (the `data-share` restore, migrated to 0029, plus this task's read-only checks) is the only baseline on this machine. The historical state (6,659 Masters, 9,470 SourceOpportunity, 75 Furas aliases, Document 1, geography reference, 6,309 map-eligible, Al-Ahsa 518/447) cannot be rebuilt from the repository. The repository does not contain a verified geography dataset, and the 75 aliases cannot be re-derived because their target records are absent. Normal scheduled sync will repopulate only part of the gap.

## CURRENT_VS_HISTORICAL_TABLE

| Item | Historical (reference only) | Current (2026-11-24) | Gap / note |
|---|---|---|---|
| Registered sources | 14 | 14 | Match |
| Sources enabled | — | 12 enabled; `waha-development`, `taadeen-mining-bids` disabled (never synced) | Per-source historical flags not recorded here |
| MasterOpportunity total | 6,659 | 587 | −6,072 |
| Masters non-merged / merged | — | 566 / 21 | — |
| SourceOpportunity | 9,470 | 3,314 | −6,156 |
| SourceObservation | — | 31,176 | No historical figure |
| Furas identity aliases (`source_identity_aliases`) | 75 | 0 (audit rows 0) | −75 |
| Quarantined IDs | — | 0 quarantine audit events; no quarantine table (policy module only) | No historical figure |
| Published documents (`APPROVED`) | 1 (Document 1) | 50 (31 from phase 1 + 19 from the phase 1b real run) | Differs; see DOCUMENT_1_STATE |
| Geography reference datasets / units | verified dataset (historical) | 0 datasets, 0 units | Not loaded (Part B) |
| Masters with geography unit assigned | — | 0 | — |
| Map-eligible (platform predicates) | 6,309 | ≈434 (436 with coordinates; 2 excluded by location review or manual flag) | See MAP_ELIGIBLE_COUNTS |
| Al-Ahsa | 518 total / 447 map-eligible | 534 by city text (non-merged); 2 source records flagged `is_al_ahsa` | Not comparable: definitions differ (see ALAHSA_501_COUNTS) |
| Users | — | 2 (1 `admin` active, 1 `viewer` inactive) | Counts only |
| Audit history | — | 4,401 events, 2026-10-13 to 2026-11-24 | — |
| Sync jobs | — | 654 recorded; latest `SUCCESS` 2026-11-23 for furas, invest-saudi, nhc, rcu | — |

Note: the workstation baseline recorded 0 published documents before phase 1b. The current 50 are this project's own publications (engine-published, cap-limited, with audit trail), not a restoration of historical data.

## PER_SOURCE_GAPS

The historical per-source record counts are not stored in any repository document available here, so per-source "missing vs historical" cannot be computed exactly. Only aggregate historical totals are known. The table gives current state and whether a normal scheduled sync is expected to restore data.

| Source | Enabled | Latest job (2026-11-23 unless noted) | Current SO rows | Normal sync restores data? |
|---|---|---|---|---|
| furas | yes | SUCCESS, 431 parsed | 514 (436 mastered) | Partly. Al-Ahsa scope only. **Furas national enumeration is OFF** (default; no flag in platform env), so national Furas records are not collected by design. |
| invest-saudi | yes | SUCCESS, 2,136 parsed | 2,605 | Yes (reconciliation guard warning on the last run; review it). |
| nhc | yes | SUCCESS, 0 parsed | 0 | Source returns 0 records; no gap to close from this run. |
| rcu-investment-opportunities | yes | SUCCESS, 6 parsed | 6 (0 mastered) | **Blocked by design:** `RCU_SCHEDULED_SYNC_ENABLED=false`. Scheduled sync will not run. |
| alahsa-opportunities | yes | FAILED: HTTP 403 Forbidden | 123 | **No.** Blocked at the source (403). This is the main Al-Ahsa source and is the largest driver of the Al-Ahsa gap. |
| ahda | yes | BLOCKED: HTTP 403 on sitemap | 8 | No. Blocked at the source. |
| kfu | yes | FAILED: self-signed certificate in chain | 6 | No. TLS trust configuration needed (see blockers). |
| rcjy-investment-opportunities | yes | FAILED: unable to get local issuer certificate | 0 | No. TLS trust configuration needed. |
| mwan | yes | FAILED (no message recorded) | 7 | No. Known Windows TLS issue (`test_source_tls` failure). |
| modon | yes | FAILED (no message recorded) | 0 | No. Cause not recorded; investigate before expecting data. |
| ncp | yes | FAILED (no message recorded) | 45 | No. Cause not recorded; investigate. |
| pif | yes | INCOMPLETE_COLLECTION_WARNING, 0 parsed | 0 | No. Investigate. |
| waha-development | **no** | NEVER_SYNCED | 0 | No (disabled). |
| taadeen-mining-bids | **no** | NEVER_SYNCED | 0 | No (disabled). |
| ncp / others | — | see above | — | — |

Notes on Furas: the scheduled sync dispatcher (`enqueue-due-sources`, every minute) enqueues by each source's polling frequency (furas 60 min). The three-hour sync referenced in the task does not exist in the beat schedule yet (`app/celery_app.py`); it would need to be defined.

## GEOGRAPHY_LOADER_FOUND

- **Loader present:** `scripts/import_geographic_reference.py` (controlled import: dry-run default; `--confirm-production-import` to commit; optional `--backup-manifest` requiring `restore_verification.status=PASSED` and a matching SHA-256). Also `app/geographic_references.py` (`validate_reference_payload`, `evaluate_reference_readiness`, `import_reference_dataset`).
- **Input required:** a JSON payload with `metadata` (dataset key, version, effective date, operator, source URL, license name and URL, `license_verified`, coverage, provenance, content hash) and `units` (level, external ID, parent external ID, Arabic and English names, aliases).
- **Verified data in the repo: NO.** The governance decision is explicit:
  - `docs/validation/deployment/nationwide-geographic-expansion/GEOGRAPHIC-REFERENCE-DECISION-20261101.md`: "We do not yet have a verified, production-usable Saudi geographic reference for Region → Governorate." Region, Governorate and City are all `NOT_VERIFIED`.
  - `GEOGRAPHIC-REFERENCE-APPROVAL-CHECKLIST.md`: "no production reference approved"; requires a named custodian, a machine-readable dataset, verified IDs and parent links, an effective date and version, and written reuse rights.
  - `GEOSA-AUTHORITATIVE-BOUNDARY-ACQUISITION-AND-CRS-PLAN-20261109.md`: `AUTHORITATIVE_BOUNDARY_REFERENCE = NOT_ACQUIRED`, `BOUNDARY_REPLACEMENT_READINESS = NOT_READY`.
- **Candidate data present but not usable:** `docs/validation/deployment/nationwide-geographic-expansion/evidence/taadeen-governorates-20261102.geojson` (15 MB). Its own evidence reports 149 governorates from a public service snapshot; GASTAT publications state 150 or 151. Licence and version are not verified. **Not loaded.**
- **Historical loader:** no record in the repo of which verified dataset produced the historical 6,309 map-eligible and 501 Al-Ahsa counts. The historical "geography reference data" is therefore not recoverable from this repository.

## GEOGRAPHY_STATUS_AFTER

No geography was loaded (Part B blocked). Status remains:

- `geographic_reference_datasets`: 0 rows. `geographic_reference_units`: 0 rows.
- Masters with `geography_reference_unit_id`: 0.
- `source_geographic_coverage`: 0 rows.
- The platform's national geography summary endpoint reports "national geographic indicators not enabled" (`/api/data-dashboard/geography-summary`).
- Catalog status: `NO_VERIFIED_REFERENCE` for every level.

## MAP_ELIGIBLE_COUNTS

Computed read-only with the platform's own predicates (from `app/main.py` location query and `LOCATION_ACCEPTANCE_THRESHOLD=0.85`):

| Measure | Current |
|---|---|
| Non-merged Masters | 566 |
| Non-merged Masters with a coordinate pair | 436 |
| Confidence ≥ 0.85 | 566 |
| Map-eligible (confidence ≥ 0.85, no manual review, coordinates present, no pending location review) | **434** |
| Historical | 6,309 |

The historical 6,309 is not reproducible here: it depends on the verified geography reference and on Masters that are not in this database.

## ALAHSA_501_COUNTS

| Measure | Current | Historical |
|---|---|---|
| Non-merged Masters with Al-Ahsa in `city` text | 534 | — |
| Source records with `opportunity_locations.is_al_ahsa = true` | 2 | — |
| Al-Ahsa total | (not directly comparable; 534 by city text) | 518 total |
| Map-eligible Al-Ahsa | not computed (depends on the reference) | 447 |

The 501 figure uses a governorate-level definition that requires the verified governorate reference, which is absent. Counting city text (534) is a different definition, so the two should not be compared.

## FURAS_ALIAS_REDERIVATION

**How the 75 were created (code path):** `app/source_identity_aliases.py::apply_approved_alias_batch` applies only a complete, pre-approved batch in one transaction. It requires `source_key == "furas"`, the exact expected count, an approved artifact reference, and the artifact SHA-256. The `source_identity_aliases` table enforces uniqueness and referential integrity. Application is separate from ingestion. The approved decision evidence is `docs/validation/deployment/nationwide-source-expansion/furas-identity-reconciliation-20261110/FURAS-75-APPROVED-ALIASES-20261110.csv`.

**Artifact integrity:** 75 rows, all `decision = APPROVED_AUTOMATICALLY`, SHA-256 `4B7B0FE7C27E3FBA2D6AFF1FB8BA10AA1CAA7BB52D4378B18608BF6B4AF646B3`, matching the preflight.

**Re-derivation test (read-only):**
- The 75 `provider_id` values are **absent** from the current database (0 of 75).
- The 75 `proposed_alias_target` values (the existing record the alias points to) are **absent** from the current database (0 of 75).
- Exact raw-text search of all 31,176 source observations for the 75 targets: **0 matches**.
- The artifact's internal row IDs (for example 3960) do not correspond to rows in the current database.

**Conclusion:** the 75 aliases cannot be re-derived deterministically from current data. Their targets and provider keys come from Furas records (2025 numbering, for example `25-10-1998507`) that are not in this database. Applying the artifact now would fail, which is the correct behavior. **No alias was created in this task.**

**Proposed procedure (not executed):**
1. Restore or re-collect the target records through the normal Furas collector only when those provider IDs are again visible on the official source. Do not enumerate Furas nationally.
2. Re-run the identity reconciliation (`FURAS-641/678` scripts) against the restored records to regenerate the decision artifact with new evidence.
3. Obtain separate authorization for the new artifact, record its SHA-256, and apply it only through `apply_approved_alias_batch` with a fresh session.
4. Verify exactly 75 active aliases and 75 applied audit rows, and confirm every Master link is unchanged.

## DOCUMENT_1_STATE

- **SourceOpportunity 3188** (provider `01-26-017001-42008`) exists and is linked to **Master 597**, which is not merged.
- **Document 1 as a row ID does not exist** in the current database (IDs were reassigned by the restore). The historical "Document 1" was the first booklet of the old database.
- **Current booklet for 3188 / Master 597:** `opportunity_documents.id = 37`, `TERMS_AND_CONDITIONS_BOOKLET`, `APPROVED`, `investor_access_level = PURCHASE_REQUIRED`, price hidden (`CURRENCY_NOT_VERIFIED`). Published by the engine from candidate 229 (`PUBLISHED`), not created manually.
- Also present for 3188: candidate 165 (`REJECTED_STALE`, from the stale dry run) and candidate 166 (`PENDING`, `UNKNOWN_DOCUMENT_TYPE`).

## SYNC_REPOPULATION_PLAN

What will refill through normal scheduled sync (no action needed):
1. **invest-saudi** (SUCCESS, large). Review the reconciliation-guard warning on the last run first.
2. **furas** Al-Ahsa scope (SUCCESS). National scope stays off by design.
3. **nhc** (SUCCESS; currently returns 0 — confirm whether the source is empty).

What will not refill until a human acts:
4. **alahsa-opportunities** (403). Restore source access, or confirm the official endpoint change. This is the largest Al-Ahsa gap.
5. **ahda** (403 on sitemap). Same as above.
6. **TLS trust** for **kfu**, **rcjy-investment-opportunities**, and **mwan**. Install or configure the required issuer in the trust store under the existing strict TLS policy. Do not disable verification.
7. **modon**, **ncp**, **pif**: failures without recorded causes. Investigate each before expecting data.
8. **rcu-investment-opportunities**: blocked by design (`RCU_SCHEDULED_SYNC_ENABLED=false`). Enable only after review.
9. **waha-development**, **taadeen-mining-bids**: disabled.

By design, not restorable by sync: Furas national enumeration and removals (forbidden), RCU enablement (needs separate authorization), geography reference (needs a verified dataset), and the 75 Furas aliases (need target records and a new authorized artifact).

**Recommended order:**
1. Resolve the Al-Ahsa and AHDA access (items 4–5), since Al-Ahsa drives most of the regional baseline.
2. Fix TLS trust for kfu, rcjy, and mwan (item 6).
3. Investigate modon, ncp, pif (item 7).
4. Let invest-saudi and furas run on their normal schedule and confirm counts.
5. Obtain a verified geography dataset via GeoSA or NCAR under the approval checklist, then run the loader in dry-run with a backup manifest.
6. Re-run the alias reconciliation only after the target records are present.
7. Define the 3-hour sync in the beat schedule only after items 1–4 are stable.

## BACKUP

**No backup taken and no write performed in this task**, because no geography load, alias application or sync was executed. The most recent backups are unchanged from the close-out of phase 1b:
- `20261124T085249Z-3574e3e4.dump` (before the real run, 2026-11-24).
- `20261124T065611Z-8e794dc8.dump` (before dry run 2).
- `20261123T120314Z-99c84fd8.dump` (before phase 1).

## FILES_MODIFIED

- `docs/validation/development/BASELINE-REESTABLISH-20261124.md` (this report). No code or data changed.

## REMAINING_BLOCKERS

1. Historical totals (6,659 Masters, 9,470 SourceOpportunity, 75 aliases, 6,309 map-eligible, 518/447 Al-Ahsa) cannot be reproduced from the repository.
2. No verified geography reference exists in the repository or on this machine. Loading requires a verified dataset (GeoSA or NCAR) under the approval checklist.
3. The 75 Furas aliases cannot be re-derived: their target records are absent. Re-establishing them needs the records to return to the official source and a new authorized artifact.
4. Al-Ahsa and AHDA sources return HTTP 403 (access blocked at source).
5. TLS trust is missing for kfu, rcjy and mwan under the strict TLS policy.
6. Furas national enumeration and RCU are off by design.
7. The 3-hour sync is not yet defined in the beat schedule.
8. Historical per-source record counts are not recorded in the repository, so per-source gaps are reported only where the inventory allows.
9. The current database is not the old baseline: it contains 50 published documents from this project's phase 1b work and 27 stale candidates now marked `REJECTED_STALE`.

## Verification

- Inventory queries were `BEGIN READ ONLY` transactions against the running dev database. No writes.
- Map-eligible and Al-Ahsa counts use the platform's predicates as read from the code (`LOCATION_ACCEPTANCE_THRESHOLD=0.85`); they are not the platform's own endpoint output, because the national geography endpoint is disabled.
- The alias artifact hash was verified against the preflight value.
