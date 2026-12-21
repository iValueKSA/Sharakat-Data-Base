"""«الإحاطة التنفيذية»: the executive briefing (exec_view). Deterministic code only: every number and every sentence is
computed here from platform data. No runtime AI. This page never compares against a target.

The thresholds of the three decision points are the named constants below. They are documented in the runbook
(docs/runbooks/executive-briefing-2026-12-20.md) and tested at their boundaries (tests/test_executive_briefing.py).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import func, select

from . import strategy as S
from .arabic_count import counted
from .models import DuplicateCandidate, LocationReview, OpportunityConflict, Opportunity, QualificationReview

# ---- thresholds (named, documented in the runbook)
DECISION_AGE_DAYS = 30        # R2: a decision item older than this many days counts as «منذ أكثر من شهر»
DECISION_MIN_COUNT = 5        # R2: triggers at this many old items or more
CONCENTRATION_PCT = 50.0      # R3: triggers when one Al-Ahsa pillar holds MORE than this share
CLOSING_WINDOW_DAYS = 14      # R4: source-stated deadlines within this many days (today included)
MAX_POINTS = 3                # the page shows at most this many decision points

HOUSE_NAME = {"alahsa": "البيت الاستراتيجي للأحساء", "ahda": "البيت الاستراتيجي لهيئة تطوير الأحساء"}
EMPTY_POINTS_TEXT = "لا توجد نقاط تستدعي قراراً اليوم"
DETAIL_NOTE = "الجداول التفصيلية متاحة من صفحة الفرص"
WEEKDAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
RIYADH_OFFSET = timedelta(hours=3)
_DEADLINE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def saudi_now(now: datetime | None = None) -> datetime:
    """The Saudi clock (UTC+3), the same clock the overview uses for «اليوم»."""
    return (now or datetime.now(timezone.utc)) + RIYADH_OFFSET


def greeting(local: datetime) -> str:
    """«مساء الخير» from 12:00 Saudi time, «صباح الخير» before."""
    return "مساء الخير" if local.hour >= 12 else "صباح الخير"


def header_line(local: datetime) -> str:
    return f"الإحاطة التنفيذية · {WEEKDAYS[local.weekday()]} {local.day} {MONTHS[local.month - 1]} {local.year}"


def title_line(local: datetime) -> str:
    return f"{greeting(local)}، هذا ما يستحق انتباهك اليوم"


def pct_text(value: float) -> str:
    """One decimal at most, without a trailing zero: 50 → «50%», 50.4 → «50.4%»."""
    return f"{value:.1f}".rstrip("0").rstrip(".") + "%"


def deadline_day(value) -> date | None:
    """A source-stated deadline as a calendar day. Anything that is not a calendar date is not a deadline here."""
    match = _DEADLINE.match(str(value or ""))
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def closing_sentence(n: int) -> str:
    """«فرصة واحدة تُغلق…» / «فرصتان تُغلقان…» / «20 فرصة تُغلق…»: the verb follows the count."""
    if n == 1:
        return "فرصة واحدة تُغلق خلال أسبوعين"
    if n == 2:
        return "فرصتان تُغلقان خلال أسبوعين"
    return f"{counted(n, 'فرصة')} تُغلق خلال أسبوعين"


def waiting_sentence(n: int) -> str:
    """«عنصر واحد في انتظار قرار…»: written without a verb so it reads the same for every count."""
    return f"{counted(n, 'عنصر')} في انتظار قرار منذ أكثر من شهر"


def _href(view_and_tab: str, extra: str = "") -> str:
    return f"?{view_and_tab}{('&' + extra) if extra else ''}"


def sector_list_href(sector_ids: list[str]) -> str:
    """The opportunities list filtered to exactly these sectors (the same filter the strategy page uses)."""
    import json
    return _href("view=opportunities&tab=list", f"sector_values={quote(json.dumps(sector_ids, ensure_ascii=False), safe='')}")


def count_old_decisions(db, cutoff: datetime) -> int:
    """Open items of the review page (duplicate, location, qualification and conflict) created before the cutoff.
    Same status rule as the review list: PENDING or OPEN."""
    pairs = (
        (DuplicateCandidate.status, DuplicateCandidate.created_at),
        (LocationReview.status, LocationReview.created_at),
        (QualificationReview.status, QualificationReview.created_at),
        (OpportunityConflict.status, OpportunityConflict.detected_at),
    )
    total = 0
    for status_column, time_column in pairs:
        model = status_column.class_
        total += int(db.scalar(select(func.count()).select_from(model).where(
            status_column.in_(("PENDING", "OPEN")), time_column < cutoff)) or 0)
    return total


def collect_facts(db, conditions: list, now: datetime) -> dict:
    """Every number the page needs. `conditions` is the overview's definition of an available opportunity."""
    content_row = S.envelope_or_file(db, S.CONTENT_KEY)
    mapping_row = S.envelope_or_file(db, S.MAPPING_KEY)
    if content_row is None or mapping_row is None:
        return {"seeded": False}
    content = S.normalize_content(content_row["data"])
    mapping = mapping_row["data"]
    counts = S.compute_counts(db, conditions, content, mapping)
    local = saudi_now(now)
    today = local.date()
    horizon = today + timedelta(days=CLOSING_WINDOW_DAYS)
    closing = 0
    for (raw,) in db.execute(select(Opportunity.submission_deadline).where(*conditions)).all():
        day = deadline_day(raw)
        if day is not None and today <= day <= horizon:
            closing += 1
    cutoff = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)) - timedelta(days=DECISION_AGE_DAYS)
    return {"seeded": True, "local": local, "today": today, "horizon": horizon, "content": content,
            "mapping_rows": mapping["rows"], "counts": counts, "closing_14": closing,
            "decision_old": count_old_decisions(db, cutoff)}


def pillar_figures(facts: dict) -> dict:
    """Per pillar: name, count of available opportunities, and the sectors mapped to it (Al-Ahsa)."""
    content, counts = facts["content"], facts["counts"]
    ahda = []
    mapped_objectives = {row.get("ahda_objective") for row in facts["mapping_rows"] if row.get("ahda_objective")}
    for pillar in content["ahda"]["pillars"]:
        objective_ids = [o["id"] for o in pillar.get("objectives", [])]
        count = sum(counts["ahda"]["objectives"].get(oid, 0) for oid in objective_ids)
        # mapped: at least one of the pillar's objectives has at least one sector in the AHDA mapping
        mapped = any(oid in mapped_objectives for oid in objective_ids)
        ahda.append({"id": pillar["id"], "name": pillar["title"], "count": count, "mapped": mapped})
    alahsa = []
    for pillar in content["alahsa"]["pillars"]:
        sectors = [row["sector_id"] for row in facts["mapping_rows"] if row.get("alahsa_item") == pillar["id"]]
        alahsa.append({"id": pillar["id"], "name": pillar["title"], "count": counts["alahsa"]["items"].get(pillar["id"], 0),
                       "sectors": sectors})
    return {"ahda": ahda, "alahsa": alahsa}


def mapped_zero_pillars(figures: dict) -> dict:
    """R1 gap check. A pillar is a gap only when it is MAPPED and has 0 available opportunities.
    Al-Ahsa: mapped = at least one sector is mapped to the pillar. AHDA: mapped = at least one of its objectives has
    at least one sector in the AHDA mapping. An unmapped pillar is never a gap."""
    ahda = [p["name"] for p in figures["ahda"] if p["count"] == 0 and p["mapped"]]
    alahsa = [p["name"] for p in figures["alahsa"] if p["count"] == 0 and p["sectors"]]
    return {"ahda": ahda, "alahsa": alahsa}


def kpis(facts: dict) -> list[dict]:
    total = facts["counts"]["available_total"]
    figures = pillar_figures(facts)
    linked = sum(facts["counts"]["ahda"]["objectives"].values())
    alignment = (linked / total * 100) if total else 0.0
    top_ahda = max(figures["ahda"], key=lambda p: p["count"], default=None)
    top_alahsa = max(figures["alahsa"], key=lambda p: p["count"], default=None)
    concentration = (top_alahsa["count"] / total * 100) if (total and top_alahsa) else 0.0
    if top_ahda and top_ahda["count"]:
        ahda_sentence = f"أكبر ركيزة في هيئة التطوير: «{top_ahda['name']}» · {counted(top_ahda['count'], 'فرصة')}"
    else:
        ahda_sentence = "لا توجد فرص مرتبطة بركائز الهيئة حالياً"
    if top_alahsa and total:
        concentration_sentence = f"من الفرص ضمن «{top_alahsa['name']}»"
        concentration_href = sector_list_href(top_alahsa["sectors"])
    else:
        concentration_sentence = "لا توجد فرص مطروحة حالياً"
        concentration_href = _href("view=opportunities&tab=list")
    empty = total == 0
    return [
        {"label": "الفرص الاستثمارية المتاحة", "number": "—" if empty else str(total),
         "sentence": "رصيد الأحساء الحالي من الفرص المطروحة عبر جميع المصادر", "href": _href("view=opportunities&tab=list")},
        {"label": "التوافق مع استراتيجية الهيئة", "number": "—" if empty else pct_text(alignment),
         "sentence": ahda_sentence, "href": _href("view=strategy&tab=ahda")},
        {"label": "تركّز الفرص", "number": "—" if empty else pct_text(concentration),
         "sentence": concentration_sentence, "href": concentration_href},
    ]


def decision_points(*, ahda_zero: list[str], alahsa_zero: list[str], decision_old: int, top_pillar: dict | None,
                    top_share_pct: float, closing_14: int, closing_href: str = "?view=opportunities&tab=list") -> list[dict]:
    """The fixed rules, in priority order (R1 to R4). Returns at most MAX_POINTS points; none → the empty sentence.
    Facts only: no advice. Each point says where it links to."""
    points = []
    for house, zero in (("ahda", ahda_zero), ("alahsa", alahsa_zero)):  # R1: one point per house at most
        if zero:
            if len(zero) == 1:
                text = f"ركيزة «{zero[0]}» بلا أي فرصة مطروحة حالياً"
            elif len(zero) == 2:
                text = f"ركيزتا «{zero[0]}» و«{zero[1]}» بلا أي فرصة مطروحة حالياً"
            else:
                names = "، ".join(f"«{name}»" for name in zero)
                text = f"{counted(len(zero), 'ركيزة')} بلا أي فرصة مطروحة حالياً: {names}"
            points.append({"rule": "R1", "text": text,
                           "caption": HOUSE_NAME[house],
                           "href": _href(f"view=strategy&tab={house}")})
    if decision_old >= DECISION_MIN_COUNT:  # R2
        points.append({"rule": "R2", "text": waiting_sentence(decision_old), "caption": "صفحة المراجعة",
                       "href": _href("view=review")})
    if top_pillar is not None and top_share_pct > CONCENTRATION_PCT:  # R3
        points.append({"rule": "R3", "text": f"تتركز {pct_text(top_share_pct)} من الفرص في «{top_pillar['name']}»",
                       "caption": "الأحساء", "href": sector_list_href(top_pillar["sectors"])})
    if closing_14 >= 1:  # R4: source-stated deadlines only
        points.append({"rule": "R4", "text": closing_sentence(closing_14), "caption": "حسب نص المصدر",
                       "href": closing_href})
    return points[:MAX_POINTS]


def build(db, conditions: list, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    facts = collect_facts(db, conditions, now)
    local = saudi_now(now)
    if not facts["seeded"]:
        return _partial(db, conditions, now, local)
    figures = pillar_figures(facts)
    total = facts["counts"]["available_total"]
    alahsa_top = max(figures["alahsa"], key=lambda p: p["count"], default=None)
    top_share = (alahsa_top["count"] / total * 100) if (total and alahsa_top) else 0.0
    gaps = mapped_zero_pillars(figures)
    points = decision_points(
        ahda_zero=gaps["ahda"],
        alahsa_zero=gaps["alahsa"],
        decision_old=facts["decision_old"],
        top_pillar=alahsa_top,
        top_share_pct=top_share,
        closing_14=facts["closing_14"],
        closing_href=_href("view=opportunities&tab=list",
                           f"deadline_after={facts['today'].isoformat()}&deadline_before={facts['horizon'].isoformat()}"),
    )
    return {"seeded": True, "header": header_line(local), "title": title_line(local),
            "kpis": kpis(facts), "points": points, "empty_text": EMPTY_POINTS_TEXT if not points else "",
            "detail_note": DETAIL_NOTE, "strategy_href": _href("view=strategy&tab=alahsa"),
            "strategy_text": "الاستراتيجية: البيتان الاستراتيجيان وعدد الفرص في كل ركيزة"}


STRATEGY_PENDING_TEXT = "تظهر مؤشرات الاستراتيجية بعد تجهيز بيانات البيتين"


def _partial(db, conditions: list, now: datetime, local: datetime) -> dict:
    """Strategy data genuinely missing: the available total, R2 and R4 still show (they need no strategy data)."""
    today = local.date()
    horizon = today + timedelta(days=CLOSING_WINDOW_DAYS)
    total = db.execute(select(func.count()).select_from(Opportunity).where(*conditions)).scalar() or 0
    closing = 0
    for (raw,) in db.execute(select(Opportunity.submission_deadline).where(*conditions)).all():
        day = deadline_day(raw)
        if day is not None and today <= day <= horizon:
            closing += 1
    cutoff = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)) - timedelta(days=DECISION_AGE_DAYS)
    points = decision_points(ahda_zero=[], alahsa_zero=[], decision_old=count_old_decisions(db, cutoff),
                             top_pillar=None, top_share_pct=0.0, closing_14=closing,
                             closing_href=_href("view=opportunities&tab=list",
                                                f"deadline_after={today.isoformat()}&deadline_before={horizon.isoformat()}"))
    kpis = [
        {"label": "الفرص الاستثمارية المتاحة", "number": "—" if total == 0 else str(total),
         "sentence": "رصيد الأحساء الحالي من الفرص المطروحة عبر جميع المصادر", "href": _href("view=opportunities&tab=list")},
        {"label": "التوافق مع استراتيجية الهيئة", "number": "—", "sentence": STRATEGY_PENDING_TEXT,
         "href": _href("view=strategy&tab=ahda")},
        {"label": "تركّز الفرص", "number": "—", "sentence": STRATEGY_PENDING_TEXT,
         "href": _href("view=opportunities&tab=list")},
    ]
    return {"seeded": True, "partial": True, "header": header_line(local), "title": title_line(local),
            "kpis": kpis, "points": points, "empty_text": EMPTY_POINTS_TEXT if not points else "",
            "detail_note": DETAIL_NOTE, "strategy_href": _href("view=strategy&tab=alahsa"),
            "strategy_text": "الاستراتيجية: البيتان الاستراتيجيان وعدد الفرص في كل ركيزة"}
