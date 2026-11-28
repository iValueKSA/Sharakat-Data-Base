"""Round B-2: one 'آخر تحديث ناجح' value for every role, and the public tile and chart data."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.models import Base, Source, User

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    with factory.begin() as session:
        session.add_all([
            Source(source_key="enabled-old", source_name_ar="أ", organization_name="أ", base_url="https://a.test",
                   opportunities_url="https://a.test/o", enabled=True, last_successful_sync=NOW - timedelta(days=2)),
            Source(source_key="enabled-new", source_name_ar="ب", organization_name="ب", base_url="https://b.test",
                   opportunities_url="https://b.test/o", enabled=True, last_successful_sync=NOW - timedelta(hours=3)),
            Source(source_key="disabled-newest", source_name_ar="ج", organization_name="ج", base_url="https://c.test",
                   opportunities_url="https://c.test/o", enabled=False, last_successful_sync=NOW - timedelta(minutes=5)),
        ])
    return factory


@contextmanager
def _client():
    client = TestClient(main.app)      # no lifespan: the fixture database is already prepared
    try:
        yield client
    finally:
        client.close()


def _cookies(factory, role):
    with factory.begin() as session:
        user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="fixture",
                    is_active=True, created_at=NOW)
        session.add(user); session.flush()
        return {security.SESSION_COOKIE: security.new_session(session, user)}


def test_last_update_is_the_latest_success_across_enabled_sources_for_every_role(db):
    expected = (NOW - timedelta(hours=3)).isoformat()
    with _client() as client:
        values = {}
        for role in (None, "viewer", "analyst", "admin"):
            cookies = _cookies(db, role) if role else None
            body = client.get("/api/status/last-update", cookies=cookies)
            assert body.status_code == 200, role
            values[role] = body.json()["last_successful_sync"]
    assert set(values.values()) == {expected}, values      # disabled source (5 minutes ago) is excluded


def test_last_update_is_never_unknown_when_a_success_exists_and_says_so_when_none(db, monkeypatch):
    with db.begin() as session:
        for source in session.query(Source).all():
            source.last_successful_sync = None
    with _client() as client:
        assert client.get("/api/status/last-update").json()["last_successful_sync"] is None
    with db.begin() as session:
        session.add(Source(source_key="late", source_name_ar="د", organization_name="د", base_url="https://d.test",
                           opportunities_url="https://d.test/o", enabled=True, last_successful_sync=NOW))
    with _client() as client:
        assert client.get("/api/status/last-update").json()["last_successful_sync"] == NOW.isoformat()


def test_header_and_sources_page_read_the_same_endpoint_and_no_static_unknown_text():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (root / "index.html").read_text(encoding="utf-8")
    js = (root / "app.js").read_text(encoding="utf-8")
    assert "تاريخ المزامنة غير معروف" not in html and "لا يوجد وقت مزامنة مسجل" not in js
    assert js.count('fetch("/api/status/last-update"') == 1          # one fetch feeds both places
    assert 'if ($("sourcesLastUpdate"))' in js and 'id="sourcesLastUpdate"' in html
    assert "لم تتم مزامنة ناجحة بعد" in js
