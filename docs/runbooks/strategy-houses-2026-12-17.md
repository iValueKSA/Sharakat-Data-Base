# Strategy houses: seed on live (phases 1–2)

Owner: Mufid Abu-Sara. Operator: Yazan. Code-only: every value comes from `app/seed/*.json` through the seed command.
Nothing in this runbook is typed by hand into the database or the browser.

## 1. Dry-run first (writes nothing)

```powershell
cd <repo folder>
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\seed_role_features.py > "$env:TEMP\rasd_audit_seed_dryrun_live.json"
```

Send the file `rasd_audit_seed_dryrun_live.json` to the owner. Check these before going on:

- `refused` is absent. If it says a sync is RUNNING or RETRYING, wait for the sync to finish and run the dry-run again.
- `plan` shows `add` only for the strategy content, mapping and approval, and for the two new role grants.
- `sector_mapping` lists every sector with its pillar and objective. `unmatched_sectors` lists the sectors that map to «غير مرتبط».
- `ahda_sum_incl_unlinked` and `alahsa_sum_incl_unlinked` equal `available_total`.

## 2. Apply (only after the owner approves the dry-run output)

```powershell
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\seed_role_features.py --apply > "$env:TEMP\rasd_audit_seed_apply_live.json"
```

The apply writes only what is missing. It never overwrites an existing value, so an admin edit survives. Running it a second time changes nothing.

## 3. Verifiers (after apply)

```powershell
$env:PYTHONIOENCODING = "utf-8"
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\verify_opportunity_export.py
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\verify_map.py
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\verify_dashboard_links.py
```

Expected: 0 mismatched cells, 0 FAIL, 0 failures.

## 4. Afterwards

- The strategy page («الاستراتيجية») appears for users whose role holds `strategy_view`. By default that is the executive VP and the general director. Only `admin` edits.
- The approval tick stays off («بانتظار اعتماد الهيئة») until an admin ticks «معتمد من الهيئة».
- To roll back a role grant, remove the permission in the permissions tab. The seed never grants it again.
