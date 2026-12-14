"""Investor questionnaire: versioned definition, answers kept under the version they were given, admin editing rules."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select

from ..models import InvestorProfileAnswer, QuestionnaireOption, QuestionnaireQuestion, QuestionnaireVersion
from ..standardization import SECTOR_CHOICE_LABELS
from .towns import ANY_LOCATION, TOWN_CENTRES

MATCHING = "MATCHING"
INFO = "INFO"
LOCATIONS = ("الأحساء", "العقير", "العمران", "سلوى")  # version 1 options only (history)
TOWN_OPTIONS = tuple(TOWN_CENTRES)  # version 2 (2026-12-13): the five sourced centres, chosen on the map
LEGACY_CITY_MAPS = set(LOCATIONS)

# Version 1 (owner decisions, 2026-12-10). Matching questions are locked: options may be relabelled and reordered,
# never deleted, and the question itself cannot be removed or re-dimensioned.
SEED_V1 = [
    {"key": "investor_type", "label": "ما نوع المستثمر؟", "dimension": "INVESTOR_TYPE", "multi": False, "locked": True,
     "options": [("individual", "فرد", None), ("sme", "منشأة صغيرة ومتوسطة", None),
                 ("large_company", "شركة كبيرة", None), ("fund", "صندوق أو جهة استثمارية", None)]},
    {"key": "budget", "label": "ما الميزانية التقريبية؟", "dimension": "BUDGET", "multi": False, "locked": True,
     "options": [("under_500k", "أقل من 500 ألف ريال", "under_500k"),
                 ("500k_5m", "500 ألف – 5 مليون ريال", "500k_5m"),
                 ("5m_50m", "5 – 50 مليون ريال", "5m_50m"),
                 ("over_50m", "أكثر من 50 مليون ريال", "over_50m")]},
    {"key": "sectors", "label": "ما القطاعات التي تهمك؟ (يمكن اختيار أكثر من قطاع)", "dimension": "SECTOR", "multi": True,
     "locked": True,
     "options": [(f"sector_{i}", label, label) for i, label in enumerate(SECTOR_CHOICE_LABELS)]
                + [("other", "أخرى", "أخرى")]},
    {"key": "opportunity_kind", "label": "ما نوع الفرصة التي تبحث عنها؟", "dimension": "OPPORTUNITY_KIND", "multi": False,
     "locked": True,
     "options": [("short_rent", "تأجير قصير", "تأجير مؤقت"), ("long_investment", "استثمار طويل الأمد", "استثمار"),
                 ("both", "الاثنين", "*")]},
    {"key": "location", "label": "ما الموقع المفضل في الأحساء؟", "dimension": "LOCATION", "multi": False, "locked": True,
     "options": [(f"city_{i}", city, city) for i, city in enumerate(LOCATIONS)] + [("any", "لا فرق", "*")]},
    {"key": "timeline", "label": "متى تريد البدء؟", "dimension": "TIMELINE", "multi": False, "locked": True,
     "options": [("now", "فوراً", "NOW"), ("six_months", "خلال 6 أشهر", "6M"), ("later", "لاحقاً", "LATER")]},
]
MATCHING_KEYS = {q["key"] for q in SEED_V1 if q["dimension"]}
# Budget bands are the owner's labels; the tier rules live in matching.py.


def current_version(db):
    """The newest published version: the one investors see and answer."""
    return db.scalar(select(QuestionnaireVersion).where(QuestionnaireVersion.published_at.isnot(None))
                     .order_by(QuestionnaireVersion.version_no.desc()).limit(1))


def questions_of(db, version_id: int):
    questions = db.scalars(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == version_id,
                                                              QuestionnaireQuestion.active.is_(True))
                           .order_by(QuestionnaireQuestion.position, QuestionnaireQuestion.id)).all()
    options = {}
    for question in questions:
        options[question.id] = db.scalars(select(QuestionnaireOption).where(
            QuestionnaireOption.question_id == question.id, QuestionnaireOption.active.is_(True))
            .order_by(QuestionnaireOption.position, QuestionnaireOption.id)).all()
    return questions, options


def definition_payload(db, version) -> dict:
    """What investors see: active questions only, in order."""
    questions, options = questions_of(db, version.id)
    return {"version_no": version.version_no, "questions": [
        {"key": q.question_key, "label": q.label_ar, "kind": q.kind, "dimension": q.matching_dimension,
         "multi": q.multi_select, "locked": q.is_locked,
         "required": q.kind == MATCHING or bool(q.is_required),
         "options": [{"key": o.option_key, "label": o.label_ar} for o in options[q.id]]} for q in questions]}


def all_rows(db, version_id: int):
    """Every question and option of a version, including hidden ones (admin editor and copies only)."""
    questions = db.scalars(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == version_id)
                           .order_by(QuestionnaireQuestion.position, QuestionnaireQuestion.id)).all()
    options = {q.id: db.scalars(select(QuestionnaireOption).where(QuestionnaireOption.question_id == q.id)
                                .order_by(QuestionnaireOption.position, QuestionnaireOption.id)).all() for q in questions}
    return questions, options


def admin_definition(db, version) -> dict:
    """The editor's view: every question and option with its active flag, required flag and map targets."""
    questions, options = all_rows(db, version.id)
    return {"version_no": version.version_no, "questions": [
        {"key": q.question_key, "label": q.label_ar, "kind": q.kind, "dimension": q.matching_dimension,
         "multi": q.multi_select, "locked": q.is_locked, "active": q.active,
         "required": q.kind == MATCHING or bool(q.is_required),
         "options": [{"key": o.option_key, "label": o.label_ar, "maps_to": o.maps_to, "active": o.active}
                     for o in options[q.id]]} for q in questions]}


def history(db) -> list[dict]:
    from ..models import User
    rows = db.scalars(select(QuestionnaireVersion).order_by(QuestionnaireVersion.version_no.desc())).all()
    out = []
    for v in rows:
        author = db.get(User, v.created_by_user_id) if v.created_by_user_id else None
        out.append({"version_no": v.version_no, "note": v.note,
                    "published_at": v.published_at.isoformat() if v.published_at else None,
                    "saved_by": (author.display_name or author.email) if author else "—"})
    return out


def seed_v1(db, actor_user_id: int | None = None):
    """Create version 1 from SEED_V1. Idempotent: does nothing when any version exists. Returns the version or None."""
    if db.scalar(select(func.count(QuestionnaireVersion.id))):
        return None
    version = QuestionnaireVersion(version_no=1, note="الإصدار الأول", created_at=datetime.now(timezone.utc),
                                   published_at=datetime.now(timezone.utc), created_by_user_id=actor_user_id)
    db.add(version)
    db.flush()
    for position, spec in enumerate(SEED_V1, start=1):
        question = QuestionnaireQuestion(version_id=version.id, question_key=spec["key"], label_ar=spec["label"],
                                         kind=MATCHING, matching_dimension=spec["dimension"], multi_select=spec["multi"],
                                         is_locked=spec["locked"], position=position, active=True)
        db.add(question)
        db.flush()
        for option_pos, (key, label, maps_to) in enumerate(spec["options"], start=1):
            db.add(QuestionnaireOption(question_id=question.id, option_key=key, label_ar=label, maps_to=maps_to,
                                       position=option_pos, active=True))
    db.flush()
    return version


def validate_answers(db, version, answers: dict, *, require_all: bool = True) -> list[dict]:
    """answers: {question_key: option_key | [option_keys] | text}. Returns rows to store, or raises 422.

    require_all=False is the registration draft: unanswered questions are simply not stored. Picks that are given are
    still checked against the current options, so a draft can never hold a retired option."""
    questions, options = questions_of(db, version.id)
    rows = []
    for question in questions:
        allowed = {o.option_key: o.label_ar for o in options[question.id]}
        raw = answers.get(question.question_key)
        if question.kind == INFO:
            if raw in (None, "", []):
                if question.is_required and require_all:
                    raise HTTPException(422, f"يرجى الإجابة: {question.label_ar}")
                continue
            rows.append({"question_key": question.question_key, "option_key": None,
                         "free_text": str(raw)[:1000], "label_snapshot": question.label_ar})
            continue
        values = raw if isinstance(raw, list) else ([] if raw in (None, "") else [raw])
        if not values:
            if not require_all:
                continue
            raise HTTPException(422, f"يرجى الإجابة: {question.label_ar}")
        if not question.multi_select and len(values) != 1:
            raise HTTPException(422, f"اختر خياراً واحداً: {question.label_ar}")
        for key in dict.fromkeys(values):
            if key not in allowed:
                raise HTTPException(422, f"{STALE_MESSAGE} ({question.label_ar})")
            rows.append({"question_key": question.question_key, "option_key": key, "free_text": None,
                         "label_snapshot": allowed[key]})
    return rows


def save_answers(db, investor_id: int, version, answers: dict, *, require_all: bool = True) -> list[InvestorProfileAnswer]:
    """Replace this investor's answers for this version. Earlier versions' answers are left as they were."""
    rows = validate_answers(db, version, answers, require_all=require_all)
    db.query(InvestorProfileAnswer).filter(InvestorProfileAnswer.investor_id == investor_id,
                                           InvestorProfileAnswer.version_id == version.id).delete(synchronize_session=False)
    now = datetime.now(timezone.utc)
    stored = []
    for row in rows:
        answer = InvestorProfileAnswer(investor_id=investor_id, version_id=version.id, answered_at=now, **row)
        db.add(answer)
        stored.append(answer)
    db.flush()
    return stored


def latest_answers(db, investor_id: int) -> tuple[QuestionnaireVersion | None, dict]:
    """The investor's answers under the newest version they answered, as {question_key: [option_key or text]}."""
    version_id = db.scalar(select(func.max(InvestorProfileAnswer.version_id)).where(InvestorProfileAnswer.investor_id == investor_id))
    if version_id is None:
        return None, {}
    version = db.get(QuestionnaireVersion, version_id)
    values: dict = {}
    for row in db.scalars(select(InvestorProfileAnswer).where(InvestorProfileAnswer.investor_id == investor_id,
                                                              InvestorProfileAnswer.version_id == version_id)
                          .order_by(InvestorProfileAnswer.id)).all():
        if row.option_key is not None:
            values.setdefault(row.question_key, []).append(row.option_key)
        elif row.free_text is not None:
            values.setdefault(row.question_key, []).append(row.free_text)
    return version, values


# ---- Admin editing (every change publishes a new version; old answers keep their version) ----
def _copy_version(db, source, actor_user_id: int, note: str):
    next_no = (db.scalar(select(func.max(QuestionnaireVersion.version_no))) or 0) + 1
    new = QuestionnaireVersion(version_no=next_no, note=note, created_at=datetime.now(timezone.utc),
                               published_at=datetime.now(timezone.utc), created_by_user_id=actor_user_id)
    db.add(new)
    db.flush()
    questions, options = all_rows(db, source.id)
    for question in questions:
        copy_q = QuestionnaireQuestion(version_id=new.id, question_key=question.question_key, label_ar=question.label_ar,
                                       kind=question.kind, matching_dimension=question.matching_dimension,
                                       multi_select=question.multi_select, is_locked=question.is_locked,
                                       position=question.position, active=question.active, is_required=question.is_required)
        db.add(copy_q)
        db.flush()
        for option in options[question.id]:
            db.add(QuestionnaireOption(question_id=copy_q.id, option_key=option.option_key, label_ar=option.label_ar,
                                       maps_to=option.maps_to, position=option.position, active=option.active))
    db.flush()
    return new


def edit_options(db, actor_user_id: int, question_key: str, changes: list[dict], note: str):
    """changes: [{option_key, label?, position?}]. Matching options are relabelled and reordered, never removed."""
    source = current_version(db)
    if source is None:
        raise HTTPException(409, "لا يوجد إصدار منشور للاستبيان.")
    new = _copy_version(db, source, actor_user_id, note or f"تعديل خيارات: {question_key}")
    question = db.scalar(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == new.id,
                                                            QuestionnaireQuestion.question_key == question_key))
    if question is None:
        raise HTTPException(404, "السؤال غير موجود.")
    option_rows = {o.option_key: o for o in db.scalars(select(QuestionnaireOption).where(
        QuestionnaireOption.question_id == question.id)).all()}
    for change in changes:
        option = option_rows.get(change.get("option_key"))
        if option is None:
            raise HTTPException(422, "خيار غير موجود.")
        label = (change.get("label") or option.label_ar).strip()
        if not label or len(label) > 300:
            raise HTTPException(422, "نص الخيار غير صالح.")
        option.label_ar = label
        if change.get("position") is not None:
            option.position = int(change["position"])
    db.flush()
    return new


def add_info_question(db, actor_user_id: int, *, key: str, label: str, multi: bool, note: str):
    """A new admin question is information only (stored and shown, never used in matching)."""
    source = current_version(db)
    if source is None:
        raise HTTPException(409, "لا يوجد إصدار منشور للاستبيان.")
    if not key or not key.replace("_", "").isalnum() or len(key) > 60:
        raise HTTPException(422, "معرّف السؤال غير صالح.")
    if key in MATCHING_KEYS:
        raise HTTPException(409, "هذا المعرّف محجوز لسؤال مطابقة.")
    new = _copy_version(db, source, actor_user_id, note or f"سؤال معلومات جديد: {key}")
    position = (db.scalar(select(func.max(QuestionnaireQuestion.position)).where(QuestionnaireQuestion.version_id == new.id)) or 0) + 1
    db.add(QuestionnaireQuestion(version_id=new.id, question_key=key, label_ar=label.strip()[:500], kind=INFO,
                                 matching_dimension=None, multi_select=multi, is_locked=False, position=position, active=True))
    db.flush()
    return new


def check_matching_intact(db, version) -> None:
    """Guard: every locked matching question must exist in the version with its dimension."""
    keys = {q.question_key: q for q in db.scalars(select(QuestionnaireQuestion).where(
        QuestionnaireQuestion.version_id == version.id, QuestionnaireQuestion.active.is_(True))).all()}
    for key in MATCHING_KEYS:
        if key not in keys or keys[key].kind != MATCHING:
            raise HTTPException(409, f"سؤال المطابقة مفقود: {key}")


def option_targets(db, version_id: int) -> dict:
    """{question_key: {option_key: maps_to}} for the matching questions of one version."""
    targets: dict = {}
    questions, options = questions_of(db, version_id)
    for question in questions:
        if question.kind != MATCHING:
            continue
        targets[question.question_key] = {o.option_key: o.maps_to for o in options[question.id]}
    return targets


# ---- Draft save: one request, one new version, every rule checked ----
ALLOWED_MAPS = {
    "budget": {"under_500k", "500k_5m", "5m_50m", "over_50m"},
    "sectors": set(SECTOR_CHOICE_LABELS) | {"أخرى"},
    "opportunity_kind": {"تأجير مؤقت", "استثمار", "*"},
    "location": set(LOCATIONS) | set(TOWN_OPTIONS) | {"*"},
    "timeline": {"NOW", "6M", "LATER"},
}


def _valid_key(key: str) -> bool:
    import re
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9_]{0,59}", key or ""))


def save_draft(db, actor_user_id: int | None, payload: dict):
    """Validate the whole editor state and publish it as ONE new version.

    payload = {"note": str, "questions": [ordered]}; each question {key, label, kind, multi, active, required,
    options: [ordered {key, label, maps_to?, active}]}. Order in the list is the position.
    Rules: matching questions and their options are kept (never removed or hidden); a matching option may be
    relabelled or added only with a maps_to the matching rules understand; information questions are added,
    relabelled, reordered, hidden (active false) or made required, but never removed.
    """
    source = current_version(db)
    if source is None:
        raise HTTPException(409, "لا يوجد إصدار منشور للاستبيان.")
    items = payload.get("questions")
    if not isinstance(items, list) or not items:
        raise HTTPException(422, "الاستبيان لا يمكن أن يكون فارغاً.")
    src_questions, src_options = all_rows(db, source.id)
    src_by_key = {q.question_key: q for q in src_questions}
    seen = set()
    out_questions = []
    for item in items:
        key = str(item.get("key") or "").strip()
        label = str(item.get("label") or "").strip()
        if not _valid_key(key):
            raise HTTPException(422, f"معرّف السؤال غير صالح: {key or '—'}")
        if key in seen:
            raise HTTPException(422, f"سؤال مكرر: {key}")
        seen.add(key)
        if not label or len(label) > 500:
            raise HTTPException(422, f"نص السؤال مطلوب (حتى 500 حرف): {key}")
        src = src_by_key.get(key)
        kind = str(item.get("kind") or INFO)
        if src is None:
            if key in MATCHING_KEYS:
                raise HTTPException(409, f"سؤال المطابقة ثابت: {key}")
            if kind != INFO:
                raise HTTPException(422, "لا يمكن إضافة سؤال مطابقة جديد؛ الأسئلة المرتبطة بالمطابقة ثابتة.")
        else:
            if src.kind != kind:
                raise HTTPException(422, f"لا يمكن تغيير نوع السؤال: {key}")
        active = bool(item.get("active", True))
        if src is not None and src.kind == MATCHING:
            if not active:
                raise HTTPException(422, f"لا يمكن إخفاء سؤال مرتبط بالمطابقة: {label}. المطابقة تعتمد عليه.")
            if bool(item.get("multi")) != src.multi_select:
                raise HTTPException(422, f"لا يمكن تغيير نوع الإجابة (فردي/متعدد) لسؤال المطابقة: {label}")
        multi = bool(src.multi_select) if (src is not None and src.kind == MATCHING) else bool(item.get("multi"))
        required = kind == INFO and bool(item.get("required"))
        # ---- options ----
        opts_in = item.get("options") or []
        if kind == MATCHING and not opts_in:
            raise HTTPException(422, f"سؤال المطابقة يحتاج خيارات: {label}")
        existing = {o.option_key: o for o in (src_options.get(src.id, []) if src is not None else [])}
        out_opts = []
        opt_seen = set()
        for opt in opts_in:
            okey = str(opt.get("key") or "").strip()
            olabel = str(opt.get("label") or "").strip()
            if not _valid_key(okey):
                raise HTTPException(422, f"معرّف الخيار غير صالح في: {label}")
            if okey in opt_seen:
                raise HTTPException(422, f"خيار مكرر في: {label}")
            opt_seen.add(okey)
            if not olabel or len(olabel) > 300:
                raise HTTPException(422, f"نص الخيار مطلوب في: {label}")
            o_active = bool(opt.get("active", True))
            old = existing.get(okey)
            if kind == MATCHING:
                if not o_active:
                    raise HTTPException(422, f"لا يمكن إخفاء خيار مرتبط بالمطابقة: {olabel}")
                if old is not None:
                    maps_to = old.maps_to
                else:
                    if key == "investor_type":
                        maps_to = okey
                    else:
                        dim = key
                        allowed = ALLOWED_MAPS.get(dim)
                        maps_to = str(opt.get("maps_to") or "").strip()
                        if allowed is None or maps_to not in allowed:
                            raise HTTPException(422, f"الخيار «{olabel}» لا يطابق قواعد المطابقة. اختر قيمة رسمية مدعومة (مثلاً قطاعاً من القائمة الرسمية).")
                out_opts.append({"key": okey, "label": olabel, "maps_to": maps_to, "active": True})
            else:
                out_opts.append({"key": okey, "label": olabel, "maps_to": None, "active": o_active})
        if src is not None:
            for okey, old in existing.items():
                if okey not in opt_seen:
                    if kind == MATCHING or old.active:
                        raise HTTPException(422, f"لا يمكن حذف الخيار «{old.label_ar}» لأن المطابقة تعتمد عليه. يمكن تعديل نصه أو ترتيبه فقط.")
                    out_opts.append({"key": okey, "label": old.label_ar, "maps_to": old.maps_to, "active": False})
        if kind == INFO and src is not None and existing and not opts_in:
            raise HTTPException(422, f"لا يمكن تحويل سؤال له خيارات إلى نص حر: {label}")
        out_questions.append({"key": key, "label": label, "kind": kind, "multi": multi, "active": active,
                              "required": required, "options": out_opts, "locked": src.is_locked if src else False,
                              "dimension": src.matching_dimension if src else None})
    # Every existing matching question and every information question must still be present.
    missing = [k for k in src_by_key if k not in seen]
    if missing:
        raise HTTPException(422, "لا يمكن حذف سؤال من الاستبيان؛ يمكن إخفاؤه بدلاً من ذلك.")
    next_no = (db.scalar(select(func.max(QuestionnaireVersion.version_no))) or 0) + 1
    new = QuestionnaireVersion(version_no=next_no, note=str(payload.get("note") or "").strip()[:300] or f"تحديث الاستبيان ({next_no})",
                               created_at=datetime.now(timezone.utc), published_at=datetime.now(timezone.utc),
                               created_by_user_id=actor_user_id)
    db.add(new)
    db.flush()
    for position, q in enumerate(out_questions, start=1):
        row = QuestionnaireQuestion(version_id=new.id, question_key=q["key"], label_ar=q["label"], kind=q["kind"],
                                    matching_dimension=q["dimension"] if q["kind"] == MATCHING else None,
                                    multi_select=q["multi"], is_locked=q["locked"], position=position, active=q["active"],
                                    is_required=bool(q["required"]) and q["kind"] == INFO)
        db.add(row)
        db.flush()
        for opos, o in enumerate(q["options"], start=1):
            db.add(QuestionnaireOption(question_id=row.id, option_key=o["key"], label_ar=o["label"], maps_to=o["maps_to"],
                                       position=opos, active=o["active"]))
    db.flush()
    check_matching_intact(db, new)
    return new


# ---- Version 2 for the location question: towns on the map, several allowed (2026-12-13) ----
def town_location_plan(db) -> dict:
    """What publishing the town options would change. Reads only."""
    version = current_version(db)
    if version is None:
        return {"status": "no_version"}
    questions, options = all_rows(db, version.id)
    location = next((q for q in questions if q.question_key == "location" and q.kind == MATCHING), None)
    if location is None:
        return {"status": "no_location_question", "version_no": version.version_no}
    active = [o for o in options[location.id] if o.active]
    active_maps = {o.maps_to for o in active}
    if location.multi_select and active_maps == set(TOWN_OPTIONS) | {ANY_LOCATION}:
        return {"status": "already_applied", "version_no": version.version_no}
    # Legacy city options go inactive first; a town is added unless an active option already offers it.
    remaining = {o.maps_to for o in active if o.maps_to not in LEGACY_CITY_MAPS}
    return {"status": "would_publish", "version_no": version.version_no,
            "multi_select": {"from": location.multi_select, "to": True},
            "deactivate": [o.label_ar for o in active if o.maps_to in LEGACY_CITY_MAPS],
            "add": [t for t in TOWN_OPTIONS if t not in remaining],
            "keep": [o.label_ar for o in active if o.maps_to == ANY_LOCATION]}


def publish_town_locations(db, actor_user_id, note: str = "المدن على الخريطة: الهفوف، المبرز، المنيزلة، الجفر، العمران") -> dict:
    """Creates the next version with the town options. Refuses when the plan says it is already applied."""
    plan = town_location_plan(db)
    if plan["status"] != "would_publish":
        return plan
    source = current_version(db)
    new = _copy_version(db, source, actor_user_id, note)
    questions = db.scalars(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == new.id,
                                                              QuestionnaireQuestion.question_key == "location")).all()
    location = next(q for q in questions if q.kind == MATCHING)
    location.multi_select = True
    rows = db.scalars(select(QuestionnaireOption).where(QuestionnaireOption.question_id == location.id)
                      .order_by(QuestionnaireOption.position, QuestionnaireOption.id)).all()
    for option in rows:
        if option.maps_to in LEGACY_CITY_MAPS:
            option.active = False
    active_maps = {o.maps_to for o in rows if o.active and o.maps_to not in LEGACY_CITY_MAPS}
    for index, town in enumerate(TOWN_OPTIONS):
        if town in active_maps:
            continue
        db.add(QuestionnaireOption(question_id=location.id, option_key=f"town_{index}", label_ar=town,
                                   maps_to=town, position=100 + index, active=True))
    any_option = next((o for o in rows if o.maps_to == ANY_LOCATION and o.active), None)
    if any_option is not None:
        any_option.position = 200
    db.flush()
    check_matching_intact(db, new)
    return {"status": "published", "version_no": new.version_no, "from_version": source.version_no}


# ---- Stale answers (2026-12-13) ----
# An investor's answer is stored with the version they answered under. When the editor later deactivates that option,
# the answer is stale: the wizard and the chips do not send it back, saving rejects it with a clear message, and
# matching treats it as "no answer" for that criterion. Nothing is deleted by reading.
STALE_MESSAGE = "هذا الخيار لم يعد متاحاً، يرجى الاختيار من جديد"


def stale_picks(db, version, values: dict) -> dict:
    """{question_key: [picked keys]} for choice answers that are no longer active options of `version`.
    A question removed from the version makes all of its picks stale."""
    questions, options = questions_of(db, version.id)
    by_key = {q.question_key: q for q in questions}
    stale = {}
    for key, picks in values.items():
        question = by_key.get(key)
        if question is not None and question.kind == INFO:
            continue
        if question is None:
            gone = list(picks)
        else:
            active = {o.option_key for o in options[question.id]}
            gone = [p for p in picks if p not in active]
        if gone:
            stale[key] = gone
    return stale


def usable_answers(db, investor_id: int):
    """(current version, answers still valid in it, stale picks). Matching and the wizard use the first two only."""
    current = current_version(db)
    version, values = latest_answers(db, investor_id)
    if current is None or version is None:
        return current, values, {}
    stale = stale_picks(db, current, values)
    kept = {}
    for key, picks in values.items():
        left = [p for p in picks if p not in set(stale.get(key, []))]
        if left:
            kept[key] = left
    return current, kept, stale


def _choice_maps(db, version_id: int) -> dict:
    """{(question_key, option_key): maps_to} for every choice option of one version, active or not."""
    out = {}
    for question in db.scalars(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == version_id)).all():
        for option in db.scalars(select(QuestionnaireOption).where(QuestionnaireOption.question_id == question.id)).all():
            out[(question.question_key, option.option_key)] = option.maps_to
    return out


def remap_work(db) -> tuple[dict, list[dict]]:
    """The remap plan, read only. Returns (report, work). `work` holds the rows the apply step writes.

    An investor is moved only when one of their answers is stale in the current version. Each stale pick is mapped to
    the current option that offers the same place or value (same maps_to, same question); a pick with no exact
    equivalent is dropped and logged. Every other answer of that investor is copied unchanged."""
    current = current_version(db)
    report = {"current_version_no": current.version_no if current else None, "investors_checked": 0,
              "investors_to_move": 0, "answers_copied": 0, "answers_remapped": 0, "answers_dropped": 0}
    if current is None:
        report["status"] = "no_version"
        return report, []
    questions, options = questions_of(db, current.id)
    current_targets: dict = {}
    for question in questions:
        if question.kind != MATCHING:
            continue
        current_targets[question.question_key] = {o.maps_to: o.option_key for o in options[question.id] if o.maps_to}
    labels = {(q.question_key, o.option_key): o.label_ar for q in questions for o in options[q.id]}
    investor_ids = sorted({row for row in db.scalars(select(InvestorProfileAnswer.investor_id).distinct()).all()})
    work = []
    for investor_id in investor_ids:
        report["investors_checked"] += 1
        latest_id = db.scalar(select(func.max(InvestorProfileAnswer.version_id)).where(
            InvestorProfileAnswer.investor_id == investor_id))
        if latest_id == current.id:
            continue
        rows = db.scalars(select(InvestorProfileAnswer).where(
            InvestorProfileAnswer.investor_id == investor_id, InvestorProfileAnswer.version_id == latest_id)
            .order_by(InvestorProfileAnswer.id)).all()
        values: dict = {}
        for row in rows:
            if row.option_key is not None:
                values.setdefault(row.question_key, []).append(row.option_key)
        stale = stale_picks(db, current, values)
        if not stale:
            continue
        legacy = _choice_maps(db, latest_id)
        copies, remapped, dropped = [], [], []
        for row in rows:
            if row.option_key is None or row.option_key not in stale.get(row.question_key, []):
                copies.append({"question_key": row.question_key, "option_key": row.option_key,
                               "free_text": row.free_text, "label_snapshot": row.label_snapshot,
                               "answered_at": row.answered_at})
                continue
            target = None
            maps_to = legacy.get((row.question_key, row.option_key))
            if maps_to:
                target = current_targets.get(row.question_key, {}).get(maps_to)
            if target is None:
                dropped.append({"question_key": row.question_key, "option_key": row.option_key})
                continue
            remapped.append({"question_key": row.question_key, "from": row.option_key, "to": target})
            copies.append({"question_key": row.question_key, "option_key": target, "free_text": None,
                           "label_snapshot": labels[(row.question_key, target)], "answered_at": row.answered_at})
        work.append({"investor_id": investor_id, "from_version_id": latest_id, "copies": copies,
                     "remapped": remapped, "dropped": dropped})
        report["investors_to_move"] += 1
        report["answers_copied"] += len(copies)
        report["answers_remapped"] += len(remapped)
        report["answers_dropped"] += len(dropped)
    report["status"] = "would_move" if work else "nothing_to_do"
    report["investors"] = [{"investor_id": w["investor_id"], "remapped": w["remapped"], "dropped": w["dropped"]}
                           for w in work]
    return report, work


def remap_apply(db, actor_user_id: int | None, work: list[dict], current_version_id: int) -> int:
    """Write the planned copies into the current version and audit each investor once. Returns investors moved."""
    from ..security import audit
    for item in work:
        for row in item["copies"]:
            db.add(InvestorProfileAnswer(investor_id=item["investor_id"], version_id=current_version_id, **row))
        audit(db, "INVESTOR_ANSWERS_REMAPPED", actor_user_id, "investor_accounts", str(item["investor_id"]),
              metadata={"from_version_id": item["from_version_id"], "to_version_id": current_version_id,
                        "remapped": item["remapped"], "dropped": item["dropped"]})
    db.flush()
    return len(work)
