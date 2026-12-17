"""Visitor and staff rules, round 3: source lists by scope rule, staff-only endpoints, the staff type split,
the land-area counter, "جديد هذا الأسبوع" (date rule and fresh-server rule), and the "لماذا الأحساء؟" write."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security, service
from app.models import AuditEvent, Base, Opportunity, Source, SourceOpportunity, SystemSetting

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
NOW = datetime.now(timezone.utc)
TOKENS = {"admin-token": {"id": 1, "role": "admin"}, "analyst-token": {"id": 2, "role": "analyst"},
          "viewer-token": {"id": 3, "role": "viewer"}}


@pytest.fixture
def world(monkeypatch):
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
        yield client, factory
    finally:
        client.close()
        engine.dispose()


def _master(db, canonical, *, sector="السياحة", area=None, first_seen=NOW, publication=None, source_key=None, opp_type=None):
    master = Opportunity(canonical_id=canonical, title_ar=f"فرصة {canonical}", normalized_title=canonical,
                         primary_publication_platform="fixture", status="متاحة", submission_deadline=None,
                         sector=sector, land_area_sqm=area, opportunity_type=opp_type, publication_date=publication,
                         location_confidence_score=1, location_detection_method="f", location_evidence="f",
                         data_quality_score=1, manual_review_required=False, first_seen_at=first_seen, last_seen_at=first_seen,
                         last_updated_at=first_seen, created_at=first_seen, updated_at=first_seen)
    db.add(master); db.flush()
    if source_key:
        source = db.scalar(select(Source).where(Source.source_key == source_key))
        db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=f"S-{canonical}",
                                 source_title=master.title_ar, normalized_source_title=canonical, source_url="https://x.example/a",
                                 raw_status="متاح", canonical_status="متاحة", first_seen_at=first_seen, last_seen_at=first_seen,
                                 content_hash="h" * 64, parser_version="test"))
    return master


# ---- Sources: one source of truth (the scope rules), nhc scoped, probe-only hidden from visitors -------------------

def test_visitors_see_14_sources_and_admins_17(world):   # tbc-estithmar added (+1 each, 2026-12-16)
    client, factory = world
    with factory() as db:
        _master(db, "NCP-1", source_key="ncp")   # ncp has contributed one Master, so the scope rule shows it
        db.commit()
    public = client.get("/api/sources").json()
    assert len(public["sources"]) == 14
    assert set(public) == {"sources", "with_opportunities", "official_total", "available_total"}
    assert all(set(item) == {"name", "url", "available_count"} for item in public["sources"])
    staff = client.get("/api/staff/sources", cookies={security.SESSION_COOKIE: "admin-token"}).json()
    assert len(staff) == 17


def test_staff_sources_and_coverage_are_refused_to_visitors_and_viewers(world):
    client, _ = world
    assert client.get("/api/staff/sources").status_code == 401
    assert client.get("/api/staff/sources", cookies={security.SESSION_COOKIE: "viewer-token"}).status_code == 403
    assert client.get("/api/source-coverage").status_code == 401
    assert client.get("/api/source-coverage", cookies={security.SESSION_COOKIE: "viewer-token"}).status_code == 403
    assert client.get("/api/source-coverage", cookies={security.SESSION_COOKIE: "analyst-token"}).status_code == 200


def test_executive_is_401_for_visitors_and_open_to_signed_in_roles(world):
    client, _ = world
    assert client.get("/api/executive").status_code == 401
    assert client.get("/api/executive", cookies={security.SESSION_COOKIE: "viewer-token"}).status_code == 200


def test_executive_carries_the_three_way_type_split_for_staff(world):
    client, factory = world
    with factory() as db:
        _master(db, "T-1", opp_type="استثمار")
        _master(db, "T-2", opp_type="تأجير مؤقت")
        _master(db, "T-3", opp_type=None)
        db.commit()
    body = client.get("/api/executive", cookies={security.SESSION_COOKIE: "analyst-token"}).json()
    assert body["types"] == {"investment": 1, "temporary_rental": 1, "missing": 1}


def test_investor_calendar_and_admin_investor_export_refuse_anonymous_callers(world):
    client, _ = world
    assert client.get("/api/investor/opportunities/1/calendar.ics").status_code == 401
    assert client.get("/api/admin/investors/export.xlsx").status_code in (401, 403)


# ---- Land area counter -------------------------------------------------------------------------------------------

def test_area_counter_excludes_zero_and_missing_areas(world):
    client, factory = world
    with factory() as db:
        _master(db, "A-1", area=1000.0)
        _master(db, "A-2", area=0.0)       # invalid: zero area is never counted
        _master(db, "A-3", area=None)      # no area known
        db.commit()
    body = client.get("/api/visitor/overview").json()
    assert body["area"]["known_count"] == 1 and body["area"]["total_sqm"] == 1000.0


# ---- "جديد هذا الأسبوع": publication date when stored, otherwise first seen; hidden above 50% ----------------------

def test_fresh_server_hides_the_new_strip_when_everything_is_first_seen_today(world):
    client, factory = world
    with factory() as db:
        for index in range(4):
            _master(db, f"F-{index}")
        db.commit()
    body = client.get("/api/visitor/overview").json()
    assert body["new_week"] == 4 and body["new_week_visible"] is False and body["new_this_week"] == []


def test_new_strip_uses_the_publication_date_when_one_is_stored(world):
    client, factory = world
    old = NOW - timedelta(days=60)
    with factory() as db:
        for index in range(3):
            _master(db, f"N-{index}", first_seen=NOW, publication=None)           # first seen today: new
        for index in range(7):
            _master(db, f"O-{index}", first_seen=NOW, publication=(NOW - timedelta(days=20)).date().isoformat())
        db.commit()
    body = client.get("/api/visitor/overview").json()
    assert body["new_week"] == 3 and body["new_week_visible"] is True
    assert len(body["new_this_week"]) == 3
    assert "تاريخ النشر" in body["new_week_basis"]


# ---- "لماذا الأحساء؟": plain text, 1200 max, validated, admin-only write, audited -----------------------------------

def _put(client, token, text):
    cookies = {security.SESSION_COOKIE: token} if token else {}
    return client.put("/api/admin/visitor-why", json={"text": text}, cookies=cookies)


def test_why_text_write_is_admin_only(world):
    client, _ = world
    assert _put(client, None, "نص").status_code == 401
    assert _put(client, "analyst-token", "نص").status_code == 403
    assert _put(client, "viewer-token", "نص").status_code == 403
    assert _put(client, "admin-token", "نص").status_code == 200
    investor = client.put("/api/admin/visitor-why", json={"text": "نص"}, cookies={"investor_session": "anything"})
    assert investor.status_code == 401


def test_why_text_limit_is_1200_characters(world):
    client, _ = world
    assert _put(client, "admin-token", "س" * 1200).status_code == 200
    assert _put(client, "admin-token", "س" * 1201).status_code == 422


def test_why_text_refuses_markup_and_control_characters(world):
    client, _ = world
    assert _put(client, "admin-token", "<script>alert(1)</script>").status_code == 422
    assert _put(client, "admin-token", "نص <b>غامق</b>").status_code == 422
    assert _put(client, "admin-token", "سطر\x00مخفي").status_code == 422


def test_why_text_is_stored_and_returned_as_plain_text(world):
    client, _ = world
    plain = 'الأحساء & "الواحة" \'تراث\' 100%'
    assert _put(client, "admin-token", plain).status_code == 200
    assert client.get("/api/visitor/overview").json()["why_text"] == plain


def test_why_text_write_leaves_an_audit_event_without_the_text(world):
    client, factory = world
    text = "نص تعريفي اختباري"
    assert _put(client, "admin-token", text).status_code == 200
    with factory() as db:
        event = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "visitor_why.updated")).one()
        assert event.user_id == 1 and event.entity_id == "visitor.why_alahsa"
        assert event.after_json["length"] == len(text) and len(event.after_json["sha256"]) == 64
        assert text not in repr(event.after_json) and text not in repr(event.before_json)


def test_why_text_is_rendered_with_text_content_and_shown_only_when_saved():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "$(\"whyHeroBody\").replaceChildren" in app_js   # paragraphs, textContent only
    assert "$(\"whyHero\").hidden = !body;" in app_js
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'id="voWhyInput" rows="5" maxlength="1200"' in html


# ---- Staff overview: the type split is the three opportunity types, linked to the list filter --------------------

def test_staff_hero_shows_the_three_opportunity_types():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "const types = exec.types || { investment: 0, temporary_rental: 0, missing: 0 };" in app_js
    assert '"استثمار", types.investment' in app_js and '"تأجير مؤقت", types.temporary_rental' in app_js
    assert 'legend("ov-dot-missing", "غير محدد"' in app_js
