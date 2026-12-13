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
from .questionnaire import current_version, latest_answers, option_targets, usable_answers
from .sector_families import family_choice
from .settings import DEFAULT_TIERS, location_radius_km
from .towns import ANY_LOCATION, DEFAULT_RADIUS_KM, TOWN_CENTRES, nearest_chosen_town
from .tiers import budget_eligible, kind_of, tier_of, tier_range_text

DISCLAIMER = "التطابق استرشادي ولا يمثل قيمة استثمارية رسمية."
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
        return 0, "open"  # unknown: no points, flagged as a gap
    days = (deadline - today).days
    if days < 0:
        return 0, "past"
    if timeline == "NOW":
        return (15 if days <= 90 else 8), "open"
    if timeline == "6M":
        return (15 if days <= 180 else 8), "open"
    return 15, "open"


def _chip(chips, key: str) -> None:
    if chips is not None:
        chips.append(key)


def in_interest(sector: str | None, profile: dict) -> bool:
    """True when the opportunity belongs to the investor's chosen sectors (the first dashboard section).

    No sector chosen, or "أخرى" chosen, means every sector counts. Families (sector_families.py) count as chosen.
    An opportunity without a sector is never in the first section when specific sectors were chosen."""
    chosen_all = profile["sectors"]
    if not chosen_all or "أخرى" in chosen_all:
        return True
    value = (sector or "").strip()
    if value in chosen_all:
        return True
    return family_choice(value, set(chosen_all)) is not None


def score_opportunity(opportunity, profile: dict, today: date, thresholds: dict | None = None, chips: list | None = None,
                      radius_km: float = DEFAULT_RADIUS_KM):
    """Return (score, group, reasons, gaps) for one opportunity, or None when it must not be shown.

    Rule (2026-12-13): a criterion with no data in the source gives 0 points for that criterion, never full or neutral
    points, and is listed in `gaps` so the card can say what is unknown. A criterion the investor set to "لا فرق" is a
    preference, not data, so it still gives its points. When `chips` is a list, the matched criteria are appended as
    keys: type, sector, size, location, deadline."""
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
    # 1. opportunity type: points only when the source states it
    if kind is None:
        gaps.append("نوع الفرصة غير محدد")
    else:
        score += 30
        reasons.append(f"تناسب نوع ما تبحث عنه ({KIND_LABEL[kind]})")
        _chip(chips, "type")
    # 2. sector
    sector = (opportunity.sector or "").strip()
    chose_other = "أخرى" in profile["sectors"]
    chosen = set(profile["sectors"]) - {"أخرى"}
    if not sector or sector in ("غير محدد", "قيمة مفقودة"):
        gaps.append("القطاع غير مذكور في المصدر")
    elif sector in chosen or (chose_other and sector not in SECTOR_CHOICE_LABELS):
        score += 25
        reasons.append(f"القطاع «{sector}» ضمن اهتماماتك")
        _chip(chips, "sector")
    elif family_choice(sector, chosen) is not None:
        # Same family (sector_families.py): indicative, so it scores a little below an exact match.
        score += 20
        reasons.append(f"ضمن قطاع {family_choice(sector, chosen)} (القطاع في المصدر: «{sector}»)")
        _chip(chips, "sector")
    # 3. size tier and budget: needs a known type and a known land area
    if kind is not None and tier is not None:
        score += 20
        reasons.append(f"حجمها {tier} ({tier_range_text(kind, tier, thresholds)}) ويتوافق مع الميزانية التي اخترتها")
        _chip(chips, "size")
    elif kind is not None:
        gaps.append("مساحة الفرصة غير محددة")
    # 4. location: by the opportunity's own coordinates when the investor chose towns (see towns.py)
    location = profile["location"]
    city = (opportunity.city or "").strip()
    if location is None:
        pass  # no usable answer for this criterion (e.g. the option was retired): no points, no filter
    elif location == ANY_LOCATION:
        score += 10  # "لا فرق": the investor's preference, the same for every opportunity
    elif isinstance(location, list):
        if opportunity.latitude is None or opportunity.longitude is None:
            gaps.append("الموقع غير محدد على الخريطة")
        else:
            nearest = nearest_chosen_town(opportunity.latitude, opportunity.longitude, location)
            if nearest is None:
                gaps.append("الموقع غير محدد على الخريطة")
            else:
                town, km = nearest
                if km <= radius_km:
                    score += 10
                    reasons.append(f"على بعد {km:.1f} كم من {town}")
                    _chip(chips, "location")
                else:
                    gaps.append(f"يبعد {km:.1f} كم عن أقرب مدينة اخترتها")
    elif not city or city in ("قيمة مفقودة", "غير محدد"):
        gaps.append("المدينة غير مذكورة في المصدر")
    elif city == location:
        score += 10
        reasons.append(f"تقع في {city}")
        _chip(chips, "location")
    # 5. timeline against the deadline: no deadline, no points
    deadline = _deadline(opportunity.submission_deadline)
    points, state = _timeline_points(profile["timeline"], deadline, today)
    score += points
    if state == "past":
        return score, 2, reasons, gaps
    if deadline is None:
        gaps.append("موعد التقديم غير مذكور في المصدر")
        return score, 1, reasons, gaps
    reasons.append(f"آخر موعد للتقديم {deadline.isoformat()}")
    _chip(chips, "deadline")
    return score, 0, reasons, gaps


def completeness(opportunity) -> int:
    """How many of the five criteria the source gives data for: type, sector, land area, location, deadline."""
    known = [
        kind_of(opportunity.opportunity_type) is not None,
        bool((opportunity.sector or "").strip()) and opportunity.sector not in ("غير محدد", "قيمة مفقودة"),
        opportunity.land_area_sqm is not None,
        (opportunity.latitude is not None and opportunity.longitude is not None)
        or bool((opportunity.city or "").strip() and opportunity.city not in ("قيمة مفقودة", "غير محدد")),
        opportunity.submission_deadline is not None and _deadline(opportunity.submission_deadline) is not None,
    ]
    return sum(known)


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
    places = [p for p in mapped("location") if p]
    # Towns (list) when the investor picked any; "*" for no preference; a single legacy city name otherwise.
    # No usable location answer at all is "no answer" (None), not "no preference".
    if not places:
        location = None
    elif ANY_LOCATION in places:
        location = ANY_LOCATION
    elif all(p in TOWN_CENTRES for p in places):
        location = sorted(set(places))
    else:
        location = places[0]
    timeline = _first(mapped("timeline"))
    if kind_key is None:
        return None
    return {"budget": budget, "kind": kind_key, "sectors": sectors, "location": location, "timeline": timeline}


def rank_profile(db, profile: dict, *, today: date | None = None, thresholds: dict | None = None,
                 radius_km: float | None = None) -> list[dict]:
    """Every available opportunity that fits the profile, best first. Shared by the matches list and the live counter.

    Each row has `section`: "interest" (chosen sectors, families included) or "other" (the rest)."""
    today = today or local_today()
    thresholds = thresholds or DEFAULT_TIERS
    if radius_km is None:
        radius_km = location_radius_km(db)
    rows = db.scalars(select(Opportunity).where(available_condition(), Opportunity.merged_into_id.is_(None))).all()
    scored = []
    for opportunity in rows:
        chips: list = []
        result = score_opportunity(opportunity, profile, today, thresholds, chips, radius_km=radius_km)
        if result is None:
            continue
        score, group, reasons, gaps = result
        section = "interest" if in_interest(opportunity.sector, profile) else "other"
        # A specific type was chosen: an opportunity whose type the source does not state is not a match for it.
        if section == "interest" and profile["kind"] != "both" and kind_of(opportunity.opportunity_type) is None:
            section = "other"
        scored.append({"opportunity": opportunity, "score": score, "group": group, "reasons": reasons,
                       "gaps": gaps, "chips": chips, "section": section, "completeness": completeness(opportunity)})
    # Score first. Past deadlines always go last. At equal scores the more complete record ranks higher
    # (the missing deadline counts against completeness, so no separate group demotes it any more).
    scored.sort(key=lambda item: (item["group"] == 2, -item["score"], -item["completeness"], item["opportunity"].id))
    return scored


def split_sections(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(matched to the investor's sectors, the rest), each in the same order as the input."""
    matched = [row for row in rows if row["section"] == "interest"]
    other = [row for row in rows if row["section"] == "other"]
    return matched, other


def count_profile(db, profile: dict, *, today: date | None = None, thresholds: dict | None = None) -> int:
    """The live counter and the KPIs count the first section only."""
    matched, _ = split_sections(rank_profile(db, profile, today=today, thresholds=thresholds))
    return len(matched)


def match_investor(db, investor_id: int, *, today: date | None = None, limit: int = MAX_RESULTS,
                   thresholds: dict | None = None) -> dict:
    today = today or local_today()
    thresholds = thresholds or DEFAULT_TIERS
    version, values, _stale = usable_answers(db, investor_id)
    profile = profile_from_answers(db, version, values)
    if profile is None:
        return {"complete": False, "disclaimer": DISCLAIMER, "items": [],
                "message": "أكمل الاستبيان لنعرض لك الفرص المناسبة."}
    matched, other = split_sections(rank_profile(db, profile, today=today, thresholds=thresholds))
    scored = matched
    items = []
    for row in scored[:limit]:
        opportunity = row["opportunity"]
        kind = kind_of(opportunity.opportunity_type)
        tier = tier_of(opportunity.opportunity_type, opportunity.land_area_sqm, thresholds)
        reasons = row["reasons"]
        items.append({
            "id": opportunity.id,
            "title": opportunity.title_ar,
            "sector": opportunity.sector,
            "city": opportunity.city,
            "latitude": opportunity.latitude,
            "longitude": opportunity.longitude,
            "opportunity_type": KIND_LABEL.get(kind) if kind else None,
            "size_tier": tier,
            "size_note": tier_range_text(kind, tier, thresholds) if tier else None,
            "deadline": opportunity.submission_deadline,
            "score": min(100, row["score"]),
            "why": " . ".join(reasons) + "." if reasons else "مناسبة بشكل عام لاهتماماتك.",
            "chips": row["chips"],
            "data_gaps": row["gaps"],
        })
    return {"complete": True, "disclaimer": DISCLAIMER, "total": len(matched), "other_total": len(other), "items": items}
