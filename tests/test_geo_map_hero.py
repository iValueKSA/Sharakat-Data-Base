"""Shared Al-Ahsa map: the geography payload (kind counts, admin-only outliers), the cold-load link, static guards.
The drawing, framing, clustering and drill-down rules run in the browser (GeoMap.selfTest) during verification."""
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
from app.models import Base, Opportunity, Source, SourceOpportunity, User

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
MAP_JS = (STATIC / "geo-map.js").read_text(encoding="utf-8")
MAP_CSS = (STATIC / "geo-map.css").read_text(encoding="utf-8")
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
DATA_JS = (STATIC / "data-dashboard.js").read_text(encoding="utf-8")
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)
INSIDE = (49.58, 25.38)       # lon, lat: Hofuf (inside the governorate boundary)
INSIDE_B = (49.6, 25.4)
OUTSIDE = (45.0, 24.0)        # lon, lat: outside Al-Ahsa (stored coordinates are kept as they are)


@pytest.fixture
def map_client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    ids = {}
    with factory.begin() as db:
        furas = Source(source_key="furas", source_name_ar="فرص", organization_name="جهة", base_url="https://furas.example.test",
                       opportunities_url="https://furas.example.test/list", source_type="official", enabled=True,
                       technical_health="HEALTHY", coverage_status="UNKNOWN_COVERAGE")
        ahda = Source(source_key="ahda", source_name_ar="الهيئة", organization_name="الهيئة", base_url="https://ahda.example.test",
                      opportunities_url="https://ahda.example.test/list", source_type="official", enabled=True,
                      technical_health="HEALTHY", coverage_status="UNKNOWN_COVERAGE")
        db.add_all([furas, ahda]); db.flush()
        rows = [("A", INSIDE, furas), ("B", INSIDE, furas), ("C", INSIDE_B, furas), ("D", OUTSIDE, furas)]
        for key, (lon, lat), source in rows:
            master = Opportunity(canonical_id=f"AH-{key}", title_ar=f"فرصة {key}", normalized_title=f"فرصة {key}",
                                 primary_publication_platform="fixture", status="متاحة", submission_deadline="2027-01-25",
                                 latitude=lat, longitude=lon, location_confidence_score=1, location_detection_method="f",
                                 location_evidence="f", data_quality_score=1, manual_review_required=False,
                                 first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW)
            db.add(master); db.flush()
            db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=f"{source.source_key}-{key}",
                                     source_title=master.title_ar, normalized_source_title=master.title_ar,
                                     source_url=f"https://{source.source_key}.example.test/{key}", raw_status="متاح",
                                     canonical_status="متاحة", raw_data_json={"geometry": {"x": lon, "y": lat}},
                                     first_seen_at=NOW, last_seen_at=NOW, content_hash=key * 64, parser_version="test"))
            ids[key] = master.id
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client, factory, ids
    finally:
        client.close()
        engine.dispose()


def _cookies(factory, role):
    if role == "anonymous":
        return {}
    with factory.begin() as db:
        user = db.query(User).filter(User.email == f"{role}@example.test").one_or_none()
        if user is None:
            user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="fixture", is_active=True, created_at=NOW)
            db.add(user); db.flush()
        return {security.SESSION_COOKIE: security.new_session(db, user)}


def test_geography_points_carry_kind_counts_and_coordinates_are_untouched(map_client):
    client, factory, ids = map_client
    payload = client.get("/api/data-dashboard/geography", cookies=_cookies(factory, "anonymous")).json()
    by_ids = {tuple(sorted(point["ids"])): point for point in payload["points"]}
    grouped = by_ids[tuple(sorted([ids["A"], ids["B"]]))]
    assert grouped["count"] == 2 and grouped["tender_count"] == 2 and grouped["promotional_count"] == 0
    assert grouped["latitude"] == pytest.approx(INSIDE[1]) and grouped["longitude"] == pytest.approx(INSIDE[0])
    single = by_ids[(ids["C"],)]
    assert single["tender_count"] + single["promotional_count"] <= single["count"] == 1
    assert ids["D"] not in {i for point in payload["points"] for i in point["ids"]}   # outside: not drawn


def test_outliers_are_listed_for_admin_only_and_never_for_anonymous_or_viewer_or_analyst(map_client):
    client, factory, ids = map_client
    assert client.get("/api/data-dashboard/geography", cookies=_cookies(factory, "anonymous")).json().get("review_points") is None
    assert client.get("/api/data-dashboard/geography", cookies=_cookies(factory, "viewer")).json().get("review_points") is None
    assert client.get("/api/data-dashboard/geography", cookies=_cookies(factory, "analyst")).json().get("review_points") is None
    admin = client.get("/api/data-dashboard/geography", cookies=_cookies(factory, "admin")).json()
    assert [item["id"] for item in admin["review_points"]] == [ids["D"]]
    outlier = admin["review_points"][0]
    assert outlier["reference"] == "AH-D" and outlier["source"] == ["furas"]
    assert outlier["latitude"] == pytest.approx(OUTSIDE[1]) and outlier["longitude"] == pytest.approx(OUTSIDE[0])
    assert outlier["reason"] == "خارج حدود المحافظة"


def test_card_reads_the_public_detail_endpoint_so_anonymous_gets_no_internal_fields(map_client):
    client, factory, ids = map_client
    body = client.get(f"/api/opportunities/{ids['A']}").json()
    for internal in ("owner_source", "source_facts", "confidence", "changes", "source_opportunity_id", "raw_status", "evidence"):
        assert internal not in body
    for public in ("title", "owner", "kind_label", "deadline_label"):
        assert public in body
    assert "/api/opportunities/${id}" in MAP_JS and "data.documents" in MAP_JS
    assert "TERMS_AND_CONDITIONS_BOOKLET" in MAP_JS and "publication_status === \"APPROVED\"" in MAP_JS


def test_shared_module_contains_the_framing_collision_and_drilldown_rules():
    assert "function robustBounds(items, trim = 0.01)" in MAP_JS          # outer 1% ignored
    assert "const MIN_PX = 44" in MAP_JS and "const LEVEL_FACTOR = 2.4" in MAP_JS
    assert "const CLUSTER_PX = 70" in MAP_JS
    assert "function clusterItems(items, scale, minPx = CLUSTER_PX)" in MAP_JS
    assert "const MAX_ZOOM_FACTOR = 60" in MAP_JS and "function selfTest()" in MAP_JS
    assert "reduce" in MAP_JS and "prefers-reduced-motion" in MAP_JS      # reduced motion respected


def test_no_external_requests_or_tiles_in_the_map_files():
    for source in (MAP_JS, MAP_CSS):
        assert not re.search(r"https?://", source), "external URL in the map files"
    assert "tileLayer" not in MAP_JS and "tile.openstreetmap" not in MAP_JS   # the attribution names the source; no tile URL


def test_cold_load_url_opens_the_opportunity_detail():
    assert 'const openId = new URLSearchParams(location.search).get("id");' in APP_JS
    assert 'initialView === "opportunities" && openId && /^\\d+$/.test(openId)' in APP_JS
    assert "showDetail(openId)" in APP_JS


def test_overview_and_analysis_use_the_same_module_and_the_national_map_is_unchanged():
    assert "window.GeoMap.mount(mount, { variant: \"hero\"" in APP_JS
    assert 'data.map_scope === "NATIONAL"' in DATA_JS and 'window.GeoMap.mount($("rdOpportunityMap"), { variant: "analysis" })' in DATA_JS
    assert "geo-map.js" in INDEX and "geo-map.css" in INDEX and "entity-map.js" not in INDEX


def test_review_note_is_admin_only_in_the_markup_and_the_script():
    assert 'id="mhReview"' in INDEX and "مواقع تحتاج مراجعة" in APP_JS
    assert "if (!Array.isArray(items)) { box.hidden = true;" in APP_JS
    # Visitors get review_points == null; the module must pass null through (not []) so the note stays hidden.
    assert "payload.review_points) ? payload.review_points : null" in MAP_JS


def test_only_the_alahsa_pin_is_clickable_and_no_coming_soon_label_is_shown():
    import json
    pins = json.loads((STATIC / "geo" / "city-pins.json").read_text(encoding="utf-8"))["pins"]
    active = [pin["id"] for pin in pins if pin.get("active") is True]
    assert active == ["alahsa"]                                   # only Al-Ahsa is clickable
    for source in (MAP_JS, APP_JS, INDEX):
        assert "قريباً" not in source and "قريبا" not in source   # no "coming soon" label anywhere on the map


def test_card_booklet_line_reads_only_the_public_projection():
    assert "data.documents" in MAP_JS
    assert 'doc.document_category === "TERMS_AND_CONDITIONS_BOOKLET"' in MAP_JS
    assert 'doc.publication_status === "APPROVED"' in MAP_JS
    assert '<span>الكراسة:</span> غير منشورة' in MAP_JS           # the honest fallback line when no approved booklet


def test_boundary_source_note_records_the_hashes_of_the_derived_files():
    import hashlib
    note = (STATIC / "geo" / "SOURCE-saudi-arabia-national.md").read_text(encoding="utf-8")
    for name in ("saudi-arabia-national.geojson", "alahsa-governorate.geojson"):
        digest = hashlib.sha256((STATIC / "geo" / name).read_bytes()).hexdigest()
        assert digest in note, f"SOURCE note does not record the SHA-256 of {name}"


def test_title_anchor_sits_at_the_top_centre_of_the_map_and_lines_are_hidden_on_narrow_screens():
    """Old-design map label (2026-12-09): one centred title, a glowing anchor under it, thin teal lines to the pins."""
    assert "const ANCHOR_TOP_PX = 14" in MAP_JS
    assert "x: container.clientWidth / 2, y: ANCHOR_TOP_PX" in MAP_JS          # inside the clipped canvas
    assert "const narrowScreen = () => !!(global.innerWidth && global.innerWidth < 720)" in MAP_JS
    assert "const anchor = config.arcAnchor && !narrowScreen() ? anchorPoint() : null" in MAP_JS
    # the lines are drawn whether or not motion is reduced; only the moving pulses depend on it (drawFanLines, national view)
    assert "if (anchor && pinLayout) drawFanLines(anchor, pinLayout, t)" in MAP_JS
    assert "if (!reduce) targets.forEach" in MAP_JS
    assert "ctx.strokeStyle = `rgba(${FAN_RGB},${(0.42 * f).toFixed(3)})`; ctx.lineWidth = 0.9" in MAP_JS   # thin, semi-transparent accent


def test_title_is_the_single_centred_heading_above_the_map():
    assert INDEX.count('id="map-hero-title"') == 1
    assert ".mh-head { display: grid; gap: 4px; margin-bottom: 4px; justify-items: center; text-align: center; }" in CSS
    assert "geo-map.js?v=geo-map-19" in INDEX



def test_fan_lines_exist_only_in_the_national_view_to_every_city_pin():
    """Owner (2026-12-10): the fan is drawn only in the national view, from the anchor to each city pin."""
    assert 'state.mode === "national" && national && state.pins' in MAP_JS   # the layout exists only in the national view
    assert "const targets = layout.screen.filter(({ pin }) => !pin.active && MAJOR_IDS.has(pin.id));" in MAP_JS
    assert "if (anchor && pinLayout) drawFanLines(anchor, pinLayout, t)" in MAP_JS  # static arcs
    assert "if (!reduce) targets.forEach" in MAP_JS                 # moving dots follow the same list
    # The Al-Ahsa boundary fan and its sampler are removed, not hidden.
    for gone in ("BOUNDARY_FAN_COUNT", "boundaryFan", "evenlySpacedAlongRing", "GeoMapSampling", "fanPlane.push"):
        assert gone not in MAP_JS, gone


def test_the_view_switch_shows_the_fan_in_national_and_hides_it_in_al_ahsa():
    # Drilling into Al-Ahsa (the pill or "الواحة كاملة") switches the mode to "alahsa", so fanPlane is empty.
    assert 'state.mode = "alahsa"' in MAP_JS
    assert 'flyTo(to, FLIGHT_MS, "alahsa")' in MAP_JS
    # Returning to the national view switches the mode back, and the fan list is recomputed every frame.
    assert 'state.mode = "national";' in MAP_JS
    assert MAP_JS.index('state.mode === "national" && national && state.pins') < MAP_JS.index("if (anchor && pinLayout) drawFanLines")
    # No fan is drawn anywhere else, so nothing can keep lines on screen in the Al-Ahsa view.
    assert MAP_JS.count("drawFanLines(") == 2   # the definition and the one call


def test_narrow_screens_move_the_toolbar_below_the_gold_pill_and_hide_the_inset():
    css = (STATIC / "geo-map.css").read_text(encoding="utf-8")
    assert "@media (max-width: 720px) {" in css
    assert ".gm-toolbar { top: auto; bottom: 10px; }" in css
    assert ".gm-inset { display: none; }" in css


def test_region_file_loads_with_thirteen_regions_and_its_source_note():
    import json
    regions = json.loads((STATIC / "geo" / "saudi-arabia-regions.geojson").read_text(encoding="utf-8"))
    assert regions["type"] == "FeatureCollection"
    assert len(regions["features"]) == 13
    assert all(f["geometry"]["type"] in ("Polygon", "MultiPolygon") for f in regions["features"])
    note = (STATIC / "geo" / "SOURCE-saudi-arabia-regions.md").read_text(encoding="utf-8")
    assert "SAU-ADM1-25081817" in note and "ODbL 1.0" in note and "70e26e3d2fe046223b52fc30db8931c74e75676efc4a8df695e5c52d35d12a6f" in note


def test_region_borders_are_drawn_in_the_national_view_and_credited():
    assert 'const REGIONS_URL = "/static/geo/saudi-arabia-regions.geojson";' in MAP_JS
    assert "if (state.mode === \"national\" && state.regionRings) {" in MAP_JS
    assert "geoBoundaries gbOpen SAU ADM1" in MAP_JS and "ODbL 1.0" in MAP_JS   # attribution text in the map entity
