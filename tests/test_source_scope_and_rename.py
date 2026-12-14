"""Al-Ahsa source scope (RCJY and rcu always hidden; never delete or disable) and the admin rename."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.source_scope import ALWAYS_HIDDEN, SCOPED_BY_DESIGN, visibility

ROOT = Path(__file__).resolve().parents[1]


def test_rcjy_and_rcu_are_always_hidden_even_with_contributions():
    for key in ("rcjy-investment-opportunities", "rcu-investment-opportunities"):
        assert visibility(key, 0)["visible"] is False
        assert visibility(key, 999)["visible"] is False


def test_al_ahsa_scoped_sources_are_shown_by_design():
    for key in SCOPED_BY_DESIGN:
        assert visibility(key, 0)["visible"] is True, key


def test_other_sources_are_shown_only_if_they_ever_contributed():
    assert visibility("modon", 0)["visible"] is False
    assert visibility("nhc", 0)["visible"] is True  # scoped by design (2026-12-14, owner)
    assert visibility("ncp", 1)["visible"] is True
    assert visibility("ncp", 0)["visible"] is False


def test_the_visible_set_for_the_current_data_is_as_reported():
    # the expected visible set from the Al-Ahsa contribution probe (ever contributed or scoped by design)
    contributions = {"furas": 519, "alahsa-opportunities": 123, "ahda": 8, "invest-saudi": 19, "kfu": 3, "ncp": 1,
                     "modon": 0, "nhc": 0, "pif": 0, "mwan": 0, "waha-development": 0, "taadeen-mining-bids": 0,
                     "rcjy-investment-opportunities": 0, "rcu-investment-opportunities": 0}
    shown = sorted(k for k, n in contributions.items() if visibility(k, n)["visible"])
    assert shown == ["ahda", "alahsa-opportunities", "furas", "invest-saudi", "kfu", "ncp", "nhc"]


def test_hidden_sources_carry_a_reason():
    for key in ALWAYS_HIDDEN:
        assert visibility(key, 0)["reason"]


def test_all_scope_is_staff_only_and_anonymous_gets_401():
    from app.main import app
    client = TestClient(app)
    assert client.get("/api/staff/sources", params={"scope": "all"}).status_code == 401


def test_unknown_scope_is_rejected(monkeypatch):
    from app import main
    from app.main import app
    monkeypatch.setattr(main, "user_for_session", lambda token: {"id": 1, "role": "admin"})
    client = TestClient(app)
    assert client.get("/api/staff/sources", params={"scope": "everything"}).status_code == 422


def test_admin_view_is_renamed_and_the_view_id_is_kept():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "<span>إعدادات المنصة</span></button>" in html
    assert 'data-view="admin"' in html and 'id="view-admin"' in html
    assert "<span>الإدارة</span>" not in html
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'admin: "إعدادات المنصة"' in js and 'admin: "الإدارة"' not in js
