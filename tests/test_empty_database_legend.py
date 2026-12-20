"""An empty database shows 0 (never None) in the type legend and the overview; the donut shows the plain empty sentence.
Test data is generated here; no owner data."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security, service
from app.models import Base

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
TYPE_KEYS = ("investment", "temporary_rental", "missing")
TOKENS = {"admin-token": {"id": 1, "role": "admin"}}


@pytest.fixture
def empty_world(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    monkeypatch.setattr(main, "user_for_session", lambda token: TOKENS.get(token))
    with factory() as db:
        service.seed_sources(db)
        db.commit()
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()
        engine.dispose()


def test_empty_database_overview_shows_zero_for_every_type(empty_world):
    overview = empty_world.get("/api/visitor/overview").json()
    assert overview["types"] == {"investment": 0, "temporary_rental": 0, "missing": 0}
    legend = overview["type_slices"]["slices"]
    assert [row["key"] for row in legend] == list(TYPE_KEYS), "every kind stays in the legend"
    assert all(row["count"] == 0 and row["pct"] == 0.0 for row in legend)
    assert overview["type_slices"]["total"] == 0
    assert "null" not in json.dumps(overview["type_slices"]), "no missing values in the legend"


def test_slice_rule_keeps_always_keys_at_zero_and_never_divides_by_zero():
    slices = main.visitor_slices([{"key": "investment", "label": "استثمار", "count": 0},
                                  {"key": "temporary_rental", "label": "تأجير مؤقت", "count": 0},
                                  {"key": "missing", "label": "غير محدد", "count": 0}],
                                 max_big=3, always=TYPE_KEYS)
    assert [row["key"] for row in slices["slices"]] == list(TYPE_KEYS)
    assert slices["total"] == 0 and all(row["pct"] == 0.0 for row in slices["slices"])


def test_slice_rule_without_always_still_drops_empty_kinds():
    slices = main.visitor_slices([{"key": "a", "label": "أ", "count": 5}, {"key": "b", "label": "ب", "count": 0}], max_big=3)
    assert [row["key"] for row in slices["slices"]] == ["a"], "other callers keep the old behaviour"
    assert slices["slices"][0]["pct"] == 100.0


def test_donut_shows_the_plain_empty_sentence_and_numbers_read_zero():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "if (!total || !slices.length) return '<p class=\"vo-empty\">لا توجد بيانات بعد.</p>';" in app_js
    assert 'const ovNum = value => Number(value || 0).toLocaleString("en-US-u-nu-latn");' in app_js
