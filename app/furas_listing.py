"""Furas public-listing mirror: identifier verification for records that drop out of the listing scan.

The official listing (gisapps.balady.gov.sa/opportunities/main.js) shows Announced records with
QualifyingOpportunity=0 and LASTRFPSELLDATE >= today in the Al-Ahsa city scope. A previously
listed record that is no longer in that scan is looked up here by its layer OBJECTID, WITHOUT the
date clause:
- still "Announced" at the source  -> NOT_LISTED_AT_SOURCE (admin-only, never public), and it is
  NOT aged toward the absence removal;
- "Deleted"                       -> محذوفة من المصدر;
- not found in the layer          -> left to the existing absence path;
- lookup failed                   -> kept as present (never aged on an unverified answer).
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request

from .http_timeouts import URLLIB_TIMEOUT_SECONDS
from datetime import datetime

from sqlalchemy import select

from .models import ChangeHistory, Opportunity, SourceOpportunity
from .status_lifecycle import DELETED, NOT_LISTED, aggregate_master_status, listing_state_from_identifier_lookup

LIVE_STATUSES = ("متاحة", "منشورة")
PROXY = "https://gisapps.balady.gov.sa/opportunities/proxy/proxy.ashx?"
CONFIG_URL = "https://gisapps.balady.gov.sa/opportunities/assets/config.json"
BATCH = 100
PAUSE_SECONDS = 0.5
USER_AGENT = "sharakat-furas-listing-verification"


class FurasLookupError(RuntimeError):
    pass


def _get_json(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=URLLIB_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def layer_url() -> str:
    config = _get_json(CONFIG_URL)
    return config["gisLayerUrl"]["investmentMapServerInvestmentP"] + "/" + str(
        config["gisLayerIndex"]["investmentMapServerInvestmentP"])


def lookup_by_objectid(objectids: list[int], *, fetch=None) -> dict[int, dict]:
    """Attributes by OBJECTID for the given ids (no status, scope or date filter). Raises on failure."""
    fetch = fetch or _get_json
    layer = layer_url()
    found: dict[int, dict] = {}
    for start in range(0, len(objectids), BATCH):
        batch = objectids[start:start + BATCH]
        query = (f"{layer}/query?f=json&returnGeometry=false&outFields=OBJECTID,OPPORTUNITYID,"
                 f"OPPORTUNITYACTIVESTATUS,STATUS,QualifyingOpportunity,CITY_ID&objectIds={','.join(map(str, batch))}")
        payload = fetch(PROXY + query)
        if payload.get("error"):
            raise FurasLookupError(str(payload.get("error"))[:200])
        for feature in payload.get("features", []):
            attributes = feature.get("attributes") or {}
            if attributes.get("OBJECTID") is not None:
                found[int(attributes["OBJECTID"])] = attributes
        time.sleep(PAUSE_SECONDS)
    return found


def _project_master(db, row: SourceOpportunity, checked_at: datetime, source) -> None:
    master = db.get(Opportunity, row.master_opportunity_id) if row.master_opportunity_id else None
    if master is None:
        return
    linked = db.scalars(select(SourceOpportunity.canonical_status).where(
        SourceOpportunity.master_opportunity_id == master.id)).all()
    projected, _flags = aggregate_master_status(linked)
    if projected != master.status:
        previous = master.status
        master.status = projected
        master.last_updated_at = checked_at
        db.add(ChangeHistory(opportunity_id=master.id, changed_field="status", previous_value=previous,
                             new_value=projected, source_id=source.id, detected_at=checked_at))


def verify_listed_absences(db, source, seen_ids: set[str], checked_at: datetime, *, fetch=None) -> dict:
    """Verify previously listed Furas records that the listing scan did not return.

    Returns {"keep_present": set of external ids that must not age, "summary": counts}.
    """
    candidates = db.scalars(select(SourceOpportunity).where(
        SourceOpportunity.source_id == source.id,
        SourceOpportunity.canonical_status.in_(LIVE_STATUSES))).all()
    candidates = [row for row in candidates if row.source_opportunity_id not in seen_ids]
    by_objectid = {}
    for row in candidates:
        attributes = (row.raw_data_json or {}).get("attributes") or {}
        oid = attributes.get("OBJECTID")
        if oid is not None:
            by_objectid[int(oid)] = row
    summary = {"candidates": len(candidates), "verifiable": len(by_objectid), "not_listed": 0,
               "deleted": 0, "not_found": 0, "lookup_error": 0}
    keep_present: set[str] = set()
    if not by_objectid:
        return {"keep_present": keep_present, "summary": summary}
    try:
        found = lookup_by_objectid(sorted(by_objectid), fetch=fetch)
    except Exception as error:  # noqa: BLE001 - any failure keeps the records present (never aged unverified)
        summary["lookup_error"] = len(by_objectid)
        summary["lookup_error_type"] = type(error).__name__
        keep_present.update(row.source_opportunity_id for row in by_objectid.values())
        return {"keep_present": keep_present, "summary": summary}
    for oid, row in by_objectid.items():
        attributes = found.get(oid)
        if attributes is None:
            summary["not_found"] += 1
            continue
        status = str(attributes.get("OPPORTUNITYACTIVESTATUS") or attributes.get("STATUS") or "")
        proven = listing_state_from_identifier_lookup(status)
        if proven == NOT_LISTED:
            row.canonical_status = NOT_LISTED
            summary["not_listed"] += 1
        elif proven == DELETED:
            row.canonical_status = DELETED
            summary["deleted"] += 1
        else:
            summary["not_found"] += 1          # unknown status: leave to the absence path
            continue
        row.last_seen_at = checked_at
        keep_present.add(row.source_opportunity_id)
        _project_master(db, row, checked_at, source)
    return {"keep_present": keep_present, "summary": summary}
