"""Admin approval of investor accounts (INVESTOR_ACCOUNT_ACTIVATION = admin_approval or email_and_approval).

Decisions are stored without new columns: the account status (PENDING_APPROVAL, ACTIVE, REJECTED) is the state, and
every decision is an audit row whose request_metadata carries the reason. The reason is read back from the latest
INVESTOR_REJECTED row when a rejected investor signs in, so the admin's reason reaches the investor without storing
anything extra about them.

The one alert per pending investor (type INVESTOR_PENDING_APPROVAL, severity HIGH) is identified by the investor's
account id in its fingerprint. Its payload holds only the name and the investor type, as the owner specified.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from ..models import AlertEvent, AuditEvent, InvestorAccount, InvestorProfileAnswer
from ..security import audit as audit_event
from . import questionnaire

STATUS_PENDING = "PENDING_APPROVAL"
STATUS_ACTIVE = "ACTIVE"
STATUS_REJECTED = "REJECTED"
ALERT_TYPE = "INVESTOR_PENDING_APPROVAL"
PENDING_MESSAGE = "تم استلام طلبك، وسيتم تفعيل حسابك بعد مراجعته من إدارة المنصة."
PENDING_LOGIN = "حسابك قيد المراجعة من إدارة المنصة"
REJECTED_LOGIN = "لم تتم الموافقة على طلبك"
REASON_MAX = 500
BULK_MAX = 100


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def investor_type_label(organization: str | None) -> str:
    """The investor type is answered in the questionnaire, which comes after approval. Until then the alert uses what
    the registration form tells us: an organisation name means a company or entity, otherwise an individual."""
    return "جهة أو منشأة" if (organization or "").strip() else "فرد"


SUMMARY_KEYS = ("investor_type", "budget", "sectors", "opportunity_kind", "location", "timeline")


def answers_summary(db, account_id: int) -> dict:
    """What a pending investor has answered so far, for the admin: the summary rows, how many of the required
    questions are answered, and whether that is complete or partial (the wizard was closed midway)."""
    current = questionnaire.current_version(db)
    version, _ = questionnaire.latest_answers(db, account_id)
    questions = questionnaire.questions_of(db, version.id)[0] if version is not None else (
        questionnaire.questions_of(db, current.id)[0] if current is not None else [])
    required = [q for q in questions if q.kind == questionnaire.MATCHING or q.is_required]
    labels_of = {q.question_key: q.label_ar for q in questions}
    picked: dict = {}
    if version is not None:
        for row in db.scalars(select(InvestorProfileAnswer).where(InvestorProfileAnswer.investor_id == account_id,
                                                                  InvestorProfileAnswer.version_id == version.id)
                              .order_by(InvestorProfileAnswer.id)).all():
            text = row.label_snapshot or row.free_text or row.option_key
            if text:
                picked.setdefault(row.question_key, []).append(text)
    answered = sum(1 for q in required if q.question_key in picked)
    complete = bool(required) and answered == len(required)
    return {"answered": answered, "required": len(required), "complete": complete,
            "partial": bool(picked) and not complete,
            "items": [{"key": key, "question": labels_of.get(key, key), "answer": "، ".join(picked[key])}
                      for key in SUMMARY_KEYS if key in picked],
            "investor_type": (picked.get("investor_type") or [None])[0]}


def investor_kind(db, account: InvestorAccount) -> str:
    """The investor type for the alert: the answer when the questionnaire has one, else what the form implies."""
    summary = answers_summary(db, account.id)
    return summary["investor_type"] or investor_type_label(account.organization_name)


def alert_title(name: str, kind: str) -> str:
    return f"مستثمر جديد بانتظار الموافقة: {name} — {kind}"


def refresh_alert(db, account: InvestorAccount) -> bool:
    """Keep the open alert's title and type in step with the answers. Returns True when something changed."""
    row = db.scalar(select(AlertEvent).where(AlertEvent.fingerprint == alert_fingerprint(account.id),
                                             AlertEvent.status == "OPEN"))
    if row is None:
        return False
    kind = investor_kind(db, account)
    payload = dict(row.payload or {})
    if payload.get("investor_type") == kind and payload.get("title") == alert_title(account.display_name, kind):
        return False
    payload.update({"title": alert_title(account.display_name, kind), "name": account.display_name, "investor_type": kind})
    row.payload = payload
    return True


def alert_fingerprint(account_id: int) -> str:
    return hashlib.sha256(f"{ALERT_TYPE}|investor_account|{account_id}".encode()).hexdigest()


def open_pending_alert(db, account: InvestorAccount, *, now: datetime | None = None) -> bool:
    """One HIGH alert per pending investor. Returns False when it already exists (it is never raised twice)."""
    fingerprint = alert_fingerprint(account.id)
    if db.scalar(select(AlertEvent.id).where(AlertEvent.fingerprint == fingerprint)):
        return False
    kind = investor_kind(db, account)
    db.add(AlertEvent(fingerprint=fingerprint, event_type=ALERT_TYPE, severity="HIGH", source_id=None,
                      payload={"title": alert_title(account.display_name, kind), "name": account.display_name,
                               "investor_type": kind},
                      status="OPEN", created_at=now or utcnow()))
    return True


def resolve_pending_alert(db, account_id: int, reason: str, *, now: datetime | None = None) -> None:
    row = db.scalar(select(AlertEvent).where(AlertEvent.fingerprint == alert_fingerprint(account_id),
                                             AlertEvent.status == "OPEN"))
    if row is None:
        return
    payload = dict(row.payload or {})
    payload["resolution_reason"] = reason
    row.payload = payload
    row.status = "RESOLVED"
    row.resolved_at = now or utcnow()


def pending_count(db) -> int:
    from sqlalchemy import func
    return int(db.scalar(select(func.count(InvestorAccount.id)).where(InvestorAccount.status == STATUS_PENDING)) or 0)


def rejection_reason(db, account_id: int) -> str | None:
    """The reason the admin gave for the latest rejection of this investor, if any."""
    row = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_REJECTED",
                                             AuditEvent.entity_type == "investor_account",
                                             AuditEvent.entity_id == str(account_id))
                    .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(1))
    reason = (row.request_metadata or {}).get("reason") if row is not None else None
    return reason or None


def _reason(value) -> str | None:
    text = (value or "").strip()
    if len(text) > REASON_MAX:
        raise HTTPException(422, f"سبب الرفض يتجاوز {REASON_MAX} حرفاً.")
    return text or None


def _decide(db, actor_user_id: int | None, account: InvestorAccount, *, approve: bool, reason: str | None,
            now: datetime) -> None:
    if account.status != STATUS_PENDING:
        raise HTTPException(409, "هذا الطلب تمت معالجته بالفعل أو لم يعد بانتظار الموافقة.")
    before = {"status": account.status}
    account.status = STATUS_ACTIVE if approve else STATUS_REJECTED
    account.is_active = True            # a rejected investor must still reach the reason at sign-in
    account.updated_at = now
    event = "INVESTOR_APPROVED" if approve else "INVESTOR_REJECTED"
    audit_event(db, event, actor_user_id, "investor_account", str(account.id), before=before,
                after={"status": account.status}, metadata={} if approve else {"reason": reason})
    resolve_pending_alert(db, account.id, "approved" if approve else "rejected", now=now)


def approve(db, actor_user_id: int | None, account: InvestorAccount) -> InvestorAccount:
    _decide(db, actor_user_id, account, approve=True, reason=None, now=utcnow())
    db.commit()
    return account


def reject(db, actor_user_id: int | None, account: InvestorAccount, reason) -> InvestorAccount:
    _decide(db, actor_user_id, account, approve=False, reason=_reason(reason), now=utcnow())
    db.commit()
    return account


def reject_bulk(db, actor_user_id: int | None, ids: list[int], reason) -> dict:
    """Rejects the pending accounts among `ids`; anything else is reported as skipped, never changed."""
    if not ids:
        raise HTTPException(422, "لم يُحدَّد أي طلب.")
    if len(ids) > BULK_MAX:
        raise HTTPException(422, f"الحد الأقصى {BULK_MAX} طلباً في المرة الواحدة.")
    clean_reason = _reason(reason)
    now = utcnow()
    rejected, skipped = [], []
    for account_id in sorted(set(int(i) for i in ids)):
        account = db.get(InvestorAccount, account_id)
        if account is None or account.status != STATUS_PENDING:
            skipped.append(account_id)
            continue
        _decide(db, actor_user_id, account, approve=False, reason=clean_reason, now=now)
        rejected.append(account_id)
    db.commit()
    return {"rejected": rejected, "skipped": skipped}
