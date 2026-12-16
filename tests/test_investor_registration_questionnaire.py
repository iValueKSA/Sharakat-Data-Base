"""The registration questionnaire (admin_approval and email_and_approval): answered right after the account form, stored
with the pending account, partial when the wizard is closed midway, shown to the admin, used for the alert title, and
the investor lands on the dashboard with matches once approved. Through the real HTTP stack.
"""
from __future__ import annotations

import re

import pytest
from datetime import datetime, timezone

from sqlalchemy import select

from app.investors import auth as iauth
from app.models import AlertEvent, InvestorAccount
from tests.test_alert_sound_stream import _cookies, client_and_factory  # noqa: F401  (fixture)
from tests.test_investor_accounts import (PASSWORD, _form, _investor_login, _outbox_token, _seed_questionnaire,  # noqa: F401
                                          fresh_rate_limits, flag_on)
from tests.test_investor_workspace import _add_opportunity, _day

NOW = datetime.now(timezone.utc)
FULL = {"investor_type": "individual", "budget": "500k_5m", "sectors": ["sector_0"],
        "opportunity_kind": "long_investment", "location": "any", "timeline": "later"}


@pytest.fixture()
def mode(monkeypatch):
    def set_mode(value):
        monkeypatch.setenv("INVESTOR_ACCOUNT_ACTIVATION", value)
    return set_mode


@pytest.fixture()
def seeded(client_and_factory, flag_on, mode):
    client, factory = client_and_factory
    mode("admin_approval")
    _seed_questionnaire(factory)
    _add_opportunity(factory, canonical="REG-1", deadline=_day(10))
    return client, factory


def _draft_cookie(client, email):
    """Register and return the draft cookie registration issued (the only thing the wizard needs)."""
    response = _form(client, email=email)
    assert response.status_code == 202, response.text
    cookie = response.cookies.get(iauth.COOKIE)
    assert cookie, "registration in an approval mode must issue the draft session"
    return response, {iauth.COOKIE: cookie}


def _account(factory, email):
    with factory() as db:
        row = db.scalar(select(InvestorAccount).where(InvestorAccount.email == email))
        return None if row is None else {"id": row.id, "status": row.status, "name": row.display_name}


def _alert(factory, name):
    with factory() as db:
        rows = db.scalars(select(AlertEvent).where(AlertEvent.event_type == "INVESTOR_PENDING_APPROVAL")).all()
        for row in rows:
            if (row.payload or {}).get("name") == name:
                return {"status": row.status, "payload": dict(row.payload or {})}
    return None


# ---------- registration response and the draft session ----------
def test_admin_approval_registration_asks_for_the_questionnaire_and_issues_only_a_draft_session(seeded):
    client, factory = seeded
    response, cookies = _draft_cookie(client, "draft1@example.test")
    assert response.json()["questionnaire"] is True
    assert client.get("/api/investor/registration/questionnaire", cookies=cookies).status_code == 200
    # The draft session opens nothing else: no workspace, no profile, no answers route for ACTIVE investors.
    assert client.get("/api/investor/me", cookies=cookies).status_code == 401
    assert client.get("/api/investor/matches", cookies=cookies).status_code == 401
    assert client.put("/api/investor/answers", json={"answers": FULL}, cookies=cookies).status_code == 401


def test_email_mode_registration_is_unchanged_and_issues_no_session(client_and_factory, flag_on, mode):
    client, _ = client_and_factory
    mode("email")
    response = _form(client, email="mailmode@example.test")
    assert response.json()["questionnaire"] is False
    assert iauth.COOKIE not in response.cookies


def test_a_duplicate_email_gets_the_same_answer_and_no_session(seeded):
    client, factory = seeded
    _draft_cookie(client, "dupe@example.test")
    again = _form(client, email="dupe@example.test")
    assert again.json()["questionnaire"] is True
    assert iauth.COOKIE not in again.cookies


def test_the_questionnaire_needs_the_draft_session(seeded):
    client, _ = seeded
    assert client.get("/api/investor/registration/questionnaire").status_code == 401


# ---------- partial and complete answers ----------
def test_a_partial_draft_is_stored_and_reported_as_partial(seeded):
    client, factory = seeded
    _, cookies = _draft_cookie(client, "partial@example.test")
    response = client.put("/api/investor/registration/answers",
                          json={"answers": {"investor_type": "individual", "budget": "500k_5m"}, "complete": False},
                          cookies=cookies)
    assert response.status_code == 200
    summary = response.json()["summary"]
    assert summary["partial"] is True and summary["complete"] is False
    assert 0 < summary["answered"] < summary["required"]
    assert response.json()["status"] == "PENDING_APPROVAL"


def test_a_finished_questionnaire_needs_every_required_answer(seeded):
    client, factory = seeded
    _, cookies = _draft_cookie(client, "short@example.test")
    refused = client.put("/api/investor/registration/answers", json={"answers": {"budget": "500k_5m"}, "complete": True},
                         cookies=cookies)
    assert refused.status_code == 422


def test_a_retired_option_is_refused_even_in_a_draft(seeded):
    client, factory = seeded
    _, cookies = _draft_cookie(client, "stale@example.test")
    refused = client.put("/api/investor/registration/answers",
                         json={"answers": {"budget": "no_such_budget"}, "complete": False}, cookies=cookies)
    assert refused.status_code == 422


def test_a_finished_draft_is_stored_and_complete(seeded):
    client, factory = seeded
    _, cookies = _draft_cookie(client, "done@example.test")
    response = client.put("/api/investor/registration/answers", json={"answers": FULL, "complete": True}, cookies=cookies)
    assert response.status_code == 200
    summary = response.json()["summary"]
    assert summary["complete"] is True and summary["partial"] is False
    assert summary["answered"] == summary["required"]


def test_the_alert_title_uses_the_real_investor_type_from_the_answers(seeded):
    client, factory = seeded
    _, cookies = _draft_cookie(client, "titled@example.test")
    assert "جهة أو منشأة" in _alert(factory, "سارة الأحسائية")["payload"]["title"]     # before answers: form-based
    client.put("/api/investor/registration/answers", json={"answers": FULL, "complete": True}, cookies=cookies)
    alert = _alert(factory, "سارة الأحسائية")
    assert alert["status"] == "OPEN"
    assert alert["payload"]["investor_type"] == "فرد"
    assert alert["payload"]["title"] == "مستثمر جديد بانتظار الموافقة: سارة الأحسائية — فرد"


# ---------- the admin sees the answers ----------
def test_the_pending_tab_shows_the_answers_and_whether_they_are_partial(seeded):
    client, factory = seeded
    _, full_cookies = _draft_cookie(client, "shown-full@example.test")
    client.put("/api/investor/registration/answers", json={"answers": FULL, "complete": True}, cookies=full_cookies)
    _, part_cookies = _draft_cookie(client, "shown-part@example.test")
    client.put("/api/investor/registration/answers", json={"answers": {"budget": "500k_5m"}, "complete": False},
               cookies=part_cookies)
    data = client.get("/api/admin/investors/pending", cookies=_cookies(factory, "admin")).json()
    by_email = {}
    for item in data["items"]:
        by_email[item["email"]] = item
    full = by_email["shown-full@example.test"]
    part = by_email["shown-part@example.test"]
    assert full["answers_complete"] is True and full["answers_partial"] is False
    assert {row["key"] for row in full["answers_summary"]} >= {"investor_type", "budget", "sectors", "opportunity_kind",
                                                              "location", "timeline"}
    assert part["answers_partial"] is True and part["answers_complete"] is False
    assert part["answers_answered"] < part["answers_required"]
    assert part["investor_type"] == "جهة أو منشأة" and part["answers_summary"]   # the one answer given is shown


def test_the_analyst_cannot_see_the_pending_answers(seeded):
    client, factory = seeded
    assert client.get("/api/admin/investors/pending", cookies=_cookies(factory, "analyst")).status_code == 403


# ---------- approval, then the dashboard with matches ----------
def test_after_approval_the_investor_signs_in_straight_to_the_dashboard_with_matches(seeded):
    client, factory = seeded
    _, cookies = _draft_cookie(client, "land@example.test")
    client.put("/api/investor/registration/answers", json={"answers": FULL, "complete": True}, cookies=cookies)
    account = _account(factory, "land@example.test")
    client.post(f"/api/admin/investors/{account['id']}/approve", cookies=_cookies(factory, "admin"))
    response = client.post("/api/auth/login", json={"email": "land@example.test", "password": PASSWORD})
    assert response.status_code == 200
    fresh = {iauth.COOKIE: response.cookies.get(iauth.COOKIE)}
    me = client.get("/api/investor/me", cookies=fresh)
    assert me.status_code == 200 and me.json()["answers_version"] is not None   # no questionnaire again
    matches = client.get("/api/investor/matches", cookies=fresh).json()
    assert matches["complete"] is True and len(matches["items"]) >= 1


def test_an_investor_who_closed_the_wizard_midway_finishes_after_approval(seeded):
    client, factory = seeded
    _, cookies = _draft_cookie(client, "midway@example.test")
    client.put("/api/investor/registration/answers", json={"answers": {"budget": "500k_5m"}, "complete": False},
               cookies=cookies)
    account = _account(factory, "midway@example.test")
    client.post(f"/api/admin/investors/{account['id']}/approve", cookies=_cookies(factory, "admin"))
    fresh = {iauth.COOKIE: client.post("/api/auth/login", json={"email": "midway@example.test", "password": PASSWORD})
             .cookies.get(iauth.COOKIE)}
    # The partial answers are kept: the workspace asks for the rest on the normal (ACTIVE) questionnaire route.
    state = client.get("/api/investor/questionnaire", cookies=fresh).json()
    assert state["answers"].get("budget") == ["500k_5m"]
    done = client.put("/api/investor/answers", json={"answers": FULL}, cookies=fresh)
    assert done.status_code == 200


def test_a_rejection_with_a_reason_is_shown_at_sign_in_and_the_draft_is_kept(seeded):
    client, factory = seeded
    _, cookies = _draft_cookie(client, "rejected-q@example.test")
    client.put("/api/investor/registration/answers", json={"answers": FULL, "complete": True}, cookies=cookies)
    account = _account(factory, "rejected-q@example.test")
    client.post(f"/api/admin/investors/{account['id']}/reject", json={"reason": "المستندات غير مكتملة"},
                cookies=_cookies(factory, "admin"))
    refused = client.post("/api/auth/login", json={"email": "rejected-q@example.test", "password": PASSWORD})
    assert refused.status_code == 403 and "المستندات غير مكتملة" in refused.json()["detail"]
    assert _alert(factory, "سارة الأحسائية")["status"] == "RESOLVED"        # the decision resolves the alert
    assert _account(factory, "rejected-q@example.test")["status"] == "REJECTED"


# ---------- email_and_approval: answers before the mail is confirmed ----------
def test_email_and_approval_keeps_the_answers_given_before_the_mail_is_confirmed(seeded, mode, flag_on):
    client, factory = seeded
    mode("email_and_approval")
    _, cookies = _draft_cookie(client, "mailfirst@example.test")
    answered = client.put("/api/investor/registration/answers", json={"answers": FULL, "complete": True}, cookies=cookies)
    assert answered.status_code == 200 and answered.json()["status"] == "PENDING_VERIFICATION"
    token = _outbox_token(flag_on)
    assert client.post("/api/investor/verify", json={"token": token}).status_code == 200
    account = _account(factory, "mailfirst@example.test")
    assert account["status"] == "PENDING_APPROVAL"
    alert = _alert(factory, "سارة الأحسائية")
    assert alert["payload"]["investor_type"] == "فرد"



def test_the_registration_wizard_is_wired_to_the_draft_routes_and_saves_on_close():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "app" / "static" / "investor.js").read_text(encoding="utf-8")
    assert "result.questionnaire" in js and "openWizard(null, true)" in js
    assert '"/api/investor/registration/questionnaire"' in js and '"/api/investor/registration/answers"' in js
    assert "async function leaveWizard()" in js and "complete: false" in js
    assert 'document.addEventListener("keydown", event => { if (event.key === "Escape") { closeMenu(); if (state.wiz) leaveWizard(); }' in js
    assert "احفظ وأرسل الطلب" in js


def test_the_wizard_is_outside_the_investor_shell_so_a_draft_can_show_it():
    # The investor shell stays hidden until a signed-in ACTIVE investor enters the workspace; a registration draft
    # has no workspace, so the questionnaire must sit after the shell closes, not inside it.
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert html.count('id="invWizard"') == 1
    shell_close = html.index('</section>\n\n</div>\n  <div class="inv-wizard" id="invWizard"')
    assert shell_close < html.index('id="invWizard"')
    assert html.index('id="investorShell"') < shell_close


def test_the_shared_login_form_shows_the_investor_decision_message_on_403():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'response.status === 403' in js and "(await response.json()).detail" in js
    assert "تعذر تسجيل الدخول. تحقق من البريد وكلمة المرور." in js     # the generic text stays for wrong passwords
    html = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert re.search(r"app\.js\?v=[\w-]+", html)


def test_the_pending_tab_is_a_real_investors_tab_for_admins_only():
    # app.js switches tabs only for names listed in PAGE_TABS; without "pending" the tab silently fell back to database.
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'investors: ["database", "pending", "demand", "questions", "settings"]' in js
    assert '"investors/pending": ["investors_approve"]' in js
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-tab-name="pending"' in html and re.search(r"app\.js\?v=[\w-]+", html)
