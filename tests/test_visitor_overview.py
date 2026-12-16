"""Visitor overview: public aggregates only; every download and every internal analytics payload is staff-only.

Staff means admin or analyst. Anonymous callers get 401, other signed-in roles (viewer) get 403. The overview payload a
visitor receives carries no sync jobs, review backlog, source health or export links."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.models import Base, Opportunity, Source, SourceOpportunity, SyncJob, User

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
NOW = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)

DOWNLOADS = [
    "/api/export.csv",
    "/api/export.xlsx",
    "/api/export/executive.pdf",
    "/api/export/executive-print.html",
    "/api/export/data-appendix.xlsx",
    "/api/export/dashboard.xlsx",
]
INTERNAL_PAYLOADS = ["/api/data-dashboard", "/api/executive", "/api/admin/source-health", "/api/admin/system-status"]


@pytest.fixture
def world(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    with factory.begin() as db:
        source = Source(source_key="furas", source_name_ar="فرص", organization_name="جهة رسمية",
                        base_url="https://furas.momah.gov.sa", opportunities_url="https://furas.momah.gov.sa/ar/list",
                        source_type="official", enabled=True, technical_health="HEALTHY", coverage_status="UNKNOWN_COVERAGE",
                        last_attempted_sync=NOW, last_successful_sync=NOW)
        db.add(source)
        db.flush()
        master = Opportunity(canonical_id="AH-100", title_ar="مركز تجاري في الأحساء", normalized_title="مركز تجاري",
                             primary_publication_platform="fixture", status="متاحة", submission_deadline="2027-01-25",
                             sector="السياحة", location_confidence_score=1, location_detection_method="f", location_evidence="f",
                             data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                             last_updated_at=NOW, created_at=NOW, updated_at=NOW)
        db.add(master)
        db.flush()
        db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id="FURAS-9001",
                                 source_title="مركز تجاري في الأحساء", normalized_source_title="مركز تجاري",
                                 source_url="https://furas.momah.gov.sa/ar/opportunity/9001", raw_status="متاح",
                                 canonical_status="متاحة", first_seen_at=NOW, last_seen_at=NOW,
                                 content_hash="h" * 64, parser_version="test"))
        db.add(SyncJob(source_id=source.id, status="SUCCEEDED", pages_scanned=3, raw_count=7, started_at=NOW, finished_at=NOW))
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client, factory
    finally:
        client.close()
        engine.dispose()


def _cookies(factory, role):
    if role == "anonymous":
        return {}
    with factory.begin() as db:
        user = db.query(User).filter(User.email == f"{role}@example.test").one_or_none()
        if user is None:
            user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="fixture",
                        is_active=True, created_at=NOW)
            db.add(user)
            db.flush()
        return {security.SESSION_COOKIE: security.new_session(db, user)}


# ---------------------------------------------------------------- server: the download gate
@pytest.mark.parametrize("path", DOWNLOADS + INTERNAL_PAYLOADS)
def test_anonymous_gets_401_on_every_download_and_internal_payload(world, path):
    client, _factory = world
    assert client.get(path).status_code == 401, path


# /api/executive is the staff overview summary; it has always accepted any signed-in role (viewer included), and it is
# never requested by a visitor. Its anonymous 401 is covered above.
VIEWER_REFUSED = DOWNLOADS + [path for path in INTERNAL_PAYLOADS if path != "/api/executive"]


@pytest.mark.parametrize("path", VIEWER_REFUSED)
def test_viewer_is_refused_with_403_on_every_download_and_internal_payload(world, path):
    client, factory = world
    response = client.get(path, cookies=_cookies(factory, "viewer"))
    assert response.status_code == 403, (path, response.status_code)


@pytest.mark.parametrize("role", ["analyst", "admin"])
@pytest.mark.parametrize("path", ["/api/export.csv", "/api/export.xlsx", "/api/export/data-appendix.xlsx",
                                  "/api/export/dashboard.xlsx", "/api/data-dashboard"])
def test_staff_gets_200_on_the_file_and_analytics_endpoints(world, path, role):
    client, factory = world
    response = client.get(path, cookies=_cookies(factory, role))
    assert response.status_code == 200, (path, role, response.text[:200])


@pytest.mark.parametrize("role", ["analyst", "admin"])
def test_staff_passes_the_gate_on_the_executive_pdf_and_print_view(world, monkeypatch, role):
    from app import executive_pdf
    client, factory = world
    monkeypatch.setattr(executive_pdf, "produce", lambda *args, **kwargs: (b"%PDF-1.4 test", "dashboard.pdf", False))
    monkeypatch.setattr(executive_pdf, "run_bounded", lambda build, timeout: build())
    pdf = client.get("/api/export/executive.pdf", cookies=_cookies(factory, role))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    printed = client.get("/api/export/executive-print.html", cookies=_cookies(factory, role))
    assert printed.status_code == 200


def test_csv_for_staff_keeps_the_technical_source_ids_and_for_anonymous_nothing(world):
    client, factory = world
    assert client.get("/api/export.csv").status_code == 401
    staff = client.get("/api/export.csv", cookies=_cookies(factory, "analyst"))
    assert staff.status_code == 200 and "FURAS-9001" in staff.text


# ---------------------------------------------------------------- the visitor overview payload
def test_visitor_dashboard_carries_only_public_aggregates(world):
    client, factory = world
    visitor = client.get("/api/dashboard").json()
    assert set(visitor) <= set(main.VISITOR_DASHBOARD_KEYS)
    for internal in ("recent_jobs", "pending_duplicates", "pending_conflicts", "pending_qualifications",
                     "pending_locations", "source_listings_collected", "enabled_sources", "deadline_months",
                     "pending_review_total", "multi_source_opportunities"):
        assert internal not in visitor, internal
    body = client.get("/api/dashboard").text
    assert "recent_jobs" not in body and "SUCCEEDED" not in body and "/api/export" not in body


def test_staff_dashboard_keeps_the_operational_detail(world):
    client, factory = world
    staff = client.get("/api/dashboard", cookies=_cookies(factory, "analyst")).json()
    assert "recent_jobs" in staff and "pending_duplicates" in staff and "enabled_sources" in staff


def test_last_update_endpoint_returns_only_the_date_and_scope(world):
    client, _factory = world
    body = client.get("/api/status/last-update").json()
    assert set(body) == {"last_successful_sync", "scope"}


# ---------------------------------------------------------------- UI: export controls render only for staff
def _anchors(html: str):
    return re.findall(r"<a\b[^>]*>", html)


def test_every_download_link_in_the_page_is_marked_staff_only():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    export_anchors = [tag for tag in _anchors(html) if re.search(r'href="/api/export|download', tag)]
    assert export_anchors, "the page should still have its export controls for staff"
    for tag in export_anchors:
        assert re.search(r'data-perm="[a-z_,]+"', tag), tag


def test_overview_export_block_and_stale_source_banner_are_staff_only():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<p class="overview-export" data-perm="export_executive_pdf,export_excel">', html)
    assert re.search(r'id="staleSourceNote" data-perm="view_overview"', html)
    assert re.search(r'<a class="kpi-tile" href="\?view=sources" data-perm="sources_view">', html)


def test_the_visitor_call_to_action_is_registration_gated_and_visitor_only():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    # One registration call to action on the overview: the teaser button, hidden until registration is open.
    assert "visitor-cta" not in html and "visitorRegisterCta" not in html
    assert re.search(r'<section class="visitor-only vo" id="visitorOverview"', html)
    assert html.count("سجّل كمستثمر") == 1 and '<button type="button" class="button button-gold" id="voTeaserCta" hidden>' in html
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'document.body.dataset.userRole === "" && window.investorRegistrationEnabled === true' in app_js
    investor_js = (STATIC / "investor.js").read_text(encoding="utf-8")
    assert "window.investorRegistrationEnabled = !!state.enabled;" in investor_js


def test_visitors_never_request_the_source_list_or_the_staff_summary():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    kpi = app_js[app_js.index("async function loadKpiTiles"):app_js.index("// ---- Overview panels")]
    assert 'isStaffUser() ? api("/api/staff/sources") : null' in kpi
    dashboard = app_js[app_js.index("async function loadDashboard()"):app_js.index("const dashNum")]
    assert 'state.user ? await api("/api/executive")' in dashboard
    assert "await renderOverviewSignedOut()" in dashboard


def test_analysis_tab_is_limited_to_staff_in_the_tab_table():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '"opportunities/analysis": ["view_opportunities"]' in app_js
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    tab = re.search(r'<button[^>]*data-tab-name="analysis"[^>]*>', html).group(0)
    assert 'data-perm="view_opportunities"' in tab
