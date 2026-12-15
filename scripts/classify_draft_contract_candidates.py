"""Classify staged draft-contract candidates as DRAFT_CONTRACT (2026-12-09). Dry-run by default.

The candidates were staged with the category UNKNOWN_DOCUMENT_TYPE because the engine's composite check
(CATEGORY_HINT_NOT_COMPOSITE) did not confirm the hint. The hint itself, HREF_FILENAME = DRAFT_CONTRACT, and the
page excerpt "مسودة العقد" say the file is a draft contract. This command records that classification through the
existing document-type mechanism (app/document_collection/publication.py DRAFT_CONTRACT).

Selection is BY CONDITION, never by id: PENDING candidates whose category is still UNKNOWN_DOCUMENT_TYPE, whose
evidence category_hint is DRAFT_CONTRACT and whose page excerpt names a draft contract.

What it does NOT do, on purpose:
  * it does not approve, publish, or change review_status or verification_status;
  * it does not remove any missing-evidence code: CATEGORY_HINT_NOT_COMPOSITE and DIRECT_DOWNLOAD_LISTING_REDIRECT
    stay on the candidate, and the publication gate G2 (CONTRACT_REQUIRES_DIRECT_DOWNLOAD,
    CONTRACT_TYPE_NOT_ROUTE_VERIFIED) still decides every publication, exactly as for any draft contract.
Each change writes one AuditEvent. Nothing is deleted. Idempotent: a classified candidate is no longer UNKNOWN.
Refuses while a sync or a document collection run is RUNNING.

  python scripts/classify_draft_contract_candidates.py            # dry-run (default)
  python scripts/classify_draft_contract_candidates.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.document_collection.publication import DRAFT_CONTRACT, HUMAN_APPROVAL, evaluate_candidate  # noqa: E402
from app.models import AuditEvent, DocumentCandidate, DocumentCollectionRun, SyncJob  # noqa: E402

RULE_VERSION = "classify-draft-contract-candidates-2026-12-09"
RULE_KEY = "DRAFT_CONTRACT_CATEGORY_FROM_COMPOSITE_HINT_AND_EXCERPT"
EVENT_TYPE = "DOCUMENT_CANDIDATE_CLASSIFIED_DRAFT_CONTRACT"
ACTOR = "SYSTEM:classify_draft_contract_candidates"
UNCLASSIFIED = "UNKNOWN_DOCUMENT_TYPE"
CONTRACT_PHRASE = "مسودة العقد"
BLOCKING_SYNC_STATES = ("RUNNING", "RETRYING")


class RunInProgress(RuntimeError):
    pass


def ensure_nothing_running(db) -> None:
    syncs = db.scalars(select(SyncJob.id).where(SyncJob.job_state.in_(BLOCKING_SYNC_STATES))).all()
    runs = db.scalars(select(DocumentCollectionRun.id).where(DocumentCollectionRun.status == "RUNNING")).all()
    if syncs or runs:
        raise RunInProgress(f"Refused: sync jobs {sorted(syncs)} or document collection runs {sorted(runs)} in progress.")


def is_draft_contract(candidate: DocumentCandidate) -> bool:
    evidence = candidate.evidence_json if isinstance(candidate.evidence_json, dict) else {}
    return (candidate.review_status == "PENDING" and candidate.document_category == UNCLASSIFIED
            and evidence.get("category_hint") == DRAFT_CONTRACT
            and CONTRACT_PHRASE in (evidence.get("page_excerpt") or ""))


def classify(db) -> list[dict]:
    plan = []
    for candidate in db.scalars(select(DocumentCandidate).order_by(DocumentCandidate.id)).all():
        if not is_draft_contract(candidate):
            continue
        # The gate decides on the CLASSIFIED state, so evaluate that state in memory, then restore the original
        # values at once: the plan must still see the candidate as unclassified when it is applied.
        original = (candidate.document_category, candidate.document_type)
        try:
            candidate.document_category = DRAFT_CONTRACT
            candidate.document_type = DRAFT_CONTRACT
            with db.no_autoflush:          # the in-memory change must never be written by a read or a dry run
                result = evaluate_candidate(db, candidate, None, mode=HUMAN_APPROVAL)
        finally:
            candidate.document_category, candidate.document_type = original
        plan.append({"candidate_id": candidate.id, "opportunity_id": candidate.opportunity_id,
                     "source_opportunity_id": candidate.source_opportunity_id,
                     "before_category": candidate.document_category, "after_category": DRAFT_CONTRACT,
                     "gate_reasons": sorted(set(result.reasons)), "gate_level": result.level})
    return plan


def apply_plan(db, plan: list[dict], now: datetime | None = None) -> int:
    moment = now or datetime.now(timezone.utc)
    changed = 0
    for item in plan:
        candidate = db.get(DocumentCandidate, item["candidate_id"])
        if candidate is None or not is_draft_contract(candidate):
            continue                                              # idempotent: classified since the dry run
        before = {"document_category": candidate.document_category, "document_type": candidate.document_type,
                  "review_status": candidate.review_status, "verification_status": candidate.verification_status}
        candidate.document_category = DRAFT_CONTRACT
        candidate.document_type = DRAFT_CONTRACT
        db.add(AuditEvent(user_id=None, event_type=EVENT_TYPE, entity_type="document_candidate",
                          entity_id=str(candidate.id), before_json=before,
                          after_json={"document_category": DRAFT_CONTRACT, "document_type": DRAFT_CONTRACT,
                                      "review_status": candidate.review_status,
                                      "verification_status": candidate.verification_status,
                                      "missing_evidence_kept": list(candidate.missing_evidence_json or []),
                                      "gate_reasons_now": item["gate_reasons"]},
                          request_metadata={"actor": ACTOR, "actor_role": "system", "human_decision": False,
                                            "decision_kind": "CLASSIFICATION", "rule": RULE_KEY,
                                            "rule_version": RULE_VERSION}, created_at=moment))
        changed += 1
    db.flush()
    return changed


def counts(db) -> dict:
    rows = db.scalars(select(DocumentCandidate)).all()
    return {"candidates": len(rows), "draft_contract_category": sum(1 for r in rows if r.document_category == DRAFT_CONTRACT),
            "unclassified": sum(1 for r in rows if r.document_category == UNCLASSIFIED)}


def run(*, apply: bool, session_factory=None) -> dict:
    from app.database import SessionLocal
    factory = session_factory or SessionLocal
    with factory() as db:
        ensure_nothing_running(db)
        plan = classify(db)
        result = {"mode": "apply" if apply else "dry-run", "rule_version": RULE_VERSION, "selected": len(plan),
                  "gate_reasons": dict(Counter(reason for item in plan for reason in item["gate_reasons"])),
                  "items": plan, "counts_before": counts(db)}
        if apply and plan:
            ensure_nothing_running(db)
            result["applied"] = apply_plan(db, plan)
            db.commit()
            result["counts_after"] = counts(db)
        else:
            db.rollback()
            result["applied"] = 0
    return result


def main_cli(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="plan only (default)")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--output", help="also write the full result as JSON to this path")
    args = parser.parse_args(argv)
    try:
        result = run(apply=args.apply)
    except RunInProgress as exc:
        raise SystemExit(str(exc))
    print(f"mode={result['mode']} selected={result['selected']} applied={result['applied']}")
    print(f"gate_reasons_today={result['gate_reasons']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"counts_before={result['counts_before']}")
    if "counts_after" in result:
        print(f"counts_after={result['counts_after']}")
    return result


if __name__ == "__main__":
    main_cli()
