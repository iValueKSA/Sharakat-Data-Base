# Duplicates and NCP news: live runbook

For: Yazan. Scope: the duplicate-review commands and the NCP news marker, in live.

Rules that hold for every command below:
- Every command selects by condition on the database it runs against. None takes a list of database ids from another environment.
- Every command is a dry run by default. Nothing is written until `--apply` is given.
- Every command refuses while a sync is RUNNING or RETRYING.
- Every write is one audit event per row. Nothing is deleted.
- A re-run changes nothing new (idempotent).

Run these in a PowerShell window in the project folder. `$py` is the platform's Python:

```powershell
$py = "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe"
```

## 1. Backup first

```powershell
& $py -m sharakat_runtime backup
```

Confirm the backup line reports `"status": "SUCCESS"` and note its `size_bytes`. Do not continue without it.

## 2. Dry runs, in this order, and compare with the expected numbers

| Step | Command (dry run) | Expected today (DEV, 2026-12-14) |
|---|---|---|
| Reopen system-closed candidates | `& $py scripts/reopen_system_rejected_duplicates.py` | 19 would reopen (see note) |
| Merge HIGH pairs | `& $py scripts/governed_duplicate_merge.py --confidence HIGH` | 4 pairs; available 666 -> 662; no PROBLEM lines |
| Create pending candidates | `& $py scripts/create_pending_duplicate_candidates.py` | 8 would create; 0 skipped |
| Mark NCP news | `& $py scripts/mark_ncp_news_not_opportunities.py` | 45 would mark |

If a count differs from the expected value, stop. Do not apply. Send the output to the owner.

## 3. Apply, one command at a time, in the same order

Only after every dry run matches:

```powershell
& $py scripts/reopen_system_rejected_duplicates.py --apply
& $py scripts/governed_duplicate_merge.py --confidence HIGH --apply
& $py scripts/create_pending_duplicate_candidates.py --apply
& $py scripts/mark_ncp_news_not_opportunities.py --apply
```

After each one, read the printed counts. A second run of the same command must report zero new changes.

## Survivor rule

The lower id stays visible. The higher id is merged into it. A pair typed with the higher id first is refused (`SURVIVOR_MUST_BE_LOWER_ID`). The rule is written in each merge audit event (`survivor_rule: LOWER_ID`), along with how the pair was selected (`HIGH_CONFIDENCE_SELECTION` or `EXPLICIT_IDS`).

## What the merge check refuses

Each pair is re-checked on the live database before any write: both masters available and unmerged; areas within 1%; titles match after the Furas suffix is removed; no different lot or unit numbers; records from more than one source; towns not contradictory. A pair that fails any check is refused, whether it was selected or typed. If any pair in a batch fails, the whole batch is refused and nothing is written.

## How to reverse a merge

Each merge is reversible from its audit record. Use the admin duplicate review page, or call the same action directly:

```
POST /api/admin/duplicates/{candidate_id}/undo
```

The candidate id is in the merge audit event (`DUPLICATE_MERGED_GOVERNED`, `entity_id`). Undo restores the loser record and its child rows, and marks the merge audit as undone. Confirm the result on the review page.

## Notes

- Note on the reopen count: 19 candidates would reopen today, not 6. The extra 13 are older system closures (October 2026 and the 3 from 2026-12-03 that were not in the first batch). All 19 were written by the system under `AUTONOMOUS_REVIEW_RESOLUTION_V1`, with no user. The owner decides whether all 19 reopen.
- 16 older REJECTED rows have no decision audit. They are skipped and never reopened.
- A master linked to a news record is reported, not changed. Master 228 is one such case.
- Live must run with the sync scheduler in normal operation. The commands refuse during a sync, so run them between syncs.
