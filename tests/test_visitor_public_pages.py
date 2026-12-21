"""Visitor pages: the overview and the sources page expose only the public fields listed here.

Anonymous visitors get: the overview aggregates, the sources name/link/available count, and the admin-written
"لماذا الأحساء؟" text when it is saved. Staff get the same payloads, plus the staff views elsewhere."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.models import Base, Opportunity, Source, SourceOpportunity, SystemSetting, User

NOW = datetime.now(timezone.utc)
OVERVIEW_KEYS = {"available", "closing_30", "new_week", "new_week_visible", "new_week_basis", "area", "sources", "booklets", "priority_sectors", "other_sectors", "sectors_covered", "sector_slices", "type_slices", "deadline_slices", "platform_slices",
                 "types", "closing_soon", "new_this_week", "teaser", "registration_enabled", "why_text", "why_title", "why_tiles"}
SOURCE_KEYS = {"name", "url", "available_count"}
FORBIDDEN_KEYS = {"enabled", "technical_health", "freshness_status", "last_successful_sync", "recent_jobs", "pending_review_total",
                  "data_quality", "worker_id", "error", "raw_status", "source_key", "coverage_status", "al_ahsa_scope"}


@pytest.fixture
def world(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    monkeypatch.setenv("INVESTOR_REGISTRATION_ENABLED", "false")
    soon = ((datetime.now(timezone.utc) + timedelta(hours=3)).date() + timedelta(days=5)).isoformat()   # Saudi calendar day, read when seeding
    with factory.begin() as db:
        furas = Source(source_key="furas", source_name_ar="فرص", organization_name="جهة", base_url="https://f.example",
                       opportunities_url="https://f.example/list", source_type="official", enabled=True,
                       technical_health="HEALTHY", coverage_status="UNKNOWN_COVERAGE", priority=1)
        empty = Source(source_key="nhc", source_name_ar="جهة بلا فرص", organization_name="جهة", base_url="https://n.example",
                       opportunities_url="https://n.example/list", source_type="official", enabled=True,
                       technical_health="HEALTHY", coverage_status="UNKNOWN_COVERAGE", priority=2)
        db.add_all([furas, empty]); db.flush()
        rows = [("AH-1", "مركز تجاري", "السياحة", soon, 1000.0), ("AH-2", "أرض زراعية", "الزراعة", "2027-06-01", 5000.0),
                ("AH-3", "مستودع", "الخدمات اللوجستية", None, None)]
        for canonical, title, sector, deadline, area in rows:
            master = Opportunity(canonical_id=canonical, title_ar=title, normalized_title=title,
                                 primary_publication_platform="فرص", status="متاحة", submission_deadline=deadline,
                                 sector=sector, land_area_sqm=area, location_confidence_score=1, location_detection_method="f",
                                 location_evidence="f", data_quality_score=1, manual_review_required=False,
                                 first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW)
            db.add(master); db.flush()
            db.add(SourceOpportunity(source_id=furas.id, master_opportunity_id=master.id, source_opportunity_id=f"F-{canonical}",
                                     source_title=title, normalized_source_title=title, source_url="https://f.example/x",
                                     raw_status="متاح", canonical_status="متاحة", first_seen_at=NOW, last_seen_at=NOW,
                                     content_hash="h" * 64, parser_version="test"))
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client, factory
    finally:
        client.close()
        engine.dispose()


def test_overview_is_public_and_carries_only_visitor_fields(world):
    client, _ = world
    response = client.get("/api/visitor/overview")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == OVERVIEW_KEYS
    assert body["available"] == 3
    assert body["area"]["known_count"] == 2 and body["area"]["total_sqm"] == 6000.0
    assert body["area"]["share_pct"] == round(2 / 3 * 100, 1)
    assert body["closing_30"] == 1 and body["closing_soon"][0]["title"] == "مركز تجاري"
    assert body["closing_soon"][0]["days_left"] == 5
    # Fresh server: all three records were first seen today and none has a publication date, so all count as new;
    # the strip is hidden rather than showing everything as new.
    assert body["new_week"] == 3 and body["new_week_visible"] is False and body["new_this_week"] == []
    assert body["sources"] == {"with_opportunities": 1, "official_total": 2}
    assert body["booklets"] == {"available": 0, "free": 0}
    priority = {row["canonical_id"]: row["count"] for row in body["priority_sectors"]}
    assert set(priority) == {"sector:tourism", "sector:agriculture", "sector:logistics", "sector:culture"}
    assert body["registration_enabled"] is False
    from app import managed_settings
    assert body["why_text"] == managed_settings.read_files()[0]["visitor.why_alahsa"]   # empty database: the managed file, read only
    assert len(body["teaser"]) == 3
    assert not (FORBIDDEN_KEYS & _all_keys(body))


def _all_keys(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(key); _all_keys(item, found)
    elif isinstance(value, list):
        for item in value: _all_keys(item, found)
    return found


def test_visitor_sources_show_only_name_link_and_count_sorted(world):
    client, _ = world
    body = client.get("/api/visitor/sources").json()
    assert body["official_total"] == 2 and body["with_opportunities"] == 1
    assert [row["name"] for row in body["sources"]] == ["فرص", "جهة بلا فرص"]
    assert [row["available_count"] for row in body["sources"]] == [3, 0]
    for row in body["sources"]:
        assert set(row) == SOURCE_KEYS
    assert not (FORBIDDEN_KEYS & _all_keys(body))


def test_why_text_is_admin_only_to_write_and_visible_to_visitors_once_saved(world):
    client, factory = world
    assert client.put("/api/admin/visitor-why", json={"text": "نص"}).status_code == 401
    with factory.begin() as db:
        db.add(User(email="admin@example.test", display_name="admin", role="admin", password_hash="fixture", is_active=True))
    with factory.begin() as db:
        user = db.query(User).filter_by(email="admin@example.test").one()
        cookie = {security.SESSION_COOKIE: security.new_session(db, user)}
    assert client.put("/api/admin/visitor-why", json={"text": "نص"}, cookies={security.SESSION_COOKIE: ""}).status_code in (401, 403)
    assert client.put("/api/admin/visitor-why", json={"text": "نص"}, cookies=cookie).status_code == 200
    assert client.get("/api/visitor/overview").json()["why_text"] == "نص"


def test_registration_flag_drives_the_teaser_and_the_visitor_cta(world, monkeypatch):
    client, _ = world
    monkeypatch.setenv("INVESTOR_REGISTRATION_ENABLED", "true")
    assert client.get("/api/visitor/overview").json()["registration_enabled"] is True
    monkeypatch.setenv("INVESTOR_REGISTRATION_ENABLED", "false")
    assert client.get("/api/visitor/overview").json()["registration_enabled"] is False


def test_static_header_menu_and_teaser_wiring():
    from pathlib import Path
    static = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    app_js = (static / "app.js").read_text(encoding="utf-8")
    investor_js = (static / "investor.js").read_text(encoding="utf-8")
    css = (static / "ui-theme.css").read_text(encoding="utf-8")
    # The standalone header button is gone; the visitor reaches registration through the account menu.
    assert "ensureHeaderButton" not in investor_js and "investorRegisterBtn" not in investor_js
    assert 'id="visitorLoginItem"' in html and 'id="visitorRegisterItem"' in html and 'hidden><span>إنشاء حساب مستثمر' in html
    assert 'visitorRegisterItem.hidden = !state.enabled' in investor_js
    # Staff items stay staff-only in the visitor menu.
    assert 'id="openChangePassword" data-staff>' in html
    assert 'id="logoutButton" data-staff>' in html
    assert "if (!state.user) { const visitorMenu" in app_js
    # Refresh is hidden for visitors, and the overview blocks are hidden from visitors and staff alike.
    assert 'body[data-user-role=""] #refreshBtn' in css and 'body[data-user-role=""] .overview-content' in css
    # Teaser call to action follows the registration flag; the explanation stays.
    assert "$(\"voTeaserCta\").hidden = !data.registration_enabled;" in app_js
    assert '<button type="button" class="button button-gold" id="voTeaserCta" hidden>' in html
    # Empty "لماذا الأحساء؟" block stays hidden for visitors; the placeholder is staff-only.
    assert '<section class="why-hero" id="whyHero" aria-labelledby="whyHeroTitle" hidden>' in html   # hero above the map, hidden while empty
    assert 'class="why-hero-content"' in html and 'class="why-hero-visual"' in html   # two columns: content, visual
    assert 'placeholder="نص تعريفي بانتظار اعتماد الهيئة" data-perm="edit_why_text"' in html
    assert 'data-perm="edit_why_text" hidden aria-labelledby="voWhyStaffTitle"' in html


def test_sector_cards_open_the_filtered_list_and_keep_canonical_ids(world):
    from pathlib import Path
    static = Path(__file__).resolve().parents[1] / "app" / "static"
    app_js = (static / "app.js").read_text(encoding="utf-8")
    assert "sector_values=${encodeURIComponent(JSON.stringify([id]))}" in app_js
    client, _ = world
    body = client.get("/api/visitor/overview").json()
    assert [row["canonical_id"] for row in body["priority_sectors"]] == [
        "sector:tourism", "sector:agriculture", "sector:logistics", "sector:culture"]
    tourism = next(row for row in body["priority_sectors"] if row["canonical_id"] == "sector:tourism")
    assert tourism["count"] == 1 and tourism["name"]


def test_visitor_sources_page_is_cards_only_with_the_header_line():
    from pathlib import Path
    static = Path(__file__).resolve().parents[1] / "app" / "static"
    app_js = (static / "app.js").read_text(encoding="utf-8")
    # The subtitle is descriptive only: no counts in it (the counts live in the KPI row and the cards).
    index = (static / "index.html").read_text(encoding="utf-8")
    assert 'id="vsSummary">الجهات الرسمية التي نجمع منها فرص الأحساء<' in index
    assert "vsSummary\").textContent" not in app_js
    # Zero-count sources are one compact section, not a repeated "no opportunities" line on every card.
    assert "مصادر نرصدها باستمرار" in (static / "index.html").read_text(encoding="utf-8")
    assert "تُضاف فرصها تلقائياً عند نشرها" in (static / "index.html").read_text(encoding="utf-8")
    assert "لا توجد فرص حالياً" not in app_js.split("async function renderVisitorSources")[1].split("\n}\n")[0]
    assert "زيارة المصدر" in app_js
    assert 'if (!isStaffUser()) { await renderVisitorSources(); return; }' in app_js
