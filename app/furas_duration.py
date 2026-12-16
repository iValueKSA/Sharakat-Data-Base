"""Furas contract duration, user decision D1 (2026-12-08): show only what the official source states.

Furas exposes DURATION as a bare integer with no unit. The public Furas pages show:
  - Investment:       "<DURATION> شهر"  -> stored and shown as months; years = months / 12 kept for internal use.
  - TemporaryRental:  "0 يوم" whatever DURATION holds -> the source does not state a duration. Shown as
                      "غير واضح المدة"; the raw value stays only in raw_data_json and is never converted,
                      shown, or used in a calculation.
  - any other type, zero, negative or non-integer values -> no decision; the review item stays open.

Unit, status and provenance live in the source record's existing standardized_data_json field entry
(fields["contract_duration_years"]); no schema change.
"""
from __future__ import annotations

import re
from typing import Any

RULE = "furas_duration_d1_v1"
UNKNOWN_DURATION_LABEL = "غير واضح المدة"
MONTHS, UNKNOWN = "MONTHS_SOURCE_CONFIRMED", "UNKNOWN_BY_DECISION_D1"
INVESTMENT, TEMPORARY_RENTAL = "Investment", "TemporaryRental"
_BARE_INTEGER = re.compile(r"[+-]?\d+(?:\.0+)?")


def bare_integer(value: Any) -> int | None:
    """The value as an int when it is a bare integer (no unit, no text); otherwise None."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not _BARE_INTEGER.fullmatch(text):
        return None
    return int(float(text))


def decide(attributes: dict | None) -> dict | None:
    """D1 decision for one Furas attribute set, or None when the rule does not apply (stays in review)."""
    attributes = attributes or {}
    amount = bare_integer(attributes.get("DURATION"))
    if amount is None or amount <= 0:
        return None
    kind = str(attributes.get("OPPORTUNITYTYPE") or "").strip()
    if kind == INVESTMENT:
        return {"status": MONTHS, "months": amount, "years": amount / 12, "label": f"{amount} شهر"}
    if kind == TEMPORARY_RENTAL:
        return {"status": UNKNOWN, "label": UNKNOWN_DURATION_LABEL}
    return None


def standardized_field(decision: dict) -> dict:
    """The fields["contract_duration_years"] entry for a D1 decision."""
    if decision["status"] == MONTHS:
        return {"raw": decision["months"], "normalized": decision["years"], "canonical_id": None,
                "canonical_label": decision["label"], "display_text": decision["label"],
                "source_value": decision["months"], "source_unit": "month", "duration_status": MONTHS,
                "provenance": "source_confirmed", "mapping_status": "VALID", "rule": RULE, "review_flags": []}
    # The raw DURATION stays in raw_data_json["attributes"] only: it is not copied here.
    return {"raw": None, "raw_path": "attributes.DURATION", "normalized": None, "canonical_id": None,
            "canonical_label": UNKNOWN_DURATION_LABEL, "display_text": UNKNOWN_DURATION_LABEL,
            "source_unit": None, "duration_status": UNKNOWN, "provenance": "user_decision_D1",
            "mapping_status": "UNKNOWN_BY_DECISION", "rule": RULE, "review_flags": []}


def apply_to_standardization(standardization: dict, attributes: dict | None) -> dict | None:
    """Write the D1 field into a standardization payload (sync path). Returns the decision, or None."""
    decision = decide(attributes)
    if decision is None:
        return None
    fields = standardization.setdefault("fields", {})
    fields["contract_duration_years"] = standardized_field(decision)
    issues = standardization.get("issues")
    if isinstance(issues, list):
        standardization["issues"] = [issue for issue in issues if not (
            isinstance(issue, dict) and issue.get("field") == "contract_duration_years"
            and issue.get("code") == "UNVERIFIED_DURATION_UNIT_OR_SEMANTICS")]
    return decision


def _number_text(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}".rstrip("0").rstrip(".")


def display_duration(opportunity) -> dict:
    """Public duration fields for a Master: duration, duration_unit, duration_text.

    A Furas D1 decision on a linked record wins when the Master has no other duration or holds the same
    months/12 value; otherwise the Master's own years value (from a source that states years) is shown."""
    years = opportunity.contract_duration_years
    d1 = None
    for record in getattr(opportunity, "source_records", None) or []:
        field = ((getattr(record, "standardized_data_json", None) or {}).get("fields") or {}).get("contract_duration_years") or {}
        if field.get("rule") == RULE:
            if field.get("duration_status") == MONTHS:
                d1 = field
                break
            d1 = d1 or field
    if d1 and d1.get("duration_status") == MONTHS:
        months = d1.get("source_value")
        if years is None or abs(float(years) - float(months) / 12) < 1e-9:
            return {"duration": months, "duration_unit": "month", "duration_text": d1.get("display_text")}
    if years is not None:
        return {"duration": years, "duration_unit": "year", "duration_text": f"{_number_text(years)} سنة"}
    if d1 and d1.get("duration_status") == UNKNOWN:
        return {"duration": None, "duration_unit": None, "duration_text": UNKNOWN_DURATION_LABEL}
    # Owner rule: a temporary rental shows its duration only when the source states it; otherwise "غير واضح المدة".
    if _is_temporary_rental(opportunity):
        return {"duration": None, "duration_unit": None, "duration_text": UNKNOWN_DURATION_LABEL}
    return {"duration": None, "duration_unit": None, "duration_text": None}


def _is_temporary_rental(opportunity) -> bool:
    from .standardization import canonical_value
    return canonical_value("opportunity_type", getattr(opportunity, "opportunity_type", None)) == "تأجير مؤقت"
