"""Probe-only sources ("بحاجة لإعداد") are visible to admins only, enforced by GET /api/sources per role."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main
from app.database import SessionLocal, engine
from app.models import Base
from app.new_source_adapters import PROBE_ONLY
from app.service import seed_sources


@pytest.fixture()
def client():
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        seed_sources(session)
        session.commit()
    return TestClient(main.app)


def _keys_for(client, monkeypatch, role):
    identity = None if role is None else {"id": 1, "role": role}
    monkeypatch.setattr(main, "user_for_session", lambda token: identity)
    body = client.get("/api/sources").json()
    return {item["key"]: item for item in body}


@pytest.mark.parametrize("role", [None, "viewer", "analyst"])
def test_public_viewer_and_analyst_never_see_probe_only_sources(client, monkeypatch, role):
    keys = _keys_for(client, monkeypatch, role)
    assert not (set(PROBE_ONLY) & set(keys))
    assert "zatca-elan" in keys and "umm-al-qura-watchlist" in keys


def test_admin_sees_every_probe_only_source_marked_visible_for_admin(client, monkeypatch):
    keys = _keys_for(client, monkeypatch, "admin")
    assert set(PROBE_ONLY) <= set(keys)
    assert all(keys[key]["al_ahsa_scope"]["visible"] for key in PROBE_ONLY)
    # Only the sources that still have no parser are "بحاجة لإعداد"; the heuristic listing sources are not.
    assert "بحاجة لإعداد" in keys["health-cluster-alahsa"]["al_ahsa_scope"]["reason"]
    from app.new_sources import HEURISTIC_LISTING_KEYS
    assert not set(HEURISTIC_LISTING_KEYS) & set(PROBE_ONLY)


@pytest.mark.parametrize("role", [None, "viewer", "analyst", "admin"])
def test_furas_pending_promotion_count_is_returned_to_admins_only(client, monkeypatch, role):
    keys = _keys_for(client, monkeypatch, role)
    furas = keys.get("furas")
    if role == "admin":
        assert furas is not None and furas["pending_promotion_count"] == 0     # seeded sources, no Furas rows yet
    else:
        assert all("pending_promotion_count" not in item for item in keys.values())
