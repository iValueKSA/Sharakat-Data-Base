"""One-time correction: available Furas masters that are Announced at the source but not in the public listing.

Set NOT_LISTED_AT_SOURCE through the normal status-change path (ChangeHistory + audit), idempotently.
Only masters that are currently available, have a Furas record whose OBJECTID is NOT in the public
listing, and are not excluded by the caller are changed. Anything else is never touched.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .archive_rule import archive_condition
from .availability import available_condition
from .models import ChangeHistory, Opportunity, Source, SourceOpportunity
from .security import audit
from .status_lifecycle import NOT_LISTED, local_today

ACTOR = "system:furas-listing-mirror"
REASON = "Furas public listing mirror: Announced at the source but not in the public listing (admin-only status)"
PREVIOUS = "متاحة"


def _furas_rows(db, master_id):
    return db.execute(select(SourceOpportunity, Source.source_key).join(Source, Source.id == SourceOpportunity.source_id)
                      .where(SourceOpportunity.master_opportunity_id == master_id, Source.source_key == "furas")).all()


def plan_listing_mirror(db, public_objectids: set[int], excluded_master_ids: set[int]):
    """Read-only: the masters that would be set to NOT_LISTED_AT_SOURCE."""
    available = db.scalars(select(Opportunity.id).where(
        Opportunity.merged_into_id.is_(None), available_condition(local_today()))).all()
    plan = []
    for master_id in sorted(available):
        if master_id in excluded_master_ids:
            continue
        for so, _key in _furas_rows(db, master_id):
            attributes = (so.raw_data_json or {}).get("attributes") or {}
            oid = attributes.get("OBJECTID")
            if attributes.get("OPPORTUNITYACTIVESTATUS") == "Announced" and oid is not None and int(oid) not in public_objectids:
                plan.append({"master_id": master_id, "source_record_id": so.id,
                             "source_opportunity_id": so.source_opportunity_id, "objectid": int(oid)})
                break
    return plan


def apply_listing_mirror(db, public_objectids: set[int], excluded_master_ids: set[int], *, now=None):
    """Apply. Returns the changed masters (empty on a repeat run)."""
    now = now or datetime.now(timezone.utc)
    changed = []
    for entry in plan_listing_mirror(db, public_objectids, excluded_master_ids):
        master = db.get(Opportunity, entry["master_id"])
        if master is None or master.status != PREVIOUS:
            continue                                   # already changed, or not in the expected state
        source_id = db.scalar(select(Source.id).where(Source.source_key == "furas"))
        db.add(ChangeHistory(opportunity_id=master.id, changed_field="status", previous_value=PREVIOUS,
                             new_value=NOT_LISTED, source_id=source_id, detected_at=now))
        master.status = NOT_LISTED
        master.last_updated_at = now
        for so, _key in _furas_rows(db, master.id):
            so.canonical_status = NOT_LISTED
        audit(db, "FURAS_LISTING_MIRROR_STATUS", None, "opportunity", str(master.id),
              before={"status": PREVIOUS}, after={"status": NOT_LISTED},
              metadata={"actor": ACTOR, "reason": REASON, "objectid": entry["objectid"]})
        changed.append({"master_id": master.id, "objectid": entry["objectid"]})
    db.flush()
    return changed
