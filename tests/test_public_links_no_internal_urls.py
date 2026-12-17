"""Owner rule (2026-12-17): no CMS or API address is ever shown as a link. Internal = /backend/, /wp-json/, wp-admin.

The shared rule (app/source_links.py) turns an internal address into the publisher's listing page, labelled "صفحة المصدر".
A backstop scrubs every JSON response, and the export cell writer blanks such values."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app import main
from app.excel_export import _is_web_url
from app.source_links import (INTERNAL_SOURCE_URL, SOURCE_PAGE_LABEL, is_internal_url, opportunity_link,
                              preferred_official_link, public_safe_url, resolve_source_link, scrub_internal_urls)

LISTING = "https://investsaudi.sa/investment-opportunities"
BACKEND = "https://investsaudi.sa/backend/opportunity/al-ahsa-construction-and-demolition-waste-treatment-facility-3/"


def _invest_saudi(source_url, **extra):
    source = SimpleNamespace(source_key="invest-saudi", base_url="https://investsaudi.sa/",
                             opportunities_url=LISTING, source_name_ar="استثمر في السعودية")
    record = SimpleNamespace(id=10, source=source, source_url=source_url, raw_data_json=extra.pop("raw", {}),
                             link_status=None, link_checked_url=None, link_checked_at=None, link_strike_at=None,
                             link_final_url=None, source_opportunity_id="44827", official_source_id_original="44827",
                             source_reference_number=None, last_seen_at=None, source_id=2, master_opportunity_id=1)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


@pytest.mark.parametrize("url", [BACKEND, "https://investsaudi.sa/wp-json/v3/opportunities/1", "https://x.example/wp-admin/post.php?post=1",
                                 "HTTPS://INVESTSAUDI.SA/BACKEND/opportunity/x/"])
def test_internal_addresses_are_recognised(url):
    assert is_internal_url(url)
    assert public_safe_url(url) is None


@pytest.mark.parametrize("url", [LISTING, "https://furas.momah.gov.sa/index.php/ar/opportunity/1?type=Investment", "https://furas.momah.gov.sa/index.php/ar/opportunity/02-22-017001-1013?type=TempRental", None, ""])
def test_public_addresses_are_not_internal(url):
    assert not is_internal_url(url)


def test_invest_saudi_backend_record_shows_the_publisher_page_labelled_source_page():
    record = _invest_saudi(BACKEND)
    link = resolve_source_link(record, record.source)
    assert link["url"] is None and link["link_health"] == INTERNAL_SOURCE_URL
    assert "backend" not in str(link)
    assert preferred_official_link([record]) == {"url": LISTING, "historical_url": None, "checked_url": LISTING,
                                                  "checked_at": None, "stored_url": None, "link_health": "SOURCE_PAGE",
                                                  "url_repaired": False, "label": SOURCE_PAGE_LABEL}


def test_a_record_with_missing_fields_gets_the_labelled_publisher_page():
    record = _invest_saudi(None)
    assert opportunity_link([record]) == {"url": LISTING, "label": SOURCE_PAGE_LABEL}


def test_a_public_record_keeps_its_own_link_and_no_label():
    from types import SimpleNamespace
    public = "https://furas.momah.gov.sa/index.php/ar/opportunity/02-22-017001-1013?type=TempRental"
    furas = SimpleNamespace(source_key="furas", base_url="https://furas.momah.gov.sa/", opportunities_url=None,
                            source_name_ar="فرص", organization_name="Furas")
    record = SimpleNamespace(id=2, source=furas, source_url=public, raw_data_json={}, source_reference_number=None,
                             official_source_id_original=None, source_opportunity_id="x", link_checked_at=None,
                             link_final_url=None, link_status=None, master_opportunity_id=2)
    assert resolve_source_link(record, furas)["url"] == public
    assert opportunity_link([record]) == {"url": public, "label": None}


def test_the_scrub_removes_internal_values_and_keeps_the_structure():
    data = {"url": BACKEND, "items": [{"title": "x", "link": "https://investsaudi.sa/backend/wp-content/uploads/a.pdf"}],
            "text": f"See {BACKEND} for details", "public": LISTING}
    cleaned = scrub_internal_urls(data)
    assert cleaned["url"] is None and cleaned["items"][0]["link"] is None
    assert cleaned["public"] == LISTING
    assert "backend" not in cleaned["text"] and cleaned["text"].startswith("See")


def test_export_cells_never_turn_an_internal_address_into_a_hyperlink():
    assert main.spreadsheet_safe(BACKEND) == ""
    assert main.spreadsheet_safe(LISTING) == LISTING
    assert not _is_web_url(main.spreadsheet_safe(BACKEND))


def test_every_json_response_is_scrubbed_by_the_backstop(monkeypatch):
    async def leaky(request: Request):
        return JSONResponse({"items": [{"title": "t", "url": BACKEND, "note": f"at {BACKEND}"}], "source": LISTING})

    main.app.add_api_route("/api/_test_leaky_links", leaky, methods=["GET"])
    try:
        body = TestClient(main.app).get("/api/_test_leaky_links").text
    finally:
        main.app.router.routes = [r for r in main.app.router.routes if getattr(r, "path", "") != "/api/_test_leaky_links"]
    assert "/backend/" not in body and "wp-json" not in body and "wp-admin" not in body
    assert LISTING in body


@pytest.fixture
def api_env(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app import security
    from app.models import Base, User
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    with factory.begin() as db:
        db.add(User(email="admin@example.test", display_name="admin", role="admin", password_hash="", is_active=True))
    with factory() as db:
        admin = db.query(User).filter_by(email="admin@example.test").one()
        token = security.new_session(db, admin)
        db.commit()
    return TestClient(main.app), {security.SESSION_COOKIE: token}


PUBLIC_JSON = ["/api/opportunities", "/api/visitor/overview", "/api/data-dashboard", "/api/data-dashboard/geography",
               "/api/dashboard", "/api/status/last-update"]
STAFF_JSON = ["/api/admin/sources", "/api/sources", "/api/data-dashboard", "/api/dashboard"]


@pytest.mark.parametrize("path", PUBLIC_JSON)
def test_public_api_responses_never_show_a_cms_or_api_address(api_env, path):
    client, _cookies = api_env
    response = client.get(path)
    assert response.status_code < 500, (path, response.status_code)
    body = response.text.lower()
    for marker in ("/backend/", "/wp-json/", "wp-admin", "/sectors-opportunities/"):
        assert marker not in body, (path, marker)


@pytest.mark.parametrize("path", STAFF_JSON)
def test_staff_api_responses_never_show_a_cms_or_api_address(api_env, path):
    client, cookies = api_env
    response = client.get(path, cookies=cookies)
    assert response.status_code < 500, (path, response.status_code)
    body = response.text.lower()
    for marker in ("/backend/", "/wp-json/", "wp-admin", "/sectors-opportunities/"):
        assert marker not in body, (path, marker)


@pytest.mark.parametrize("path", ["/api/opportunities", "/api/data-dashboard/geography", "/api/visitor/overview"])
def test_visitor_payloads_show_only_public_source_fields(api_env, path):
    """Visitors may see a source's public name and link, never internal fields (owner rule, 2026-12-17)."""
    client, _cookies = api_env
    body = client.get(path).text
    for internal in ('"source_key"', '"source_id"', '"link_health"', '"checked_at"', '"review_points"', '"sync_status"'):
        assert internal not in body, (path, internal)
    assert "/sectors-opportunities/" not in body and "/backend/" not in body
