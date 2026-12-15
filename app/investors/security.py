"""Investor-side security primitives: tokens, password policy, timing parity and signed form tokens."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

from ..security import hash_password, verify_password

MIN_PASSWORD = 12
MAX_PASSWORD = 256
# Short built-in list (no third-party breach API). Lower-cased comparison.
COMMON_PASSWORDS = {
    "password1234", "password12345", "123456789012", "qwerty123456", "iloveyou1234",
    "letmein12345", "welcome12345", "adminadmin12", "al-ahsa-2026", "alahsa123456",
    "sharakat1234", "sa1234567890", "passw0rd1234",
}
_DUMMY_HASH: str | None = None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def _secret() -> bytes:
    key = os.getenv("SECRET_KEY", "")
    if not key:
        from .settings import is_protected_environment
        if is_protected_environment():
            raise RuntimeError("SECRET_KEY is required for investor accounts in this environment")
        key = "development-only-investor-key"
    return key.encode()


def digest(token: str, purpose: str) -> str:
    """Stored form of a token: keyed by SECRET_KEY and by purpose, so a session token can never verify as an email token."""
    return hmac.new(_secret(), f"{purpose}:{token}".encode(), hashlib.sha256).hexdigest()


def password_problem(password: str, email: str) -> str | None:
    """Arabic reason the password is refused, or None when it passes the policy."""
    if len(password) < MIN_PASSWORD:
        return "كلمة المرور يجب ألا تقل عن 12 حرفاً."
    if len(password) > MAX_PASSWORD:
        return "كلمة المرور طويلة جداً."
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        return "كلمة المرور يجب أن تحتوي على حروف وأرقام."
    lowered = password.lower()
    local = email.split("@", 1)[0].lower()
    if lowered in COMMON_PASSWORDS or (local and len(local) >= 4 and local in lowered):
        return "كلمة المرور شائعة أو تحتوي على البريد الإلكتروني، اختر كلمة أخرى."
    return None


def dummy_verify(password: str) -> None:
    """Spend the same time as a real check when no account exists, so the login answer cannot reveal the email."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("dummy-password-for-timing-only")
    verify_password(password, _DUMMY_HASH)


def form_token(now: float | None = None) -> str:
    stamp = str(int(now if now is not None else time.time()))
    mac = hmac.new(_secret(), f"form:{stamp}".encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{stamp}.{mac}".encode()).decode()


def form_token_problem(token: str, now: float | None = None, min_seconds: int = 3, max_seconds: int = 7200) -> str | None:
    """None when the registration form was opened long enough ago (bot check). Honeypot is checked by the caller."""
    try:
        decoded = base64.urlsafe_b64decode(token.encode()).decode()
        stamp, mac = decoded.split(".", 1)
    except (ValueError, UnicodeDecodeError):
        return "نموذج التسجيل غير صالح، أعد تحميل الصفحة."
    expected = hmac.new(_secret(), f"form:{stamp}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, mac):
        return "نموذج التسجيل غير صالح، أعد تحميل الصفحة."
    age = (now if now is not None else time.time()) - int(stamp)
    if age < min_seconds:
        return "أرسلت النموذج بسرعة كبيرة، حاول مرة أخرى."
    if age > max_seconds:
        return "انتهت صلاحية النموذج، أعد تحميل الصفحة."
    return None
