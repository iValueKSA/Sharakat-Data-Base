"""«المتابعة التشغيلية» (ops_view): the operations page and its weekly PDF.

Deterministic code only; no runtime AI. NO per-staff data: nothing here names, ranks or splits anything by a staff
member. Decisions are counted as one total. Every number is computed once here and read by both the page and the PDF,
so they cannot disagree.

Definitions (the same as the review page, the export and the verifiers):
- open review item: a row of the four review tables whose status is PENDING or OPEN (as the review page lists them).
- available opportunity: the overview's definition (app.main._visitor_visible_conditions).
- dead link: every linked source record of the opportunity has link_status DEAD (app.link_status.dead_record_ids).
- rental with unclear duration: a temporary rental whose duration the source does not state (furas_duration).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select

from .arabic_count import counted
from .briefing import MONTHS, RIYADH_OFFSET, deadline_day, header_line, saudi_now
from .furas_duration import UNKNOWN_DURATION_LABEL, display_duration
from .link_status import dead_record_ids
from .models import (AuditEvent, DuplicateCandidate, InvestorAccount, InvestorFavourite, LocationReview, Opportunity,
                     OpportunityConflict, QualificationReview, SourceOpportunity)

# ---- thresholds (named; documented in docs/runbooks/operations-2026-12-20.md)
STALE_DAYS = 30          # a review item older than this is «أقدم من 30 يوماً» (danger tone)
YOUNG_DAYS = 7           # below this an item is young (success tone); from here to STALE_DAYS it is warning
DEADLINE_WINDOW_DAYS = 14
OLDEST_LIMIT = 5
DETAIL_LIMIT = 50        # titles listed under each data-quality issue
OPEN_STATUSES = ("PENDING", "OPEN")
PENDING_INVESTOR = "PENDING_APPROVAL"

# audit events that record one review decision each (one total on the page and in the PDF; never per person)
DECISION_EVENTS = (
    "REVIEW_FIELD_KEEP", "REVIEW_FIELD_USE_SOURCE", "REVIEW_DUPLICATE_MERGED", "REVIEW_DUPLICATE_REJECTED",
    "REVIEW_LOCATION_REJECTED", "REVIEW_QUALIFICATION_ACCEPTED", "REVIEW_QUALIFICATION_REJECTED",
    "REVIEW_SECTOR_INFERENCE_ACCEPTED", "REVIEW_STALE_CONDITION_RESOLVED", "REVIEW_STALE_RESOLVED_KEEP",
    "DUPLICATE_MERGED_GOVERNED",
)

TYPE_DUPLICATE = "مكرر محتمل"
TYPE_OWNER = "تعارض في الجهة المالكة"
TYPE_APPROVAL = "بانتظار الاعتماد"
TYPE_CLASSIFICATION = "مراجعة التصنيف"
TYPE_DATA = "تعارض في البيانات"
NO_STAGE = "غير متاح بعد"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def age_days(created: datetime | None, now: datetime) -> int:
    created = _utc(created)
    if created is None:
        return 0
    return max(0, (_utc(now) - created).days)


def age_tone(days: int) -> str:
    """success under 7 days, warning from 7 to 30, danger above 30."""
    if days < YOUNG_DAYS:
        return "success"
    if days <= STALE_DAYS:
        return "warning"
    return "danger"


def age_text(days: int) -> str:
    if days <= 0:
        return "منذ أقل من يوم"
    return f"منذ {counted(days, 'يوم')}"


def _title(db, master_id):
    master = db.get(Opportunity, master_id) if master_id else None
    return master.title_ar if master else "فرصة غير متاحة"


def open_items(db, now: datetime) -> list[dict]:
    """Every open item of the four review tables, oldest first. The same rows the review page lists as OPEN."""
    items: list[dict] = []
    for row in db.scalars(select(DuplicateCandidate).where(DuplicateCandidate.status.in_(OPEN_STATUSES))).all():
        items.append({"domain": "duplicate", "type": TYPE_DUPLICATE, "created": row.created_at,
                      "title": f"{_title(db, row.left_opportunity_id)} ↔ {_title(db, row.right_opportunity_id)}",
                      "masters": [row.left_opportunity_id, row.right_opportunity_id]})
    for row in db.scalars(select(LocationReview).where(LocationReview.status.in_(OPEN_STATUSES))).all():
        record = db.get(SourceOpportunity, row.source_record_id) if row.source_record_id else None
        items.append({"domain": "location", "type": TYPE_APPROVAL, "created": row.created_at, "title": row.title or "",
                      "masters": [record.master_opportunity_id] if record and record.master_opportunity_id else []})
    for row in db.scalars(select(QualificationReview).where(QualificationReview.status.in_(OPEN_STATUSES))).all():
        record = db.get(SourceOpportunity, row.source_record_id) if row.source_record_id else None
        items.append({"domain": "qualification", "type": TYPE_CLASSIFICATION, "created": row.created_at,
                      "title": row.title or "",
                      "masters": [record.master_opportunity_id] if record and record.master_opportunity_id else []})
    for row in db.scalars(select(OpportunityConflict).where(OpportunityConflict.status.in_(OPEN_STATUSES))).all():
        if row.conflict_type == "TAXONOMY_CONFLICT":
            kind, label = "taxonomy_conflict", TYPE_CLASSIFICATION
        elif row.field_name == "opportunity_owner":
            kind, label = "field_conflict", TYPE_OWNER
        else:
            kind, label = "field_conflict", TYPE_DATA
        items.append({"domain": kind, "type": label, "created": row.detected_at,
                      "title": _title(db, row.opportunity_id), "masters": [row.opportunity_id]})
    items.sort(key=lambda item: _utc(item["created"]) or datetime.min.replace(tzinfo=timezone.utc))
    for item in items:
        item["age"] = age_days(item["created"], now)
    return items


def open_master_ids(items: list[dict]) -> set[int]:
    return {mid for item in items for mid in item["masters"] if mid}


def decision_queue(items: list[dict]) -> dict:
    old = sum(1 for item in items if item["age"] > STALE_DAYS)
    return {"open": len(items), "old": old}


# ---- data quality (available opportunities)

ISSUE_KEYS = ("owner", "area", "city", "sector", "dead_link", "rental_duration")
ISSUE_LABELS = {"owner": "بلا جهة مالكة", "area": "بلا مساحة", "city": "بلا مدينة", "sector": "بلا قطاع",
                "dead_link": "رابط معطل", "rental_duration": "إيجار بمدة غير واضحة"}


def data_quality(db, conditions: list) -> dict:
    masters = db.scalars(select(Opportunity).where(*conditions).order_by(Opportunity.id)).all()
    ids = [m.id for m in masters]
    dead = dead_record_ids(db)
    linked: dict[int, list[int]] = {}
    if ids:
        for record_id, master_id in db.execute(select(SourceOpportunity.id, SourceOpportunity.master_opportunity_id)
                                               .where(SourceOpportunity.master_opportunity_id.in_(ids))).all():
            linked.setdefault(master_id, []).append(record_id)
    issues: dict[str, list[dict]] = {key: [] for key in ISSUE_KEYS}
    with_issue: set[int] = set()
    for m in masters:
        flags = []
        if not (m.opportunity_owner or "").strip():
            flags.append("owner")
        if m.land_area_sqm is None:
            flags.append("area")
        if not (m.city or "").strip():
            flags.append("city")
        if not (m.sector or "").strip():
            flags.append("sector")
        records = linked.get(m.id, [])
        if records and all(rid in dead for rid in records):
            flags.append("dead_link")
        if display_duration(m).get("duration_text") == UNKNOWN_DURATION_LABEL and _is_rental(m):
            flags.append("rental_duration")
        for key in flags:
            issues[key].append({"id": m.id, "title": m.title_ar})
            with_issue.add(m.id)
    return {"available": len(masters), "with_issue": len(with_issue), "issues": issues}


def _is_rental(m) -> bool:
    from .furas_duration import _is_temporary_rental
    return _is_temporary_rental(m)


def quality_breakdown(quality: dict) -> str:
    counts = {key: len(quality["issues"][key]) for key in ISSUE_KEYS}
    return " · ".join(f"{ISSUE_LABELS[key]}: {counts[key]}" for key in ISSUE_KEYS)


# ---- deadlines within the window (the same definition as briefing R4)

def deadlines(db, conditions: list, today: date) -> dict:
    horizon = today + timedelta(days=DEADLINE_WINDOW_DAYS)
    available = 0
    dated = 0
    closing = 0
    for (raw,) in db.execute(select(Opportunity.submission_deadline).where(*conditions)).all():
        available += 1
        day = deadline_day(raw)
        if day is not None:
            dated += 1
            if today <= day <= horizon:
                closing += 1
    return {"closing": closing, "dated": dated, "available": available, "horizon": horizon}


# ---- investors awaiting admin approval

def investors_pending(db) -> int:
    return int(db.scalar(select(func.count(InvestorAccount.id)).where(InvestorAccount.status == PENDING_INVESTOR)) or 0)


# ---- funnel: stages from existing fields only

def funnel(db, conditions: list, items: list[dict]) -> list[dict]:
    from sqlalchemy import func
    raw_total = int(db.scalar(select(func.count(Opportunity.id)).where(Opportunity.merged_into_id.is_(None))) or 0)
    under_review = len(open_master_ids(items))
    available = int(db.scalar(select(func.count(Opportunity.id)).where(*conditions)) or 0)
    favourites = int(db.scalar(select(func.count(func.distinct(InvestorFavourite.opportunity_id)))) or 0)
    stages = [
        {"key": "seen", "label": "مرصودة", "count": raw_total},
        {"key": "review", "label": "قيد المراجعة", "count": under_review},
        {"key": "approved", "label": "معتمدة", "count": None},
        {"key": "published", "label": "منشورة", "count": available},
        {"key": "interest", "label": "عليها اهتمام", "count": favourites},
        {"key": "offered", "label": "مطروحة / مرساة", "count": None},
    ]
    previous = None
    for stage in stages:
        stage["conversion"] = None
        if stage["count"] is not None and previous is not None and previous["count"] is not None:
            stage["conversion"] = round(stage["count"] / previous["count"] * 100, 1) if previous["count"] else None
        previous = stage if stage["count"] is not None else None
    return stages


def pct_text(value: float | None) -> str | None:
    if value is None:
        return None
    return f"{value:.1f}".rstrip("0").rstrip(".") + "%"


# ---- the week (Sunday to Saturday, Saudi time)

def week_window(now: datetime) -> dict:
    local = saudi_now(now)
    today = local.date()
    start = today - timedelta(days=(today.weekday() + 1) % 7)
    end = start + timedelta(days=7)
    utc_start = datetime.combine(start, time(0, 0), tzinfo=timezone.utc) - RIYADH_OFFSET
    utc_end = datetime.combine(end, time(0, 0), tzinfo=timezone.utc) - RIYADH_OFFSET
    return {"start": start, "end": end - timedelta(days=1), "utc_start": utc_start, "utc_end": utc_end}


def _day_label(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def weekly(db, conditions: list, now: datetime, items: list[dict]) -> dict:
    window = week_window(now)
    new_by_source: dict[str, int] = {}
    new_total = 0
    for platform, first_seen in db.execute(select(Opportunity.primary_publication_platform, Opportunity.first_seen_at)
                                           .where(*conditions)).all():
        seen = _utc(first_seen)
        if seen is not None and window["utc_start"] <= seen < window["utc_end"]:
            new_total += 1
            key = platform or "غير محدد"
            new_by_source[key] = new_by_source.get(key, 0) + 1
    decisions = 0
    for (created,) in db.execute(select(AuditEvent.created_at).where(AuditEvent.event_type.in_(DECISION_EVENTS))).all():
        created = _utc(created)
        if created is not None and window["utc_start"] <= created < window["utc_end"]:
            decisions += 1
    return {"label": f"من {_day_label(window['start'])} إلى {_day_label(window['end'])}",
            "new_total": new_total,
            "new_by_source": sorted(new_by_source.items(), key=lambda pair: (-pair[1], pair[0])),
            "decisions": decisions,
            "older": decision_queue(items)["old"]}


# ---- the page

def build(db, conditions: list, now: datetime) -> dict:
    local = saudi_now(now)
    today = local.date()
    items = open_items(db, now)
    queue = decision_queue(items)
    quality = data_quality(db, conditions)
    dl = deadlines(db, conditions, today)
    pending = investors_pending(db)
    stages = funnel(db, conditions, items)
    week = weekly(db, conditions, now, items)

    if queue["open"]:
        banner = {"count": queue["open"], "tone": "warning", "text": f"يحتاج قرارك الآن: {counted(queue['open'], 'عنصر')}",
                  "sub": "قرارات تنتظر مراجعتك في صفحة المراجعة", "button": "ابدأ المراجعة", "href": "?view=review"}
    else:
        banner = {"count": 0, "tone": "success", "text": "لا توجد عناصر بانتظار قرارك", "sub": "", "button": None,
                  "href": "?view=review"}

    queue_sub = (f"منها {counted(queue['old'], 'عنصر')} أقدم من {STALE_DAYS} يوماً" if queue["old"]
                 else f"لا يوجد منها ما هو أقدم من {STALE_DAYS} يوماً")
    queue_tone = "success" if queue["open"] == 0 else ("danger" if queue["old"] >= 5 else "warning")
    closing_href = (f"?view=opportunities&tab=list&deadline_after={today.isoformat()}"
                    f"&deadline_before={dl['horizon'].isoformat()}")
    cards = [
        {"key": "queue", "title": "طابور القرارات", "number": str(queue["open"]), "sub": queue_sub,
         "tone": queue_tone, "href": "?view=review"},
        {"key": "quality", "title": "جودة البيانات", "number": str(quality["with_issue"]),
         "sub": quality_breakdown(quality), "tone": "success" if quality["with_issue"] == 0 else "warning",
         "href": "?view=opportunities&tab=list"},
        {"key": "deadlines", "title": f"تواريخ إغلاق خلال {DEADLINE_WINDOW_DAYS} يوماً", "number": str(dl["closing"]),
         "sub": f"حسب نص المصدر · التغطية: {dl['dated']} من {dl['available']}",
         "tone": "success" if dl["closing"] == 0 else "warning", "href": closing_href},
        {"key": "investors", "title": "طلبات المستثمرين", "number": str(pending),
         "sub": "تسجيلات بانتظار موافقتك", "tone": "success" if pending == 0 else "warning",
         "href": "?view=investors&tab=pending"},
    ]
    oldest = [{"type": item["type"], "title": item["title"], "age": item["age"], "age_text": age_text(item["age"]),
               "tone": age_tone(item["age"]), "href": "?view=review"} for item in items[:OLDEST_LIMIT]]
    first = stages[0]["count"] or 0
    stage_rows = []
    for stage in stages:
        stage_rows.append({"key": stage["key"], "label": stage["label"],
                           "count": stage["count"], "text": "" if stage["count"] is not None else NO_STAGE,
                           "conversion": stage["conversion"], "conversion_text": pct_text(stage["conversion"]),
                           "share": round(stage["count"] / first * 100, 1) if stage["count"] is not None and first else 0.0})
    return {"header": header_line(local), "title": "المتابعة التشغيلية", "banner": banner, "cards": cards,
            "details": {"quality": {key: quality["issues"][key][:DETAIL_LIMIT] for key in ISSUE_KEYS},
                        "quality_labels": ISSUE_LABELS, "quality_total": {key: len(quality["issues"][key]) for key in ISSUE_KEYS}},
            "oldest": oldest, "funnel": stage_rows,
            "weekly": {"label": week["label"], "new_total": week["new_total"], "decisions": week["decisions"],
                       "older": week["older"], "by_source": week["new_by_source"], "href": "/api/operations-weekly.pdf"},
            "stale_days": STALE_DAYS}


def nav_counts(db, perms: set[str]) -> dict:
    """Sidebar badges: open review items (review_decide), pending investors (investors_approve) and open HIGH or
    CRITICAL alerts (alerts_business or alerts_technical). None when the user may not see the count."""
    from .models import AlertEvent
    review = len(open_items(db, datetime.now(timezone.utc))) if "review_decide" in perms else None
    investors = investors_pending(db) if "investors_approve" in perms else None
    alerts = None
    if perms & {"alerts_business", "alerts_technical"}:
        alerts = int(db.scalar(select(func.count(AlertEvent.id)).where(AlertEvent.status == "OPEN",
                     AlertEvent.severity.in_(("HIGH", "CRITICAL")))) or 0)
    return {"review": review, "investors": investors, "alerts": alerts}
