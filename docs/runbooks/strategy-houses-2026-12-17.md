# Strategy houses and role themes: seed on live

Owner: Mufid Abu-Sara. Operator: Yazan. Code-only: every value comes from `app/seed/*.json` through the seed command.
Nothing in this runbook is typed by hand into the database or the browser. No migration is needed for any of it.

## 0. What the seed command writes (all of it from the files in app/seed)

| Source file | What it writes | Rule |
|---|---|---|
| `strategy.json` | the two houses' text, the sector mapping, the approval flag | only when the setting is missing |
| `strategy.json` (descriptions) | the Al-Ahsa pillar and enabler descriptions | fills only EMPTY fields; never a field an admin edited |
| `strategy_changes.json` | a text that changed in a later seed | replaces the value ONLY if it equals the previous seed text exactly AND no admin edited it; otherwise kept and reported |
| `role_features.json` (permissions) | the two strategy permissions and their default roles | grants only where a role lacks the permission; never again after an admin removes it |
| `role_features.json` (role_themes) | a default theme per role | only for roles with no stored choice; an admin's choice is never overwritten |

The sector labels shown on every page and in the editor are the canonical labels of the sector ids. A stored label is never shown.

## 1. Dry-run first (writes nothing)

```powershell
cd <repo folder>
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\seed_role_features.py > "$env:TEMP\rasd_audit_seed_dryrun_live.json"
```

Send the file `rasd_audit_seed_dryrun_live.json` to the owner. Check these before going on:

- `refused` is absent. If it says a sync is RUNNING or RETRYING, wait for the sync to finish and run the dry-run again.
- `plan`: every `fill`, `change`, `add`, `grant` and `error` line is listed. A `skip` line with a reason says what was kept and why.
- `sector_mapping` lists every sector with its canonical label, pillar and objective. `unmatched_sectors` lists the sectors that map to «غير مرتبط».
- `ahda_sum_incl_unlinked` and `alahsa_sum_incl_unlinked` equal `available_total`.

## 2. Apply (only after the owner approves the dry-run output)

```powershell
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\seed_role_features.py --apply > "$env:TEMP\rasd_audit_seed_apply_live.json"
```

Then run the dry-run again. It must list nothing left to add, fill or change:

```powershell
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\seed_role_features.py --fail-if-pending > "$env:TEMP\rasd_audit_seed_dryrun_after.json"
```

The command exits with code 4 if anything is still pending.

## 3. Editing the strategy page (admins, in the page)

The strategy page («الاستراتيجية») has the two houses behind tabs. The editor is the «تحرير» drawer at the bottom of the page, visible to `strategy_manage` only.

- **Approval:** the tick «معتمد من الهيئة» in the drawer.
- **Mapping:** one row per sector, with a pillar for Al-Ahsa and an objective for the AHDA house. «غير مرتبط» removes the link.
- **Content:** form fields only. Each text field has a length limit and rejects markup. Ids and the number of pillars, enablers and objectives are fixed. The Al-Ahsa mission, values and objectives are optional and show on the page only when filled.

Every save is versioned and audited. A field an admin saves is recorded, so no later seed changes it.

**Restore one field:** a field an admin edited shows «استرجاع النص الافتراضي» under it. It asks for confirmation («سيتم استبدال النص الحالي بالنص الافتراضي»), then sets the field to its seed value. An empty seed value leaves the field empty, and its box is hidden. The field leaves the admin-edit record, so a later seed can reach it again. The restore is versioned and audited. Only `strategy_manage` can restore.

**Audit origin:** every strategy, permissions and theme change records its origin in the audit event: the route, the HTTP method, and a client tag. «المحرر» means the platform's page sent it; «نص برمجي» means any other caller; «بذر البيانات» means the seed command. No IP address or token is recorded. The change log is downloaded from the permissions tab, see section 4.

## 3a. Changing the structure (admins, in «تحرير»)

In the drawer of the active house, admins can add, delete and reorder pillars, enablers, objectives and values, and choose a pillar's icon from a fixed set of twelve. Buttons save at once; texts still save with «حفظ المحتوى».
- Limits: pillars 1–6 per house, objectives 0–6 per pillar, values 0–8, enablers 0–6. At the limit the add button is disabled with a short reason.
- Numbers are computed from the order on every save: pillars 01, 02…; objectives 1.1, 1.2…; the foundation enablers continue after the pillars (04…) for هيئة التطوير.
- Deleting a pillar, enabler or objective that has sectors linked to it asks first: move the sectors to another item of the same house, or leave them unlinked. A pillar's objectives are checked the same way. Nothing is deleted silently.
- Each house has a list of previous versions («النسخ السابقة»). Every save makes a version. «استرجاع هذه النسخة» replaces the whole house (texts, structure and its links) and is saved as a new version.
- Adding, deleting or reordering pillars, enablers or objectives on an approved strategy asks «سيعود البيت إلى حالة بانتظار اعتماد الهيئة. متابعة؟» and resets the approval. Text edits, values and icons keep it.
- The seed command never adds a structure item: it only fills an empty install. A deleted item stays deleted.
- The change log (Excel) writes each structural change as one plain sentence.

## 4. Role themes, change log and staff names (admin pages)

**Role experiences:** the tab «مظهر الأدوار» in «إعدادات المنصة» has one card per role. Each card has two dropdowns and one «حفظ» button for the whole tab:
- «التجربة»: one of five experiences (رصد, فخامة, قيادة, تحليل, تقني). An experience sets the page background, sidebar, card look and layout density only. Status, data and opportunity-type colours never change.
- «الصفحة الأولى بعد الدخول»: lists only the pages that role can see. If the page is not set or the role no longer has it, the user lands on the first page they can see.

Default experiences and start pages come from `app/seed/role_features.json` (`role_themes`). Planned pages (الإحاطة التنفيذية, المتابعة التشغيلية, مراقبة النظام) are not built yet; their seed entries carry a fallback page until they are. The tab needs `permissions_manage`. Each saved change is audited (ROLE_THEMES_UPDATED, ROLE_LANDING_UPDATED).

**Change log (Excel):** the permissions tab has one button, «تصدير سجل التغييرات (Excel)», for admins only. It downloads «سجل-التغييرات-YYYY-MM-DD.xlsx», one row per change, newest first, with these columns: التاريخ والوقت (بتوقيت السعودية)، المستخدم، الدور، القسم، ما الذي تغيّر، القيمة السابقة، القيمة الجديدة، المصدر. The «الدور» column is the role the user had when the change was made, read from the audit event. Events recorded before this change have no stored role and show «غير مسجل»; they are never backfilled. The file holds no ids, keys, routes, JSON or addresses.

**Staff display names:** in «إعدادات المنصة» → «المستخدمون», each staff row has «تعديل الاسم». It opens a field «الاسم الظاهر» with «حفظ». It needs `users_manage`, rejects an empty name, and is audited with the old and new name. The change shows in the change log under «الحسابات».

**Bars:** every percentage, share, progress or meter bar fills from the right toward the left, with the empty track on the left. All bars use one shared class, `rtl-bar` with `rtl-bar-fill`. A test fails if any bar fill is anchored to the left, and the browser check measures that each fill touches the right edge of its track.

## 5. Verifiers (after apply)

**Browser checks are read-only.** During any browser check on DEV, never submit a form and never call a write endpoint (PUT, POST, DELETE). Open pages and read them only. The visitor check is: open `?view=strategy&tab=alahsa` while signed out, confirm the redirect to the overview and the رصد background.

```powershell
$env:PYTHONIOENCODING = "utf-8"
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\verify_opportunity_export.py
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\verify_map.py
& "$env:LOCALAPPDATA\Sharakat\venv\Scripts\python.exe" scripts\verify_dashboard_links.py
```

Expected: 0 mismatched cells, 0 FAIL, 0 failures.

## 6. Afterwards

- The strategy page appears for users whose role holds `strategy_view`. By default that is the executive VP and the general director. Only `admin` edits.
- The approval tick stays off («بانتظار اعتماد الهيئة») until an admin ticks «معتمد من الهيئة».
- To roll back a role grant, remove the permission in the permissions tab. The seed never grants it again.
- Continuous integration (`.github/workflows/ci.yml`, job `validation`) runs the seed on a clean PostgreSQL database and fails if the dry-run afterwards still has anything to add. **CI-only:** `--database-from-env` reads DATABASE_URL from the environment instead of the runtime configuration. The command refuses it (exit code 5) unless the environment variable `CI` is `true`, which GitHub Actions sets. Never use this flag on DEV or on any machine that runs the platform. The CI database is a throwaway service container with trust authentication; it holds no password.
