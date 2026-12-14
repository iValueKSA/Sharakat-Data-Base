"""Governed Furas promotion: public-listing Furas source rows that have no Master yet.

Rows reach this step only because the checkpoint capture stored them with
allow_master_creation=False. Promotion decides, per row, one of four outcomes:

- CREATE  no exact evidence links the row to a Master and no Master has the same
          normalized title -> a new Master through the validated record path
          (_safe_record with match_existing=False, so no fuzzy matching runs).
- LINK    exact evidence names exactly one Master: the same Furas OBJECTID on a
          linked record, the same normalized official reference on a Master from
          another source, or an active approved alias.
- REVIEW  exact evidence names several Masters, or the normalized title equals an
          existing Master without exact evidence (for example a re-tender series).
          A review item is written; the platform never guesses.
- BLOCKED a gate refused the row: identity quarantine, alias lookup-only,
          outside the Al-Ahsa CITY_ID scope, or unusable raw data.

Classification is read-only. apply() recomputes the classification before it writes,
so a run never acts on a stale plan. Nothing here is exposed as a real run until the
owner approves it after a backup.
"""
from __future__ import annotations

import argparse
import json
import urllib.parse
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from .adapters import FurasAdapter, furas_raw_from_feature
from .furas_identity_quarantine import resolve_or_quarantine_furas_national
from .furas_listing import PROXY, FurasLookupError, _get_json, layer_url
from .models import Opportunity, QualificationReview, Source, SourceIdentityAlias, SourceOpportunity
from .normalization import normalize_arabic
from .security import audit
from .source_identity_aliases import resolve_source_identity
from .status_lifecycle import local_today

ACTOR = "system:furas-promotion"
CREATE, LINK, REVIEW, BLOCKED = "CREATE", "LINK", "REVIEW", "BLOCKED"
OUTCOMES = (CREATE, LINK, REVIEW, BLOCKED)
REVIEW_PROPOSED_TYPE = "FURAS_PROMOTION_MATCH_REVIEW"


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
    alias = db.scalar(select(SourceIdentityAlias).where(
        SourceIdentityAlias.source_id == source.id, SourceIdentityAlias.alias_provider_id == row.source_opportunity_id,
        SourceIdentityAlias.status == "ACTIVE"))
    if alias is not None and alias.target_source_opportunity_id:
        target = db.get(SourceOpportunity, alias.target_source_opportunity_id)
        if target is not None and target.master_opportunity_id:
            targets.setdefault(target.master_opportunity_id, "APPROVED_ALIAS")
    return targets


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
    matches = []
    for master_id in candidates:
        links = db.scalars(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master_id)).all()
        furas_only = bool(links) and all(link.source_id == source.id for link in links)
        if furas_only and oid is not None and all(str(_attributes(link).get("OBJECTID")) != str(oid) for link in links):
            continue
        matches.append(master_id)
    return matches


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


def classify(db, source, public_ids: set[int], approved_links: dict[int, int] | None = None) -> list[dict]:
    """Read-only plan: one entry per public-listing Furas row that has no Master.

    approved_links maps source_record_id -> master_id for links the owner approved after reviewing the evidence.
    Such a row becomes LINK with evidence OWNER_APPROVED_LINK, and only if the master exists and the gates pass.
    """
    approved_links = approved_links or {}
    rows = db.scalars(select(SourceOpportunity).where(
        SourceOpportunity.source_id == source.id, SourceOpportunity.master_opportunity_id.is_(None)).order_by(
        SourceOpportunity.id)).all()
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
        if len(targets) == 1:
            (master_id, evidence), = targets.items()
            entry.update(outcome=LINK, master_ids=[master_id], evidence=evidence, reason="EXACT_EVIDENCE")
        elif len(targets) > 1:
            entry.update(outcome=REVIEW, master_ids=sorted(targets), evidence="; ".join(sorted(set(targets.values()))),
                         reason="EXACT_EVIDENCE_NAMES_SEVERAL_MASTERS")
        else:
            same_title = _same_title_masters(db, source, row, oid)
            if same_title:
                entry.update(outcome=REVIEW, master_ids=sorted(same_title),
                             reason="SAME_NORMALIZED_TITLE_WITHOUT_EXACT_EVIDENCE")
            else:
                entry.update(outcome=CREATE, reason="NO_EXACT_EVIDENCE_NO_SAME_TITLE")
        plan.append(entry)
    return same_title_within_batch(plan, source)


def summarize(plan: list[dict]) -> dict:
    counts = {outcome: 0 for outcome in OUTCOMES}
    for entry in plan:
        counts[entry["outcome"]] += 1
    return counts


def apply(db, source, public_ids: set[int], *, now=None) -> dict:
    """Owner-approved real run. Re-classifies first; idempotent (linked rows are skipped)."""
    from .service import _safe_record  # validated record path; imported here to avoid a cycle
    now = now or datetime.now(timezone.utc)
    done = {CREATE: 0, LINK: 0, REVIEW: 0, BLOCKED: 0}
    for entry in classify(db, source, public_ids):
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
              after={"outcome": outcome, "master_ids": entry["master_ids"]},
              metadata={"actor": ACTOR, "reason": entry["reason"], "evidence": entry["evidence"],
                        "objectid": entry["objectid"], "applied_at": now.isoformat()})
        done[outcome] += 1
    from .authority_sector import classify_all as classify_authority_sectors
    classify_authority_sectors(db, now=now)   # authority sector for new Masters; outcome counts stay unchanged
    db.flush()
    return done


AUTO_PROMOTION_FLAG = "FURAS_AUTO_PROMOTION_ENABLED"


def auto_promotion_enabled(environ=None) -> bool:
    """On unless explicitly switched off (owner decision 2026-12-07: approve new Furas rows automatically)."""
    import os
    value = (os.environ if environ is None else environ).get(AUTO_PROMOTION_FLAG, "true")
    return str(value).strip().casefold() not in {"0", "false", "no", "off"}


def auto_promote(db, source, public_ids, *, now=None) -> dict:
    """Run apply() after a complete, successful Furas scan, inside a savepoint.

    public_ids is the scan's own membership snapshot, so no extra request is made. Duplicates are never created:
    exact evidence links the row to its existing Master, and an ambiguous match goes to the review queue.
    A failure here rolls back only the promotion; the sync result stands and the error is reported.
    """
    if not auto_promotion_enabled():
        return {"status": "DISABLED"}
    ids = {int(value) for value in public_ids}
    if not ids:
        return {"status": "SKIPPED_NO_SNAPSHOT"}
    savepoint = db.begin_nested()
    try:
        done = apply(db, source, ids, now=now)
        savepoint.commit()
        return {"status": "APPLIED", **done}
    except Exception as exc:  # the sync itself already succeeded; keep it
        savepoint.rollback()
        return {"status": "FAILED", "error": f"{type(exc).__name__}: {exc}"[:300]}


class PromotionRefused(RuntimeError):
    """The apply was refused; nothing was written."""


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
    headers = ["معرف فرص", "رقم الكائن", "العنوان", "النتيجة", "السبب", "الدليل", "السجل الموجود", "معرف السجل المصدر"]
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
    for entry in sorted(plan, key=lambda item: (item["outcome"], item["source_opportunity_id"])):
        sheet.append([entry["source_opportunity_id"], entry["objectid"], entry["title"], labels[entry["outcome"]],
                      entry["reason"], entry["evidence"], ", ".join(str(m) for m in entry["master_ids"]),
                      entry["source_record_id"]])
    for column, width in zip("ABCDEFGH", (26, 14, 60, 22, 40, 28, 18, 18)):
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
    """Dry run writes files only. --apply creates Masters for the CREATE rows of an earlier dry-run plan, after a backup."""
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
            result = apply_creates(db, source, public_ids, planned, backup_id=args.backup_id)
        out.mkdir(parents=True, exist_ok=True)
        (out / "revert.json").write_text(json.dumps(revert_file(result), ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"created": len(result["created"]), "backup_id": args.backup_id,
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
