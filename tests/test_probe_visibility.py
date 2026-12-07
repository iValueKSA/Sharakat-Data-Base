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
    assert "بحاجة لإعداد" in keys["chamber-alahsa"]["al_ahsa_scope"]["reason"]
