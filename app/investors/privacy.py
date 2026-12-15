"""Privacy notice versions (admin-editable) and consent records (PDPL: explicit, versioned, timestamped)."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select

from ..models import InvestorConsent, PrivacyNoticeVersion

PLACEHOLDER_TITLE = "مسودة — بانتظار اعتماد الهيئة"
PLACEHOLDER_BODY = (
    f"{PLACEHOLDER_TITLE}\n\n"
    "نص إشعار الخصوصية هذا مؤقت، ولم تعتمده هيئة تطوير الأحساء بعد. لا تُعد موافقتك عليه نهائية إلى حين اعتماده.\n\n"
    "البيانات التي نجمعها: الاسم، البريد الإلكتروني، رقم الجوال، اسم الجهة (اختياري)، وإجاباتك على استبيان الاستثمار.\n"
    "الغرض: عرض فرص استثمارية مناسبة لك على المنصة. التطابق استرشادي.\n"
    "حقوقك: الاطلاع على بياناتك وتعديلها، وطلب حذف حسابك وبياناته.\n"
    "الإشعارات التسويقية والتنبيهات اختيارية وتحتاج موافقة منفصلة."
)
CONSENT_PRIVACY = "PRIVACY"
CONSENT_NOTIFICATIONS = "NOTIFICATIONS"


def current_notice(db):
    return db.scalar(select(PrivacyNoticeVersion).order_by(PrivacyNoticeVersion.version_no.desc()).limit(1))


def ensure_placeholder_notice(db, user_id=None):
    """Seed version 1 as a placeholder when no notice exists. Idempotent."""
    if current_notice(db) is not None:
        return None
    notice = PrivacyNoticeVersion(version_no=1, body_ar=PLACEHOLDER_BODY, is_placeholder=True,
                                  published_at=datetime.now(timezone.utc), published_by_user_id=user_id)
    db.add(notice)
    db.flush()
    return notice


def publish_notice(db, body: str, actor_user_id: int, is_placeholder: bool):
    body = (body or "").strip()
    if len(body) < 40:
        raise HTTPException(422, "نص إشعار الخصوصية قصير جداً.")
    next_no = (db.scalar(select(func.max(PrivacyNoticeVersion.version_no))) or 0) + 1
    notice = PrivacyNoticeVersion(version_no=next_no, body_ar=body, is_placeholder=is_placeholder,
                                  published_at=datetime.now(timezone.utc), published_by_user_id=actor_user_id)
    db.add(notice)
    db.flush()
    return notice


def record_consent(db, investor_id: int, notice_version_id, consent_type: str, granted: bool) -> InvestorConsent:
    row = InvestorConsent(investor_id=investor_id, notice_version_id=notice_version_id, consent_type=consent_type,
                          granted=granted, recorded_at=datetime.now(timezone.utc))
    db.add(row)
    return row


def latest_consent(db, investor_id: int, consent_type: str):
    return db.scalar(select(InvestorConsent).where(InvestorConsent.investor_id == investor_id,
                                                   InvestorConsent.consent_type == consent_type)
                     .order_by(InvestorConsent.recorded_at.desc(), InvestorConsent.id.desc()).limit(1))
