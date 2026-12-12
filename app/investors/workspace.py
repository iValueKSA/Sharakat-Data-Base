"""Investor workspace ("مساحتي الاستثمارية"): cards, saved list, compare, deadlines, calendar file, apply steps.

Rules that hold everywhere in this module:
  * Every investor query is scoped to the signed-in investor. Another investor's favourite or note is "not found".
  * Links come only from the shared source-link rule (preferred_official_record / resolve_source_link) and the
    verified document rule (_verified_opportunity_documents). A link with an active recorded 404 is never returned.
  * "كيف أتقدم؟" steps use only stored source fields and official links. No fee, amount or procedure is invented:
    when a value is missing the step says so and points to the official source page.
  * Matching stays indicative: the disclaimer is always returned with the list.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import select

from ..availability import available_condition
from ..booklet_price import price_by_master, public_price_for
from ..models import InvestorFavourite, Opportunity
from ..source_links import UNAVAILABLE_CONFIRMED, preferred_official_record
from ..status_lifecycle import local_today
from .matching import DISCLAIMER, count_profile, profile_from_answers, rank_profile, split_sections
from .questionnaire import current_version, definition_payload, latest_answers
from .settings import DEFAULT_TIERS, location_radius_km
from .tiers import kind_of, tier_of, tier_range_text

PRIORITY_SECTORS = ("السياحة", "الزراعة", "الخدمات اللوجستية", "الثقافة")
MAX_COMPARE = 3
MAX_CARDS = 60
MAX_MAP_POINTS = 1000  # every matched opportunity with coordinates, not only the cards shown
NOTE_MAX = 1000
LEVEL_HIGH, LEVEL_MID = 70, 50
KIND_LABEL = {"rental": "تأجير قصير", "investment": "استثمار طويل الأمد"}
BOOKLET_CATEGORY = "TERMS_AND_CONDITIONS_BOOKLET"
CONTRACT_CATEGORY = "DRAFT_CONTRACT"


def _m():
    from .. import main as main_module  # lazy: main imports the investor router at its own import time
    return main_module


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _parse_day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def deadline_info(value: str | None, today: date) -> dict:
    day = _parse_day(value)
    if day is None:
        return {"date": None, "days_left": None, "label": "الموعد غير محدد", "closing_soon": False, "passed": False}
    days = (day - today).days
    if days < 0:
        label = "انتهى الموعد"
    elif days == 0:
        label = "آخر يوم اليوم"
    else:
        label = f"باقي {days} يوماً"
    return {"date": day.isoformat(), "days_left": days, "label": label,
            "closing_soon": 0 <= days <= 30, "passed": days < 0}


def level_of(score: int) -> str:
    if score >= LEVEL_HIGH:
        return "high"
    if score >= LEVEL_MID:
        return "mid"
    return "low"


def _links(db, opportunity: Opportunity) -> dict:
    """Official links for one opportunity: the source page, booklet and draft-contract destinations."""
    from ..document_collection.booklet_scope import active_not_found_ids
    not_found = active_not_found_ids(db)
    _, source_link = preferred_official_record(opportunity.source_records, not_found)
    # The shared rule keeps a dead record's URL, marked UNAVAILABLE_CONFIRMED, for the staff page. An investor
    # never gets a link that is marked unavailable.
    source_page = None if source_link.get("link_health") == UNAVAILABLE_CONFIRMED else source_link.get("url")
    booklets, contracts = [], []
    for doc in _m()._verified_opportunity_documents(db, opportunity):
        if doc.get("source_opportunity_id") is not None and doc.get("source_opportunity_id") in _dead_source_ids(opportunity, not_found):
            continue
        level = doc.get("investor_access_level")
        if doc.get("document_category") == BOOKLET_CATEGORY:
            if level == "DIRECT_DOWNLOAD" and doc.get("link_url"):
                booklets.append({"label": "تحميل الكراسة من المصدر الرسمي", "url": doc["link_url"], "access": level})
            elif level == "PURCHASE_REQUIRED":
                url = doc.get("official_purchase_url") or doc.get("source_opportunity_url")
                if url:
                    booklets.append({"label": "شراء الكراسة من المنصة الرسمية", "url": url, "access": level})
            elif level == "OFFICIAL_PAGE_ONLY" and doc.get("source_opportunity_url"):
                booklets.append({"label": "صفحة الكراسة في المصدر الرسمي", "url": doc["source_opportunity_url"], "access": level})
        elif doc.get("document_category") == CONTRACT_CATEGORY and level == "DIRECT_DOWNLOAD" and doc.get("link_url"):
            contracts.append({"label": "مسودة العقد", "url": doc["link_url"]})
    return {"source_page": source_page, "booklets": booklets, "contracts": contracts}


def _dead_source_ids(opportunity: Opportunity, not_found: set) -> set:
    return {record.id for record in opportunity.source_records if record.id in not_found}


def _price(db, opportunity_id: int) -> dict | None:
    return public_price_for(price_by_master(db, [opportunity_id]).get(opportunity_id))


def apply_steps(opportunity: Opportunity, links: dict, price: dict | None, deadline: dict) -> list[dict]:
    """How to apply, built only from stored source data and official links."""
    steps = []
    if links["booklets"]:
        first = links["booklets"][0]
        steps.append({"text": "احصل على كراسة الشروط من المصدر الرسمي.", "url": first["url"], "link_label": first["label"]})
    elif price is not None and price.get("class") in ("FREE", "PAID"):
        steps.append({"text": f"كراسة الشروط: {price['display']}.", "url": None, "link_label": None})
    else:
        steps.append({"text": "لم يُذكر في المصدر ما إذا كانت هناك كراسة شروط. راجع صفحة الفرصة في المصدر الرسمي.",
                      "url": None, "link_label": None})
    if deadline["date"]:
        steps.append({"text": f"قدّم قبل {deadline['date']} ({deadline['label']}).", "url": None, "link_label": None})
    else:
        steps.append({"text": "موعد التقديم غير مذكور في المصدر. راجع صفحة الفرصة في المصدر الرسمي.", "url": None, "link_label": None})
    if links["source_page"]:
        steps.append({"text": "تفاصيل ومتطلبات التقديم في صفحة الفرصة بالمصدر الرسمي.", "url": links["source_page"],
                      "link_label": "صفحة الفرصة في المصدر الرسمي"})
    if links["contracts"]:
        steps.append({"text": "يتوفر مسودة عقد للاطلاع عليها قبل التقديم.", "url": links["contracts"][0]["url"],
                      "link_label": "مسودة العقد"})
    return steps


def card_for(db, opportunity: Opportunity, *, score: int, reasons: list, chips: list, gaps: list,
             today: date, thresholds: dict, saved: dict, last_visit: datetime | None) -> dict:
    kind = kind_of(opportunity.opportunity_type)
    tier = tier_of(opportunity.opportunity_type, opportunity.land_area_sqm, thresholds)
    deadline = deadline_info(opportunity.submission_deadline, today)
    links = _links(db, opportunity)
    price = _price(db, opportunity.id)
    first_seen = _utc(opportunity.first_seen_at)
    is_new = bool(last_visit and first_seen and first_seen > last_visit)
    return {
        "id": opportunity.id,
        "title": opportunity.title_ar,
        "sector": opportunity.sector,
        "city": opportunity.city,
        "district": opportunity.district,
        "latitude": opportunity.latitude,
        "longitude": opportunity.longitude,
        "opportunity_type": KIND_LABEL.get(kind) if kind else None,
        "land_area_sqm": opportunity.land_area_sqm,
        "size_tier": tier,
        "size_note": tier_range_text(kind, tier, thresholds) if tier else None,
        "score": min(100, score),
        "level": level_of(min(100, score)),
        "chips": chips,
        "why": reasons,
        "data_gaps": gaps,
        "deadline": deadline,
        "booklet": price,
        "links": links,
        "steps": apply_steps(opportunity, links, price, deadline),
        "saved": opportunity.id in saved,
        "note": saved.get(opportunity.id),
        "is_new": is_new,
    }


def workspace_count(db, profile: dict, thresholds: dict | None = None) -> int:
    """Number of matched opportunities for a profile that is not saved yet (wizard live counter)."""
    return count_profile(db, profile, thresholds=thresholds or DEFAULT_TIERS)


def _answer_chips(db, version, values: dict) -> list[dict]:
    if version is None:
        return []
    definition = definition_payload(db, version)
    chips = []
    for question in definition["questions"]:
        picked = values.get(question["key"]) or []
        if not picked:
            continue
        labels = {option["key"]: option["label"] for option in question["options"]}
        chips.append({"key": question["key"], "question": question["label"],
                      "values": [labels.get(key, key) for key in picked]})
    return chips


def saved_map(db, investor_id: int) -> dict:
    rows = db.scalars(select(InvestorFavourite).where(InvestorFavourite.investor_id == investor_id)).all()
    return {row.opportunity_id: row.note or "" for row in rows}


def workspace(db, account, *, today: date | None = None, thresholds: dict | None = None) -> dict:
    """Everything the dashboard needs in one call. Read-only: the visit is recorded by `record_visit`."""
    today = today or local_today()
    thresholds = thresholds or DEFAULT_TIERS
    version, values = latest_answers(db, account.id)
    last_visit = _utc(account.last_visit_at)
    base = {"me": {"name": account.display_name, "email": account.email}, "disclaimer": DISCLAIMER,
            "last_visit_at": last_visit.isoformat() if last_visit else None,
            "priority_sectors": list(PRIORITY_SECTORS), "answers_version": version.version_no if version else None}
    profile = profile_from_answers(db, version, values)
    if profile is None:
        base.update({"complete": False, "chips": _answer_chips(db, version, values), "items": [],
                     "kpis": {"matched": 0, "closing_30": 0, "new_since_visit": 0}})
        return base
    saved = saved_map(db, account.id)
    radius = location_radius_km(db)
    matched, other = split_sections(rank_profile(db, profile, today=today, thresholds=thresholds, radius_km=radius))

    def cards(rows):
        return [card_for(db, row["opportunity"], score=row["score"], reasons=row["reasons"], chips=row["chips"],
                         gaps=row["gaps"], today=today, thresholds=thresholds, saved=saved, last_visit=last_visit)
                for row in rows[:MAX_CARDS]]

    points = []
    for row in matched:
        opportunity = row["opportunity"]
        if opportunity.latitude is None or opportunity.longitude is None:
            continue
        if len(points) >= MAX_MAP_POINTS:
            break
        score = min(100, row["score"])
        points.append({"id": opportunity.id, "title": opportunity.title_ar, "sector": opportunity.sector,
                       "city": opportunity.city, "latitude": opportunity.latitude, "longitude": opportunity.longitude,
                       "score": score, "level": level_of(score),
                       "deadline": deadline_info(opportunity.submission_deadline, today),
                       "links": {"source_page": _links(db, opportunity)["source_page"]}})
    with_xy = sum(1 for row in matched if row["opportunity"].latitude is not None
                  and row["opportunity"].longitude is not None)
    closing = sum(1 for row in matched if deadline_info(row["opportunity"].submission_deadline, today)["closing_soon"])
    new_count = sum(1 for row in matched if _utc(row["opportunity"].first_seen_at) and last_visit
                    and _utc(row["opportunity"].first_seen_at) > last_visit)
    base.update({"complete": True, "chips": _answer_chips(db, version, values), "items": cards(matched),
                 "other_items": cards(other), "other_total": len(other),
                 "total": len(matched), "favourites_count": len(saved), "location_radius_km": radius,
                 "map": {"points": points, "matched": len(matched), "with_coordinates": with_xy,
                         "without_coordinates": len(matched) - with_xy},
                 "kpis": {"matched": len(matched), "closing_30": closing, "new_since_visit": new_count}})
    return base


def record_visit(db, account, *, now: datetime | None = None) -> datetime | None:
    """Store this visit. Returns the previous visit time so the page can show what is new since then."""
    previous = _utc(account.last_visit_at)
    account.last_visit_at = now or datetime.now(timezone.utc)
    return previous


def _available_opportunity(db, opportunity_id: int) -> Opportunity | None:
    return db.scalar(select(Opportunity).where(Opportunity.id == opportunity_id,
                                               Opportunity.merged_into_id.is_(None), available_condition()))


def favourites(db, account, *, today: date | None = None, thresholds: dict | None = None) -> list[dict]:
    today = today or local_today()
    thresholds = thresholds or DEFAULT_TIERS
    rows = db.scalars(select(InvestorFavourite).where(InvestorFavourite.investor_id == account.id)
                      .order_by(InvestorFavourite.created_at.desc())).all()
    out = []
    for row in rows:
        opportunity = db.get(Opportunity, row.opportunity_id)
        if opportunity is None:
            continue
        kind = kind_of(opportunity.opportunity_type)
        tier = tier_of(opportunity.opportunity_type, opportunity.land_area_sqm, thresholds)
        deadline = deadline_info(opportunity.submission_deadline, today)
        links = _links(db, opportunity)
        out.append({"id": opportunity.id, "title": opportunity.title_ar, "sector": opportunity.sector,
                    "city": opportunity.city, "opportunity_type": KIND_LABEL.get(kind) if kind else None,
                    "size_tier": tier, "deadline": deadline, "booklet": _price(db, opportunity.id),
                    "links": links, "note": row.note or "", "saved_at": _iso(row.created_at)})
    return out


def _iso(value):
    return _utc(value).isoformat() if value else None


def add_favourite(db, account, opportunity_id: int) -> dict:
    opportunity = _available_opportunity(db, opportunity_id)
    if opportunity is None:
        raise HTTPException(404, "الفرصة غير متاحة للحفظ.")
    existing = db.scalar(select(InvestorFavourite).where(InvestorFavourite.investor_id == account.id,
                                                         InvestorFavourite.opportunity_id == opportunity.id))
    if existing is None:
        db.add(InvestorFavourite(investor_id=account.id, opportunity_id=opportunity.id, note=None,
                                 created_at=datetime.now(timezone.utc)))
    return {"ok": True, "id": opportunity.id, "saved": True}


def remove_favourite(db, account, opportunity_id: int) -> dict:
    row = db.scalar(select(InvestorFavourite).where(InvestorFavourite.investor_id == account.id,
                                                    InvestorFavourite.opportunity_id == opportunity_id))
    if row is None:
        raise HTTPException(404, "هذه الفرصة غير موجودة في قائمتك.")
    db.delete(row)
    return {"ok": True, "id": opportunity_id, "saved": False}


def set_note(db, account, opportunity_id: int, note: str | None) -> dict:
    row = db.scalar(select(InvestorFavourite).where(InvestorFavourite.investor_id == account.id,
                                                    InvestorFavourite.opportunity_id == opportunity_id))
    if row is None:
        raise HTTPException(404, "هذه الفرصة غير موجودة في قائمتك.")
    cleaned = (note or "").strip()
    if len(cleaned) > NOTE_MAX:
        raise HTTPException(422, f"الملاحظة أطول من {NOTE_MAX} حرف.")
    row.note = cleaned or None
    row.updated_at = datetime.now(timezone.utc)
    return {"ok": True, "id": opportunity_id, "note": cleaned}


def compare(db, account, ids: list[int], *, today: date | None = None, thresholds: dict | None = None) -> dict:
    today = today or local_today()
    thresholds = thresholds or DEFAULT_TIERS
    unique = list(dict.fromkeys(ids))
    if not unique:
        raise HTTPException(422, "اختر فرصة واحدة على الأقل للمقارنة.")
    if len(unique) > MAX_COMPARE:
        raise HTTPException(422, f"يمكن مقارنة {MAX_COMPARE} فرص كحد أقصى.")
    items = []
    for opportunity_id in unique:
        opportunity = _available_opportunity(db, opportunity_id)
        if opportunity is None:
            raise HTTPException(404, "إحدى الفرص غير متاحة للمقارنة.")
        kind = kind_of(opportunity.opportunity_type)
        tier = tier_of(opportunity.opportunity_type, opportunity.land_area_sqm, thresholds)
        deadline = deadline_info(opportunity.submission_deadline, today)
        links = _links(db, opportunity)
        price = _price(db, opportunity.id)
        items.append({
            "id": opportunity.id, "title": opportunity.title_ar,
            "opportunity_type": KIND_LABEL.get(kind) if kind else None,
            "land_area_sqm": opportunity.land_area_sqm,
            "size_tier": tier,
            "duration_years": opportunity.contract_duration_years,
            "deadline": deadline,
            "booklet": price,
            "sector": opportunity.sector,
            "location": " · ".join(part for part in [opportunity.city, opportunity.district] if part),
            "source_page": links["source_page"],
        })
    return {"items": items, "disclaimer": DISCLAIMER}


def timeline(db, account, *, today: date | None = None, thresholds: dict | None = None) -> list[dict]:
    """Saved opportunities and top matches with a future deadline, soonest first."""
    today = today or local_today()
    thresholds = thresholds or DEFAULT_TIERS
    entries: dict[int, dict] = {}
    for item in favourites(db, account, today=today, thresholds=thresholds):
        if item["deadline"]["date"] and not item["deadline"]["passed"]:
            entries[item["id"]] = {"id": item["id"], "title": item["title"], "date": item["deadline"]["date"],
                                   "days_left": item["deadline"]["days_left"], "source": "saved",
                                   "source_page": item["links"]["source_page"]}
    version, values = latest_answers(db, account.id)
    profile = profile_from_answers(db, version, values)
    if profile is not None:
        matched, _ = split_sections(rank_profile(db, profile, today=today, thresholds=thresholds))
        for row in matched[:MAX_CARDS]:
            opportunity = row["opportunity"]
            deadline = deadline_info(opportunity.submission_deadline, today)
            if deadline["date"] and not deadline["passed"] and opportunity.id not in entries:
                entries[opportunity.id] = {"id": opportunity.id, "title": opportunity.title_ar, "date": deadline["date"],
                                           "days_left": deadline["days_left"], "source": "match",
                                           "source_page": _links(db, opportunity)["source_page"]}
    return sorted(entries.values(), key=lambda entry: (entry["date"], entry["id"]))


def _ics_escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n")
            .replace("\n", "\\n").replace("\r", ""))


def ics_for(db, account, opportunity_id: int, *, now: datetime | None = None) -> tuple[str, str]:
    """(filename, calendar text). One all-day event on the deadline, with the official link when one exists."""
    opportunity = _available_opportunity(db, opportunity_id)
    if opportunity is None:
        raise HTTPException(404, "الفرصة غير متاحة.")
    day = _parse_day(opportunity.submission_deadline)
    if day is None:
        raise HTTPException(404, "لا يوجد موعد تقديم في المصدر لإضافته إلى التقويم.")
    links = _links(db, opportunity)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    description = "موعد التقديم حسب المصدر الرسمي. التطابق استرشادي."
    if links["source_page"]:
        description += f" الرابط: {links['source_page']}"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Sharakat//Investor workspace//AR", "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:opportunity-{opportunity.id}-{day.strftime('%Y%m%d')}@sharakat",
        f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
        f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
        f"SUMMARY:{_ics_escape('آخر موعد للتقديم: ' + opportunity.title_ar)}",
        f"DESCRIPTION:{_ics_escape(description)}",
    ]
    if links["source_page"]:
        lines.append(f"URL:{links['source_page']}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return f"deadline-{opportunity.id}.ics", "\r\n".join(lines) + "\r\n"
