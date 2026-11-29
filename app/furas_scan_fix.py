"""One-time correction after the Furas scan fix (Round furas-scan-fix).

The scan used to drop records whose LASTRFPSELLDATE had passed, and the absence rule then marked
them "أزيلت من المصدر". The source still listed 39 of them as "Announced" (class A), and 3 as
"Deleted" (class B). This module sets those masters to their source status through the normal
status-change path: a ChangeHistory row per change, an audit event, and an idempotent check.

Only the masters named by the caller are touched. The caller must pass the ids it has verified.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .models import ChangeHistory, Opportunity, Source, SourceOpportunity
from .security import audit

ACTOR = "system:furas-scan-fix-correction"
REASON = "Furas scan no longer drops records by LASTRFPSELLDATE; source status restored by identifier verification"
AVAILABLE_STATUS = "متاحة"
DELETED_STATUS = "محذوفة من المصدر"
REMOVED_STATUS = "أزيلت من المصدر"


def _furas_rows(db, master_id):
    return db.execute(select(SourceOpportunity, Source.source_key).join(Source, Source.id == SourceOpportunity.source_id)
                      .where(SourceOpportunity.master_opportunity_id == master_id, Source.source_key == "furas")).all()


def plan_correction(db, available_ids, deleted_ids):
    """Read-only: the changes that would be made, with the values needed for the revert file."""
    plan = []
    for master_id, target in [(i, AVAILABLE_STATUS) for i in available_ids] + [(i, DELETED_STATUS) for i in deleted_ids]:
        master = db.get(Opportunity, master_id)
        if master is None:
            plan.append({"master_id": master_id, "error": "MASTER_NOT_FOUND"})
            continue
        furas = _furas_rows(db, master_id)
        records = [{"source_record_id": so.id, "previous_canonical_status": so.canonical_status,
                    "previous_missing_checks": so.missing_successful_checks,
                    "previous_last_missing_at": so.last_missing_at.isoformat() if so.last_missing_at else None}
                   for so, _key in furas]
        plan.append({"master_id": master_id, "previous_status": master.status, "target_status": target,
                     "changes": master.status != target, "furas_records": records,
                     "furas_raw": [(so.raw_data_json or {}).get("attributes", {}).get("OPPORTUNITYACTIVESTATUS")
                                   for so, _key in furas]})
    return plan


def apply_correction(db, available_ids, deleted_ids, *, now=None):
    """Apply the correction. Returns the list of masters actually changed (empty on a repeat run)."""
    now = now or datetime.now(timezone.utc)
    changed = []
    for entry in plan_correction(db, available_ids, deleted_ids):
        if entry.get("error") or not entry["changes"]:
            continue
        master = db.get(Opportunity, entry["master_id"])
        expected_previous = REMOVED_STATUS
        if master.status != expected_previous:
            # Only the absence-based removal is corrected; anything else is reported, never overwritten.
            changed.append({"master_id": master.id, "skipped": True, "current_status": master.status})
            continue
        furas = _furas_rows(db, master.id)
        source_id = db.scalar(select(Source.id).where(Source.source_key == "furas"))
        db.add(ChangeHistory(opportunity_id=master.id, changed_field="status", previous_value=master.status,
                             new_value=entry["target_status"], source_id=source_id, detected_at=now))
        master.status = entry["target_status"]
        master.last_updated_at = now
        for so, _key in furas:
            so.canonical_status = entry["target_status"]
            so.missing_successful_checks = 0
            so.last_missing_at = None
        audit(db, "FURAS_SCAN_FIX_STATUS", None, "opportunity", str(master.id),
              before={"status": REMOVED_STATUS}, after={"status": entry["target_status"]},
              metadata={"actor": ACTOR, "reason": REASON})
        changed.append({"master_id": master.id, "previous_status": REMOVED_STATUS, "new_status": entry["target_status"]})
    db.flush()
    return changed
