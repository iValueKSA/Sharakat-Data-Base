"""Strict-gated automatic booklet publication, review routing and reversible unpublish.

A candidate auto-publishes only when ALL gates pass:
  G1 SOURCE_RECORD   exact recognized SourceOpportunity, identity resolves EXACT (not
                     quarantined), current non-merged Master, no Master create/merge/reassign
  G2 BOOKLET_TYPE    booklet category proven by structured source evidence (field, label or
                     section), never by a title or filename alone
  G3 URL             HTTPS, exact approved official host, no credentials/secrets, every
                     redirect on the allowlist, official page matches the stored record
  G4 ACCESS          investor access level verified with persisted evidence
  G5 RIGHTS          linking allowed and the Documents MVP publication gate passes
  G6 DEDUPE          no published/revoked booklet for this record or identity, no competing
                     candidate; never creates a second record, never touches a published one
  G7 POLICY          flag on, source allowlisted, run cap not exceeded
Anything else stays PENDING in the review queue with machine-readable reason codes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

from sqlalchemy import select

from ..database import SessionLocal
from ..documents import DocumentCandidateError, _host, is_official_http_url, official_source_page, validate_document_candidate
from ..models import (AuditEvent, DocumentCandidate, DocumentVerificationEvent, Opportunity,
                      OpportunityDocument, OpportunityDocumentVerification, Source, SourceOpportunity)
from . import ENGINE_VERSION
from .access import DIRECT_DOWNLOAD, derive_investor_access_level, direct_download_evidence, publishable_price
from .config import AutoPublishPolicy, auto_publish_policy
from .registry import adapter_for

SYSTEM_ACTOR = "system:document-auto-publisher"
BOOKLET = "TERMS_AND_CONDITIONS_BOOKLET"
DRAFT_CONTRACT = "DRAFT_CONTRACT"
AUTO_CATEGORIES = (BOOKLET, DRAFT_CONTRACT)
STRUCTURAL_TYPE_EVIDENCE_PREFIXES = ("SOURCE_FIELD:", "PAGE_SECTION:", "PAGE_LABEL:")
GATES = ("G1_SOURCE_RECORD", "G2_BOOKLET_TYPE", "G3_URL", "G4_ACCESS", "G5_RIGHTS", "G6_DEDUPE", "G7_POLICY")

# Every reason code a candidate can be routed to review with.
REASON_CODES = {
    "SOURCE_RECORD_MISSING", "SOURCE_NOT_RECOGNIZED", "SOURCE_NAMESPACE_MISMATCH", "PROVIDER_ID_MISMATCH",
    "SOURCE_IDENTITY_UNRESOLVED_OR_QUARANTINED", "MASTER_MISSING_OR_MERGED", "MASTER_ASSOCIATION_MISMATCH",
    "NOT_OPPORTUNITY_SCOPED",
    "NOT_A_BOOKLET", "BOOKLET_TYPE_NOT_STRUCTURALLY_VERIFIED", "BOOKLET_LINK_NOT_IN_BOOKLET_SECTION",
    "URL_MISSING", "URL_NOT_HTTPS", "URL_UNSAFE", "URL_HOST_NOT_ALLOWLISTED", "REDIRECT_OUTSIDE_ALLOWLIST",
    "OFFICIAL_PAGE_MISMATCH",
    "CANDIDATE_NOT_READY", "TEMPORARILY_UNREACHABLE", "NOT_VERIFIED", "ACCESS_LEVEL_UNVERIFIED",
    "ACCESS_LOGIN_REQUIRED", "ACCESS_RESTRICTED", "DIRECT_DOWNLOAD_EVIDENCE_INCOMPLETE",
    "DIRECT_DOWNLOAD_NOT_CONFIRMED", "DIRECT_DOWNLOAD_SIGNATURE_UNVERIFIED", "DIRECT_DOWNLOAD_CONTENT_TYPE_UNVERIFIED",
    "DIRECT_DOWNLOAD_FINAL_STATUS_UNVERIFIED", "DIRECT_DOWNLOAD_SIZE_UNKNOWN", "DIRECT_DOWNLOAD_NOT_HTTPS",
    "RIGHTS_NOT_LINK_ALLOWED", "MVP_PUBLICATION_GATE_BLOCKED",
    "ALREADY_REVIEWED", "ALREADY_PUBLISHED_FOR_SOURCE_RECORD", "DEDUPE_KEY_EXISTS", "DUPLICATE_BOOKLET_CANDIDATE",
    "AUTO_PUBLISH_DISABLED", "SOURCE_NOT_ALLOWLISTED", "RUN_CAP_REACHED",
    "PUBLISHED_DOCUMENT_CHANGED", "SUSPECTED_WITHDRAWN", "SUPERSEDED_BY_DIRECT_BOOKLET",
    "DIRECT_ROUTE_NOT_OPPORTUNITY_SCOPED", "PDF_FIRST_PAGE_CHECK_MISSING", "PDF_PHRASE_NOT_FOUND",
    "PDF_TEXT_NOT_EXTRACTABLE", "PDF_ENCRYPTED", "PDF_MALFORMED", "PDF_TOO_LARGE", "PDF_PARSE_TIMEOUT",
    "PDF_PARSER_UNAVAILABLE", "CONTRACT_REQUIRES_DIRECT_DOWNLOAD", "CONTRACT_TYPE_NOT_ROUTE_VERIFIED",
    "IDENTITY_MISMATCH_ON_REFRESH",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class RunBudget:
    """Per-run publication counter shared by every candidate in one run."""
    published: int = 0


@dataclass
class GateResult:
    passed: bool
    reasons: list[str]
    gates: dict[str, dict] = field(default_factory=dict)
    level: str | None = None
    price_status: str = "NO_PRICE"
    price_amount: object = None
    price_currency: str | None = None


def _add(gates: dict, gate: str, reasons: list[str], codes: list[str]) -> None:
    gates[gate] = {"passed": not codes, "reasons": codes}
    reasons.extend(code for code in codes if code not in reasons)


def _is_page_fallback(candidate: DocumentCandidate) -> bool:
    return bool((candidate.provenance_json or {}).get("page_fallback"))


def _structural_booklet_evidence(evidence: dict) -> list[str]:
    return [item for item in (evidence.get("booklet_type_evidence") or [])
            if isinstance(item, str) and item.startswith(STRUCTURAL_TYPE_EVIDENCE_PREFIXES)]


AUTOMATIC = "AUTOMATIC"
HUMAN_APPROVAL = "HUMAN_APPROVAL"


def evaluate_candidate(db, candidate: DocumentCandidate, policy: AutoPublishPolicy | None,
                       budget: RunBudget | None = None, *, mode: str = AUTOMATIC) -> GateResult:
    """Evaluate every gate (collecting all failures); performs no writes.

    mode=AUTOMATIC applies every gate. mode=HUMAN_APPROVAL (an explicit admin/analyst approval
    with a reason) applies the same content and safety gates G1-G6, but not the
    automatic-publication gates: G0 (the source disallows automatic publication) and G7 (kill
    switch, source allowlist, run cap).
    """
    reasons: list[str] = []
    gates: dict[str, dict] = {}
    evidence = candidate.evidence_json if isinstance(candidate.evidence_json, dict) else {}

    # G1 exact source record, recognized, not quarantined, exact non-merged Master.
    codes: list[str] = []
    record = db.get(SourceOpportunity, candidate.source_opportunity_id)
    source = db.get(Source, record.source_id) if record is not None else None
    master = None
    if record is None or source is None:
        codes.append("SOURCE_RECORD_MISSING")
    else:
        adapter = adapter_for(source.source_key)
        if adapter is None:
            codes.append("SOURCE_NOT_RECOGNIZED")
        if candidate.source_id != record.source_id:
            codes.append("SOURCE_NAMESPACE_MISMATCH")
        if candidate.provider_opportunity_id != record.source_opportunity_id:
            codes.append("PROVIDER_ID_MISMATCH")
        from ..source_identity_aliases import SourceIdentityAliasError, resolve_source_identity
        try:
            identity = resolve_source_identity(db, source, record.source_opportunity_id)
            if identity.status != "EXACT" or identity.record is None or identity.record.id != record.id:
                codes.append("SOURCE_IDENTITY_UNRESOLVED_OR_QUARANTINED")
        except SourceIdentityAliasError:
            codes.append("SOURCE_IDENTITY_UNRESOLVED_OR_QUARANTINED")
        master = db.get(Opportunity, record.master_opportunity_id) if record.master_opportunity_id is not None else None
        if master is None or master.merged_into_id is not None:
            codes.append("MASTER_MISSING_OR_MERGED")
        elif candidate.opportunity_id != master.id:
            codes.append("MASTER_ASSOCIATION_MISMATCH")
    if candidate.document_scope != "OPPORTUNITY":
        codes.append("NOT_OPPORTUNITY_SCOPED")
    _add(gates, "G1_SOURCE_RECORD", reasons, codes)

    # G0 a source adapter can rule out automatic publication outright (review only),
    # whatever the environment policy says.
    source_adapter = adapter_for(source.source_key) if source is not None else None
    if mode == AUTOMATIC and source_adapter is not None and not getattr(source_adapter, "auto_publication_allowed", True):
        _add(gates, "G0_SOURCE_AUTO_PUBLICATION", reasons, ["SOURCE_AUTO_PUBLICATION_DISABLED"])

    # G4 access level first: G2/G3 depend on whether the link is a direct file.
    codes = []
    level, level_reasons = derive_investor_access_level(candidate, evidence)
    if candidate.verification_status == "TEMPORARILY_UNREACHABLE":
        codes.append("TEMPORARILY_UNREACHABLE")
    elif candidate.verification_status != "READY_FOR_APPROVAL":
        codes.append("CANDIDATE_NOT_READY")
    if candidate.last_verified_at is None:
        codes.append("NOT_VERIFIED")
    codes.extend(level_reasons)
    if level is None and not level_reasons:
        codes.append("ACCESS_LEVEL_UNVERIFIED")

    # G2 booklet type from structured evidence.
    g2: list[str] = []
    if candidate.document_category == DRAFT_CONTRACT:
        if level != DIRECT_DOWNLOAD:
            g2.append("CONTRACT_REQUIRES_DIRECT_DOWNLOAD")
        if not evidence.get("contract_type_evidence"):
            g2.append("CONTRACT_TYPE_NOT_ROUTE_VERIFIED")
    elif candidate.document_category != BOOKLET:
        g2.append("NOT_A_BOOKLET")
    elif not _structural_booklet_evidence(evidence):
        g2.append("BOOKLET_TYPE_NOT_STRUCTURALLY_VERIFIED")
    _add(gates, "G2_BOOKLET_TYPE", reasons, g2)

    # G3 URL safety on the exact source host allowlist, redirects included.
    g3: list[str] = []
    url = candidate.url
    allowed = tuple(getattr(adapter_for(source.source_key), "allowed_hosts", ())) if source is not None else ()
    if not url:
        g3.append("URL_MISSING")
    else:
        parts = urlsplit(url)
        if parts.scheme.lower() != "https":
            g3.append("URL_NOT_HTTPS")
        if _host(url) is None:
            g3.append("URL_UNSAFE")
        host = (parts.hostname or "").rstrip(".").lower()
        if host not in {item.lower() for item in allowed}:
            g3.append("URL_HOST_NOT_ALLOWLISTED")
        if source is not None and record is not None and not is_official_http_url(
                url, [source.base_url, source.opportunities_url, record.source_url]):
            g3.append("URL_HOST_NOT_ALLOWLISTED")
    chains = list(evidence.get("redirect_chain") or []) + list((evidence.get("direct_link") or {}).get("redirect_chain") or [])
    if level == DIRECT_DOWNLOAD:
        chains.append((evidence.get("direct_link") or {}).get("final_url") or "")
    for hop in chains:
        hop_host = (urlsplit(hop).hostname or "").rstrip(".").lower() if hop else ""
        if hop and (hop_host not in {item.lower() for item in allowed} or not hop.lower().startswith("https://")):
            g3.append("REDIRECT_OUTSIDE_ALLOWLIST")
            break
    if record is not None and candidate.source_opportunity_url != official_source_page(source, record):
        g3.append("OFFICIAL_PAGE_MISMATCH")
    _add(gates, "G3_URL", reasons, list(dict.fromkeys(g3)))
    _add(gates, "G4_ACCESS", reasons, list(dict.fromkeys(codes)))

    # G5 rights / Documents MVP publication gate.
    g5: list[str] = []
    amount, currency, price_status = publishable_price(
        verified_amount=candidate.verified_amount, verified_currency=candidate.verified_currency,
        price_evidence=evidence.get("price"))
    if candidate.rights_status not in {"DIRECT_LINK_APPROVED", "SOURCE_PAGE_LINK_ONLY"}:
        g5.append("RIGHTS_NOT_LINK_ALLOWED")
    elif record is not None and source is not None and master is not None:
        try:
            validate_document_candidate({
                "source_opportunity_id": record.id, "source_id": source.id, "master_opportunity_id": master.id,
                "association_status": "EXACT_ASSOCIATION_VERIFIED", "document_category": candidate.document_category,
                "access_status": candidate.access_status, "rights_status": candidate.rights_status,
                "participation_requirement": candidate.participation_requirement, "url": candidate.url,
                "source_opportunity_url": candidate.source_opportunity_url, "official_purchase_url": None,
                "purchase_url_verified": None, "publication_status": "APPROVED",
                "authentication_required": candidate.authentication_required,
                "payment_required_for_document": candidate.payment_required_for_document,
                "link_verification_status": candidate.link_verification_status,
                "booklet_price_amount": amount, "currency": currency,
            }, record, source)
        except DocumentCandidateError:
            g5.append("MVP_PUBLICATION_GATE_BLOCKED")
    _add(gates, "G5_RIGHTS", reasons, g5)

    # G6 dedupe against published documents and competing candidates.
    g6: list[str] = []
    if candidate.review_status != "PENDING":
        g6.append("ALREADY_REVIEWED")
    if record is not None:
        published = db.execute(select(OpportunityDocument.id).where(
                OpportunityDocument.source_opportunity_id == record.id,
                OpportunityDocument.document_category == candidate.document_category,
                OpportunityDocument.publication_status == "APPROVED")).scalars().all()
        supersedes = evidence.get("supersedes_document_id")
        upgrade = (supersedes is not None and list(published) == [supersedes] and level == DIRECT_DOWNLOAD)
        if published and not upgrade:
            g6.append("ALREADY_PUBLISHED_FOR_SOURCE_RECORD")
        if db.scalar(select(OpportunityDocument.id).where(
                OpportunityDocument.source_opportunity_id == record.id,
                OpportunityDocument.deduplication_key == candidate.identity_key,
                OpportunityDocument.id != (supersedes or 0)).limit(1)) is not None:
            g6.append("DEDUPE_KEY_EXISTS")
        competitors = db.scalars(select(DocumentCandidate).where(
                DocumentCandidate.source_opportunity_id == record.id,
                DocumentCandidate.document_category == candidate.document_category,
                DocumentCandidate.review_status != "REJECTED",
                DocumentCandidate.identity_key != candidate.identity_key)).all()
        candidate_is_fallback = _is_page_fallback(candidate)
        for competitor in competitors:
            if candidate_is_fallback and level != DIRECT_DOWNLOAD and not _is_page_fallback(competitor):
                g6.append("SUPERSEDED_BY_DIRECT_BOOKLET")
            elif level == DIRECT_DOWNLOAD and _is_page_fallback(competitor):
                continue
            else:
                g6.append("DUPLICATE_BOOKLET_CANDIDATE")
                break
    _add(gates, "G6_DEDUPE", reasons, list(dict.fromkeys(g6)))

    # G7 policy: kill switch, allowlist, cap (automatic publication only).
    g7: list[str] = []
    if mode != AUTOMATIC:
        pass
    elif policy is None or not policy.enabled:
        g7.append("AUTO_PUBLISH_DISABLED")
    if mode == AUTOMATIC and (source is None or policy is None or not policy.source_allowed(source.source_key)):
        g7.append("SOURCE_NOT_ALLOWLISTED")
    if mode == AUTOMATIC and (budget.published if budget else 0) >= (policy.max_per_run if policy else 0):
        g7.append("RUN_CAP_REACHED")
    _add(gates, "G7_POLICY", reasons, g7)

    return GateResult(passed=not reasons, reasons=reasons, gates=gates, level=level, price_status=price_status,
                      price_amount=amount, price_currency=currency)


def _event(db, candidate: DocumentCandidate, event_type: str, outcome: str, evidence: dict) -> None:
    db.add(DocumentVerificationEvent(
        run_id=candidate.run_id, candidate_id=candidate.id, source_id=candidate.source_id,
        source_opportunity_id=candidate.source_opportunity_id, event_type=event_type, outcome=outcome,
        evidence_json=evidence, before_sha256=candidate.source_payload_sha256, after_sha256=candidate.source_payload_sha256,
        parser_version=candidate.parser_version, collector_version=ENGINE_VERSION, created_at=_utcnow()))


def _create_published_document(db, candidate: DocumentCandidate, result: GateResult, *, gate_summary: dict,
                               published_by: str, event_type: str, audit_event_type: str,
                               actor_id: int | None = None, extra_evidence: dict | None = None) -> OpportunityDocument:
    """Create exactly one published record from a candidate whose gates all passed (shared by the
    automatic and the human-approval paths)."""
    record = db.get(SourceOpportunity, candidate.source_opportunity_id)
    evidence = candidate.evidence_json if isinstance(candidate.evidence_json, dict) else {}
    _complete, _missing, facts = direct_download_evidence(evidence)
    is_direct = result.level == DIRECT_DOWNLOAD
    now = _utcnow()
    superseded = db.get(OpportunityDocument, evidence["supersedes_document_id"]) if evidence.get("supersedes_document_id") else None
    version = (superseded.document_version + 1) if superseded is not None else 1
    document = OpportunityDocument(
        opportunity_id=record.master_opportunity_id, source_id=record.source_id, source_opportunity_id=record.id,
        title=(candidate.original_title or "كراسة الشروط والمواصفات")[:500], url=candidate.url,
        document_type=candidate.document_type, document_category=candidate.document_category,
        first_seen_at=candidate.created_at or now,
        source_opportunity_url=official_source_page(db.get(Source, record.source_id), record), access_status=candidate.access_status,
        rights_status=candidate.rights_status, authentication_required=candidate.authentication_required,
        payment_required_for_document=candidate.payment_required_for_document,
        participation_requirement=candidate.participation_requirement,
        booklet_price_amount=result.price_amount, currency=result.price_currency,
        link_verification_status=candidate.link_verification_status, last_verified_at=candidate.last_verified_at,
        official_purchase_url=None, purchase_url_verified=None,
        source_provenance_json={
            "direct_download_status": "AVAILABLE_VERIFIED" if is_direct else "UNAVAILABLE",
            "source_candidate_id": candidate.id, "identity_key": candidate.identity_key,
            "source_payload_sha256": candidate.source_payload_sha256,
            "booklet_type_evidence": evidence.get("booklet_type_evidence") or [],
            "price_status": result.price_status,
            # Kept privately: never serialized to the public API.
            "raw_price": {"amount": str(candidate.raw_amount) if candidate.raw_amount is not None else None,
                          "currency": candidate.raw_currency},
            "parser_version": candidate.parser_version, "collector_version": candidate.collector_version},
        document_version=version, deduplication_key=candidate.identity_key, publication_status="APPROVED",
        investor_access_level=result.level, file_content_type=facts["content_type"] if is_direct else None,
        file_size_bytes=facts["file_size_bytes"] if is_direct else None, published_by=published_by,
        source_candidate_id=candidate.id, supersedes_document_id=evidence.get("supersedes_document_id"),
        created_at=now, updated_at=now)
    db.add(document)
    db.flush()
    db.add(OpportunityDocumentVerification(
        document_id=document.id, last_verified_at=candidate.last_verified_at, last_attempt_at=candidate.last_verified_at,
        last_verification_result="VERIFIED_AT_PUBLICATION", verification_state="ACTIVE",
        definitive_failure_count=0, last_observed_payload_sha256=candidate.source_payload_sha256, updated_at=now))
    candidate.review_status = "APPROVED"
    candidate.auto_publish_status = "PUBLISHED"
    candidate.review_reason_codes = []
    candidate.updated_at = now
    audit_evidence = {"document_id": document.id, "candidate_id": candidate.id, "gates": gate_summary,
                      "investor_access_level": result.level, "price_status": result.price_status,
                      "evidence": {"booklet_type_evidence": evidence.get("booklet_type_evidence"),
                                   "purchase_action_observed": evidence.get("purchase_action_observed"),
                                   "direct_link": {key: (evidence.get("direct_link") or {}).get(key)
                                                   for key in ("outcome", "status_code", "content_type", "signature",
                                                               "file_size_bytes", "final_url")},
                                   "page_outcome": evidence.get("page_outcome")}}
    _event(db, candidate, event_type, "PUBLISHED", {**audit_evidence, **(extra_evidence or {})})
    db.add(AuditEvent(user_id=actor_id, event_type=audit_event_type, entity_type="opportunity_document",
                      entity_id=str(document.id), before_json=None,
                      after_json={"publication_status": "APPROVED", "investor_access_level": result.level,
                                  "source_opportunity_id": record.id, "master_opportunity_id": record.master_opportunity_id},
                      request_metadata={"actor": published_by, **audit_evidence, **(extra_evidence or {})}, created_at=now))
    return document


def process_candidate(candidate_id: int, *, session_factory=SessionLocal, budget: RunBudget | None = None,
                      dry_run: bool = False, policy: AutoPublishPolicy | None = None) -> dict:
    """Auto-publish one candidate if every gate passes; otherwise route it to review.

    Idempotent: re-running on the same candidate writes nothing new unless its
    gate outcome changed. Dry-run never publishes.
    """
    budget = budget if budget is not None else RunBudget()
    with session_factory() as db, db.begin():
        candidate = db.scalar(select(DocumentCandidate).where(DocumentCandidate.id == candidate_id).with_for_update())
        if candidate is None:
            raise LookupError("DOCUMENT_CANDIDATE_NOT_FOUND")
        # Serialize decisions per source record (PostgreSQL row lock; no-op on SQLite).
        db.scalar(select(SourceOpportunity.id).where(SourceOpportunity.id == candidate.source_opportunity_id).with_for_update())
        if candidate.review_status == "APPROVED" and candidate.auto_publish_status == "PUBLISHED":
            return {"candidate_id": candidate.id, "outcome": "ALREADY_PUBLISHED", "reasons": [], "level": None}
        if candidate.document_category not in AUTO_CATEGORIES:
            return {"candidate_id": candidate.id, "outcome": "NOT_AUTO_PUBLISHABLE", "reasons": ["NOT_A_BOOKLET"], "level": None}
        current_policy = policy or auto_publish_policy()          # kill switch read per decision
        result = evaluate_candidate(db, candidate, current_policy, budget)
        gate_summary = {name: result.gates.get(name, {}) for name in GATES}
        if not result.passed or dry_run:
            status = "WOULD_PUBLISH" if (dry_run and result.passed) else "HELD_FOR_REVIEW"
            reasons = [] if status == "WOULD_PUBLISH" else result.reasons
            changed = (candidate.auto_publish_status != status or list(candidate.review_reason_codes or []) != reasons)
            if changed:
                candidate.auto_publish_status = status
                candidate.review_reason_codes = reasons
                _event(db, candidate, "AUTO_PUBLISH_EVALUATED", status,
                       {"gates": gate_summary, "reasons": reasons, "investor_access_level": result.level,
                        "dry_run": dry_run, "price_status": result.price_status})
            return {"candidate_id": candidate.id, "outcome": status, "reasons": reasons, "level": result.level,
                    "price_status": result.price_status, "written": changed}

        # Every gate passed: create exactly one published record from the candidate.
        document = _create_published_document(db, candidate, result, gate_summary=gate_summary,
            published_by=SYSTEM_ACTOR, event_type="AUTO_PUBLISHED", audit_event_type="DOCUMENT_AUTO_PUBLISHED")
        budget.published += 1
        return {"candidate_id": candidate.id, "outcome": "PUBLISHED", "document_id": document.id, "reasons": [],
                "level": result.level, "price_status": result.price_status, "written": True}


def publish_after_human_approval(db, candidate: DocumentCandidate, *, actor_id: int | None, actor_role: str,
                                 reason: str) -> dict:
    """Publish a candidate an admin/analyst explicitly approved, with a written reason.

    Runs inside the caller's transaction. The same content and safety gates as automatic
    publication apply (G1-G6); only the automatic-publication gates (G0, G7) do not. If any gate
    fails, nothing is written and the caller refuses the approval with the reasons.
    """
    if actor_role not in {"admin", "analyst", "admin_token"}:
        raise ValueError("REVIEW_ROLE_NOT_AUTHORIZED")
    if not reason or len(reason.strip()) < 8:
        raise ValueError("A review reason of at least 8 characters is required")
    db.scalar(select(SourceOpportunity.id).where(SourceOpportunity.id == candidate.source_opportunity_id).with_for_update())
    result = evaluate_candidate(db, candidate, None, None, mode=HUMAN_APPROVAL)
    gate_summary = {name: result.gates.get(name, {}) for name in GATES}
    if not result.passed:
        return {"candidate_id": candidate.id, "outcome": "BLOCKED", "reasons": result.reasons, "level": result.level,
                "price_status": result.price_status}
    document = _create_published_document(
        db, candidate, result, gate_summary=gate_summary, published_by=f"{actor_role}:{actor_id}",
        event_type="HUMAN_APPROVED_PUBLISHED", audit_event_type="DOCUMENT_HUMAN_APPROVED_PUBLISHED", actor_id=actor_id,
        extra_evidence={"actor_role": actor_role, "reason": reason[:1000], "publication_mode": HUMAN_APPROVAL})
    return {"candidate_id": candidate.id, "outcome": "PUBLISHED", "document_id": document.id, "reasons": [],
            "level": result.level, "price_status": result.price_status}


def unpublish_document(document_id: int, *, actor_id: int | None, actor_role: str, reason: str,
                       session_factory=SessionLocal) -> dict:
    """Authorized, audited reversal of a publication. Sets REVOKED; never deletes."""
    if actor_role not in {"admin", "admin_token"}:
        raise PermissionError("UNPUBLISH_ROLE_NOT_AUTHORIZED")
    if not reason or len(reason.strip()) < 8:
        raise ValueError("An unpublish reason of at least 8 characters is required")
    with session_factory() as db, db.begin():
        document = db.scalar(select(OpportunityDocument).where(OpportunityDocument.id == document_id).with_for_update())
        if document is None:
            raise LookupError("OPPORTUNITY_DOCUMENT_NOT_FOUND")
        if document.publication_status == "REVOKED":
            return {"document_id": document.id, "publication_status": "REVOKED", "idempotent": True}
        before = {"publication_status": document.publication_status}
        now = _utcnow()
        document.publication_status = "REVOKED"
        document.revoked_at = now
        document.revoked_reason = reason.strip()[:1000]
        document.updated_at = now
        db.add(AuditEvent(user_id=actor_id, event_type="DOCUMENT_UNPUBLISHED", entity_type="opportunity_document",
                          entity_id=str(document.id), before_json=before,
                          after_json={"publication_status": "REVOKED", "reason": document.revoked_reason},
                          request_metadata={"actor_role": actor_role, "hard_delete": False,
                                            "published_by": document.published_by}, created_at=now))
        return {"document_id": document.id, "publication_status": "REVOKED", "idempotent": False}
