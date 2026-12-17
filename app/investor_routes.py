"""HTTP routes for investor accounts: self-service (/api/investor), admin investor database and questionnaire editor.

Investor routes read only the investor cookie. Admin routes use the staff checks in main.py (admin_auth for personal
data, internal_read_auth for aggregates only). Everything is behind INVESTOR_REGISTRATION_ENABLED, except the admin
views, which keep working so existing data stays reachable when registration is switched off.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.responses import Response as RawResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from .models import (AuditEvent, InvestorAccount, InvestorConsent, InvestorExportAudit, InvestorProfileAnswer,
                     PrivacyNoticeVersion, QuestionnaireVersion, SystemSetting)
from .security import allow_rate, audit
from .investors import accounts, approval, auth as iauth, demand, export, matching, privacy, questionnaire, security as isec
from .investors.settings import (MIN_CELL, REGISTER_LIMIT_PER_HOUR, SETTING_TIERS, VERIFY_LIMIT_PER_HOUR,
                                 registration_enabled, tier_thresholds, validate_thresholds)

router = APIRouter()


def _m():
    from . import main as main_module  # lazy: main imports this router at its own import time
    return main_module


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _require_enabled() -> None:
    if not registration_enabled():
        raise HTTPException(404, "غير متاح حالياً.")


def _iso(value):
    return value.astimezone(timezone.utc).isoformat() if isinstance(value, datetime) and value.tzinfo else (
        value.replace(tzinfo=timezone.utc).isoformat() if isinstance(value, datetime) else None)


# ---------- payloads ----------
class RegisterPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=200)
    email: str = Field(max_length=255)
    mobile: str = Field(max_length=30)
    organization: str | None = Field(default=None, max_length=300)
    password: str = Field(max_length=256)
    privacy_accepted: bool = False
    notifications_accepted: bool = False
    website: str = Field(default="", max_length=200)   # honeypot: hidden in the form, must stay empty
    form_token: str = Field(max_length=400)


class EmailPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=255)


class TokenPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(max_length=200)


class ProfilePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=200)
    mobile: str | None = Field(default=None, max_length=30)
    organization: str | None = Field(default=None, max_length=300)


class AnswersPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: dict = Field(default_factory=dict)


class NotificationsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    granted: bool


class ConfirmPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False


class AdminInvestorPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=200)
    email: str = Field(max_length=255)
    mobile: str = Field(max_length=30)
    organization: str | None = Field(default=None, max_length=300)
    password: str = Field(max_length=256)
    consent_confirmed: bool = False


class DecisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="", max_length=approval.REASON_MAX)


class BulkRejectPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(default_factory=list, max_length=approval.BULK_MAX)
    reason: str = Field(default="", max_length=approval.REASON_MAX)


class StatusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


class RolePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = Field(max_length=40)


class OptionChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    option_key: str
    label: str | None = Field(default=None, max_length=300)
    position: int | None = None


class OptionsEditPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question_key: str
    changes: list[OptionChange]
    note: str = Field(default="", max_length=300)


class InfoQuestionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(max_length=60)
    label: str = Field(max_length=500)
    multi: bool = False
    note: str = Field(default="", max_length=300)


class NoticePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(max_length=20000)
    is_placeholder: bool = False


class TiersPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    investment: dict = Field(default_factory=dict)
    rental: dict = Field(default_factory=dict)


# ---------- public ----------
@router.get("/api/investor/status")
def investor_status():
    return {"enabled": registration_enabled()}


@router.get("/api/investor/privacy-notice")
def public_notice():
    with _m().SessionLocal() as db:
        notice = privacy.current_notice(db)
        if notice is None:
            return {"version_no": None, "body": privacy.PLACEHOLDER_BODY, "is_placeholder": True}
        return {"version_no": notice.version_no, "body": notice.body_ar, "is_placeholder": notice.is_placeholder}


@router.get("/api/investor/register-token")
def register_token():
    _require_enabled()
    return {"token": isec.form_token()}


@router.post("/api/investor/register", status_code=202)
def register(payload: RegisterPayload, request: Request, response: Response):
    _require_enabled()
    if not allow_rate("investor-register:" + _ip(request), REGISTER_LIMIT_PER_HOUR, 3600):
        raise HTTPException(429, "محاولات كثيرة، حاول لاحقاً.")
    if payload.website.strip():
        # Bot: answer like a normal success, store nothing.
        return {"ok": True, "message": accounts.GENERIC_ACCEPTED}
    problem = isec.form_token_problem(payload.form_token)
    if problem:
        raise HTTPException(422, problem)
    with _m().SessionLocal() as db:
        try:
            result = accounts.register(db, name=payload.name, email=payload.email, mobile=payload.mobile,
                                       organization=payload.organization, password=payload.password,
                                       privacy_accepted=payload.privacy_accepted,
                                       notifications_accepted=payload.notifications_accepted)
        except RuntimeError:
            raise HTTPException(503, "خدمة البريد الإلكتروني غير متاحة حالياً. حاول لاحقاً.")
        draft = result.pop("_session", None)
        if draft:
            iauth.set_cookie(response, draft)
        return result


class RegistrationAnswersPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: dict = Field(default_factory=dict)
    complete: bool = False


def _registration_account(db, request: Request):
    _require_enabled()
    account = iauth.registration_account_for_request(db, request)
    if account is None:
        raise HTTPException(401, "يلزم تسجيل الدخول كمستثمر.")
    return account


@router.get("/api/investor/registration/questionnaire")
def registration_questionnaire(request: Request):
    """The registration questionnaire for a pending investor (the draft session from registration only)."""
    with _m().SessionLocal() as db:
        account = _registration_account(db, request)
        version = questionnaire.current_version(db)
        if version is None:
            raise HTTPException(409, "الاستبيان غير متاح حالياً.")
        _, values, stale = questionnaire.usable_answers(db, account.id)
        return {"definition": questionnaire.definition_payload(db, version), "answers": values, "stale": sorted(stale)}


@router.put("/api/investor/registration/answers")
def registration_save_answers(payload: RegistrationAnswersPayload, request: Request):
    """Saves the draft (complete=false keeps partial answers) or the finished questionnaire (complete=true)."""
    with _m().SessionLocal() as db:
        account = _registration_account(db, request)
        version = questionnaire.current_version(db)
        if version is None:
            raise HTTPException(409, "الاستبيان غير متاح حالياً.")
        questionnaire.save_answers(db, account.id, version, payload.answers, require_all=payload.complete)
        approval.refresh_alert(db, account)
        audit(db, "INVESTOR_REGISTRATION_ANSWERS", None, "investor_account", str(account.id),
              metadata={"version_no": version.version_no, "complete": payload.complete})
        db.commit()
        return {"ok": True, "complete": payload.complete, "status": account.status,
                "summary": approval.answers_summary(db, account.id)}


@router.post("/api/investor/resend-verification")
def resend(payload: EmailPayload, request: Request):
    _require_enabled()
    if not allow_rate("investor-resend:" + _ip(request), VERIFY_LIMIT_PER_HOUR, 3600):
        raise HTTPException(429, "محاولات كثيرة، حاول لاحقاً.")
    with _m().SessionLocal() as db:
        try:
            return accounts.resend_verification(db, payload.email)
        except RuntimeError:
            raise HTTPException(503, "خدمة البريد الإلكتروني غير متاحة حالياً. حاول لاحقاً.")


@router.post("/api/investor/verify")
def verify(payload: TokenPayload, request: Request):
    _require_enabled()
    if not allow_rate("investor-verify:" + _ip(request), VERIFY_LIMIT_PER_HOUR, 3600):
        raise HTTPException(429, "محاولات كثيرة، حاول لاحقاً.")
    with _m().SessionLocal() as db:
        accounts.verify(db, payload.token)
        return {"ok": True}


@router.post("/api/investor/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(iauth.COOKIE)
    if token:
        with _m().SessionLocal() as db:
            from .investors.security import digest
            from .models import InvestorSession
            row = db.scalar(select(InvestorSession).where(InvestorSession.token_hash == digest(token, "session")))
            if row is not None:
                db.delete(row)
                db.commit()
    iauth.clear_cookie(response)
    return {"ok": True}


# ---------- investor (signed in) ----------
def _account_view(db, account):
    notice = privacy.latest_consent(db, account.id, privacy.CONSENT_NOTIFICATIONS)
    version, _values = questionnaire.latest_answers(db, account.id)
    return {"id": account.id, "name": account.display_name, "email": account.email, "mobile": account.mobile,
            "organization": account.organization_name, "status": account.status,
            "email_verified": account.email_verified_at is not None,
            "notifications_consent": bool(notice and notice.granted),
            "answers_version": version.version_no if version else None,
            "created_at": _iso(account.created_at), "last_login_at": _iso(account.last_login_at)}


@router.get("/api/investor/me")
def me(request: Request):
    with _m().SessionLocal() as db:
        account = iauth.require_investor(db, request)
        return _account_view(db, account)


@router.patch("/api/investor/me")
def update_me(payload: ProfilePayload, request: Request):
    with _m().SessionLocal() as db:
        account = iauth.require_investor(db, request)
        accounts.update_profile(db, account, name=payload.name, mobile=payload.mobile, organization=payload.organization)
        return _account_view(db, account)


@router.get("/api/investor/questionnaire")
def questionnaire_definition(request: Request):
    with _m().SessionLocal() as db:
        account = iauth.require_investor(db, request)
        version = questionnaire.current_version(db)
        if version is None:
            raise HTTPException(409, "الاستبيان غير متاح حالياً.")
        _, values, stale = questionnaire.usable_answers(db, account.id)
        # Retired answers are not sent back: the wizard asks again on those questions.
        return {"definition": questionnaire.definition_payload(db, version), "answers": values,
                "stale": sorted(stale)}


@router.put("/api/investor/answers")
def save_answers(payload: AnswersPayload, request: Request):
    with _m().SessionLocal() as db:
        account = iauth.require_investor(db, request)
        if account.status != "ACTIVE":
            raise HTTPException(403, iauth.UNVERIFIED)
        version = questionnaire.current_version(db)
        if version is None:
            raise HTTPException(409, "الاستبيان غير متاح حالياً.")
        questionnaire.save_answers(db, account.id, version, payload.answers)
        audit(db, "INVESTOR_ANSWERS_SAVED", None, "investor_account", str(account.id),
              metadata={"version_no": version.version_no})
        db.commit()
        return {"ok": True, "answers_version": version.version_no}


@router.get("/api/investor/matches")
def my_matches(request: Request):
    with _m().SessionLocal() as db:
        account = iauth.require_investor(db, request)
        if account.status != "ACTIVE":
            raise HTTPException(403, iauth.UNVERIFIED)
        return matching.match_investor(db, account.id, thresholds=tier_thresholds(db))


class FavouritePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opportunity_id: int


class NotePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = Field(default=None, max_length=1000)


class PreviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: dict = Field(default_factory=dict)


def _active_investor(db, request: Request):
    account = iauth.require_investor(db, request)
    if account.status != "ACTIVE":
        raise HTTPException(403, iauth.UNVERIFIED)
    return account


@router.get("/api/investor/workspace")
def workspace_view(request: Request):
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        return workspace.workspace(db, account, thresholds=tier_thresholds(db))


@router.post("/api/investor/visit")
def record_visit(request: Request):
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        previous = workspace.record_visit(db, account)
        db.commit()
        return {"ok": True, "previous_visit_at": previous.isoformat() if previous else None}


@router.post("/api/investor/matches/preview")
def preview_matches(payload: PreviewPayload, request: Request):
    """Live counter while the wizard runs: the same matching rules, on the answers typed so far (not saved)."""
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        version = questionnaire.current_version(db)
        if version is None:
            raise HTTPException(409, "الاستبيان غير متاح حالياً.")
        values = {key: (value if isinstance(value, list) else [value]) for key, value in payload.answers.items() if value}
        profile = matching.profile_from_answers(db, version, values)
        if profile is None:
            return {"complete": False, "count": None}
        return {"complete": True, "count": workspace.workspace_count(db, profile, tier_thresholds(db))}


@router.get("/api/investor/favourites")
def favourites_view(request: Request):
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        return {"items": workspace.favourites(db, account, thresholds=tier_thresholds(db))}


@router.post("/api/investor/favourites", status_code=201)
def add_favourite(payload: FavouritePayload, request: Request):
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        result = workspace.add_favourite(db, account, payload.opportunity_id)
        db.commit()
        return result


@router.delete("/api/investor/favourites/{opportunity_id}")
def remove_favourite(opportunity_id: int, request: Request):
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        result = workspace.remove_favourite(db, account, opportunity_id)
        db.commit()
        return result


@router.put("/api/investor/favourites/{opportunity_id}/note")
def set_favourite_note(opportunity_id: int, payload: NotePayload, request: Request):
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        result = workspace.set_note(db, account, opportunity_id, payload.note)
        db.commit()
        return result


@router.get("/api/investor/compare")
def compare_view(request: Request, ids: str = Query("", max_length=80)):
    from .investors import workspace
    try:
        parsed = [int(part) for part in ids.split(",") if part.strip()]
    except ValueError:
        raise HTTPException(422, "معرّفات المقارنة غير صالحة.")
    with _m().SessionLocal() as db:
        _active_investor(db, request)
        return workspace.compare(db, None, parsed, thresholds=tier_thresholds(db))


@router.get("/api/investor/timeline")
def timeline_view(request: Request):
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        return {"items": workspace.timeline(db, account, thresholds=tier_thresholds(db))}


@router.get("/api/investor/opportunities/{opportunity_id}/calendar.ics")
def calendar_file(opportunity_id: int, request: Request):
    from .investors import workspace
    with _m().SessionLocal() as db:
        account = _active_investor(db, request)
        filename, body = workspace.ics_for(db, account, opportunity_id)
        return RawResponse(content=body.encode("utf-8"), media_type="text/calendar; charset=utf-8",
                           headers={"Content-Disposition": f'attachment; filename="{filename}"',
                                    "Cache-Control": "no-store"})


@router.post("/api/investor/notifications")
def notifications(payload: NotificationsPayload, request: Request):
    with _m().SessionLocal() as db:
        account = iauth.require_investor(db, request)
        notice = privacy.current_notice(db)
        privacy.record_consent(db, account.id, notice.id if notice else None, privacy.CONSENT_NOTIFICATIONS, payload.granted)
        db.commit()
        return {"ok": True, "notifications_consent": payload.granted}


@router.post("/api/investor/deletion-request")
def deletion_request(payload: ConfirmPayload, request: Request):
    if not payload.confirm:
        raise HTTPException(422, "يلزم تأكيد طلب الحذف.")
    with _m().SessionLocal() as db:
        account = iauth.require_investor(db, request)
        due = accounts.request_deletion(db, account).due_at
        return {"ok": True, "status": "DELETION_REQUESTED", "due_at": _iso(due)}


# ---------- admin: investor database (personal data: admin only) ----------
def _admin(x_admin_token):
    return _m().admin_auth(x_admin_token)


@router.get("/api/admin/investors")
def admin_list(request: Request, x_admin_token: str | None = Header(default=None), q: str = "", status: str = "",
               sector: str = "", budget: str = "", investor_type: str = "", date_from: str = "", date_to: str = "",
               limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        accounts_q = select(InvestorAccount).order_by(InvestorAccount.created_at.desc(), InvestorAccount.id.desc())
        if q:
            needle = f"%{q.strip()}%"
            accounts_q = accounts_q.where(or_(InvestorAccount.display_name.ilike(needle),
                                              InvestorAccount.email.ilike(needle),
                                              InvestorAccount.organization_name.ilike(needle)))
        if status:
            accounts_q = accounts_q.where(InvestorAccount.status == status)
        if date_from:
            accounts_q = accounts_q.where(InvestorAccount.created_at >= datetime.fromisoformat(date_from).replace(tzinfo=timezone.utc))
        if date_to:
            accounts_q = accounts_q.where(InvestorAccount.created_at < datetime.fromisoformat(date_to).replace(tzinfo=timezone.utc)
                                          + timedelta(days=1))
        if sector:
            accounts_q = accounts_q.where(InvestorAccount.id.in_(select(InvestorProfileAnswer.investor_id).where(
                InvestorProfileAnswer.question_key == "sectors", InvestorProfileAnswer.label_snapshot == sector)))
        if budget:
            accounts_q = accounts_q.where(InvestorAccount.id.in_(select(InvestorProfileAnswer.investor_id).where(
                InvestorProfileAnswer.question_key == "budget", InvestorProfileAnswer.option_key == budget)))
        if investor_type:
            accounts_q = accounts_q.where(InvestorAccount.id.in_(select(InvestorProfileAnswer.investor_id).where(
                InvestorProfileAnswer.question_key == "investor_type", InvestorProfileAnswer.option_key == investor_type)))
        total = db.scalar(select(func.count()).select_from(accounts_q.subquery()))
        page = db.scalars(accounts_q.limit(limit).offset(offset)).all()
        items = []
        for account in page:
            _, values = questionnaire.latest_answers(db, account.id)
            items.append({"id": account.id, "name": account.display_name, "email": account.email, "mobile": account.mobile,
                          "organization": account.organization_name, "status": account.status,
                          "is_active": account.is_active, "registered_at": _iso(account.created_at),
                          "email_verified": account.email_verified_at is not None,
                          "budget": (values.get("budget") or [None])[0],
                          "investor_type": (values.get("investor_type") or [None])[0]})
        audit(db, "INVESTOR_LIST_VIEWED", identity.get("id") if identity else None, "investor_account", None,
              metadata={"count": len(items), "total": total, "filters": {"status": status, "sector": sector,
                                                                         "budget": budget, "investor_type": investor_type}})
        db.commit()
        return {"total": total, "limit": limit, "offset": offset, "items": items}


def _pending_view(db, account: InvestorAccount) -> dict:
    summary = approval.answers_summary(db, account.id)
    return {"id": account.id, "name": account.display_name, "email": account.email, "mobile": account.mobile,
            "organization": account.organization_name, "status": account.status,
            "email_verified": account.email_verified_at is not None,
            "registered_at": _iso(account.created_at),
            "investor_type": summary["investor_type"] or approval.investor_type_label(account.organization_name),
            "answers_summary": summary["items"], "answers_answered": summary["answered"],
            "answers_required": summary["required"], "answers_complete": summary["complete"],
            "answers_partial": summary["partial"]}


@router.get("/api/admin/investors/pending")
def admin_pending(x_admin_token: str | None = Header(default=None), limit: int = Query(50, ge=1, le=200),
                  offset: int = Query(0, ge=0)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        query = select(InvestorAccount).where(InvestorAccount.status == approval.STATUS_PENDING)
        query = query.order_by(InvestorAccount.created_at.asc(), InvestorAccount.id.asc())
        rows = db.scalars(query.limit(limit).offset(offset)).all()
        count = approval.pending_count(db)
        audit(db, "INVESTOR_PENDING_LIST_VIEWED", identity.get("id") if identity else None, "investor_account", None,
              metadata={"count": len(rows), "pending_total": count})
        db.commit()
        return {"count": count, "limit": limit, "offset": offset, "items": [_pending_view(db, a) for a in rows]}


@router.post("/api/admin/investors/reject-bulk")
def admin_reject_bulk(payload: BulkRejectPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        return approval.reject_bulk(db, identity.get("id") if identity else None, payload.ids, payload.reason)


@router.post("/api/admin/investors/{investor_id}/approve")
def admin_approve(investor_id: int, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        account = db.get(InvestorAccount, investor_id)
        if account is None:
            raise HTTPException(404, "المستثمر غير موجود.")
        approval.approve(db, identity.get("id") if identity else None, account)
        return {"id": account.id, "status": account.status, "is_active": account.is_active}


@router.post("/api/admin/investors/{investor_id}/reject")
def admin_reject(investor_id: int, payload: DecisionPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        account = db.get(InvestorAccount, investor_id)
        if account is None:
            raise HTTPException(404, "المستثمر غير موجود.")
        approval.reject(db, identity.get("id") if identity else None, account, payload.reason)
        return {"id": account.id, "status": account.status, "is_active": account.is_active}


@router.get("/api/admin/investors/demand")
def admin_demand(x_admin_token: str | None = Header(default=None)):
    # Admin and analyst: aggregates only (no names, emails or mobiles).
    _m().internal_read_auth(x_admin_token)
    with _m().SessionLocal() as db:
        return demand.demand_summary(db, thresholds=tier_thresholds(db))


@router.get("/api/admin/investors/export.xlsx")
def admin_export(x_admin_token: str | None = Header(default=None), status: str = "", sector: str = "", budget: str = "",
                 investor_type: str = ""):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        accounts_q = select(InvestorAccount).order_by(InvestorAccount.id)
        if status:
            accounts_q = accounts_q.where(InvestorAccount.status == status)
        rows = []
        for account in db.scalars(accounts_q).all():
            version, values = questionnaire.latest_answers(db, account.id)
            if sector and sector not in (values.get("sectors") or []):
                continue
            if budget and (values.get("budget") or [None])[0] != budget:
                continue
            if investor_type and (values.get("investor_type") or [None])[0] != investor_type:
                continue
            rows.append([account.id, account.display_name, account.email, account.mobile, account.organization_name or "",
                         account.status, _iso(account.created_at), _iso(account.last_login_at),
                         (values.get("investor_type") or [""])[0], (values.get("budget") or [""])[0],
                         (values.get("opportunity_kind") or [""])[0], ", ".join(values.get("sectors") or []),
                         (values.get("location") or [""])[0], (values.get("timeline") or [""])[0]])
        content = export.workbook_bytes(export.LIST_HEADERS, rows, "المستثمرون")
        actor = identity.get("id") if identity else None
        filters = {"status": status, "sector": sector, "budget": budget, "investor_type": investor_type}
        db.add(InvestorExportAudit(user_id=actor, exported_at=datetime.now(timezone.utc), scope="LIST",
                                   export_format="xlsx", filters_json=filters, row_count=len(rows)))
        audit(db, "INVESTOR_EXPORT", actor, "investor_export", None, metadata={"scope": "LIST", "rows": len(rows),
                                                                             "filters": filters})
        db.commit()
    return RawResponse(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       headers={"Content-Disposition": 'attachment; filename="investors.xlsx"'})


def _question_label(db, version_id: int, question_key: str) -> str:
    from .models import QuestionnaireQuestion
    row = db.scalar(select(QuestionnaireQuestion.label_ar).where(QuestionnaireQuestion.version_id == version_id,
                                                                 QuestionnaireQuestion.question_key == question_key))
    return row or question_key


@router.get("/api/admin/investors/{investor_id}")
def admin_profile(investor_id: int, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        account = db.get(InvestorAccount, investor_id)
        if account is None:
            raise HTTPException(404, "المستثمر غير موجود.")
        version, values = questionnaire.latest_answers(db, account.id)
        answers = db.scalars(select(InvestorProfileAnswer).where(InvestorProfileAnswer.investor_id == account.id)
                             .order_by(InvestorProfileAnswer.version_id, InvestorProfileAnswer.id)).all()
        consents = db.scalars(select(InvestorConsent).where(InvestorConsent.investor_id == account.id)
                              .order_by(InvestorConsent.recorded_at)).all()
        matches = matching.match_investor(db, account.id, thresholds=tier_thresholds(db), limit=20)
        audit(db, "INVESTOR_PROFILE_VIEWED", identity.get("id") if identity else None, "investor_account", str(account.id))
        db.commit()
        return {"id": account.id, "name": account.display_name, "email": account.email, "mobile": account.mobile,
                "organization": account.organization_name, "status": account.status, "is_active": account.is_active,
                "email_verified_at": _iso(account.email_verified_at), "created_at": _iso(account.created_at),
                "last_login_at": _iso(account.last_login_at), "role": "investor",
                "answers_version": version.version_no if version else None,
                "answers": [{"version_no": db.get(QuestionnaireVersion, a.version_id).version_no, "question": a.question_key,
                             "question_label": _question_label(db, a.version_id, a.question_key),
                             "option": a.option_key, "label": a.label_snapshot or a.free_text} for a in answers],
                "consents": [{"type": c.consent_type, "granted": c.granted, "recorded_at": _iso(c.recorded_at),
                              "notice_version_id": c.notice_version_id} for c in consents],
                "matches": matches}


@router.post("/api/admin/investors", status_code=201)
def admin_create(payload: AdminInvestorPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        account = accounts.admin_create(db, identity.get("id") if identity else None, name=payload.name,
                                        email=payload.email, mobile=payload.mobile, organization=payload.organization,
                                        password=payload.password, consent_confirmed=payload.consent_confirmed)
        return {"id": account.id, "email": account.email, "status": account.status, "role": "investor"}


@router.post("/api/admin/investors/{investor_id}/status")
def admin_status(investor_id: int, payload: StatusPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        account = db.get(InvestorAccount, investor_id)
        if account is None:
            raise HTTPException(404, "المستثمر غير موجود.")
        accounts.set_active(db, identity.get("id") if identity else None, account, payload.active)
        return {"id": account.id, "status": account.status, "is_active": account.is_active}


@router.get("/api/admin/investors/{investor_id}/deletion-preview")
def admin_deletion_preview(investor_id: int, x_admin_token: str | None = Header(default=None)):
    """What a deletion will remove, before the admin confirms (investors_approve; IT never reaches this)."""
    _admin(x_admin_token)
    with _m().SessionLocal() as db:
        account = db.get(InvestorAccount, investor_id)
        if account is None: raise HTTPException(404, "المستثمر غير موجود.")
        return accounts.deletion_preview(db, account)


@router.post("/api/admin/investors/{investor_id}/deletion-request")
def admin_deletion_request(investor_id: int, payload: ConfirmPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    if not payload.confirm: raise HTTPException(422, "يجب تأكيد طلب حذف البيانات.")
    with _m().SessionLocal() as db:
        account = db.get(InvestorAccount, investor_id)
        if account is None: raise HTTPException(404, "المستثمر غير موجود.")
        if account.status in ("DELETED", "DELETION_REQUESTED"): raise HTTPException(409, "طلب الحذف مُسجَّل بالفعل أو الحساب محذوف.")
        due = accounts.request_deletion(db, account, actor_user_id=(identity or {}).get("id")).due_at
        return {"ok": True, "status": "DELETION_REQUESTED", "scheduled_for": _iso(due)}


@router.post("/api/admin/investors/{investor_id}/deletion-cancel")
def admin_deletion_cancel(investor_id: int, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        account = db.get(InvestorAccount, investor_id)
        if account is None: raise HTTPException(404, "المستثمر غير موجود.")
        accounts.cancel_deletion(db, account, (identity or {}).get("id"))
        return {"ok": True, "status": account.status, "is_active": account.is_active}


@router.post("/api/admin/investors/{investor_id}/role")
def admin_investor_role(investor_id: int, payload: RolePayload, x_admin_token: str | None = Header(default=None)):
    _admin(x_admin_token)
    accounts.refuse_role_conversion()  # investor accounts never change into staff roles (or back)


# ---------- admin: questionnaire editor ----------
@router.get("/api/admin/questionnaire")
def admin_questionnaire(x_admin_token: str | None = Header(default=None)):
    _admin(x_admin_token)  # admin only: the editor is not open to analysts
    with _m().SessionLocal() as db:
        version = questionnaire.current_version(db)
        return {"current": questionnaire.admin_definition(db, version) if version else None,
                "versions": questionnaire.history(db),
                "matching_keys": sorted(questionnaire.MATCHING_KEYS),
                "allowed_maps": {k: sorted(v) for k, v in questionnaire.ALLOWED_MAPS.items()}}


class DraftOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(max_length=60)
    label: str = Field(max_length=300)
    maps_to: str | None = Field(default=None, max_length=300)
    active: bool = True


class DraftQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(max_length=60)
    label: str = Field(max_length=500)
    kind: str = Field(pattern="^(MATCHING|INFO)$")
    multi: bool = False
    active: bool = True
    required: bool = False
    options: list[DraftOption] = Field(default_factory=list, max_length=200)


class DraftPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=300)
    questions: list[DraftQuestion] = Field(min_length=1, max_length=200)


@router.put("/api/admin/questionnaire/draft")
def admin_save_draft(payload: DraftPayload, x_admin_token: str | None = Header(default=None)):
    """'حفظ كنسخة جديدة': the whole editor state becomes one new published version."""
    identity = _admin(x_admin_token)
    actor = identity.get("id") if identity else None
    with _m().SessionLocal() as db:
        new = questionnaire.save_draft(db, actor, payload.model_dump())
        audit(db, "QUESTIONNAIRE_VERSION_PUBLISHED", actor, "questionnaire_version", str(new.version_no),
              metadata={"change": "draft", "questions": len(payload.questions)})
        db.commit()
        return {"version_no": new.version_no}


@router.post("/api/admin/questionnaire/options")
def admin_edit_options(payload: OptionsEditPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        new = questionnaire.edit_options(db, identity.get("id") if identity else None, payload.question_key,
                                         [c.model_dump(exclude_none=True) for c in payload.changes], payload.note)
        questionnaire.check_matching_intact(db, new)
        audit(db, "QUESTIONNAIRE_VERSION_PUBLISHED", identity.get("id") if identity else None, "questionnaire_version",
              str(new.version_no), metadata={"change": "options", "question": payload.question_key})
        db.commit()
        return {"version_no": new.version_no}


@router.post("/api/admin/questionnaire/info-questions")
def admin_info_question(payload: InfoQuestionPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        new = questionnaire.add_info_question(db, identity.get("id") if identity else None, key=payload.key,
                                              label=payload.label, multi=payload.multi, note=payload.note)
        questionnaire.check_matching_intact(db, new)
        audit(db, "QUESTIONNAIRE_VERSION_PUBLISHED", identity.get("id") if identity else None, "questionnaire_version",
              str(new.version_no), metadata={"change": "info_question", "key": payload.key})
        db.commit()
        return {"version_no": new.version_no}


@router.get("/api/admin/privacy-notice")
def admin_notice(x_admin_token: str | None = Header(default=None)):
    _admin(x_admin_token)
    with _m().SessionLocal() as db:
        notice = privacy.current_notice(db)
        return {"version_no": notice.version_no if notice else None, "is_placeholder": notice.is_placeholder if notice else True,
                "body": notice.body_ar if notice else privacy.PLACEHOLDER_BODY}


@router.post("/api/admin/privacy-notice")
def admin_publish_notice(payload: NoticePayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    with _m().SessionLocal() as db:
        notice = privacy.publish_notice(db, payload.body, identity.get("id") if identity else None, payload.is_placeholder)
        audit(db, "PRIVACY_NOTICE_PUBLISHED", identity.get("id") if identity else None, "privacy_notice",
              str(notice.version_no), metadata={"is_placeholder": notice.is_placeholder})
        db.commit()
        return {"version_no": notice.version_no, "is_placeholder": notice.is_placeholder}


class RadiusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    km: float


@router.get("/api/admin/investor-settings/location-radius")
def admin_radius(x_admin_token: str | None = Header(default=None)):
    _admin(x_admin_token)
    from .investors.settings import location_radius_km
    with _m().SessionLocal() as db:
        return {"km": location_radius_km(db)}


@router.put("/api/admin/investor-settings/location-radius")
def admin_save_radius(payload: RadiusPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    from .investors.towns import validate_radius
    from .investors.settings import SETTING_RADIUS, location_radius_km
    import json
    try:
        km = validate_radius(payload.km)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    with _m().SessionLocal() as db:
        before = location_radius_km(db)
        setting = db.scalar(select(SystemSetting).where(SystemSetting.key == SETTING_RADIUS))
        if setting is None:
            db.add(SystemSetting(key=SETTING_RADIUS, value=json.dumps(km)))
        else:
            setting.value = json.dumps(km)
        audit(db, "INVESTOR_LOCATION_RADIUS_CHANGED", identity.get("id") if identity else None, "system_setting",
              SETTING_RADIUS, before={"km": before}, after={"km": km})
        db.commit()
        return {"km": km}


@router.get("/api/admin/investor-settings/tiers")
def admin_tiers(x_admin_token: str | None = Header(default=None)):
    _admin(x_admin_token)
    with _m().SessionLocal() as db:
        return tier_thresholds(db)


@router.put("/api/admin/investor-settings/tiers")
def admin_save_tiers(payload: TiersPayload, x_admin_token: str | None = Header(default=None)):
    identity = _admin(x_admin_token)
    try:
        clean = validate_thresholds({"investment": payload.investment, "rental": payload.rental})
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    import json
    with _m().SessionLocal() as db:
        setting = db.scalar(select(SystemSetting).where(SystemSetting.key == SETTING_TIERS))
        if setting is None:
            db.add(SystemSetting(key=SETTING_TIERS, value=json.dumps(clean)))
        else:
            setting.value = json.dumps(clean)
        audit(db, "INVESTOR_TIERS_CHANGED", identity.get("id") if identity else None, "system_setting", SETTING_TIERS,
              after=clean)
        db.commit()
        return clean
