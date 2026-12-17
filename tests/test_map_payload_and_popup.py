"""Map payloads and popups: review points are staff-only, and the popup shows the same area and link rule as the list."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.models import Base, User

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    with factory.begin() as db:
        admin = User(email="admin@example.test", display_name="admin", role="admin", password_hash="", is_active=True)
        db.add(admin)
        db.flush()
        admin_id = admin.id
    with factory() as db:
        token = security.new_session(db, db.get(User, admin_id))
        db.commit()
    return {"client": TestClient(main.app), "admin": {security.SESSION_COOKIE: token}}


def test_the_visitor_map_payload_has_no_review_points_key(env):
    body = env["client"].get("/api/data-dashboard/geography").json()
    assert "review_points" not in body
    assert "points" in body and "counts" in body


def test_the_staff_map_payload_keeps_review_points(env):
    body = env["client"].get("/api/data-dashboard/geography", cookies=env["admin"]).json()
    assert "review_points" in body


def _popup_source() -> str:
    js = (STATIC / "geo-map.js").read_text(encoding="utf-8")
    return js[js.index("async function showSingle"):js.index("async function showList")]


@pytest.mark.parametrize("token", ["المساحة", "data.area", "data.area_unit", "opportunity_link", "رابط الفرصة", "صفحة المصدر", "UNAVAILABLE_CONFIRMED"])
def test_the_popup_carries_area_and_the_opportunity_link_rule(token):
    assert token in _popup_source()


def test_the_popup_keeps_title_type_sector_deadline_and_owner():
    source = _popup_source()
    for token in ("data.title", "data.kind_label", "data.sector", "data.deadline_label", "data.owner"):
        assert token in source, token
