"""Verification mail. DEV: a local outbox file (never SMTP). Staging and production: SMTP only (send_email)."""
from __future__ import annotations

import os
from datetime import datetime

from .settings import is_protected_environment, outbox_dir


def public_base_url() -> str:
    return os.getenv("PUBLIC_BASE_URL", "http://localhost:8080").rstrip("/")


def smtp_configured() -> bool:
    return bool(os.getenv("SMTP_HOST"))


def send_verification(email: str, display_name: str, token: str) -> str:
    """Send or write the verification message. Returns where it went ('smtp' or the outbox file path).

    Raises RuntimeError when no channel exists (production without SMTP): registration must not look successful.
    """
    link = f"{public_base_url()}/?verify_investor={token}"
    subject = "تأكيد بريدك الإلكتروني - رصد فرص الأحساء"
    body = (f"مرحباً {display_name}،\n\nلتأكيد بريدك الإلكتروني افتح الرابط التالي (صالح 24 ساعة):\n{link}\n\n"
            "إن لم تطلب إنشاء حساب فتجاهل هذه الرسالة.\n")
    if smtp_configured():
        from ..notifications import send_email
        send_email(subject, body, [email])
        return "smtp"
    if is_protected_environment():
        raise RuntimeError("no mail channel is configured for investor verification")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = outbox_dir() / f"verify-{stamp}.txt"
    path.write_text(f"To: {email}\nSubject: {subject}\n\n{body}", encoding="utf-8")
    return str(path)
