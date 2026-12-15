"""Indicative size tiers from source data only, and the owner's budget → eligibility rules. Never a monetary value."""
from __future__ import annotations

from .settings import DEFAULT_TIERS

RENTAL_TYPE = "تأجير مؤقت"
INVESTMENT_TYPE = "استثمار"
SMALL, MEDIUM, LARGE = "صغيرة", "متوسطة", "كبيرة"


def kind_of(opportunity_type: str | None) -> str | None:
    if opportunity_type == RENTAL_TYPE:
        return "rental"
    if opportunity_type == INVESTMENT_TYPE:
        return "investment"
    return None


def tier_of(opportunity_type: str | None, area_sqm, thresholds: dict | None = None) -> str | None:
    """صغيرة / متوسطة / كبيرة from land area. None when the type or the area is missing."""
    thresholds = thresholds or DEFAULT_TIERS
    kind = kind_of(opportunity_type)
    try:
        area = float(area_sqm)
    except (TypeError, ValueError):
        return None
    if kind is None or area <= 0:
        return None
    if kind == "investment":
        t = thresholds["investment"]
        if area < t["small_below"]:
            return SMALL
        return LARGE if area >= t["large_from"] else MEDIUM
    t = thresholds["rental"]
    if area <= t["small_max"]:
        return SMALL
    return LARGE if area > t["large_above"] else MEDIUM


def tier_range_text(kind: str, tier: str, thresholds: dict | None = None) -> str:
    thresholds = thresholds or DEFAULT_TIERS
    if kind == "investment":
        t = thresholds["investment"]
        return {SMALL: f"أقل من {t['small_below']:,} م²", MEDIUM: f"من {t['small_below']:,} إلى أقل من {t['large_from']:,} م²",
                LARGE: f"{t['large_from']:,} م² فأكثر"}[tier]
    t = thresholds["rental"]
    return {SMALL: f"حتى {t['small_max']:,} م²", MEDIUM: f"من {t['small_max']:,} إلى {t['large_above']:,} م²",
            LARGE: f"أكثر من {t['large_above']:,} م²"}[tier]


# Owner's budget → eligible opportunities. Keys: budget answer. Values: set of (kind, tier) allowed.
BUDGET_ELIGIBLE = {
    "under_500k": {("rental", SMALL), ("rental", MEDIUM), ("rental", LARGE), ("investment", SMALL)},
    "500k_5m": {("rental", LARGE), ("investment", SMALL), ("investment", MEDIUM)},
    "5m_50m": {("investment", MEDIUM), ("investment", LARGE)},
    "over_50m": {("investment", LARGE)},
}


def budget_eligible(budget: str, kind: str, tier: str | None) -> bool:
    if tier is None:
        return False
    return (kind, tier) in BUDGET_ELIGIBLE.get(budget, set())
