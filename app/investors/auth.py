"""Investor sessions and the shared login: one form for staff and investors, with identical failures and timing."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from sqlalchemy import select

from ..models import InvestorAccount, InvestorSession, User
from ..security import verify_password
from . import approval
from .security import digest, dummy_verify, new_token
from .settings import SESSION_HOURS, is_protected_environment

COOKIE = "investor_session"
COOKIE_PATH = "/api/investor"
INVALID = "Invalid credentials"          # the staff failure text, reused so the two cannot be told apart
UNVERIFIED = "يجب تأكيد البريد الإلكتروني أولاً. راجع الرسالة التي أُرسلت إليك."
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_email(value: str) -> str:
    email = (value or "").strip().lower()
    if len(email) > 255 or not EMAIL_RE.match(email):
        raise HTTPException(422, "البريد الإلكتروني غير صالح.")
    return email


def email_taken(db, email: str) -> bool:
    """One email, one account type: refused when used by a staff user OR an investor."""
    return bool(db.scalar(select(User.id).where(User.email == email))
                or db.scalar(select(InvestorAccount.id).where(InvestorAccount.email == email)))


def create_session(db, account: InvestorAccount) -> str:
    token = new_token()
    now = utcnow()
    db.add(InvestorSession(investor_id=account.id, token_hash=digest(token, "session"), created_at=now,
                           last_seen_at=now, expires_at=now + timedelta(hours=SESSION_HOURS)))
    return token


def set_cookie(response, token: str) -> None:
    response.set_cookie(COOKIE, token, httponly=True, secure=is_protected_environment(), samesite="lax",
                        max_age=SESSION_HOURS * 3600, path=COOKIE_PATH)


def clear_cookie(response) -> None:
    response.delete_cookie(COOKIE, path=COOKIE_PATH)


def account_for_request(db, request: Request) -> InvestorAccount | None:
    """The investor behind the investor cookie, or None. Staff cookies are never read here."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    row = db.scalar(select(InvestorSession).where(InvestorSession.token_hash == digest(token, "session"),
                                                  InvestorSession.expires_at > utcnow()))
    if row is None:
        return None
    account = db.get(InvestorAccount, row.investor_id)
    if account is None or not account.is_active or account.status != "ACTIVE":
        return None
    return account


REGISTRATION_STATUSES = ("PENDING_VERIFICATION", "PENDING_APPROVAL")


def registration_account_for_request(db, request: Request) -> InvestorAccount | None:
    """The pending investor behind the cookie that registration issued, or None.

    This session opens only the registration questionnaire (/api/investor/registration/...). It does not open the
    workspace: account_for_request still requires ACTIVE for everything else.
    """
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    row = db.scalar(select(InvestorSession).where(InvestorSession.token_hash == digest(token, "session"),
                                                  InvestorSession.expires_at > utcnow()))
    if row is None:
        return None
    account = db.get(InvestorAccount, row.investor_id)
    if account is None or not account.is_active or account.status not in REGISTRATION_STATUSES:
        return None
    return account


def require_investor(db, request: Request) -> InvestorAccount:
    account = account_for_request(db, request)
    if account is None:
        raise HTTPException(401, "يلزم تسجيل الدخول كمستثمر.")
    return account


def revoke_sessions(db, account_id: int) -> None:
    db.query(InvestorSession).filter(InvestorSession.investor_id == account_id).delete(synchronize_session=False)


def login_investor(db, account: InvestorAccount | None, password: str, now: datetime | None = None):
    """Check an investor password. Raises the same INVALID failure for every wrong case.

    Returns the account on success. `account is None` (no such email) still spends one hash check.
    """
    now = now or utcnow()
    if account is None:
        dummy_verify(password)
        raise HTTPException(401, INVALID)
    locked = account.locked_until
    if locked and locked.tzinfo is None:
        locked = locked.replace(tzinfo=timezone.utc)
    if locked and locked > now:
        dummy_verify(password)
        raise HTTPException(401, INVALID)
    if not verify_password(password, account.password_hash):
        account.failed_login_count = (account.failed_login_count or 0) + 1
        if account.failed_login_count >= 10:
            account.locked_until = now + timedelta(minutes=15)
        db.commit()
        raise HTTPException(401, INVALID)
    # The password was right, so these messages reveal nothing a wrong password would not have.
    if account.status == approval.STATUS_PENDING:
        raise HTTPException(403, approval.PENDING_LOGIN)
    if account.status == approval.STATUS_REJECTED:
        reason = approval.rejection_reason(db, account.id)
        raise HTTPException(403, f"{approval.REJECTED_LOGIN}. السبب: {reason}" if reason else approval.REJECTED_LOGIN + ".")
    if not account.is_active or account.status in ("DISABLED", "DELETED", "DELETION_REQUESTED"):
        raise HTTPException(401, INVALID)
    if account.status == "PENDING_VERIFICATION":
        raise HTTPException(403, UNVERIFIED)
    account.failed_login_count = 0
    account.locked_until = None
    account.last_login_at = now
    return account
