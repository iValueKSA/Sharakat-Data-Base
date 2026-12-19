"""Investor account activation modes (INVESTOR_ACCOUNT_ACTIVATION): email, admin_approval, email_and_approval.

Through the real HTTP stack: registration, login messages, the admin decisions (approve, reject, bulk reject), the one
alert per pending investor, the audit trail, the analyst gate, and the retention purge of stale pending accounts.
"""
from __future__ import annotations

import importlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.investors import approval, auth as iauth
from app.investors import settings as isettings
from app.investors.accounts import GENERIC_ACCEPTED
from app.models import AlertEvent, AuditEvent, InvestorAccount
from tests.test_alert_sound_stream import _cookies, client_and_factory  # noqa: F401  (fixture)
from tests.test_investor_accounts import (PASSWORD, WRONG, _form, _investor_login, _outbox_token,  # noqa: F401
                                          fresh_rate_limits, flag_on)

NOW = datetime.now(timezone.utc)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
investor_retention = importlib.import_module("investor_retention")


@pytest.fixture()
def mode(monkeypatch):
    def set_mode(value):
        if value is None:
            monkeypatch.delenv("INVESTOR_ACCOUNT_ACTIVATION", raising=False)
        else:
            monkeypatch.setenv("INVESTOR_ACCOUNT_ACTIVATION", value)
    return set_mode


def _account(factory, email):
    with factory() as db:
        row = db.scalar(select(InvestorAccount).where(InvestorAccount.email == email))
        return None if row is None else {"id": row.id, "status": row.status, "is_active": row.is_active,
                                         "email_verified": row.email_verified_at is not None,
                                         "name": row.display_name, "org": row.organization_name}


def _alerts(factory, account_id=None):
    with factory() as db:
        rows = db.scalars(select(AlertEvent).where(AlertEvent.event_type == approval.ALERT_TYPE)).all()
        return [{"id": r.id, "severity": r.severity, "status": r.status, "payload": dict(r.payload or {}),
                 "fingerprint": r.fingerprint} for r in rows]


def _audit(factory, event_type):
    with factory() as db:
        return [{"user_id": r.user_id, "entity_id": r.entity_id, "metadata": dict(r.request_metadata or {})}
                for r in db.scalars(select(AuditEvent).where(AuditEvent.event_type == event_type)).all()]


def _register(client, email, **kwargs):
    response = _form(client, email=email, **kwargs)
    assert response.status_code == 202, response.text
    return response


def _login(client, email, password=PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


# ---------- the setting ----------
def test_the_default_mode_is_email_and_an_unknown_value_falls_back_to_it(mode, monkeypatch):
    mode(None)
    assert isettings.activation_mode() == "email"
    mode("nonsense")
    assert isettings.activation_mode() == "email"
    mode("  Admin_Approval ")
    assert isettings.activation_mode() == "admin_approval"


# ---------- admin_approval ----------
def test_admin_approval_registration_is_pending_without_mail_and_raises_one_high_alert(
        client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    response = _register(client, "new1@example.test")
    assert response.json()["message"] == approval.PENDING_MESSAGE
    account = _account(factory, "new1@example.test")
    assert account["status"] == "PENDING_APPROVAL" and account["is_active"] is True and account["email_verified"] is False
    assert not list(Path(flag_on).glob("verify-*.txt"))                       # no verification mail in this mode
    alerts = _alerts(factory)
    assert len(alerts) == 1
    assert alerts[0]["severity"] == "HIGH" and alerts[0]["status"] == "OPEN"
    assert alerts[0]["payload"]["title"] == f"مستثمر جديد بانتظار الموافقة: {account['name']} — جهة أو منشأة"
    assert set(alerts[0]["payload"]) == {"title", "name", "investor_type"}      # no personal data beyond name and type


def test_a_duplicate_registration_gets_the_same_answer_and_raises_no_second_alert(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "dup@example.test")
    again = _register(client, "dup@example.test")
    assert again.json()["message"] == approval.PENDING_MESSAGE
    assert len(_alerts(factory)) == 1


def test_the_investor_type_in_the_alert_follows_the_registration_form(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "org@example.test")  # the helper always sends an organisation name
    assert _alerts(factory)[0]["payload"]["investor_type"] == "جهة أو منشأة"
    assert approval.investor_type_label(None) == "فرد" and approval.investor_type_label("  ") == "فرد"


def test_pending_login_says_under_review_only_after_a_correct_password(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "wait@example.test")
    correct = _login(client, "wait@example.test")
    assert correct.status_code == 403 and correct.json()["detail"] == approval.PENDING_LOGIN
    wrong = _login(client, "wait@example.test", password=WRONG)
    unknown = _login(client, "nobody@example.test", password=WRONG)
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "Invalid credentials"}
    assert iauth.COOKIE not in correct.cookies


def test_the_admin_approves_then_the_investor_signs_in_and_the_alert_resolves_and_is_audited(
        client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "ok@example.test")
    account = _account(factory, "ok@example.test")
    decided = client.post(f"/api/admin/investors/{account['id']}/approve", cookies=_cookies(factory, "admin"))
    assert decided.status_code == 200 and decided.json()["status"] == "ACTIVE"
    assert _account(factory, "ok@example.test")["email_verified"] is False   # approval does not pretend the mail is confirmed
    alert = _alerts(factory)[0]
    assert alert["status"] == "RESOLVED" and alert["payload"]["resolution_reason"] == "approved"
    audit = _audit(factory, "INVESTOR_APPROVED")
    assert len(audit) == 1 and audit[0]["entity_id"] == str(account["id"]) and audit[0]["user_id"] is not None
    signed_in = _login(client, "ok@example.test")
    assert signed_in.status_code == 200 and iauth.COOKIE in signed_in.cookies


def test_a_rejection_reaches_the_investor_with_the_reason_and_is_audited(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "no@example.test")
    account = _account(factory, "no@example.test")
    decided = client.post(f"/api/admin/investors/{account['id']}/reject", json={"reason": "بيانات غير مكتملة"},
                          cookies=_cookies(factory, "admin"))
    assert decided.status_code == 200 and decided.json()["status"] == "REJECTED"
    refused = _login(client, "no@example.test")
    assert refused.status_code == 403
    assert refused.json()["detail"] == f"{approval.REJECTED_LOGIN}. السبب: بيانات غير مكتملة"
    audit = _audit(factory, "INVESTOR_REJECTED")
    assert audit and audit[0]["metadata"]["reason"] == "بيانات غير مكتملة"  # the audit also records the actor's role
    assert _alerts(factory)[0]["payload"]["resolution_reason"] == "rejected"


def test_a_rejection_without_a_reason_says_only_that_it_was_not_approved(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "silent@example.test")
    account = _account(factory, "silent@example.test")
    client.post(f"/api/admin/investors/{account['id']}/reject", json={}, cookies=_cookies(factory, "admin"))
    assert _login(client, "silent@example.test").json()["detail"] == approval.REJECTED_LOGIN + "."


def test_a_decision_on_an_account_already_decided_is_refused(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "once@example.test")
    account = _account(factory, "once@example.test")
    admin = _cookies(factory, "admin")
    assert client.post(f"/api/admin/investors/{account['id']}/approve", cookies=admin).status_code == 200
    assert client.post(f"/api/admin/investors/{account['id']}/reject", json={}, cookies=admin).status_code == 409


def test_the_status_switch_cannot_bypass_the_audited_decision(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "switch@example.test")
    account = _account(factory, "switch@example.test")
    response = client.post(f"/api/admin/investors/{account['id']}/status", json={"active": True},
                           cookies=_cookies(factory, "admin"))
    assert response.status_code == 409
    assert _account(factory, "switch@example.test")["status"] == "PENDING_APPROVAL"


def test_the_analyst_cannot_list_approve_reject_or_bulk_reject(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "guard@example.test")
    account = _account(factory, "guard@example.test")
    analyst = _cookies(factory, "analyst")
    assert client.get("/api/admin/investors/pending", cookies=analyst).status_code == 403
    assert client.post(f"/api/admin/investors/{account['id']}/approve", cookies=analyst).status_code == 403
    assert client.post(f"/api/admin/investors/{account['id']}/reject", json={}, cookies=analyst).status_code == 403
    assert client.post("/api/admin/investors/reject-bulk", json={"ids": [account["id"]]}, cookies=analyst).status_code == 403
    assert _account(factory, "guard@example.test")["status"] == "PENDING_APPROVAL"


def test_the_pending_list_counts_and_shows_the_unverified_email_flag(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "list1@example.test")
    _register(client, "list2@example.test")
    data = client.get("/api/admin/investors/pending", cookies=_cookies(factory, "admin")).json()
    assert data["count"] == 2 and len(data["items"]) == 2
    first = data["items"][0]
    assert first["email_verified"] is False and first["status"] == "PENDING_APPROVAL"
    assert first["answers_summary"] == [] and first["investor_type"] in ("فرد", "جهة أو منشأة")


def test_the_investor_database_filters_by_status_and_shows_the_verified_flag(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _register(client, "db1@example.test")
    admin = _cookies(factory, "admin")
    rows = client.get("/api/admin/investors?status=PENDING_APPROVAL", cookies=admin).json()["items"]
    assert len(rows) == 1 and rows[0]["email_verified"] is False
    assert client.get("/api/admin/investors?status=REJECTED", cookies=admin).json()["items"] == []


def test_a_bulk_reject_changes_only_the_pending_accounts_and_reports_the_rest(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    for email in ("spam1@example.test", "spam2@example.test", "ok@example.test"):
        _register(client, email)
    spam = [_account(factory, e)["id"] for e in ("spam1@example.test", "spam2@example.test")]
    kept = _account(factory, "ok@example.test")["id"]
    client.post(f"/api/admin/investors/{kept}/approve", cookies=_cookies(factory, "admin"))
    result = client.post("/api/admin/investors/reject-bulk", json={"ids": spam + [kept], "reason": "spam"},
                         cookies=_cookies(factory, "admin")).json()
    assert sorted(result["rejected"]) == sorted(spam) and result["skipped"] == [kept]
    assert _account(factory, "ok@example.test")["status"] == "ACTIVE"
    assert len(_audit(factory, "INVESTOR_REJECTED")) == 2
    assert all(a["status"] == "RESOLVED" for a in _alerts(factory))


def test_a_bulk_reject_refuses_an_empty_or_oversized_selection(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    admin = _cookies(factory, "admin")
    assert client.post("/api/admin/investors/reject-bulk", json={"ids": []}, cookies=admin).status_code == 422
    too_many = list(range(1, approval.BULK_MAX + 2))
    assert client.post("/api/admin/investors/reject-bulk", json={"ids": too_many}, cookies=admin).status_code == 422


# ---------- email (unchanged) and email_and_approval ----------
def test_email_mode_still_sends_the_mail_and_activates_on_the_link_with_no_alert(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("email")
    _register(client, "mail@example.test")
    assert _account(factory, "mail@example.test")["status"] == "PENDING_VERIFICATION"
    token = _outbox_token(flag_on)
    assert client.post("/api/investor/verify", json={"token": token}).status_code == 200
    assert _account(factory, "mail@example.test")["status"] == "ACTIVE"
    assert _alerts(factory) == []


def test_email_and_approval_waits_for_the_mail_then_for_the_admin(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("email_and_approval")
    response = _register(client, "both@example.test")
    assert response.json()["message"] == GENERIC_ACCEPTED
    assert _account(factory, "both@example.test")["status"] == "PENDING_VERIFICATION"
    assert _alerts(factory) == []                      # no alert until the mail is confirmed
    token = _outbox_token(flag_on)
    assert client.post("/api/investor/verify", json={"token": token}).status_code == 200
    account = _account(factory, "both@example.test")
    assert account["status"] == "PENDING_APPROVAL" and account["email_verified"] is True
    assert len(_alerts(factory)) == 1
    assert _login(client, "both@example.test").json()["detail"] == approval.PENDING_LOGIN
    client.post(f"/api/admin/investors/{account['id']}/approve", cookies=_cookies(factory, "admin"))
    assert _login(client, "both@example.test").status_code == 200


# ---------- retention: stale pending accounts only ----------
def _age(factory, email, days, status=None):
    with factory.begin() as db:
        row = db.scalar(select(InvestorAccount).where(InvestorAccount.email == email))
        row.created_at = NOW - timedelta(days=days)
        if status:
            row.status = status


def test_the_purge_selects_only_stale_pending_approval_accounts_and_resolves_their_alert(
        client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    for email in ("stale@example.test", "fresh@example.test", "rejected@example.test", "active@example.test"):
        _register(client, email)
    _age(factory, "stale@example.test", 31)
    _age(factory, "fresh@example.test", 10)
    _age(factory, "rejected@example.test", 90, status="REJECTED")
    _age(factory, "active@example.test", 1, status="ACTIVE")
    stale_id = _account(factory, "stale@example.test")["id"]
    dry = investor_retention.run(apply=False, session_factory=factory, now=NOW)
    assert dry["mode"] == "dry-run" and dry["purge_ids"] == [stale_id] and dry["applied"] == 0
    assert _account(factory, "stale@example.test") is not None          # dry-run deletes nothing
    applied = investor_retention.run(apply=True, session_factory=factory, now=NOW)
    assert applied["purge_ids"] == [stale_id] and applied["applied"] == 1
    assert _account(factory, "stale@example.test") is None
    for email in ("fresh@example.test", "rejected@example.test", "active@example.test"):
        assert _account(factory, email) is not None
    resolved = [a for a in _alerts(factory) if a["payload"].get("resolution_reason") == "purged"]
    assert len(resolved) == 1 and resolved[0]["status"] == "RESOLVED"


# ---------- static: the page wiring ----------
def test_the_admin_page_has_the_pending_tab_admin_only_with_the_badge_and_the_actions():
    root = Path(__file__).resolve().parents[1]
    index = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (root / "app" / "static" / "investor-admin.js").read_text(encoding="utf-8")
    assert 'data-tab-name="pending"' in index and 'id="invPendingBadge"' in index
    assert 'data-tab-name="pending" aria-selected="false" data-perm="investors_approve"' in index
    assert 'value="PENDING_APPROVAL"' in index and 'value="REJECTED"' in index
    assert 'if (tab === "pending" && can("investors_approve")) loadPending();' in js
    assert "/api/admin/investors/reject-bulk" in js and 'approve ? "approve" : "reject"' in js
    assert "البريد غير مؤكد" in js and "لم يُجب بعد" in js
