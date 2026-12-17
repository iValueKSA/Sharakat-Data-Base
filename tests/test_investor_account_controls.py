"""Investor accounts: disable, re-enable, deletion request (30-day grace), cancel, and the erasure by the retention
command. Owner request, 2026-12-17. Only investors_approve (and admin) may act; IT and general staff get 403."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.investors import auth as investor_auth
from app.models import (AuditEvent, Base, InvestorAccount, InvestorDeletionRequest, InvestorProfileAnswer, InvestorSession,
                        User)
from app.permissions import permission_for
from scripts import investor_retention


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    people = {}
    with factory() as db:
        for key, role, email in (("admin", "admin", "admin@example.test"), ("it", "it", "it@example.test"),
                                 ("staff", "general-staff", "staff@example.test")):
            user = User(email=email, display_name=key, role=role, password_hash="", is_active=True)
            db.add(user); db.flush()
            people[key] = {"id": user.id, "cookie": security.new_session(db, user)}
        now = datetime.now(timezone.utc)
        investor = InvestorAccount(email="investor@example.test", display_name="Real Name", mobile="0500000000",
                                   organization_name="Real Org", password_hash="x", status="ACTIVE", is_active=True,
                                   email_verified_at=now, created_at=now)
        db.add(investor); db.flush()
        db.add(InvestorProfileAnswer(investor_id=investor.id, version_id=1, question_key="q1", option_key="o1",
                                     free_text="private answer", label_snapshot="label", answered_at=now))
        token = investor_auth.create_session(db, investor)
        db.commit()
        people["investor"] = {"id": investor.id, "token": token}
    return TestClient(main.app), people, factory


def as_(people, key):
    return {security.SESSION_COOKIE: people[key]["cookie"]}


def test_it_and_general_staff_get_403_on_every_investor_control(env):
    client, people, _ = env
    iid = people["investor"]["id"]
    for who in ("it", "staff"):
        assert client.get(f"/api/admin/investors/{iid}/deletion-preview", cookies=as_(people, who)).status_code == 403
        assert client.post(f"/api/admin/investors/{iid}/deletion-request", json={"confirm": True}, cookies=as_(people, who)).status_code == 403
        assert client.post(f"/api/admin/investors/{iid}/deletion-cancel", cookies=as_(people, who)).status_code == 403
        assert client.post(f"/api/admin/investors/{iid}/status", json={"active": False}, cookies=as_(people, who)).status_code == 403


def test_preview_shows_what_goes_and_no_personal_values(env):
    client, people, _ = env
    response = client.get(f"/api/admin/investors/{people['investor']['id']}/deletion-preview", cookies=as_(people, "admin"))
    assert response.status_code == 200
    body = response.text
    assert body.count('"questionnaire_answers":1') == 1 and '"sessions":1' in body
    for private in ("Real Name", "0500000000", "investor@example.test", "private answer"):
        assert private not in body


def test_deletion_request_starts_the_30_day_grace_and_is_audited_with_the_admin(env):
    client, people, factory = env
    iid = people["investor"]["id"]
    response = client.post(f"/api/admin/investors/{iid}/deletion-request", json={"confirm": True}, cookies=as_(people, "admin"))
    assert response.status_code == 200, response.text
    with factory() as db:
        account = db.get(InvestorAccount, iid)
        assert account.status == "DELETION_REQUESTED" and account.is_active is False
        request = db.scalar(select(InvestorDeletionRequest).where(InvestorDeletionRequest.investor_id == iid))
        assert 29 <= (request.due_at.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)).days <= 30
        event = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_DELETION_REQUESTED"))
        assert event.user_id == people["admin"]["id"]
        assert db.scalars(select(InvestorSession).where(InvestorSession.investor_id == iid)).all() == []


def test_cancel_before_the_date_restores_the_account_and_is_not_erased(env):
    client, people, factory = env
    iid = people["investor"]["id"]
    client.post(f"/api/admin/investors/{iid}/deletion-request", json={"confirm": True}, cookies=as_(people, "admin"))
    assert client.post(f"/api/admin/investors/{iid}/deletion-cancel", cookies=as_(people, "admin")).status_code == 200
    with factory() as db:
        account = db.get(InvestorAccount, iid)
        assert account.status == "ACTIVE" and account.is_active is True
        assert db.scalar(select(InvestorDeletionRequest).where(InvestorDeletionRequest.investor_id == iid,
                                                               InvestorDeletionRequest.completed_at.is_(None))) is None
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_DELETION_CANCELLED"))
        targets = investor_retention.select_targets(db, datetime.now(timezone.utc) + timedelta(days=60))
        assert iid not in targets["anonymise"]


def test_cancel_without_an_open_request_is_refused(env):
    client, people, _ = env
    assert client.post(f"/api/admin/investors/{people['investor']['id']}/deletion-cancel",
                       cookies=as_(people, "admin")).status_code == 409


def test_disable_kills_sessions_and_enable_restores_both_audited(env):
    client, people, factory = env
    iid = people["investor"]["id"]
    assert client.post(f"/api/admin/investors/{iid}/status", json={"active": False}, cookies=as_(people, "admin")).status_code == 200
    with factory() as db:
        assert db.get(InvestorAccount, iid).is_active is False
        assert db.scalars(select(InvestorSession).where(InvestorSession.investor_id == iid)).all() == []
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_DISABLED"))
    assert client.post(f"/api/admin/investors/{iid}/status", json={"active": True}, cookies=as_(people, "admin")).status_code == 200
    with factory() as db:
        assert db.get(InvestorAccount, iid).is_active is True
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_ENABLED"))


def test_enable_is_refused_while_a_deletion_is_requested(env):
    client, people, _ = env
    iid = people["investor"]["id"]
    client.post(f"/api/admin/investors/{iid}/deletion-request", json={"confirm": True}, cookies=as_(people, "admin"))
    assert client.post(f"/api/admin/investors/{iid}/status", json={"active": True}, cookies=as_(people, "admin")).status_code == 409


def test_erasure_by_the_retention_command_removes_personal_data_and_leaves_one_anonymous_line(env):
    client, people, factory = env
    iid = people["investor"]["id"]
    client.post(f"/api/admin/investors/{iid}/deletion-request", json={"confirm": True}, cookies=as_(people, "admin"))
    later = datetime.now(timezone.utc) + timedelta(days=31)
    report = investor_retention.run(apply=True, session_factory=factory, now=later)
    assert iid in report["anonymise_ids"]
    with factory() as db:
        account = db.get(InvestorAccount, iid)
        assert account.status == "DELETED" and account.display_name == "حساب محذوف"
        assert "investor@example.test" not in account.email and account.mobile == "0000000000"
        assert db.scalars(select(InvestorProfileAnswer).where(InvestorProfileAnswer.investor_id == iid)).all() == []
        line = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_ERASED"))
        assert line is not None and line.user_id is None and "investor@example.test" not in str(line.after_json)


def test_the_permissions_matrix_maps_the_new_investor_routes_to_investors_approve():
    for path in ("/api/admin/investors/7/deletion-preview", "/api/admin/investors/7/deletion-request",
                 "/api/admin/investors/7/deletion-cancel"):
        assert permission_for("GET" if path.endswith("preview") else "POST", path) == "investors_approve"
