"""Investor account lifecycle: registration, email verification, profile, deletion request and admin actions."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select

from ..models import (InvestorAccount, InvestorConsent, InvestorDeletionRequest, InvestorEmailToken, InvestorProfileAnswer,
                      InvestorSession)
from ..security import hash_password
from ..security import audit as audit_event
from . import approval, mailer, privacy
from .auth import create_session, email_taken, normalize_email, revoke_sessions, utcnow
from .security import digest, new_token, password_problem
from .settings import DELETION_GRACE_DAYS, VERIFY_HOURS, activation_mode

NAME_MIN, NAME_MAX = 2, 200
MOBILE_RE = re.compile(r"^(?:\+?966|0)?5\d{8}$")
GENERIC_ACCEPTED = "إن كان البريد صالحاً فقد أُرسل رابط التأكيد إليه."


def normalize_mobile(value: str) -> str:
    digits = re.sub(r"[\s\-()]", "", value or "")
    if not MOBILE_RE.match(digits):
        raise HTTPException(422, "رقم الجوال غير صالح. مثال: 05XXXXXXXX")
    core = digits[-9:]
    return "0" + core


def _name(value: str) -> str:
    name = (value or "").strip()
    if not (NAME_MIN <= len(name) <= NAME_MAX):
        raise HTTPException(422, "الاسم مطلوب (حرفان على الأقل).")
    return name


def _organization(value) -> str | None:
    org = (value or "").strip()
    return org[:300] or None


def _issue_verification(db, account: InvestorAccount) -> str:
    token = new_token()
    now = utcnow()
    db.add(InvestorEmailToken(investor_id=account.id, purpose="VERIFY", token_hash=digest(token, "verify"),
                              created_at=now, expires_at=now + timedelta(hours=VERIFY_HOURS)))
    return token


def register(db, *, name: str, email: str, mobile: str, organization: str | None, password: str,
             privacy_accepted: bool, notifications_accepted: bool) -> dict:
    """Create a pending account. The mode decides the next step:

    email                 PENDING_VERIFICATION, verification mail sent, ACTIVE after the link.
    admin_approval        PENDING_APPROVAL, no mail, one HIGH alert for the admin.
    email_and_approval    PENDING_VERIFICATION, mail sent; after the link PENDING_APPROVAL and the alert.

Duplicate emails get the same answer as a new account (no enumeration).
    """
    email = normalize_email(email)
    name = _name(name)
    mobile = normalize_mobile(mobile)
    if not privacy_accepted:
        raise HTTPException(422, "يلزم الموافقة على إشعار الخصوصية لإنشاء الحساب.")
    problem = password_problem(password or "", email)
    if problem:
        raise HTTPException(422, problem)
    mode = activation_mode()
    answer = approval.PENDING_MESSAGE if mode == "admin_approval" else GENERIC_ACCEPTED
    # The same answer for a new and an existing email: the questionnaire flag does not reveal which it was.
    if email_taken(db, email):
        return {"ok": True, "message": answer, "questionnaire": mode != "email"}
    notice = privacy.current_notice(db)
    status = approval.STATUS_PENDING if mode == "admin_approval" else "PENDING_VERIFICATION"
    account = InvestorAccount(email=email, display_name=name, mobile=mobile, organization_name=_organization(organization),
                              password_hash=hash_password(password), status=status, is_active=True,
                              created_at=utcnow())
    db.add(account)
    db.flush()
    privacy.record_consent(db, account.id, notice.id if notice else None, privacy.CONSENT_PRIVACY, True)
    privacy.record_consent(db, account.id, notice.id if notice else None, privacy.CONSENT_NOTIFICATIONS,
                           bool(notifications_accepted))
    if mode == "admin_approval":
        approval.open_pending_alert(db, account)
    else:
        token = _issue_verification(db, account)
        mailer.send_verification(email, name, token)
    audit_event(db, "INVESTOR_REGISTERED", None, "investor_account", str(account.id),
                metadata={"status": status, "activation": mode})
    result = {"ok": True, "message": answer, "questionnaire": mode != "email"}
    if mode != "email":
        # A draft session for the registration questionnaire only (see auth.registration_account_for_request).
        result["_session"] = create_session(db, account)
    db.commit()
    return result


def resend_verification(db, email: str) -> dict:
    email = normalize_email(email)
    account = db.scalar(select(InvestorAccount).where(InvestorAccount.email == email))
    if account and account.status == "PENDING_VERIFICATION":
        token = _issue_verification(db, account)
        mailer.send_verification(email, account.display_name, token)
        db.commit()
    return {"ok": True, "message": GENERIC_ACCEPTED}


def verify(db, token: str) -> InvestorAccount:
    now = utcnow()
    row = db.scalar(select(InvestorEmailToken).where(InvestorEmailToken.token_hash == digest(token or "", "verify")))
    expires = row.expires_at.replace(tzinfo=timezone.utc) if row and row.expires_at.tzinfo is None else (row.expires_at if row else None)
    if row is None or row.used_at is not None or expires <= now:
        raise HTTPException(400, "رابط التأكيد غير صالح أو منتهي الصلاحية.")
    account = db.get(InvestorAccount, row.investor_id)
    if account is None or account.status not in ("PENDING_VERIFICATION", "ACTIVE"):
        raise HTTPException(400, "رابط التأكيد غير صالح أو منتهي الصلاحية.")
    row.used_at = now
    account.email_verified_at = account.email_verified_at or now
    if activation_mode() == "email_and_approval" and account.status == "PENDING_VERIFICATION":
        account.status = approval.STATUS_PENDING     # the mail is confirmed; the admin decides next
        approval.open_pending_alert(db, account, now=now)
    elif account.status == "PENDING_VERIFICATION":
        account.status = "ACTIVE"
    audit_event(db, "INVESTOR_EMAIL_VERIFIED", None, "investor_account", str(account.id),
                metadata={"status": account.status})
    db.commit()
    return account


def update_profile(db, account: InvestorAccount, *, name=None, mobile=None, organization=None) -> InvestorAccount:
    if name is not None:
        account.display_name = _name(name)
    if mobile is not None:
        account.mobile = normalize_mobile(mobile)
    if organization is not None:
        account.organization_name = _organization(organization)
    account.updated_at = utcnow()
    audit_event(db, "INVESTOR_PROFILE_UPDATED", None, "investor_account", str(account.id),
                metadata={"fields": sorted(k for k, v in (("name", name), ("mobile", mobile), ("organization", organization)) if v is not None)})
    db.commit()
    return account


def request_deletion(db, account: InvestorAccount, actor_user_id: int | None = None) -> InvestorDeletionRequest:
    """Immediate: the account stops working and its sessions end. Completed later by the retention command (erasure).
    An admin's request names the admin in the audit line; the investor's own request has no actor."""
    now = utcnow()
    account.status = "DELETION_REQUESTED"
    account.is_active = False
    account.updated_at = now
    revoke_sessions(db, account.id)
    request = InvestorDeletionRequest(investor_id=account.id, requested_at=now,
                                      due_at=now + timedelta(days=DELETION_GRACE_DAYS))
    db.add(request)
    audit_event(db, "INVESTOR_DELETION_REQUESTED", actor_user_id, "investor_account", str(account.id),
                metadata={"due_days": DELETION_GRACE_DAYS, "scheduled_for": (now + timedelta(days=DELETION_GRACE_DAYS)).isoformat()})
    db.commit()
    return request


def open_deletion_request(db, account: InvestorAccount):
    return db.scalar(select(InvestorDeletionRequest).where(InvestorDeletionRequest.investor_id == account.id,
                                                           InvestorDeletionRequest.completed_at.is_(None)))


def deletion_preview(db, account: InvestorAccount) -> dict:
    """What an erasure removes and what stays, shown to the admin before confirming. Counts only, no personal values."""
    open_request = open_deletion_request(db, account)
    count = lambda model: db.scalar(select(func.count()).select_from(model).where(model.investor_id == account.id)) or 0
    return {"investor_id": account.id, "status": account.status,
            "scheduled_for": open_request.due_at.isoformat() if open_request else None,
            "will_delete": {"personal_fields": ["الاسم", "رقم الجوال", "اسم الجهة", "البريد الإلكتروني", "كلمة المرور"],
                            "questionnaire_answers": count(InvestorProfileAnswer),
                            "sessions": count(InvestorSession), "email_tokens": count(InvestorEmailToken)},
            "stays": ["سجل الموافقة على إشعار الخصوصية (بدون بيانات شخصية)",
                      "سطر تدقيق مجهول الهوية يُسجَّل عند الحذف النهائي"]}


def cancel_deletion(db, account: InvestorAccount, actor_user_id: int | None) -> InvestorAccount:
    """Ends an open deletion request before its date. The request row is closed (completed_at is set, so the retention
    command skips it) and the account returns to its normal state. No migration: the closing time marks the cancel."""
    request = open_deletion_request(db, account)
    if account.status != "DELETION_REQUESTED" or request is None:
        raise HTTPException(409, "لا يوجد طلب حذف مفتوح لهذا الحساب.")
    now = utcnow()
    request.completed_at = now
    account.status = "ACTIVE" if account.email_verified_at else "DISABLED"
    account.is_active = account.status == "ACTIVE"
    account.updated_at = now
    audit_event(db, "INVESTOR_DELETION_CANCELLED", actor_user_id, "investor_account", str(account.id),
                before={"status": "DELETION_REQUESTED"}, after={"status": account.status})
    db.commit()
    return account


def admin_create(db, actor_user_id: int, *, name: str, email: str, mobile: str, organization, password: str,
                 consent_confirmed: bool) -> InvestorAccount:
    """Manual creation by an admin: active at once (the admin attests the contact), privacy consent recorded."""
    email = normalize_email(email)
    name = _name(name)
    mobile = normalize_mobile(mobile)
    if not consent_confirmed:
        raise HTTPException(422, "يجب تأكيد أن المستثمر وافق على إشعار الخصوصية.")
    problem = password_problem(password or "", email)
    if problem:
        raise HTTPException(422, problem)
    if email_taken(db, email):
        raise HTTPException(409, "هذا البريد مستخدم بالفعل.")
    now = utcnow()
    notice = privacy.current_notice(db)
    account = InvestorAccount(email=email, display_name=name, mobile=mobile, organization_name=_organization(organization),
                              password_hash=hash_password(password), status="ACTIVE", is_active=True,
                              email_verified_at=now, created_at=now, created_by_user_id=actor_user_id)
    db.add(account)
    db.flush()
    privacy.record_consent(db, account.id, notice.id if notice else None, privacy.CONSENT_PRIVACY, True)
    audit_event(db, "INVESTOR_CREATED_BY_ADMIN", actor_user_id, "investor_account", str(account.id),
                metadata={"status": "ACTIVE"})
    db.commit()
    return account


def set_active(db, actor_user_id: int, account: InvestorAccount, active: bool) -> InvestorAccount:
    if account.status in ("DELETED", "DELETION_REQUESTED"):
        raise HTTPException(409, "لا يمكن تغيير حالة حساب طُلب حذفه.")
    if account.status in ("PENDING_APPROVAL", "REJECTED"):
        raise HTTPException(409, "هذا الحساب بانتظار قرار الموافقة أو رُفض: استخدم قبول أو رفض من تبويب بانتظار الموافقة.")
    before = {"is_active": account.is_active, "status": account.status}
    account.is_active = bool(active)
    account.status = "ACTIVE" if active and account.email_verified_at else ("DISABLED" if not active else account.status)
    if not active:
        revoke_sessions(db, account.id)
    account.updated_at = utcnow()
    audit_event(db, "INVESTOR_ENABLED" if account.is_active else "INVESTOR_DISABLED", actor_user_id, "investor_account", str(account.id),
                before=before, after={"is_active": account.is_active, "status": account.status})
    db.commit()
    return account


ROLE_CONVERSION_MESSAGE = "لا يمكن تحويل حساب مستثمر إلى حساب موظف أو العكس — أنشئ حساباً جديداً"


def refuse_role_conversion() -> None:
    raise HTTPException(409, ROLE_CONVERSION_MESSAGE)
