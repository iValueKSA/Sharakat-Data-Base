# Investor registration, questionnaire, matching and investor database: Phase 0 design

Status: PROPOSAL. No code, no migration, no DB write in this phase. Date: 2026-12-10.
Read-only evidence: DEV database through the read-only helper (`transaction_read_only = on`), alembic head `0033_source_review_items`.

---

## Part 1: Data audit for size tiers (available masters)

Population: 644 available, unmerged masters (the Excel export showed 643 data rows; the one-row difference is not explained yet and must be checked before Phase 1).

### 1.1 Counts by opportunity type

| Type (`opportunity_type`) | Count | Booklet price class | Area (m²) P25 / P50 / P75 / P90 | Contract duration (years) P25 / P50 / P75 / P90 |
|---|---|---|---|---|
| استثمار (investment) | 56 | PAID 55, FREE 1 | 1,516 / 5,223 / 9,982 / 79,000 (none missing) | 15 / 25 / 25 / 25 (none missing) |
| تأجير مؤقت (temporary rental) | 497 | NO_BOOKLET 497 | 400 / 400 / 400 / 1,350 (none missing) | not applicable (0 values) |
| no type | 91 | NONE 91 | n=59 (32 missing) P50 2,763 | n=69 (22 missing) P50 15 |

### 1.2 Booklet price (RFPPRICE)

- Investments: PAID values are 1,000 (22), 1,500 (21), 300 (3), 3,450 (2), 500 (2) and five single values. Ten distinct values in total.
- Correlation with size: none. The 1,000 SAR group has median area 5,550 m²; the 1,500 SAR group has 2,513 m²; the 300 SAR group has 9,000 m²; the 500 SAR group has 15 m². **The booklet price is not a size proxy and is not used for tiers.**
- Temporary rentals: the RFPPRICE is a rent per m², not a booklet price, and it is not a total. It does not support any budget comparison.

### 1.3 Other coverage (matching inputs)

| Field | Coverage (of 644) | Consequence |
|---|---|---|
| `sector` | 644 | Usable. Values: تجاري 470, الزراعة 82, صناعي 35, أخرى 29, الخدمات اللوجستية 8, البيئة 8, التعليم 4, الرعاية الصحية 3, العقارات والإنشاءات 3, السياحة 1, الرياضة 1 |
| `city` | 644 (الأحساء 633, العقير 8, العمران 1, سلوى 1, one missing) | Usable for location |
| `district` | **0** | Location preference cannot go below city. Q6 "preferred location in Al-Ahsa" can only use city and `location_description` (626) |
| `submission_deadline` | **84** (13%) | Timeline ↔ deadline matching is weak; treat as missing for most rows |
| `latitude` | 553 | Not needed for matching |
| `geographic_scope`, `investment_model` | null for all | The "الاثنين" (both) option cannot be matched from `investment_model`; use `opportunity_type` instead |

### 1.4 Proposed size tiers

Thresholds come from the data: the investment area list has natural gaps at about 893 → 1,516 m² and 18,200 → 28,319 m²; temporary rentals cluster at exactly 400 m² (280 of 497) with the next step at 1,050–1,500 m².

**Investments (by land area, m²):**

| Tier | Rule | Count |
|---|---|---|
| صغيرة | area < 1,000 | 14 |
| متوسطة | 1,000 ≤ area < 20,000 | 30 |
| كبيرة | area ≥ 20,000 | 12 |

**Temporary rentals (by land area, m²):**

| Tier | Rule | Count |
|---|---|---|
| صغيرة | area ≤ 400 | 384 |
| متوسطة | 400 < area ≤ 1,500 | 99 |
| كبيرة | area > 1,500 | 14 |

Rental tiers are shown but **not matched to budget**: the rent per m² does not give a total cost, so a budget answer does not apply to rentals.

**No type (91):** not tiered. The type is unknown, so neither threshold set is reliable. Shown without a tier and not ranked by size. (For reference, the investment thresholds would place 59 of them as 13 / 42 / 4, but that is not recommended.)

Untiered in total: 91 (no type). Tiered: 553 (investments 56 + rentals 497).

### 1.5 Budget → tier mapping (proposal; owner decision required)

The platform has **no investment amounts** (0% coverage), so no budget can be checked against data. Any mapping below is a policy assumption, not a derived fact. The UI must say so.

| Investor budget | Proposed investment tier |
|---|---|
| أقل من 500 ألف ريال | صغيرة |
| 500 ألف – 5 مليون | صغيرة or متوسطة |
| 5 – 50 مليون | متوسطة |
| أكثر من 50 مليون | كبيرة |

Rentals: budget is not used. Shown with the note "لا تُقارَن بالميزانية".

---

## Part 2: Technical design

### 2.1 Current authentication (what exists)

- **Accounts:** `users` table (`email`, `display_name`, `role`, `password_hash`, `is_active`, `failed_login_count`, `locked_until`, `last_login_at`). Roles allowed by the API: `admin | analyst | viewer` (`app/main.py` line ~1352).
- **Passwords:** scrypt (`n=2^15, r=8, p=1`, 16-byte salt) in `app/security.py`. No password policy (length or complexity) is enforced at login or change.
- **Sessions:** opaque random token; only an HMAC-SHA256 digest is stored in `user_sessions` (`token_hash`, `expires_at`, `last_seen_at`). Lifetime 8 hours. Cookie `alahsa_session`: `HttpOnly`, `SameSite=Lax`, `Secure` only in production/staging, rotated on password change.
- **Login protection:** 8 attempts per 5 minutes per IP+email (Redis when `REDIS_URL` is set, otherwise in memory). Account lock after 10 failures for 15 minutes.
- **Authorization:** the middleware sets `request_context["user"]`. Admin routes call `admin_auth` (admin only, plus analysts on review paths). `internal_read_auth` admits admin and analyst. Viewers are refused on `/api/admin`.
- **Secrets:** `SECRET_KEY` is required in staging, production and `local_user` (`app/main.py` ~862). The code still falls back to a development key in `security.session_digest`. Must not happen for investors (see 2.3).
- **Email:** `app/notifications.py` `send_email` exists and reads `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_TLS`. Not configured on DEV.
- **CSRF:** no token. Protection relies on `SameSite=Lax` plus JSON-only mutation endpoints (a cross-site form cannot send `application/json`).

**Can it support public investor accounts? Not as it is.** Three changes are required:

1. **Do not add investors to `users`.** The role check is a whitelist, so a new role would have to be added to every admin check, and the model's default role is `"admin"` (`models.py` line ~761). A missing role silently becomes admin. Investors get their own tables: `investor_accounts` and `investor_sessions`.
2. **Separate cookie and dependency.** `investor_session` with `Path=/api/investor`, its own dependency `investor_auth`. An investor cookie must never reach `admin_auth` or `internal_read_auth`. Admin cookies must never be accepted on investor routes.
3. **Password policy for investors:** minimum 12 characters, reject the email address and common passwords (a short built-in list; no third-party breach API). Also change the model default `role` from `"admin"` to no default, as a separate hardening item, not inside this feature.

### 2.2 Data model (proposed; NOT implemented)

All new tables. No existing table is altered.

| Table | Purpose | Key columns | Personal data |
|---|---|---|---|
| `investor_accounts` | Investor identity | `id`, `email` (unique, lower-case), `email_verified_at`, `password_hash`, `full_name`, `mobile`, `organization_name` (optional), `status` (PENDING_VERIFICATION / ACTIVE / DELETION_REQUESTED / DELETED), `created_at`, `last_login_at`, `failed_login_count`, `locked_until` | **Yes** (name, email, mobile, org) |
| `investor_sessions` | Investor sessions | `id`, `investor_id`, `token_hash`, `created_at`, `expires_at`, `last_seen_at` | No (digest only) |
| `investor_email_tokens` | Verification tokens | `id`, `investor_id`, `token_hash`, `purpose` (VERIFY / RESET), `expires_at`, `used_at` | No |
| `questionnaire_versions` | Each published version | `id`, `version_no` (unique), `created_by_user_id`, `created_at`, `published_at`, `note` | No |
| `questionnaire_questions` | Questions in a version | `id`, `version_id`, `question_key` (stable across versions), `label_ar`, `kind` (MATCHING / INFO), `matching_dimension` (TYPE / BUDGET / SECTOR / OPPORTUNITY_KIND / LOCATION / TIMELINE / null), `is_locked`, `multi_select`, `position`, `active` | No |
| `questionnaire_options` | Options of a question in a version | `id`, `question_id`, `option_key` (stable), `label_ar`, `position`, `active` (never deleted), `maps_to` (for matching options, the tier, sector, type or location value) | No |
| `investor_profile_answers` | An investor's answers | `id`, `investor_id`, `version_id`, `question_key`, `option_key` (or `free_text` for INFO), `label_snapshot`, `answered_at` | Indirect |
| `privacy_notice_versions` | Versioned notice text (admin-editable) | `id`, `version_no`, `body_ar`, `published_at`, `published_by_user_id`, `placeholder` (bool, true until AHDA approves) | No |
| `investor_consents` | Consent records | `id`, `investor_id`, `notice_version_id`, `accepted_at`, `marketing` (bool, separate, default false), `withdrawn_at` | Yes (linked to investor) |
| `investor_deletion_requests` | Deletion requests | `id`, `investor_id`, `requested_at`, `due_at` (requested + 30 days), `completed_at` | No |
| `investor_export_audit` | Admin export log | `id`, `user_id`, `exported_at`, `filters_json`, `row_count`, `format` | No (filters only) |

Notes:
- The matching run is **not** stored as a table in Phase 1. It is computed on request from the answers, the questionnaire version and the current opportunities. A cache table can follow if needed.
- An answer keeps its `version_id` and `label_snapshot`, so later edits to labels do not change history.
- Personal fields live only in `investor_accounts` (and `investor_consents` through the link). Answers, matching and exports reference the investor by id; the admin investor list shows name and email only on the profile page.

**Migration(s) required (NEED OWNER APPROVAL, NOT WRITTEN):**
- `0034_investor_accounts_and_sessions`: `investor_accounts`, `investor_sessions`, `investor_email_tokens`, `investor_export_audit`.
- `0035_investor_questionnaire_and_consent`: `questionnaire_versions`, `questionnaire_questions`, `questionnaire_options`, `investor_profile_answers`, `privacy_notice_versions`, `investor_consents`, `investor_deletion_requests`, plus the initial questionnaire seed (data rows, via a seed command, not inside the migration).
- Both are additive. No existing table changes. Rollback: drop the new tables (no data loss for existing tables).

### 2.3 Security

**Email verification.**
- Live: `send_email` with a verification link (24 h, single use). Requires SMTP settings from `platform.env`, which the owner must provide for the live server (sender domain, credentials). Never in the repository.
- DEV (no mail): an **outbox** mode, active only when `ENVIRONMENT` is `development` or `local_user` and `SMTP_HOST` is unset. It stores the message in an `investor_email_outbox` table visible to admins only, so the flow can be tested end to end. Refused in staging and production.
- Option B for later: 6-digit code instead of a link (same outbox approach).

**Password policy:** 12+ characters; not equal to the email; not in a built-in list of 500 common passwords; scrypt as today; reset by email token only.

**Rate limiting:** existing `allow_rate` (Redis when configured): registration 5 per IP per hour; login as today; verification resend 3 per account per hour; questionnaire submit 30 per account per hour.

**Fake and bot registrations (no third-party trackers, no reCAPTCHA):**
1. Mandatory email verification before any personalisation (the main gate).
2. Honeypot field (hidden input that must stay empty).
3. Minimum form time (a submit under 3 seconds is refused; the time is checked server-side from a signed timestamp).
4. Per-IP rate limit (above).
5. Optional admin review queue for new accounts (owner decision).
6. Disposable-email domain list maintained in the repository (static file, no external lookup).

**Session handling:** opaque token, digest stored, 8-hour expiry (same as admin), `HttpOnly`, `Secure` in staging/production, `SameSite=Lax`. Logout deletes the row. Password change and deletion revoke all investor sessions.

**CSRF:** JSON-only mutations on `/api/investor/*`, `SameSite=Lax`. Add an `Origin` check on investor POST routes (must match the site origin).

**Access control:**
- Investor routes return only the investor's own answers and own matches. An investor never sees admin data, other investors, or source records other than the public projection.
- Admin investor routes use `admin_auth` (admin) for the database and export, and `internal_read_auth` for the demand dashboard if analysts need it (owner decision; default: admin only for personal data, analysts see aggregates only).
- Admin reads of investor personal data are audited (who, which investor, when) into `audit_events`. Exports are audited into `investor_export_audit` as well.

**Secrets:** `SECRET_KEY`, `SMTP_PASSWORD` and any investor-specific secret come only from `platform.env`. The development fallback must never apply to investor sessions: refuse investor login when `SECRET_KEY` is unset in non-development environments (the existing `session_digest` fallback is not reused for investors).

### 2.4 PDPL (Saudi Personal Data Protection Law)

- **Consent flow:** the registration form has an unchecked consent box that links to the current privacy notice version. Consent is recorded with the notice version id and timestamp. The marketing consent is a separate, unchecked box; it is never a condition of registration.
- **Privacy notice:** versioned text in `privacy_notice_versions`, editable by the admin. Until AHDA approves the wording, the notice is marked `placeholder` and the UI says "نص مؤقت، قيد مراجعة الجهة". Only one version is active; a new version does not change existing consent records.
- **Minimal data:** name, email, mobile, optional organisation name, answers to the questionnaire. No national ID, no address, no date of birth, no IP stored (the IP is used only in memory for rate limiting).
- **Access, update, deletion:** the account page shows all stored data; the investor can edit answers and contact details, withdraw marketing consent, and request deletion. A deletion request sets `DELETION_REQUESTED` (immediate: sessions revoked, no matching, no admin view of personal fields) and completes within 30 days by removing name, mobile, email and organisation, and the answers. The `investor_consents` row keeps only the notice version and dates, with the investor link removed.
- **Retention:** accounts unverified after 7 days are deleted. Inactive accounts (no login for 24 months) are flagged for deletion after a 30-day notice email. Aggregate demand counts are kept without personal data.
- **Logging:** audit events record actions and ids, never personal values. Application logs must not contain email or mobile.
- **Exports:** admin only; personal columns are included only in the profile export (the list export uses an id and a masked email); every export is logged with filters, row count and time.

### 2.5 Matching

Each investor gets a ranked list of available masters. Score range 0–100.

| Dimension | Weight | Rule |
|---|---|---|
| Opportunity kind | 25 | Answer matches `opportunity_type` (تأجير قصير ↔ تأجير مؤقت; استثمار طويل الأمد ↔ استثمار; الاثنين = both). Full points on match, 0 otherwise. |
| Sector | 25 | Any selected sector equals the master's `sector`. Full points if matched; 0 if not; neutral (half) if the master has no sector. |
| Budget ↔ size tier | 25 | Investment masters only (see 1.5): tier allowed by the budget mapping gets full points, a neighbouring tier half, otherwise 0. Rentals: not scored (neutral). |
| Location | 10 | Preferred city matches, or "لا فرق" (full points). Unknown city: neutral. |
| Timeline ↔ deadline | 15 | "فوراً" or "خلال 6 أشهر": full points if the deadline is in the future and within 6 months (or none set = neutral). "لاحقاً": neutral. No deadline (87% of masters): neutral and flagged. |

Rules:
- A master is shown only if it matches the opportunity kind **or** the sector (otherwise it cannot be relevant).
- Missing data never counts as a mismatch. A neutral dimension gives half its points and the page shows a "بيانات غير مكتملة" badge with the missing field.
- Ties: newer publication date first, then canonical id.
- Top 20 shown, with "عرض المزيد".
- The page states: "المطابقة استرشادية وتعتمد على بيانات المصادر، وليست تقييماً للفرصة أو توصية استثمارية."

**"ليش؟" explanation:** generated from the matched dimensions in fixed Arabic templates, for example:
- "مناسبة لك لأنها استثمار طويل الأمد في قطاع التجارة، وحجمها متوسط (1,000–20,000 م²) وهو يتناسب مع الميزانية التي اخترتها (5–50 مليون ريال). الموعد النهائي للتقديم بعد 45 يوماً."
- Missing data line: "لم تُذكر مدة التقديم في المصدر، لذلك لم نحسبها في الترتيب."

No free-text from the data is inserted into the explanation.

**Behaviour when data is missing:** described above (neutral, flagged, never a silent exclusion). Rentals are never matched on budget. Masters with no type and no sector are not shown in matches.

**Performance:** 644 masters × a few answers is small. Compute per request in memory (under 50 ms expected). Cache per (investor, questionnaire version, data version) only if measured slow. Data version = a counter updated by sync completion (Phase 2 consideration).

### 2.6 Admin questionnaire editor

- Questions are grouped in versions. Editing creates a **new version** (copy of the current one with the change). Published versions are immutable.
- **Matching questions** (investor type, budget, sectors, opportunity type, location, timeline): options can be edited (label), reordered and deactivated. Options are never deleted: a deactivated option stays for old answers and can be hidden for new ones. The question itself cannot be deleted or have its `matching_dimension` changed.
- **New admin questions** are always `kind = INFO`: stored and shown to the admin, not used in matching. The UI labels them "للمعلومات فقط".
- Every change creates a new version with a note. The version shown to an investor is the latest published one; answers keep their version and label snapshot.
- Audit: each publish records the admin, time and a diff summary.

### 2.7 Admin investor database and demand dashboard

**Investor database (admin):**
- List: name, organisation, type, budget band, sectors, registration date, status, last login. Pagination (50).
- Search: name, email, organisation.
- Filters: sector, budget band, investor type, registration date range, status.
- Profile: contact details, answers with version and labels, consent history, matched opportunities (top 20 with "ليش؟").
- Export: Excel (XLSX), admin only, filtered, columns chosen in the UI; personal columns only in the profile export; logged.
- Admin actions: none that change investor data in Phase 1 except disabling an account (audited), and processing deletion requests.

**Demand dashboard (admin, aggregated):**
- Investor demand by sector, budget band, location and opportunity kind, compared with the available count per sector and per tier.
- Cells with fewer than 5 investors are hidden or merged ("أخرى") to prevent re-identification.
- Opportunity counts come from the existing available-masters rule.

### 2.8 UI and UX

- **Entry:** a banner on the overview and a header button "سجّل كمستثمر". Visitors browse everything without an account (unchanged).
- **Registration:** one short screen for the contact details and the privacy notice, then verification.
- **Questionnaire:** one screen per group (about 6 questions, a progress bar "الخطوة 2 من 4"), RTL, dark theme with the AHDA gold accent (`.button-gold` for the primary action, `.button-quiet` for back). Multi-select as checkboxes with the same styling as the settings section.
- **"فرص مناسبة لك":** ranked cards with the "ليش؟" text, the size tier with the "استرشادي" label, the deadline (or "غير متوفر"), and a link to the existing opportunity page.
- **Account page:** view and edit answers and contact details; withdraw marketing consent; request deletion (confirmation dialog stating what is deleted and that it cannot be undone).
- **Accessibility:** labels for every control, keyboard navigation, focus outline (existing), no colour-only status.

### 2.9 Phasing

**Phase 1 (this design's scope, after approval):**
- Investor accounts, verification (outbox on DEV, SMTP on live), password policy, sessions, rate limits.
- Questionnaire (seeded version 1) and answers.
- Privacy notice (placeholder text) and consent records.
- Matching page "فرص مناسبة لك" with "ليش؟".
- Account page (edit, consent, deletion request).
- Admin: investor database (list, search, filter, profile), XLSX export with audit, demand dashboard (aggregated), questionnaire editor with versions.

**Phase 2:** alerts for new matching opportunities (in-app first), and "إبداء اهتمام" (expression of interest) stored as a new table.

**Phase 3:** email notifications on the live server (new matches, deletion confirmations, password reset), depending on SMTP setup.

**Files (Phase 1), estimated:**
- New: `app/investors/` package (accounts, sessions, auth dependency, consent, deletion, matching, explanations, questionnaire service, export), `app/investor_routes.py`, `app/static/investor.js`, `app/static/investor.css`, `app/static/investor-admin.js`, migrations `0034_*` and `0035_*` (after approval), seed command under `sharakat_runtime` or `scripts/`, the privacy notice seed, the disposable-domain list.
- Changed: `app/main.py` (router include only), `app/static/index.html` (banner, header button, admin section), `app/static/app.js` (routing for investor pages), `app/excel_export.py` (investor export builder), `app/models.py` (new models only).

**Tests (Phase 1):**
- Auth: investor cookie refused on every admin route; admin cookie refused on investor routes; password policy; lockout; session expiry and revocation after deletion.
- Consent: recorded with version and timestamp; marketing is never required; deletion removes personal fields and keeps the anonymised consent.
- Questionnaire: matching questions cannot be deleted; a change creates a new version; answers keep their version; INFO questions are never used in matching.
- Matching: each dimension, neutral handling for missing deadline and sector, rentals never budget-matched, ranking tie-break, "ليش؟" text uses no raw data.
- Export: admin only; audited; personal columns only in the profile export.
- Verification flow on DEV outbox; refusal of outbox outside development.
- Frontend wiring checks in the existing style.

**Risks:**
- The budget mapping is an assumption (no amounts in the data). Mitigation: label "استرشادي", owner sign-off, revisit when amounts exist.
- Deadlines are missing for 87% of masters, so the timeline dimension is weak. Mitigation: neutral scoring and a visible note.
- No district data: location preference is city-level only.
- Live email depends on AHDA's SMTP sender; without it, verification cannot run on live.
- Personal data breach risk: keep tables separate, exports audited, no personal data in logs.
- Migration on live: additive only, after backup and the owner's go-ahead.

### 2.10 Open questions for the owner

1. **Budget mapping (1.5):** is the proposed mapping acceptable as a policy assumption, labelled "استرشادي"? Or should the budget be shown only as a question without matching until amounts exist?
2. **Admin approval of new accounts:** verified email only, or an admin review queue?
3. **Privacy notice:** who writes the final Arabic text and who approves it at AHDA (legal review)?
4. **Live email:** which sender address and SMTP provider will AHDA use? Until then, live verification cannot run.
5. **Retention periods:** 7 days for unverified accounts and 24 months of inactivity are proposals. Confirm.
6. **Analysts:** may they see investor personal data, or aggregates only? (Proposal: aggregates only.)
7. **"الاثنين" (both):** acceptable to match via `opportunity_type` since `investment_model` is empty for all masters?
8. **Sector list:** the questionnaire should use the 11 canonical values from the data. Confirm the Arabic labels, and whether "أخرى" should be offered.
9. **Location list:** only city-level (الأحساء, العقير, العمران, سلوى). Confirm that is enough until district data exists.
10. **Masters without type (91):** keep them out of matching until the type is known?
11. **Export difference:** the export showed 643 data rows while 644 masters are available. Confirm which rule is intended before Phase 1.
12. **Migration approval:** approve `0034` and `0035` as described (additive) and the timing relative to PR #3.

---

## Appendix: read-only audit scripts (in %TEMP%, not in the repository)

`rasd_audit_investor_tiers.py`, `rasd_audit_investor_hist.py`, `rasd_audit_investor_tiercount.py`, `rasd_audit_investor_fields.py` (in `%TEMP%\rasd-audit-2026-12-08`). Each runs with `ro_env` (server-enforced read-only transaction). Results: `rasd_audit_investor_*.json` and `.out` in the same folder.
