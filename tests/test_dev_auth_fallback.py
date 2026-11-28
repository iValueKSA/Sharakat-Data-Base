"""Part 0: the anonymous development authorization fallback is refused unless every condition holds."""
from __future__ import annotations

import secrets
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.models import AuditEvent, Base, User

TOKEN = secrets.token_urlsafe(16)
ADMIN_ENDPOINTS = [("GET", "/api/admin/users"), ("GET", "/api/admin/jobs"), ("GET", "/api/admin/system-status"),
                   ("GET", "/api/admin/schedules")]
PAYLOAD = {"email": "fallback-test@example.test", "display_name": "Fallback", "role": "analyst",
           "password": secrets.token_urlsafe(18)}


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    for name in ("ADMIN_TOKEN", "ENV", "ENVIRONMENT", main.DEV_FALLBACK_OPT_IN):
        monkeypatch.delenv(name, raising=False)
    return factory


@contextmanager
def _client(host="127.0.0.1"):
    # No lifespan: the production/native startup guards would otherwise run before the auth check.
    client = TestClient(main.app, client=(host, 50000))
    try:
        yield client
    finally:
        client.close()


def _with_fallback(monkeypatch, env="development", opt_in="1", token="", host="127.0.0.1"):
    monkeypatch.setenv("ENVIRONMENT", env)
    if opt_in:
        monkeypatch.setenv(main.DEV_FALLBACK_OPT_IN, opt_in)
    if token:
        monkeypatch.setenv("ADMIN_TOKEN", token)


def test_anonymous_admin_endpoints_are_401_by_default(db):
    with _client() as client:
        for method, path in ADMIN_ENDPOINTS:
            assert client.request(method, path).status_code == 401, path
        assert client.post("/api/admin/users", json=PAYLOAD).status_code == 401


def test_fallback_needs_the_explicit_opt_in(db, monkeypatch):
    _with_fallback(monkeypatch, opt_in="")
    with _client() as client:
        assert client.post("/api/admin/users", json=PAYLOAD).status_code == 401


@pytest.mark.parametrize("env", ["production", "staging", "local_user"])
def test_fallback_is_refused_in_production_and_native_runtime_settings(db, monkeypatch, env):
    _with_fallback(monkeypatch, env=env)
    with _client() as client:
        for method, path in ADMIN_ENDPOINTS:
            assert client.request(method, path).status_code == 401, (env, path)


@pytest.mark.parametrize("host", ["192.168.1.20", "10.0.0.5", "203.0.113.9"])
def test_fallback_is_refused_on_a_non_loopback_client(db, monkeypatch, host):
    _with_fallback(monkeypatch)
    with _client(host) as client:
        assert client.post("/api/admin/users", json=PAYLOAD).status_code == 401


def test_fallback_is_refused_when_an_admin_token_is_configured(db, monkeypatch):
    _with_fallback(monkeypatch, token=TOKEN)
    with _client() as client:
        assert client.post("/api/admin/users", json=PAYLOAD).status_code == 401
        assert client.post("/api/admin/users", json=PAYLOAD,
                           headers={"X-Admin-Token": TOKEN}).status_code == 200


def test_fallback_creates_a_user_only_with_all_conditions_and_records_the_actor(db, monkeypatch):
    _with_fallback(monkeypatch)
    with _client() as client:
        response = client.post("/api/admin/users", json=PAYLOAD)
        assert response.status_code == 200, response.text
    with db() as session:
        event = session.scalar(select(AuditEvent).where(AuditEvent.event_type == "USER_CREATED"))
        assert event is not None
        assert event.user_id is None                               # no session behind the request
        assert event.request_metadata.get("actor") == main.DEV_FALLBACK_ACTOR   # never a blank actor
        assert session.scalar(select(User.role).where(User.email == PAYLOAD["email"])) == "analyst"


def test_sessions_still_authorize_admin_without_the_fallback(db, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    with db.begin() as session:
        admin = User(email="admin-real@example.test", display_name="Admin", role="admin", password_hash="fixture",
                     is_active=True)
        session.add(admin); session.flush()
        cookie = {security.SESSION_COOKIE: security.new_session(session, admin)}
    with _client() as client:
        assert client.get("/api/admin/users", cookies=cookie).status_code == 200
        assert client.get("/api/admin/users").status_code == 401
