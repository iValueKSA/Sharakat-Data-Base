# New online sources: steps for the Saudi server

Branch `feature/new-sources` (not yet committed or merged). This note covers what to do once the platform runs in
Saudi Arabia. It contains no secrets, hostnames, addresses or passwords.

## What is added

| Source key | Name | Kind | How it runs | State after the first sync |
|---|---|---|---|---|
| `zatca-elan` | ZATCA Elan (investment leases, Al-Ahsa items) | tender (منافسة) | Headless Chrome render of the Elan list, then the static announcement pages | New Masters wait for admin approval |
| `umm-al-qura-watchlist` | Umm Al-Qura notices (watchlist entities or Al-Ahsa mentions) | tender (مزايدة) | First listing page, then static notice pages; one opportunity per item row | New Masters wait for admin approval |
| `health-cluster-alahsa` | تجمع الأحساء الصحي | probe only | Fetches the entry page, records diagnostics | بحاجة لإعداد |
| `ksau-hs-alahsa` | جامعة الملك سعود للعلوم الصحية (الأحساء) | probe only | Fetches the entry page | بحاجة لإعداد |
| `national-guard-alahsa` | وزارة الحرس الوطني | probe only | Entries: the owner's official home page and the official investment announcements page (sang.gov.sa). The investment page lists no tenders or Al-Ahsa items (read-only study, 2026-12-07) | بحاجة لإعداد |
| `chamber-alahsa` | غرفة الأحساء | probe only | Entry: the owner's official investment page (portal.hcci.org.sa/investment). Public, no login, robots-allowed, but the page lists no opportunity items (read-only study, 2026-12-07) | بحاجة لإعداد |
| `chamber-eastern` | غرفة الشرقية | probe only | Entry: the chamber's home page (chamber.org.sa, found by search on 2026-12-07) | بحاجة لإعداد |
| `sar-railways` | سار | probe only | Entry page | بحاجة لإعداد |
| `ncvc-alahsa` | المركز الوطني لتنمية الغطاء النباتي | probe only | Entry page | بحاجة لإعداد |

Probe-only sources never create records. Their diagnostics are stored with the sync job.

## Access decisions (ZATCA)

Recorded from the read-only study on 2026-12-07:

1. RSS: no feed link on the page. The SharePoint list feed sits under `/_layouts/`, which robots.txt disallows. Not used.
2. SharePoint REST items endpoint: anonymous request answered HTTP 401. Not used. No authentication was attempted.
3. Headless Chrome render of the list page. Used, one process per sync, with a hard timeout.

## Steps, in order

1. **Database migration (not yet run anywhere except the disposable copy).** Take a verified backup, then apply
   revision `0033_source_review_items` with the runbook (`deploy/migrate.sh`). The migration adds one table,
   `source_review_items`. It changes no existing row.
2. **Restart the API and worker** so the new source rows and adapters load. The seed adds the nine rows above.
3. **Check the sources page.** The probe-only sources show as `بحاجة لإعداد`. The two public sources show limited coverage.
4. **First sync, by hand, for each source, one at a time** (the serial gate runs them in turn):
   `sharakat` admin → sources → sync. Expect the two public sources to stage new items in the review queue.
5. **Review the queue** (`GET /api/admin/source-review-items`). Approve (`POST .../{id}/approve`, with a reason of at
   least 8 characters) or reject (`POST .../{id}/reject`, with a reason). Only approved items become Masters.
6. **Automatic publishing, later and only by decision:** `POST /api/admin/source-auto-publish/{source_key}?enabled=true`.
   The default stays on review.

## What to send back for each probe-only source

After the first probe from Saudi Arabia, send the diagnostics of each source (from the sync job's metrics,
`probe_status`, `pages`):

- the entry URL that answered, its `http_status` and `robots_status`;
- `title`, `links`, `tables`, `ahsa_matches`, `investment_matches` for each page;
- for the health cluster, whether a public tender listing exists (URL of the list, not the content);
- for the chambers, the exact public URL of the opportunities or tenders page, if one exists;
- for SAR, the URL of the tender listing, if one exists;
- for NCVC, the URL of the investment-opportunities page, if one exists.

Do not send credentials, session cookies or personal data. Send URLs and the counts above only.

Once the URL and the page structure are confirmed, the parser for that source is written and tested on recorded
fixtures, and only then is the source switched to a live parser. Until then it stays `بحاجة لإعداد`.

## Scheduling and safety

- All nine sources are in the scheduled list (`SCHEDULED_SOURCE_KEYS`, one place) with a daily interval.
- Syncs are serial, one source at a time, under the existing serial gate.
- Dev mode runs no worker and no scheduler, so nothing runs automatically on the development computer.
- Every sync is idempotent: a second run with no new items adds nothing.
- Records for Al-Ahsa only. Items that do not match the Al-Ahsa list are dropped and counted, not stored.
