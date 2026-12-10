"""Matching for investors: which available opportunities fit a profile, ranked, each with a plain-Arabic reason.

Indicative only. Points: opportunity type 30, sector 25, size tier and budget 20, location 10, timeline 15.
Budget eligibility is a filter for typed opportunities (owner's table); untyped ones are kept and scored on
sector and location only. Open deadlines come first. No monetary value is ever shown or computed.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from ..availability import available_condition
from ..models import Opportunity
from ..standardization import SECTOR_CHOICE_LABELS
from ..status_lifecycle import local_today
from .questionnaire import current_version, latest_answers, option_targets
from .settings import DEFAULT_TIERS
from .tiers import budget_eligible, kind_of, tier_of, tier_range_text

DISCLAIMER = "التطابق استرشادي ولا يمثل قيمة استثمارية رسمية."
MISSING_DEADLINE_NOTE = "لم يُذكر موعد للتقديم في المصدر، لذلك لم نحسبه في الترتيب."
KIND_LABEL = {"rental": "تأجير قصير", "investment": "استثمار طويل الأمد"}
MAX_RESULTS = 20


def _first(values):
    return values[0] if values else None


def _deadline(value) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _timeline_points(timeline: str | None, deadline: date | None, today: date) -> tuple[int, str]:
    if deadline is None:
        return 5, "open"  # unknown: neutral, flagged
    days = (deadline - today).days
    if days < 0:
        return 0, "past"
    if timeline == "NOW":
        return (15 if days <= 90 else 8), "open"
    if timeline == "6M":
        return (15 if days <= 180 else 8), "open"
    return 15, "open"


def score_opportunity(opportunity, profile: dict, today: date, thresholds: dict | None = None):
    """Return (score, group, reasons, gaps) for one opportunity, or None when it must not be shown."""
    kind = kind_of(opportunity.opportunity_type)
    tier = tier_of(opportunity.opportunity_type, opportunity.land_area_sqm, thresholds)
    if kind is not None:
        if profile["kind"] == "short_rent" and kind != "rental":
            return None
        if profile["kind"] == "long_investment" and kind != "investment":
            return None
        if not budget_eligible(profile["budget"], kind, tier):
            return None
    reasons, gaps, score = [], [], 0
    # 1. opportunity type
    if kind is None:
        score += 15
        gaps.append("نوع الفرصة غير مذكور في المصدر")
    else:
        score += 30
        reasons.append(f"تناسب نوع ما تبحث عنه ({KIND_LABEL[kind]})")
    # 2. sector
    sector = (opportunity.sector or "").strip()
    chose_other = "أخرى" in profile["sectors"]
    chosen = set(profile["sectors"]) - {"أخرى"}
    if not sector or sector in ("غير محدد", "قيمة مفقودة"):
        score += 12
        gaps.append("القطاع غير مذكور في المصدر")
    elif sector in chosen or (chose_other and sector not in SECTOR_CHOICE_LABELS):
        score += 25
        reasons.append(f"القطاع «{sector}» ضمن اهتماماتك")
    # 3. size tier and budget (typed only; untyped have no budget points)
    if kind is not None:
        score += 20
        reasons.append(f"حجمها {tier} ({tier_range_text(kind, tier, thresholds)}) ويتوافق مع الميزانية التي اخترتها")
    else:
        score += 10
    # 4. location
    city = (opportunity.city or "").strip()
    if profile["location"] == "*":
        score += 10
    elif not city or city in ("قيمة مفقودة", "غير محدد"):
        score += 5
        gaps.append("المدينة غير مذكورة في المصدر")
    elif city == profile["location"]:
        score += 10
        reasons.append(f"تقع في {city}")
    # 5. timeline against the deadline
    deadline = _deadline(opportunity.submission_deadline)
    points, state = _timeline_points(profile["timeline"], deadline, today)
    score += points
    if state == "past":
        return score, 2, reasons, gaps
    if deadline is None:
        gaps.append("موعد التقديم غير مذكور في المصدر")
        reasons.append(MISSING_DEADLINE_NOTE)
        return score, 1, reasons, gaps
    reasons.append(f"آخر موعد للتقديم {deadline.isoformat()}")
    return score, 0, reasons, gaps


def profile_from_answers(db, answers_version, values: dict) -> dict | None:
    if answers_version is None:
        return None
    targets = option_targets(db, answers_version.id)

    def mapped(question_key):
        keys = values.get(question_key) or []
        return [targets.get(question_key, {}).get(k, k) for k in keys if k]

    budget = _first(mapped("budget"))
    kind_mapped = _first(mapped("opportunity_kind"))
    if not budget or not kind_mapped:
        return None
    kind_key = {"تأجير مؤقت": "short_rent", "استثمار": "long_investment", "*": "both"}.get(kind_mapped)
    sectors = set(mapped("sectors"))
    location = _first(mapped("location")) or "*"
    timeline = _first(mapped("timeline"))
    if kind_key is None:
        return None
    return {"budget": budget, "kind": kind_key, "sectors": sectors, "location": location, "timeline": timeline}


def match_investor(db, investor_id: int, *, today: date | None = None, limit: int = MAX_RESULTS,
                   thresholds: dict | None = None) -> dict:
    today = today or local_today()
    thresholds = thresholds or DEFAULT_TIERS
    version, values = latest_answers(db, investor_id)
    profile = profile_from_answers(db, version, values)
    if profile is None:
        return {"complete": False, "disclaimer": DISCLAIMER, "items": [],
                "message": "أكمل الاستبيان لنعرض لك الفرص المناسبة."}
    rows = db.scalars(select(Opportunity).where(available_condition(), Opportunity.merged_into_id.is_(None))).all()
    scored = []
    for opportunity in rows:
        result = score_opportunity(opportunity, profile, today, thresholds)
        if result is None:
            continue
        score, group, reasons, gaps = result
        scored.append((group, -score, opportunity.id, opportunity, reasons, gaps, score))
    scored.sort(key=lambda item: item[:3])
    items = []
    for _, _, _, opportunity, reasons, gaps, score in scored[:limit]:
        kind = kind_of(opportunity.opportunity_type)
        tier = tier_of(opportunity.opportunity_type, opportunity.land_area_sqm, thresholds)
        items.append({
            "id": opportunity.id,
            "title": opportunity.title_ar,
            "sector": opportunity.sector,
            "city": opportunity.city,
            "opportunity_type": KIND_LABEL.get(kind) if kind else None,
            "size_tier": tier,
            "size_note": tier_range_text(kind, tier, thresholds) if tier else None,
            "deadline": opportunity.submission_deadline,
            "score": min(100, score),
            "why": " . ".join(reasons) + "." if reasons else "مناسبة بشكل عام لاهتماماتك.",
            "data_gaps": gaps,
        })
    return {"complete": True, "disclaimer": DISCLAIMER, "total": len(scored), "items": items}
