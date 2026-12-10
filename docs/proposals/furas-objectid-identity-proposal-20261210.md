# Proposal: identify Furas records by OBJECTID (not by reference number)

Status: PROPOSAL ONLY (2026-12-10). Not implemented. Needs a migration and owner approval.

## Problem
Furas can change a listing's reference number while keeping its OBJECTID. The platform keys a Furas record on
the reference number first (`furas_raw_from_feature`: `external_id = reference or object_id`). A changed
reference therefore creates a second source record. Three Masters are affected today: 693, 695 and one more.
In each case the pair shares one OBJECTID and one Master, so the Master is already correct; only the source
records are duplicated. Furas page links are built from the reference (`furas_detail_url`) and OBJECTID-based
pages return 404, so the reference stays the page key; the OBJECTID is only the stable identity.

## Proposed change
1. Furas identity key = OBJECTID. `external_id` becomes the OBJECTID; the reference is kept as an attribute and
   used only for the page link.
2. When a sync sees an OBJECTID already stored under another reference, it updates the existing SourceOpportunity
   (new `source_opportunity_id` value kept as history) instead of inserting a second one.
3. Merge of the existing pairs (693/695 and the third): the newer record is kept as the survivor for the link
   (the one whose page answers 200 is chosen per the live rule), the other is merged with `merged_into_id`
   recorded in an AuditEvent. Reuse app/duplicate_merge.py (rule SAME_FURAS_OBJECTID, decision D3), which already
   plans and applies merges of exact-OBJECTID pairs, dry-run first.

## Migration
Needed only if the identity column or a uniqueness constraint changes. A data-only change (updating
source_opportunity_id values and merged_into_id) needs no schema migration. The owner must confirm which
applies before implementation; if a schema change is needed, STOP and propose the Alembic revision first.

## Risks
- Two different listings that share an OBJECTID (a reused id) would be merged wrongly. Mitigation: require
  matching title and reference history in the plan; refuse on mismatch.
- Booklet and document links keyed to the old source record would move. Mitigation: re-point through the
  condition-based command, dry-run first.

## Rollback
Take a backup before the merge apply (BACKUP_RETAIN_DAILY=1000). Rollback = restore the backup dump; the
AuditEvents list every merged pair.

## Tests (to write with the implementation)
- Same OBJECTID, new reference: one SourceOpportunity after sync.
- Different OBJECTIDs, same reference: two records (no false merge).
- Plan for the three existing pairs: dry-run lists each pair, refuses on title mismatch.
- Apply is idempotent; a second run changes nothing.
- Public link: the survivor's link is the working one (public_source_links rule).
