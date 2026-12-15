"""Governed Furas promotion: public-listing Furas source rows that have no Master yet.

Rows reach this step only because the checkpoint capture stored them with
allow_master_creation=False. Promotion decides, per row, one of four outcomes:

- CREATE  (verdict NEW) the duplicate gate finds nothing: no reference match (raw or
          normalized, on any Master or linked record), no Master with the same normalized
          title, and no cross-source candidate scoring >= 0.75 under the platform's own
          entity-resolution comparison -> a new Master through the validated record path
          (_safe_record with match_existing=False).
- LINK    (verdict DUPLICATE) a certain match names exactly one Master: the same Furas
          OBJECTID on a linked record, the same reference, an active approved alias, or one
          cross-source candidate the platform would auto-merge (auto_merge_safe, score >= 0.90).
- REVIEW  (verdict POSSIBLE DUPLICATE) anything else the gate finds: several Masters, the
          same normalized title, a reference shared with a different Furas lot, or a
          cross-source candidate >= 0.75 that is not certain. A review item is written
          (FURAS_PROMOTION_MATCH_REVIEW); the platform never guesses.
- BLOCKED a gate refused the row: identity quarantine, alias lookup-only,
          outside the Al-Ahsa CITY_ID scope, or unusable raw data.

Classification is read-only. apply() recomputes the classification before it writes,
so a run never acts on a stale plan. Nothing here is exposed as a real run until the
owner approves it after a backup.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.parse
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import or_, select

from .adapters import FurasAdapter, furas_raw_from_feature
from .entity_resolution import compare_source_records
from .furas_identity_quarantine import resolve_or_quarantine_furas_national
from .furas_listing import PROXY, FurasLookupError, _get_json, layer_url
from .models import Opportunity, QualificationReview, Source, SourceIdentityAlias, SourceOpportunity
from .normalization import normalize_arabic, normalize_reference
from .security import audit
from .source_identity_aliases import resolve_source_identity
from .status_lifecycle import local_today

ACTOR = "system:furas-promotion"
CREATE, LINK, REVIEW, BLOCKED = "CREATE", "LINK", "REVIEW", "BLOCKED"
OUTCOMES = (CREATE, LINK, REVIEW, BLOCKED)
REVIEW_PROPOSED_TYPE = "FURAS_PROMOTION_MATCH_REVIEW"
VERDICTS = {CREATE: "NEW", LINK: "DUPLICATE", REVIEW: "POSSIBLE DUPLICATE", BLOCKED: "BLOCKED"}
CANDIDATE_SCORE = .75          # the sync's own duplicate-candidate threshold (service._safe_record)
CERTAIN_SCORE = .90            # the sync's own auto-merge threshold
AUTO_ACTOR = "SYSTEM:furas_auto_promotion"
AUTO_MODES = ("off", "gated")


def _attributes(row: SourceOpportunity) -> dict:
    return (row.raw_data_json or {}).get("attributes") or {}


def scan_where(today=None) -> str:
    """The public listing rule, restricted to the Al-Ahsa CITY_ID set (same as the sync scan)."""
    today = today or local_today()
    filters = ["CITY_ID IN (" + ",".join("'" + city + "'" for city in FurasAdapter.ahsa_city_ids) + ")",
               "OPPORTUNITYACTIVESTATUS='Announced'", "QualifyingOpportunity=0",
               f"LASTRFPSELLDATE >= DATE '{today.isoformat()}'"]
    return " AND ".join(filters)


def public_objectids(*, fetch=None) -> set[int]:
    """Read-only: OBJECTIDs currently in the public listing (ids-only query, no records stored)."""
    fetch = fetch or _get_json
    query = f"{layer_url()}/query?f=json&returnIdsOnly=true&where={urllib.parse.quote(scan_where())}"
    payload = fetch(PROXY + query)
    if payload.get("error"):
        raise FurasLookupError(str(payload.get("error"))[:200])
    return {int(value) for value in payload.get("objectIds") or []}


def _raw_for(row: SourceOpportunity):
    """Rebuild the RawOpportunity from the stored layer attributes with the shared sync mapping."""
    stored = row.raw_data_json or {}
    return furas_raw_from_feature(stored.get("attributes") or {}, stored.get("geometry") or {},
                                  layer=stored.get("source_endpoint") or "",
                                  enumeration_scope=stored.get("enumeration_scope") or "AL_AHSA_SUBSET_V1",
                                  where=stored.get("source_filter_where") or "",
                                  ahsa_city_ids=FurasAdapter.ahsa_city_ids)


def _gate(db, source, row):
    """Return (raw, blocked_reason). Gates: validation, identity quarantine, alias, Al-Ahsa scope."""
    raw = _raw_for(row)
    if raw is None or not raw.external_id:
        return None, "INVALID_RAW_RECORD"
    identity, quarantine = resolve_or_quarantine_furas_national(db, source, raw)
    if quarantine is not None:
        return raw, "IDENTITY_QUARANTINE:" + str(quarantine.get("quarantine_reason"))
    if identity is not None and identity.status == "ALIAS":
        return raw, "ALIAS_LOOKUP_ONLY"
    if str(_attributes(row).get("CITY_ID") or "").strip() not in FurasAdapter.ahsa_city_ids:
        return raw, "OUTSIDE_AL_AHSA_SCOPE"
    return raw, None


def _exact_link_targets(db, source, row, oid) -> dict[int, str]:
    """Master ids named by exact evidence, with the evidence kind. Never fuzzy."""
    targets: dict[int, str] = {}
    furas_rows = db.scalars(select(SourceOpportunity).join(Source, Source.id == SourceOpportunity.source_id).where(
        Source.source_key == "furas", SourceOpportunity.master_opportunity_id.is_not(None),
        SourceOpportunity.id != row.id)).all()
    for other in furas_rows:
        if oid is not None and _attributes(other).get("OBJECTID") == oid:
            targets.setdefault(other.master_opportunity_id, "SAME_FURAS_OBJECTID")
    normalized_ref = row.source_reference_number_normalized
    if normalized_ref:
        cross = db.scalars(select(SourceOpportunity).where(
            SourceOpportunity.source_id != source.id, SourceOpportunity.master_opportunity_id.is_not(None),
            SourceOpportunity.source_reference_number_normalized == normalized_ref)).all()
        for other in cross:
            targets.setdefault(other.master_opportunity_id, "SAME_OFFICIAL_REFERENCE")
    for master_id, kind in _reference_targets(db, source, row, oid).items():
        targets.setdefault(master_id, kind)
    alias = db.scalar(select(SourceIdentityAlias).where(
        SourceIdentityAlias.source_id == source.id, SourceIdentityAlias.alias_provider_id == row.source_opportunity_id,
        SourceIdentityAlias.status == "ACTIVE"))
    if alias is not None and alias.target_source_opportunity_id:
        target = db.get(SourceOpportunity, alias.target_source_opportunity_id)
        if target is not None and target.master_opportunity_id:
            targets.setdefault(target.master_opportunity_id, "APPROVED_ALIAS")
    return targets


def _other_furas_lot(db, source, master_id: int, oid) -> bool:
    """True when the Master's links are all Furas rows with a different OBJECTID: under the Furas identity rule it is
    a different lot, so sharing a title or a reference with it is not certain evidence."""
    links = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master_id)).all()
    return (bool(links) and all(link.source_id == source.id for link in links) and oid is not None
            and all(str(_attributes(link).get("OBJECTID")) != str(oid) for link in links))


def _reference_targets(db, source, row, oid) -> dict[int, str]:
    """Masters sharing the row's reference, raw or normalized, on the Master itself or on any linked record."""
    raw_ref = (row.source_reference_number or "").strip()
    norm_refs = sorted({value for value in ((row.source_reference_number_normalized or "").strip(),
                                            (normalize_reference(raw_ref) or "") if raw_ref else "") if value})
    if not raw_ref and not norm_refs:
        return {}
    found: set[int] = set()
    master_terms, record_terms = [], []
    if norm_refs:
        master_terms.append(Opportunity.reference_number_normalized.in_(norm_refs))
        record_terms.append(SourceOpportunity.source_reference_number_normalized.in_(norm_refs))
    if raw_ref:
        master_terms.append(Opportunity.reference_number == raw_ref)
        record_terms.append(SourceOpportunity.source_reference_number == raw_ref)
    found.update(db.scalars(select(Opportunity.id).where(Opportunity.merged_into_id.is_(None), or_(*master_terms))).all())
    found.update(m for m in db.scalars(select(SourceOpportunity.master_opportunity_id).where(
        SourceOpportunity.id != row.id, SourceOpportunity.master_opportunity_id.is_not(None), or_(*record_terms))).all())
    return {master_id: ("SAME_REFERENCE_OTHER_FURAS_LOT" if _other_furas_lot(db, source, master_id, oid)
                        else "SAME_REFERENCE") for master_id in sorted(found)}


def _cross_source_candidates(db, source, row) -> dict[int, dict]:
    """The platform's duplicate comparison against every record of another source linked to a live Master.

    Returns master_id -> best comparison for masters reaching the sync's candidate signal (score >= 0.75, a strong
    composite match, or the same identifier). Same-source fuzzy matching stays prohibited, as in the sync."""
    best: dict[int, dict] = {}
    priors = db.scalars(select(SourceOpportunity).join(Opportunity, Opportunity.id == SourceOpportunity.master_opportunity_id)
                        .where(SourceOpportunity.source_id != source.id, Opportunity.merged_into_id.is_(None))).all()
    for prior in priors:
        if prior.source is None:
            continue
        features = compare_source_records(prior, row)
        score = features["current_duplicate_score"]
        if not (score >= CANDIDATE_SCORE or features["strong_composite_match"] or features["exact_identifier_match"]):
            continue
        master_id = prior.master_opportunity_id
        if master_id not in best or score > best[master_id]["current_duplicate_score"]:
            best[master_id] = features
    return best


def _candidate_evidence(master_id: int, features: dict) -> str:
    text = f"master {master_id} score {features['current_duplicate_score']:.2f}"
    if features.get("positive_evidence"):
        text += ": " + "; ".join(features["positive_evidence"])
    if features.get("contradicting_evidence"):
        text += " | against: " + "; ".join(features["contradicting_evidence"])
    return text


def _same_title_masters(db, source, row, oid) -> list[int]:
    """Exact normalized-title equality (no similarity scoring), with the Furas identity rule.

    Furas reuses template titles for distinct lots, so a master whose only linked records are Furas rows with a
    different OBJECTID is a different opportunity and does not count. Any non-Furas link, or the same OBJECTID,
    still counts.
    """
    if not row.normalized_source_title:
        return []
    candidates = db.scalars(select(Opportunity.id).where(
        Opportunity.merged_into_id.is_(None), Opportunity.normalized_title == row.normalized_source_title)).all()
    return [master_id for master_id in candidates if not _other_furas_lot(db, source, master_id, oid)]


def same_title_within_batch(entries: list[dict], source) -> list[dict]:
    """Non-Furas sources only: CREATE rows that share a normalized title inside the same batch become REVIEW.

    Furas rows are exempt: the Furas identity rule (a different OBJECTID is a different opportunity) applies.
    """
    if source.source_key == "furas":
        return entries
    seen: dict[str, list[dict]] = defaultdict(list)
    for entry in entries:
        if entry["outcome"] == CREATE and entry.get("title_norm"):
            seen[entry["title_norm"]].append(entry)
    for group in seen.values():
        if len(group) > 1:
            batch_ids = ", ".join(str(e["source_record_id"]) for e in group)
            for entry in group:
                entry.update(outcome=REVIEW, reason="SAME_NORMALIZED_TITLE_WITHIN_BATCH", evidence="batch rows: " + batch_ids)
    return entries


def unpromoted_rows_query(source):
    """The candidate query promote-furas starts from: Furas rows of this source that have no Master yet."""
    return select(SourceOpportunity).where(SourceOpportunity.source_id == source.id,
                                           SourceOpportunity.master_opportunity_id.is_(None)).order_by(SourceOpportunity.id)


def pending_promotion_count(db, source) -> int:
    """Admin indicator "<n> بانتظار الترحيل": the promotion candidate query restricted to the Al-Ahsa CITY_ID scope.

    No network call, so the live public-listing check of the command is not repeated here: the count is an upper
    bound of what a dry-run selects (the dry-run still decides CREATE / LINK / REVIEW / BLOCKED)."""
    return sum(1 for row in db.scalars(unpromoted_rows_query(source)).all()
               if str(_attributes(row).get("CITY_ID") or "").strip() in FurasAdapter.ahsa_city_ids)


def classify(db, source, public_ids: set[int], approved_links: dict[int, int] | None = None) -> list[dict]:
    """Read-only plan: one entry per public-listing Furas row that has no Master.

    approved_links maps source_record_id -> master_id for links the owner approved after reviewing the evidence.
    Such a row becomes LINK with evidence OWNER_APPROVED_LINK, and only if the master exists and the gates pass.
    """
    approved_links = approved_links or {}
    rows = db.scalars(unpromoted_rows_query(source)).all()
    plan = []
    for row in rows:
        oid = _attributes(row).get("OBJECTID")
        try:
            oid = int(oid) if oid is not None else None
        except (TypeError, ValueError):
            oid = None
        if oid is None or oid not in public_ids:
            continue
        entry = {"source_record_id": row.id, "source_opportunity_id": row.source_opportunity_id,
                 "objectid": oid, "title": row.source_title or "", "outcome": None, "reason": "",
                 "evidence": "", "master_ids": [], "title_norm": row.normalized_source_title or ""}
        raw, blocked = _gate(db, source, row)
        if blocked:
            entry.update(outcome=BLOCKED, reason=blocked)
            plan.append(entry)
            continue
        if row.id in approved_links:
            master_id = approved_links[row.id]
            if db.get(Opportunity, master_id) is None:
                entry.update(outcome=BLOCKED, reason="APPROVED_LINK_MASTER_MISSING")
            else:
                entry.update(outcome=LINK, master_ids=[master_id], evidence="OWNER_APPROVED_LINK",
                             reason="OWNER_DECISION_AFTER_REVIEW")
            plan.append(entry)
            continue
        targets = _exact_link_targets(db, source, row, oid)
        uncertain = {m: kind for m, kind in targets.items() if kind == "SAME_REFERENCE_OTHER_FURAS_LOT"}
        if len(targets) == 1 and not uncertain:
            (master_id, evidence), = targets.items()
            entry.update(outcome=LINK, master_ids=[master_id], evidence=evidence, reason="EXACT_EVIDENCE")
        elif targets:
            entry.update(outcome=REVIEW, master_ids=sorted(targets), evidence="; ".join(sorted(set(targets.values()))),
                         reason="REFERENCE_SHARED_WITH_ANOTHER_FURAS_LOT" if len(targets) == 1
                         else "EXACT_EVIDENCE_NAMES_SEVERAL_MASTERS")
        else:
            same_title = _same_title_masters(db, source, row, oid)
            candidates = _cross_source_candidates(db, source, row)
            certain = {m: f for m, f in candidates.items()
                       if f["auto_merge_safe"] and f["current_duplicate_score"] >= CERTAIN_SCORE}
            evidence = "; ".join(_candidate_evidence(m, f) for m, f in sorted(candidates.items()))
            if same_title:
                entry.update(outcome=REVIEW, master_ids=sorted(set(same_title) | set(candidates)),
                             reason="SAME_NORMALIZED_TITLE_WITHOUT_EXACT_EVIDENCE",
                             evidence=("same normalized title as masters " + ", ".join(map(str, sorted(same_title)))
                                       + ("; " + evidence if evidence else "")))
            elif len(candidates) == 1 and len(certain) == 1:
                (master_id, _features), = certain.items()
                entry.update(outcome=LINK, master_ids=[master_id], reason="CERTAIN_CROSS_SOURCE_MATCH",
                             evidence=evidence)
            elif candidates:
                entry.update(outcome=REVIEW, master_ids=sorted(candidates), reason="CROSS_SOURCE_CANDIDATE",
                             evidence=evidence)
            else:
                entry.update(outcome=CREATE, reason="NO_REFERENCE_TITLE_OR_CANDIDATE_MATCH")
        plan.append(entry)
    plan = same_title_within_batch(plan, source)
    for entry in plan:
        entry["verdict"] = VERDICTS[entry["outcome"]]
    return plan


def summarize(plan: list[dict]) -> dict:
    counts = {outcome: 0 for outcome in OUTCOMES}
    for entry in plan:
        counts[entry["outcome"]] += 1
    return counts


def apply(db, source, public_ids: set[int], *, now=None, actor: str = ACTOR, extra: dict | None = None,
          details: list | None = None, plan: list[dict] | None = None) -> dict:
    """Gated run: CREATE (NEW), LINK (certain match) and REVIEW (possible duplicate) rows, one AuditEvent each.

    Re-classifies first unless a freshly computed plan is passed; idempotent (linked rows are skipped, an existing
    review item is not written twice). BLOCKED rows are never written. details, when given, collects what was done.
    """
    from .service import _safe_record  # validated record path; imported here to avoid a cycle
    now = now or datetime.now(timezone.utc)
    done = {CREATE: 0, LINK: 0, REVIEW: 0, BLOCKED: 0}
    for entry in (plan if plan is not None else classify(db, source, public_ids)):
        row = db.get(SourceOpportunity, entry["source_record_id"])
        if row is None or row.master_opportunity_id is not None:
            continue
        outcome = entry["outcome"]
        if outcome == CREATE:
            raw, _blocked = _gate(db, source, row)
            _safe_record(db, source, raw, defaultdict(int), allow_master_creation=True, match_existing=False)
            new_master = db.scalar(select(SourceOpportunity.master_opportunity_id).where(SourceOpportunity.id == row.id))
            entry["master_ids"] = [new_master] if new_master else []
        elif outcome == LINK:
            row.master_opportunity_id = entry["master_ids"][0]
        elif outcome == REVIEW:
            existing = db.scalar(select(QualificationReview.id).where(
                QualificationReview.source_id == source.id, QualificationReview.external_id == row.source_opportunity_id))
            if existing is not None:
                continue                    # the review item already exists: nothing new to record
            db.add(QualificationReview(source_id=source.id, source_record_id=row.id,
                                       external_id=row.source_opportunity_id, title=row.source_title or "",
                                       source_url=(row.source_url or "")[:1200], proposed_type=REVIEW_PROPOSED_TYPE,
                                       reason=entry["reason"] + ": " + ", ".join(str(m) for m in entry["master_ids"]),
                                       status="PENDING", created_at=now))
        else:
            continue
        audit(db, "FURAS_PROMOTION_" + outcome, None, "source_opportunity", str(row.id), before=None,
              after={"outcome": outcome, "verdict": VERDICTS[outcome], "master_ids": entry["master_ids"]},
              metadata={"actor": actor, "reason": entry["reason"], "evidence": entry["evidence"],
                        "objectid": entry["objectid"], "applied_at": now.isoformat(), **(extra or {})})
        done[outcome] += 1
        if details is not None:
            details.append({"source_record_id": row.id, "source_opportunity_id": row.source_opportunity_id,
                            "objectid": entry["objectid"], "outcome": outcome, "master_ids": entry["master_ids"]})
    from .authority_sector import classify_all as classify_authority_sectors
    classify_authority_sectors(db, now=now)   # authority sector for new Masters; outcome counts stay unchanged
    db.flush()
    return done


AUTO_PROMOTION_FLAG = "FURAS_AUTO_PROMOTION_ENABLED"   # OFF-only override: "false" turns promotion off; it never turns gated mode on


def auto_promotion_enabled(environ=None) -> bool:
    """False only when FURAS_AUTO_PROMOTION_ENABLED is explicitly switched off. The gate itself is decided by auto_promotion_mode()."""
    import os
    value = (os.environ if environ is None else environ).get(AUTO_PROMOTION_FLAG, "true")
    return str(value).strip().casefold() not in {"0", "false", "no", "off"}


class PromotionRefused(RuntimeError):
    """The apply was refused; nothing was written."""


def _plan_key(plan: list[dict]) -> set[tuple]:
    return {(e["source_record_id"], e["outcome"], tuple(e.get("master_ids") or ())) for e in plan if e["outcome"] != BLOCKED}


def apply_gated(db, source, public_ids: set[int], planned: list[dict], *, backup_id: str, now=None) -> dict:
    """Manual --apply: the dry-run plan through the duplicate gate (create NEW, link certain, queue possible).

    Refuses (and rolls back) unless the live classification still gives exactly the dry run's outcome per row."""
    if not backup_id or not backup_id.strip():
        raise PromotionRefused("a backup id is required")
    now = now or datetime.now(timezone.utc)
    fresh = classify(db, source, public_ids)
    if _plan_key(fresh) != _plan_key(planned):
        db.rollback()
        raise PromotionRefused("the database or the public listing changed since the dry run; re-run the dry run")
    details: list[dict] = []
    counts = apply(db, source, public_ids, now=now, extra={"backup_id": backup_id}, details=details, plan=fresh)
    for item in details:
        if item["outcome"] == CREATE and not item["master_ids"]:
            db.rollback()
            raise PromotionRefused(f"record {item['source_record_id']} was not linked to a new master; rolled back")
    db.commit()
    return {"counts": counts, "details": details, "backup_id": backup_id,
            "created": [{"source_record_id": d["source_record_id"], "source_opportunity_id": d["source_opportunity_id"],
                         "objectid": d["objectid"], "master_id": d["master_ids"][0]}
                        for d in details if d["outcome"] == CREATE],
            "linked": [{"source_record_id": d["source_record_id"], "source_opportunity_id": d["source_opportunity_id"],
                        "objectid": d["objectid"], "master_id": d["master_ids"][0]}
                       for d in details if d["outcome"] == LINK]}


def auto_promotion_mode() -> str:
    """FURAS_AUTO_PROMOTION: gated (default) or off. FURAS_AUTO_PROMOTION_ENABLED=false also means off.
    Anything else means gated, the safe documented default. Duplicates are never created in either mode."""
    if not auto_promotion_enabled():
        return "off"
    value = (os.environ.get("FURAS_AUTO_PROMOTION") or "gated").strip().lower()
    return value if value in AUTO_MODES else "gated"


def public_ids_from_checkpoint(checkpoint: dict | None) -> set[int]:
    """The sync's own public listing: its immutable membership snapshot minus the members that vanished during it."""
    checkpoint = checkpoint or {}
    snapshot = checkpoint.get("snapshot_object_ids")
    if not isinstance(snapshot, list):
        return set()
    missing = {str(v) for v in checkpoint.get("missing_object_ids") or []}
    found = set()
    for value in snapshot:
        if str(value) in missing:
            continue
        try:
            found.add(int(value))
        except (TypeError, ValueError):
            continue
    return found


def auto_promote_after_sync(db, source, job, checkpoint: dict | None, *, now=None) -> dict:
    """After a SUCCESSFUL, COMPLETE Furas sync: the gated promotion of its Al-Ahsa rows. Anything else does nothing.

    Uses the sync's own listing (no network call). Runs inside the sync's transaction; the caller commits."""
    mode = auto_promotion_mode()
    if mode == "off":
        return {"mode": mode, "ran": False, "reason": "FURAS_AUTO_PROMOTION=off"}
    if source is None or source.source_key != "furas" or job is None or job.status != "SUCCESS" or job.pagination_complete is not True:
        return {"mode": mode, "ran": False, "reason": "not a successful complete Furas sync"}
    public_ids = public_ids_from_checkpoint(checkpoint)
    if not public_ids:
        return {"mode": mode, "ran": False, "reason": "no listing membership in the sync checkpoint"}
    details: list[dict] = []
    counts = apply(db, source, public_ids, now=now, actor=AUTO_ACTOR, extra={"sync_job_id": job.id}, details=details)
    return {"mode": mode, "ran": True, **counts}


def apply_creates(db, source, public_ids: set[int], planned: list[dict], *, backup_id: str, now=None) -> dict:
    """Owner-approved CREATE-only run. Only the CREATE rows of the dry-run plan are applied.

    Refuses (and rolls back) unless the live classification still has exactly the same CREATE rows as the
    dry run, so a run never acts on a stale plan. LINK and REVIEW rows are never written here.
    """
    from .service import _safe_record  # validated record path; imported here to avoid a cycle
    if not backup_id or not backup_id.strip():
        raise PromotionRefused("a backup id is required")
    now = now or datetime.now(timezone.utc)
    wanted = {(e["source_record_id"], e["objectid"]) for e in planned if e["outcome"] == CREATE}
    fresh = classify(db, source, public_ids)
    if {(e["source_record_id"], e["objectid"]) for e in fresh if e["outcome"] == CREATE} != wanted:
        db.rollback()
        raise PromotionRefused("the database or the public listing changed since the dry run; re-run the dry run")
    created = []
    for entry in fresh:
        if entry["outcome"] != CREATE:
            continue
        row = db.get(SourceOpportunity, entry["source_record_id"])
        raw, blocked = _gate(db, source, row)
        if blocked:
            db.rollback()
            raise PromotionRefused(f"record {row.id} is now blocked: {blocked}")
        _safe_record(db, source, raw, defaultdict(int), allow_master_creation=True, match_existing=False)
        master_id = db.scalar(select(SourceOpportunity.master_opportunity_id).where(SourceOpportunity.id == row.id))
        if master_id is None:
            db.rollback()
            raise PromotionRefused(f"record {row.id} was not linked to a new master; rolled back")
        audit(db, "FURAS_PROMOTION_CREATE", None, "source_opportunity", str(row.id), before=None,
              after={"outcome": CREATE, "master_ids": [master_id]},
              metadata={"actor": ACTOR, "reason": entry["reason"], "evidence": entry["evidence"],
                        "objectid": entry["objectid"], "backup_id": backup_id, "applied_at": now.isoformat()})
        created.append({"source_record_id": row.id, "source_opportunity_id": row.source_opportunity_id,
                        "objectid": entry["objectid"], "master_id": master_id})
    from .authority_sector import classify_all as classify_authority_sectors
    classify_authority_sectors(db, now=now)   # authority sector for new Masters; outcome counts stay unchanged
    db.commit()
    return {"created": created, "backup_id": backup_id}


def apply_links(db, source, public_ids: set[int], planned: list[dict], *, backup_id: str, now=None) -> dict:
    """Owner-approved LINK-only run: sets master_opportunity_id on the LINK rows of the dry-run plan.

    Refuses (and rolls back) unless the live classification has exactly the same LINK rows. CREATE and REVIEW rows
    are never written here.
    """
    if not backup_id or not backup_id.strip():
        raise PromotionRefused("a backup id is required")
    now = now or datetime.now(timezone.utc)
    approved = {e["source_record_id"]: e["master_ids"][0] for e in planned if e["outcome"] == LINK}
    fresh = classify(db, source, public_ids, approved_links=approved)
    wanted = {(e["source_record_id"], e["master_ids"][0]) for e in planned if e["outcome"] == LINK}
    got = {(e["source_record_id"], e["master_ids"][0]) for e in fresh if e["outcome"] == LINK}
    if got != wanted:
        db.rollback()
        raise PromotionRefused("the LINK rows differ from the dry run; re-run the dry run")
    linked = []
    for entry in fresh:
        if entry["outcome"] != LINK:
            continue
        row = db.get(SourceOpportunity, entry["source_record_id"])
        if row.master_opportunity_id is not None:
            db.rollback()
            raise PromotionRefused(f"record {row.id} is already linked; rolled back")
        row.master_opportunity_id = entry["master_ids"][0]
        audit(db, "FURAS_PROMOTION_LINK", None, "source_opportunity", str(row.id), before=None,
              after={"outcome": LINK, "master_ids": entry["master_ids"]},
              metadata={"actor": ACTOR, "reason": entry["reason"], "evidence": entry["evidence"],
                        "objectid": entry["objectid"], "backup_id": backup_id, "applied_at": now.isoformat()})
        linked.append({"source_record_id": row.id, "source_opportunity_id": row.source_opportunity_id,
                       "objectid": entry["objectid"], "master_id": entry["master_ids"][0]})
    db.flush()
    db.commit()
    return {"linked": linked, "backup_id": backup_id}


def revert_links_file(result: dict) -> dict:
    """Undo for a LINK run: clear the master link on each linked source record."""
    return {"clear_master_link": [{"source_record_id": x["source_record_id"], "was_master_id": None,
                                    "linked_to": x["master_id"]} for x in result["linked"]],
            "backup_id": result["backup_id"]}


def revert_file(result: dict) -> dict:
    """What a revert would have to undo: the created Masters and the record links that point at them."""
    return {"created_masters": [c["master_id"] for c in result["created"]],
            "source_links": [{"source_record_id": c["source_record_id"], "master_id": c["master_id"]}
                             for c in result["created"]],
            "backup_id": result["backup_id"]}


def write_plan_xlsx(plan: list[dict], path: Path) -> Path:
    """Arabic, right-to-left workbook of the dry-run plan (one row per Furas record)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    labels = {CREATE: "إنشاء سجل جديد", LINK: "ربط بسجل موجود", REVIEW: "مراجعة", BLOCKED: "محجوب بالبوابة"}
    book = Workbook()
    sheet = book.active
    sheet.title = "خطة الترقية"
    sheet.sheet_view.rightToLeft = True
    headers = ["معرف فرص", "رقم الكائن", "العنوان", "النتيجة", "السبب", "الدليل", "السجل الموجود", "معرف السجل المصدر",
               "الحكم"]
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
    for entry in sorted(plan, key=lambda item: (item["outcome"], item["source_opportunity_id"])):
        sheet.append([entry["source_opportunity_id"], entry["objectid"], entry["title"], labels[entry["outcome"]],
                      entry["reason"], entry["evidence"], ", ".join(str(m) for m in entry["master_ids"]),
                      entry["source_record_id"], entry.get("verdict") or VERDICTS[entry["outcome"]]])
    for column, width in zip("ABCDEFGHI", (26, 14, 60, 22, 40, 60, 18, 18, 20)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    summary = book.create_sheet("الملخص")
    summary.sheet_view.rightToLeft = True
    summary.append(["النتيجة", "العدد"])
    for outcome, count in summarize(plan).items():
        summary.append([labels[outcome], count])
    summary.column_dimensions["A"].width = 24
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return path


def plan_json(plan: list[dict]) -> str:
    return json.dumps({"counts": summarize(plan), "rows": plan}, ensure_ascii=False, indent=1, default=str)


def main(argv=None) -> int:
    """Dry run writes files only. --apply runs an earlier dry-run plan through the duplicate gate, after a backup:
    NEW rows become Masters, certain matches are linked, possible duplicates go to review."""
    from .database import SessionLocal
    parser = argparse.ArgumentParser(prog="python -m app.furas_promotion")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--apply-links", action="store_true")
    parser.add_argument("--out", required=True, help="directory outside the repository for plan/revert files")
    parser.add_argument("--plan", help="plan.json from the dry run (apply)")
    parser.add_argument("--backup-id", help="backup taken before the apply (apply)")
    parser.add_argument("--approve-link", action="append", default=[],
                        help="RECORD:MASTER, an owner-approved link (dry run only)")
    parser.add_argument("--public-ids-file", help="optional JSON list of public OBJECTIDs (default: live listing query)")
    args = parser.parse_args(argv)
    if args.public_ids_file:
        public_ids = {int(v) for v in json.loads(Path(args.public_ids_file).read_text(encoding="utf-8"))}
    else:
        public_ids = public_objectids()
    out = Path(args.out)
    if args.apply_links:
        if not (args.plan and args.backup_id):
            raise SystemExit("--apply-links needs --plan and --backup-id")
        planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))["rows"]
        with SessionLocal() as db:
            source = db.scalar(select(Source).where(Source.source_key == "furas"))
            result = apply_links(db, source, public_ids, planned, backup_id=args.backup_id)
        out.mkdir(parents=True, exist_ok=True)
        (out / "revert.json").write_text(json.dumps(revert_links_file(result), ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"linked": len(result["linked"]), "backup_id": args.backup_id,
                          "revert": str(out / "revert.json")}, ensure_ascii=False))
        return 0
    if args.apply:
        if not (args.plan and args.backup_id):
            raise SystemExit("--apply needs --plan and --backup-id")
        planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))["rows"]
        with SessionLocal() as db:
            source = db.scalar(select(Source).where(Source.source_key == "furas"))
            result = apply_gated(db, source, public_ids, planned, backup_id=args.backup_id)
        out.mkdir(parents=True, exist_ok=True)
        revert = {**revert_file(result), **revert_links_file(result),
                  "review_items_opened": [d["source_record_id"] for d in result["details"] if d["outcome"] == REVIEW]}
        (out / "revert.json").write_text(json.dumps(revert, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"created": result["counts"][CREATE], "linked": result["counts"][LINK],
                          "review_items_opened": result["counts"][REVIEW], "backup_id": args.backup_id,
                          "revert": str(out / "revert.json")}, ensure_ascii=False))
        return 0
    approved = {}
    for pair in args.approve_link:
        record_id, master_id = (int(x) for x in pair.split(":"))
        approved[record_id] = master_id
    with SessionLocal() as db:
        source = db.scalar(select(Source).where(Source.source_key == "furas"))
        plan = classify(db, source, public_ids, approved_links=approved)
        db.rollback()                       # dry run: nothing is written
    write_plan_xlsx(plan, out / "plan.xlsx")
    (out / "plan.json").write_text(plan_json(plan), encoding="utf-8")
    print(json.dumps({"public_objectids": len(public_ids), "rows": len(plan), "counts": summarize(plan),
                      "plan_xlsx": str(out / "plan.xlsx")}, ensure_ascii=False))
    for entry in plan:
        print(json.dumps({"source_record_id": entry["source_record_id"], "objectid": entry["objectid"],
                          "verdict": entry["verdict"], "outcome": entry["outcome"], "reason": entry["reason"],
                          "master_ids": entry["master_ids"], "evidence": entry["evidence"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
