"""Probe-only sources ("بحاجة لإعداد") are visible to admins only. The public list (GET /api/sources) carries only
name, official link and available count; the staff view (GET /api/staff/sources) is admin and analyst only."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main
from app.database import SessionLocal, engine
from app.models import Base, Source
from app.new_source_adapters import PROBE_ONLY
from app.service import seed_sources


@pytest.fixture()
def client():
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        seed_sources(session)
        session.commit()
    return TestClient(main.app)


def _as(monkeypatch, role):
    identity = None if role is None else {"id": 1, "role": role}
    monkeypatch.setattr(main, "user_for_session", lambda token: identity)


def _staff_keys(client, monkeypatch, role):
    _as(monkeypatch, role)
    return {item["key"]: item for item in client.get("/api/staff/sources").json()}


def _probe_names():
    with SessionLocal() as session:
        return {source.source_name_ar for source in session.query(Source).filter(Source.source_key.in_(list(PROBE_ONLY))).all()}


@pytest.mark.parametrize("role", [None, "viewer"])
def test_public_list_never_shows_probe_only_sources(client, monkeypatch, role):
    _as(monkeypatch, role)
    body = client.get("/api/sources")
    assert body.status_code == 200
    names = {item["name"] for item in body.json()["sources"]}
    assert not (_probe_names() & names)
    assert all(set(item) == {"name", "url", "available_count"} for item in body.json()["sources"])


@pytest.mark.parametrize("role", ["analyst"])
def test_analyst_staff_view_never_sees_probe_only_sources(client, monkeypatch, role):
    keys = _staff_keys(client, monkeypatch, role)
    assert not (set(PROBE_ONLY) & set(keys))
    assert "zatca-elan" in keys and "umm-al-qura-watchlist" in keys


def test_admin_sees_every_probe_only_source_marked_visible_for_admin(client, monkeypatch):
    keys = _staff_keys(client, monkeypatch, "admin")
    assert set(PROBE_ONLY) <= set(keys)
    assert all(keys[key]["al_ahsa_scope"]["visible"] for key in PROBE_ONLY)
    # Only the sources that still have no parser are "بحاجة لإعداد"; the heuristic listing sources are not.
    assert "بحاجة لإعداد" in keys["health-cluster-alahsa"]["al_ahsa_scope"]["reason"]
    from app.new_sources import HEURISTIC_LISTING_KEYS
    assert not set(HEURISTIC_LISTING_KEYS) & set(PROBE_ONLY)


@pytest.mark.parametrize("role", ["admin", "analyst"])
def test_furas_pending_promotion_count_is_returned_to_admins_only(client, monkeypatch, role):
    keys = _staff_keys(client, monkeypatch, role)
    furas = keys.get("furas")
    if role == "admin":
        assert furas is not None and furas["pending_promotion_count"] == 0     # seeded sources, no Furas rows yet
    else:
        assert all("pending_promotion_count" not in item for item in keys.values())


@pytest.mark.parametrize("role", [None, "viewer"])
def test_staff_view_is_refused_to_visitors_and_viewers(client, monkeypatch, role):
    _as(monkeypatch, role)
    assert client.get("/api/staff/sources").status_code == (401 if role is None else 403)
