"""Admin demand dashboard: investor demand compared with available opportunities. Aggregates only, cells under MIN_CELL masked."""
from __future__ import annotations

from collections import Counter
from datetime import date

from sqlalchemy import select

from ..availability import available_condition
from ..models import InvestorAccount, Opportunity
from ..standardization import SECTOR_CHOICE_LABELS
from ..status_lifecycle import local_today
from .matching import _deadline
from .questionnaire import current_version, latest_answers, option_targets
from .settings import MIN_CELL, DEFAULT_TIERS
from .tiers import kind_of, tier_of

BUDGET_LABEL = {"under_500k": "أقل من 500 ألف", "500k_5m": "500 ألف – 5 مليون", "5m_50m": "5 – 50 مليون",
                "over_50m": "أكثر من 50 مليون"}
KIND_LABEL = {"short_rent": "تأجير قصير", "long_investment": "استثمار طويل الأمد", "both": "الاثنين"}


def _masked(count: int):
    return count if count >= MIN_CELL else f"أقل من {MIN_CELL}"


def demand_summary(db, *, today: date | None = None, thresholds: dict | None = None) -> dict:
    today = today or local_today()
    thresholds = thresholds or DEFAULT_TIERS
    version = current_version(db)
    accounts = db.scalars(select(InvestorAccount).where(InvestorAccount.status == "ACTIVE")).all()
    sectors, budgets, kinds, cities = Counter(), Counter(), Counter(), Counter()
    investors_with_profile = 0
    for account in accounts:
        answered_version, values = latest_answers(db, account.id)
        if answered_version is None or version is None:
            continue
        targets = option_targets(db, answered_version.id)
        mapped = lambda key: [targets.get(key, {}).get(k, k) for k in values.get(key, [])]  # noqa: E731
        budget = (values.get("budget") or [None])[0]
        kind = (values.get("opportunity_kind") or [None])[0]
        if not budget or not kind:
            continue
        investors_with_profile += 1
        budgets[budget] += 1
        kinds[kind] += 1
        for label in mapped("sectors"):
            sectors[label] += 1
        for label in mapped("location"):
            if label != "*":
                cities[label] += 1
    supply_rows = db.scalars(select(Opportunity).where(available_condition(), Opportunity.merged_into_id.is_(None))).all()
    supply_sector = Counter((o.sector or "غير محدد") for o in supply_rows)
    supply_tier = Counter()
    for o in supply_rows:
        kind_key = kind_of(o.opportunity_type)
        tier = tier_of(o.opportunity_type, o.land_area_sqm, thresholds)
        if kind_key and tier:
            supply_tier[f"{KIND_LABEL['short_rent'] if kind_key == 'rental' else KIND_LABEL['long_investment']} · {tier}"] += 1
    supply_city = Counter((o.city or "غير محدد") for o in supply_rows)
    return {
        "investors_total": len(accounts),
        "investors_with_profile": _masked(investors_with_profile) if investors_with_profile < MIN_CELL else investors_with_profile,
        "min_cell": MIN_CELL,
        "by_sector": [{"sector": s, "investors": _masked(sectors.get(s, 0)), "available": supply_sector.get(s, 0)}
                      for s in list(SECTOR_CHOICE_LABELS) + ["أخرى"]],
        "by_budget": [{"budget": BUDGET_LABEL[b], "investors": _masked(budgets.get(b, 0))} for b in BUDGET_LABEL],
        "by_kind": [{"kind": KIND_LABEL[k], "investors": _masked(kinds.get(k, 0))} for k in KIND_LABEL],
        "by_city": [{"city": c, "investors": _masked(cities.get(c, 0)), "available": supply_city.get(c, 0)}
                    for c in ("الأحساء", "العقير", "العمران", "سلوى")],
        "supply_by_tier": dict(supply_tier),
        "note": "أرقام تجميعية. الخانات التي فيها أقل من خمسة مستثمرين مُخفاة. التطابق استرشادي.",
    }
