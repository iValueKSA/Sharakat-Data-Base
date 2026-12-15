"""Server-side access control and the investor-facing projection.

Hiding a control in the UI is not security: every restriction below is enforced by the API and tested per role
(anonymous, viewer, analyst, admin). The route matrix is generated from the registered routes, so a new
/api/admin route without a role check fails the test.
"""
from __future__ import annotations

import inspect
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.models import Base, Opportunity, Source, SourceOpportunity, User

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)

# Analysts decide reviews; everything else under /api/admin is administrator-only. Viewers have no admin access.
ANALYST_PREFIXES = ("/api/admin/review-queue", "/api/admin/review-workbench", "/api/admin/document-collection",
                    "/api/admin/validation-report", "/api/admin/location-reviews", "/api/admin/conflicts",
                    "/api/admin/duplicates", "/api/admin/qualification-reviews",
                    # Analysts watch the alert feed that drives the admin notification sound (2026-12-09);
                    # writing the severity setting is still admin-only and is a POST, not matched here.
                    "/api/admin/alerts/stream", "/api/admin/alerts/sound-settings")

# Internal keys that must never appear in an investor-facing payload (anonymous or viewer).
INTERNAL_KEYS = {"source_opportunity_id", "source_external_id", "provider_opportunity_reference", "source_id",
                 "source_key", "key", "changes", "raw_location", "raw_status", "link_health", "checked_url",
                 "owner_source", "source_facts", "confidence", "status_review_flags", "raw_title", "source_title"}


@pytest.fixture
def client_and_factory(monkeypatch):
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
                        last_attempted_sync=datetime(2026, 12, 3, 6, 0), last_successful_sync=datetime(2026, 12, 3, 6, 0))
        db.add(source)
        db.flush()
        master = Opportunity(canonical_id="AH-100", title_ar="مركز تجاري في الأحساء", normalized_title="مركز تجاري",
                             primary_publication_platform="fixture", status="متاحة", submission_deadline="2027-01-25",
                             location_confidence_score=1, location_detection_method="f", location_evidence="f",
                             data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                             last_updated_at=NOW, created_at=NOW, updated_at=NOW)
        db.add(master)
        db.flush()
        db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id="FURAS-9001",
                                 source_title="مركز تجاري في الأحساء", normalized_source_title="مركز تجاري",
                                 source_url="https://furas.momah.gov.sa/ar/opportunity/9001", raw_status="متاح",
                                 canonical_status="متاحة", first_seen_at=NOW, last_seen_at=NOW,
                                 content_hash="h" * 64, parser_version="test"))
        master_id = master.id
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client, factory, master_id
    finally:
        client.close()
        engine.dispose()


def _cookie(factory, role):
    with factory.begin() as db:
        user = db.query(User).filter(User.email == f"{role}@example.test").one_or_none()
        if user is None:
            user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="fixture",
                        is_active=True, created_at=NOW)
            db.add(user)
            db.flush()
        return security.new_session(db, user)


def _cookies(factory, role):
    return {} if role == "anonymous" else {security.SESSION_COOKIE: _cookie(factory, role)}


def _walk_keys(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(key)
            _walk_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            _walk_keys(item, found)
    return found


# ---- 1. Route-by-role matrix generated from the registered routes -------------------------------------------

def _admin_routes():
    return [route for route in main.app.routes if isinstance(route, APIRoute) and route.path.startswith("/api/admin/")]


def test_every_admin_route_has_an_explicit_role_check_in_its_handler():
    missing = []
    for route in _admin_routes():
        source = inspect.getsource(route.endpoint)
        if not any(marker in source for marker in ("admin_auth(", "review_write_auth(",
                                                   "internal_read_auth(", 'get("role")')):
            missing.append(route.path)
    assert missing == [], f"admin routes without a role check: {missing}"


def test_route_matrix_anonymous_and_viewer_are_refused_and_analysts_only_see_review_routes(client_and_factory):
    client, factory, _master = client_and_factory
    cookies = {role: _cookies(factory, role) for role in ("viewer", "analyst", "admin")}
    failures = []
    for route in _admin_routes():
        if "GET" not in route.methods or "{" in route.path:
            continue
        path = route.path
        anonymous = client.get(path)
        if anonymous.status_code != 401:
            failures.append((path, "anonymous", anonymous.status_code))
        viewer = client.get(path, cookies=cookies["viewer"])
        if viewer.status_code not in (401, 403):
            failures.append((path, "viewer", viewer.status_code))
        analyst = client.get(path, cookies=cookies["analyst"])
        review_route = path.startswith(ANALYST_PREFIXES)
        if not review_route and analyst.status_code not in (401, 403):
            failures.append((path, "analyst", analyst.status_code))
        admin = client.get(path, cookies=cookies["admin"])
        if admin.status_code in (401, 403) or admin.status_code >= 500:
            failures.append((path, "admin", admin.status_code))
    assert failures == []


@pytest.mark.parametrize("path", ["/api/admin/review-queue", "/api/admin/conflicts", "/api/admin/schedules",
                                  "/api/admin/source-health", "/api/admin/users", "/api/admin/alerts"])
def test_viewer_is_refused_on_review_and_other_admin_data(client_and_factory, path):
    client, factory, _master = client_and_factory
    response = client.get(path, cookies=_cookies(factory, "viewer"))
    assert response.status_code == 403, response.text


def test_viewer_cannot_post_admin_actions(client_and_factory):
    client, factory, _master = client_and_factory
    response = client.post("/api/admin/sources/furas/pause?confirm=true", cookies=_cookies(factory, "viewer"))
    assert response.status_code == 403


# ---- 2. Investor-facing projection ---------------------------------------------------------------------------

def test_public_detail_hides_internal_fields_from_anonymous_and_viewer(client_and_factory):
    client, factory, master_id = client_and_factory
    for role in ("anonymous", "viewer"):
        body = client.get(f"/api/opportunities/{master_id}", cookies=_cookies(factory, role)).json()
        leaked = INTERNAL_KEYS & _walk_keys(body)
        assert leaked == set(), f"{role} saw internal keys {sorted(leaked)}"
        assert body["id"] == master_id and body["canonical_id"] == "AH-100"
        assert body["sources"] and body["sources"][0]["url"].startswith("https://furas.momah.gov.sa/")
        assert "FURAS-9001" not in str(body)


def test_public_list_hides_internal_fields_from_anonymous_and_viewer(client_and_factory):
    client, factory, _master = client_and_factory
    for role in ("anonymous", "viewer"):
        body = client.get("/api/opportunities", cookies=_cookies(factory, role)).json()
        assert body["items"], role
        leaked = INTERNAL_KEYS & _walk_keys(body)
        assert leaked == set(), f"{role} saw internal keys {sorted(leaked)}"
        assert "FURAS-9001" not in str(body)


def test_analyst_and_admin_keep_the_full_payload(client_and_factory):
    client, factory, master_id = client_and_factory
    for role in ("analyst", "admin"):
        body = client.get(f"/api/opportunities/{master_id}", cookies=_cookies(factory, role)).json()
        assert "source_external_id" in body["sources"][0], role
        assert "changes" in body and "source_facts" in body, role


def test_export_csv_is_staff_only_and_keeps_the_source_ids_for_staff(client_and_factory):
    client, factory, _master = client_and_factory
    assert client.get("/api/export.csv").status_code == 401
    assert client.get("/api/export.csv", cookies=_cookies(factory, "viewer")).status_code == 403
    for role in ("analyst", "admin"):
        staff = client.get("/api/export.csv", cookies=_cookies(factory, role))
        assert staff.status_code == 200 and "معرّفات المصدر التقنية" in staff.text and "FURAS-9001" in staff.text


def test_xlsx_builder_blanks_technical_source_ids_when_not_internal():
    from app import excel_export

    class _Source:
        source_key = "furas"
        source_name_ar = "فرص"

    class _Record:
        source_opportunity_id = "FURAS-9001"
        source = _Source()

    class _Opp:
        title_ar = "x"
        opportunity_owner = None
        sector = None
        activity = None
        sub_activity = None
        subsector = None
        opportunity_type = None
        city = None
        location_description = None
        investment_model = None
        land_area_sqm = None
        investment_value = None
        currency = None
        contract_duration_years = None
        publication_date = None
        submission_deadline = None
        status = None
        reference_number = None
        primary_publication_platform = None
        source_records = [_Record()]
        asset_facility_type_assignments = []

    def _fact(_opp):
        return {"locations": None, "stages": None}

    internal = excel_export._opportunity_export_values(_Opp(), _fact, lambda v: v, lambda k, v: v, lambda _o: {}, True)
    public = excel_export._opportunity_export_values(_Opp(), _fact, lambda v: v, lambda k, v: v, lambda _o: {}, False)
    assert len(internal) == len(public) == len(excel_export.HEADERS)
    column = excel_export.HEADERS.index("معرّفات المصدر التقنية")
    assert internal[column] == "furas:FURAS-9001" and public[column] is None


# ---- 3. Historical KPI: one definition on every surface ----------------------------------------------------

def test_historical_kpi_equals_the_filter_count(client_and_factory):
    client, factory, _master = client_and_factory
    with factory.begin() as db:
        db.add(Opportunity(canonical_id="AH-HIST", title_ar="فرصة منتهية", normalized_title="منتهية",
                           primary_publication_platform="fixture", status=main.HISTORICAL_STATUSES[0],
                           submission_deadline="2026-06-01", location_confidence_score=1, location_detection_method="f",
                           location_evidence="f", data_quality_score=1, manual_review_required=False,
                           first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW))
    filters = client.get("/api/filters").json()["historical_count"]
    dashboard = client.get("/api/data-dashboard", cookies=_cookies(factory, "analyst")).json()["kpis"]["historical"]
    assert filters == dashboard == 1


# ---- 4. /metrics ----------------------------------------------------------------------------------------------

def test_metrics_are_not_public(client_and_factory, monkeypatch):
    client, factory, _master = client_and_factory
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", cookies=_cookies(factory, "viewer")).status_code == 403
    assert client.get("/metrics", cookies=_cookies(factory, "admin")).status_code == 200
    scrape_value = secrets.token_urlsafe(16)
    monkeypatch.setenv("ADMIN_TOKEN", scrape_value)
    assert client.get("/metrics", headers={"X-Admin-Token": scrape_value}).status_code == 200
    assert client.get("/metrics", headers={"X-Admin-Token": scrape_value[::-1]}).status_code == 401


# ---- 5. Export limiter is per account ---------------------------------------------------------------------------

def test_export_limit_is_per_account_not_per_address(client_and_factory):
    client, factory, _master = client_and_factory
    admin = _cookies(factory, "admin")
    analyst = _cookies(factory, "analyst")
    for _ in range(25):  # more than the old per-address limit of 20 per minute
        assert client.get("/api/export.csv", cookies=admin).status_code == 200
    assert client.get("/api/export.csv", cookies=analyst).status_code == 200


# ---- 6. Schedules on SQLite (naive datetimes) ---------------------------------------------------------------------

def test_schedules_do_not_fail_on_naive_sqlite_datetimes(client_and_factory):
    client, factory, _master = client_and_factory
    response = client.get("/api/admin/schedules", cookies=_cookies(factory, "admin"))
    assert response.status_code == 200, response.text
    assert response.json()["sources"][0]["last_success"].startswith("2026-12-03T06:00:00")


def test_schedules_show_no_next_run_for_a_disabled_or_unscheduled_source(client_and_factory):
    """A disabled source is never enqueued by Beat, so a computed next_run would be a false promise."""
    client, factory, _master = client_and_factory
    with factory.begin() as db:
        for key, enabled in (("rcjy-investment-opportunities", False), ("waha-development", True)):
            db.add(Source(source_key=key, source_name_ar=key, organization_name=key, base_url="https://x.test",
                          opportunities_url="https://x.test/list", source_type="official", enabled=enabled,
                          technical_health="HEALTHY", coverage_status="UNKNOWN_COVERAGE",
                          last_attempted_sync=datetime(2026, 12, 2, 6, 0),
                          last_successful_sync=datetime(2026, 12, 2, 6, 0)))
    rows = {row["source_key"]: row for row in
            client.get("/api/admin/schedules", cookies=_cookies(factory, "admin")).json()["sources"]}

    assert rows["furas"]["scheduled"] is True and rows["furas"]["next_run"]          # enabled and scheduled
    disabled = rows["rcjy-investment-opportunities"]
    assert disabled["enabled"] is False and disabled["scheduled"] is False
    assert disabled["next_run"] is None and disabled["health"] != "STALE"
    unscheduled = rows["waha-development"]                                           # enabled, but has no adapter
    assert unscheduled["scheduled"] is False and unscheduled["next_run"] is None
    assert disabled["last_run"].startswith("2026-12-02T06:00:00")                    # history is still reported


def test_utc_normalisation_accepts_naive_and_aware_values():
    naive = datetime(2026, 12, 3, 6, 0)
    aware = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
    assert main._utc_aware(naive).tzinfo is timezone.utc
    assert main._utc_aware(aware).utcoffset().total_seconds() == 0
    assert main._utc_aware(None) is None
    assert (main._utc_aware(naive) - main._utc_aware(aware)).total_seconds() == -3 * 3600


# ---- 7. Wording and the frontend guards ----------------------------------------------------------------------------

def test_login_rate_limit_says_too_many_attempts(client_and_factory, monkeypatch):
    client, _factory, _master = client_and_factory
    monkeypatch.setattr(main, "allow_login_attempt", lambda _key: False)
    response = client.post("/api/auth/login", json={"email": "x@example.test", "password": "wrong"})
    assert response.status_code == 429
    assert response.json()["detail"] == "محاولات كثيرة، حاول بعد دقائق."


def test_background_reads_never_open_the_sign_in_dialog():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    api_block = app_js[app_js.index("async function api(url, options = {})"):app_js.index("function applyRoleVisibility")]
    assert 'if (method === "GET") throw Error(AUTH_NOTE);' in api_block
    assert "promptLogin()" in api_block and api_block.index('method === "GET"') < api_block.index("promptLogin()")
    dashboard = app_js[app_js.index("async function loadDashboard()"):app_js.index("const dashNum")]
    assert 'state.user ? await api("/api/executive")' in dashboard
    assert "await renderOverviewSignedOut()" in dashboard


def test_detail_reference_uses_the_same_rule_as_the_list():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '["الرقم المرجعي", item.reference || item.canonical_id]' in app_js
    assert "item.reference || item.canonical_id" in app_js  # list card rule


def test_no_bidi_isolate_marks_in_displayed_values():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "⁦" not in app_js and "⁩" not in app_js


def test_overview_arrows_are_positioned_inside_their_tile():
    theme = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
    assert re.search(r"\.ov-tile,\s*\.ov-row,\s*\.ov-row-button,\s*\.ov-click\s*\{\s*position:\s*relative", theme)


def test_geography_summary_is_not_called_by_the_ui_and_is_off_by_design():
    for path in STATIC.rglob("*.js"):
        assert "geography-summary" not in path.read_text(encoding="utf-8"), path
    assert "geography-summary" not in (STATIC / "index.html").read_text(encoding="utf-8")


# ---- Export slot and dashboard review backlog ------------------------------------------------------------------

def test_ten_sequential_xlsx_exports_from_one_account_all_succeed(client_and_factory):
    client, factory, _master = client_and_factory
    cookies = _cookies(factory, "analyst")
    statuses = [client.get("/api/export.xlsx", cookies=cookies).status_code for _ in range(10)]
    assert statuses == [200] * 10


def test_export_slot_is_free_once_the_response_is_returned_not_only_after_it_is_sent(client_and_factory, monkeypatch):
    from app import export_storage

    client, _factory, _master = client_and_factory
    monkeypatch.setattr(main, "require_staff_session", lambda: {"role": "admin"})  # the slot is under test, not the gate
    response = main.export_xlsx()  # built, not yet streamed
    try:
        export_storage.acquire_export_slot()  # must not raise ExportCapacityBusy
        export_storage.release_export_slot()
    finally:
        response.cleanup_export_file()


def test_pending_review_total_is_only_returned_to_admin_and_analyst(client_and_factory):
    client, factory, _master = client_and_factory
    assert "pending_review_total" not in client.get("/api/dashboard").json()
    assert "pending_review_total" not in client.get("/api/dashboard", cookies=_cookies(factory, "viewer")).json()
    assert "pending_review_total" in client.get("/api/dashboard", cookies=_cookies(factory, "analyst")).json()
    assert "pending_review_total" in client.get("/api/dashboard", cookies=_cookies(factory, "admin")).json()
