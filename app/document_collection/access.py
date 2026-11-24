"""Investor-facing booklet access levels, derived from the existing fine-grained fields.

The finer access fields (access_status, rights_status, link_verification_status,
authentication_required, payment_required_for_document, participation_requirement)
stay authoritative and are never collapsed. Each published booklet resolves to at
most one investor-facing level:

    DIRECT_DOWNLOAD     official file publicly reachable over verified HTTPS on an
                        approved host, final 200/206, real document signature (not an
                        HTML/login/listing page), size recorded.
    PURCHASE_REQUIRED   official evidence that the booklet must be bought before
                        participation; linked through the verified official page.
    OFFICIAL_PAGE_ONLY  booklet existence verified on the official page; no public file
                        and no verified purchase evidence.

Pure functions only: no I/O, no database access.
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

DIRECT_DOWNLOAD = "DIRECT_DOWNLOAD"
PURCHASE_REQUIRED = "PURCHASE_REQUIRED"
OFFICIAL_PAGE_ONLY = "OFFICIAL_PAGE_ONLY"
INVESTOR_ACCESS_LEVELS = (DIRECT_DOWNLOAD, PURCHASE_REQUIRED, OFFICIAL_PAGE_ONLY)
# Highest first: the investor sees the best level that is actually verified.
LEVEL_RANK = {DIRECT_DOWNLOAD: 3, PURCHASE_REQUIRED: 2, OFFICIAL_PAGE_ONLY: 1}

# Real document signatures. HTML, login and listing pages never qualify.
DOCUMENT_SIGNATURES = {"%PDF-": "application/pdf", "PK-OOXML": "application/vnd.openxmlformats-officedocument",
                       "OLE2": "application/msword"}
DOCUMENT_CONTENT_TYPES = ("application/pdf", "application/octet-stream", "binary/octet-stream",
                          "application/vnd.openxmlformats-officedocument", "application/msword",
                          "application/x-pdf", "application/zip")
SAME_OPPORTUNITY_ROUTE = "SAME_PROVIDER_OPPORTUNITY_ATTACHMENT"
ISO_CURRENCIES = frozenset({"SAR"})
# Lowest plausible booklet price. Observed Furas RFPPRICE values below 10 are placeholders
# (0.1, 0.003, 2.5...); no observed real booklet price is in the 10-99 range.
MIN_PLAUSIBLE_BOOKLET_PRICE = Decimal(os.environ.get("SHARAKAT_BOOKLET_MIN_PRICE_SAR", "10"))
VERIFIED_PRICE_EVIDENCE = "FIELD_MATCHED_TO_BOOKLET_PRICE_LABEL"


def _get(source: Any, name: str, default=None):
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def direct_download_evidence(evidence: Mapping | None) -> tuple[bool, list[str], dict]:
    """Check persisted direct-link evidence; returns (complete, missing_reasons, facts)."""
    direct = (evidence or {}).get("direct_link") or {}
    reasons: list[str] = []
    if direct.get("outcome") != "CONFIRMED_DOCUMENT":
        reasons.append("DIRECT_DOWNLOAD_NOT_CONFIRMED")
    signature = direct.get("signature")
    if signature not in DOCUMENT_SIGNATURES:
        reasons.append("DIRECT_DOWNLOAD_SIGNATURE_UNVERIFIED")
    content_type = str(direct.get("content_type") or "").lower()
    if not content_type or not content_type.startswith(DOCUMENT_CONTENT_TYPES):
        reasons.append("DIRECT_DOWNLOAD_CONTENT_TYPE_UNVERIFIED")
    status_code = direct.get("status_code")
    if status_code not in (200, 206):
        reasons.append("DIRECT_DOWNLOAD_FINAL_STATUS_UNVERIFIED")
    size = direct.get("file_size_bytes")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        reasons.append("DIRECT_DOWNLOAD_SIZE_UNKNOWN")
    final_url = str(direct.get("final_url") or "")
    if not final_url.lower().startswith("https://"):
        reasons.append("DIRECT_DOWNLOAD_NOT_HTTPS")
    if direct.get("route_scope") != SAME_OPPORTUNITY_ROUTE:
        reasons.append("DIRECT_ROUTE_NOT_OPPORTUNITY_SCOPED")
    check = direct.get("first_page_check") or {}
    if not check:
        reasons.append("PDF_FIRST_PAGE_CHECK_MISSING")
    elif check.get("status") != "PHRASE_FOUND":
        reasons.append(str(check.get("status") or "PDF_FIRST_PAGE_CHECK_MISSING"))
    facts = {"content_type": content_type or None, "file_size_bytes": size if isinstance(size, int) and size > 0 else None,
             "signature": signature, "final_url": final_url or None,
             "first_page_check": {key: check.get(key) for key in ("status", "method", "matched_phrase", "page_count",
                                                                  "pages_checked", "sha256", "size_bytes", "checked_at")}
             if check else None}
    return not reasons, reasons, facts


def purchase_evidence(fields: Any, evidence: Mapping | None) -> bool:
    """Official evidence that buying the booklet is required (never inferred from price alone)."""
    evidence = evidence or {}
    if (_get(fields, "access_status") == "PAYMENT_REQUIRED_FOR_DOCUMENT"
            and _get(fields, "payment_required_for_document") is True):
        return True
    return (_get(fields, "participation_requirement") == "PURCHASE_REQUIRED_FOR_PARTICIPATION"
            and evidence.get("purchase_action_observed") is True)


def derive_investor_access_level(fields: Any, evidence: Mapping | None = None, *,
                                 require_evidence: bool = True) -> tuple[str | None, list[str]]:
    """Return (level, reason_codes). level is None when no investor level is verified.

    With require_evidence=False (legacy published rows that predate evidence
    capture), only the stored fine-grained fields are used.
    """
    access = _get(fields, "access_status")
    rights = _get(fields, "rights_status")
    link = _get(fields, "link_verification_status")
    auth = _get(fields, "authentication_required")
    payment = _get(fields, "payment_required_for_document")
    reasons: list[str] = []

    if access in {"RESTRICTED", "UNAVAILABLE"} or rights == "RESTRICTED":
        return None, ["ACCESS_RESTRICTED"]
    if access == "LOGIN_REQUIRED":
        return None, ["ACCESS_LOGIN_REQUIRED"]
    if access == "UNKNOWN" or rights == "UNVERIFIED":
        return None, ["ACCESS_LEVEL_UNVERIFIED"]

    if (rights == "DIRECT_LINK_APPROVED" and access == "PUBLIC_DIRECT_DOWNLOAD"
            and link == "VERIFIED_PUBLIC" and auth is False and payment is False):
        if not require_evidence:
            return DIRECT_DOWNLOAD, []
        complete, missing, _facts = direct_download_evidence(evidence)
        if complete:
            return DIRECT_DOWNLOAD, []
        return None, ["DIRECT_DOWNLOAD_EVIDENCE_INCOMPLETE", *missing]

    if rights == "SOURCE_PAGE_LINK_ONLY" and link == "VERIFIED_SOURCE_PAGE":
        if require_evidence:
            if purchase_evidence(fields, evidence):
                return PURCHASE_REQUIRED, []
        elif (_get(fields, "participation_requirement") == "PURCHASE_REQUIRED_FOR_PARTICIPATION"
              or (access == "PAYMENT_REQUIRED_FOR_DOCUMENT" and payment is True)):
            return PURCHASE_REQUIRED, []
        if access in {"PUBLIC_SOURCE_PAGE", "PAYMENT_REQUIRED_FOR_DOCUMENT"}:
            return OFFICIAL_PAGE_ONLY, []
    reasons.append("ACCESS_LEVEL_UNVERIFIED")
    return None, reasons


def publishable_price(*, verified_amount, verified_currency, price_evidence: Mapping | None) -> tuple[Decimal | None, str | None, str]:
    """Public booklet price only when the amount is matched to a source-specific
    BOOKLET-price label and the currency is separately verified; else NULL.

    Never a bid security, rent, investment value or fee: the evidence must be the
    booklet-price label match produced by the source adapter.
    """
    evidence = price_evidence or {}
    if verified_amount is None and evidence.get("raw_amount") is None and not evidence.get("raw_field"):
        return None, None, "NO_PRICE"
    if evidence.get("verification") != VERIFIED_PRICE_EVIDENCE:
        return None, None, "AMOUNT_NOT_VERIFIED_AS_BOOKLET_PRICE"
    try:
        amount = Decimal(str(verified_amount)) if verified_amount is not None else None
    except (InvalidOperation, ValueError):
        amount = None
    if amount is None or not amount.is_finite() or amount < 0:
        return None, None, "AMOUNT_NOT_VERIFIED_AS_BOOKLET_PRICE"
    if amount < MIN_PLAUSIBLE_BOOKLET_PRICE:
        return None, None, "AMOUNT_IMPLAUSIBLE_PLACEHOLDER"
    if verified_currency not in ISO_CURRENCIES:
        return None, None, "CURRENCY_NOT_VERIFIED"
    return amount, verified_currency, "VERIFIED"


def best_level(levels) -> str | None:
    ranked = [level for level in levels if level in LEVEL_RANK]
    return max(ranked, key=LEVEL_RANK.__getitem__) if ranked else None
