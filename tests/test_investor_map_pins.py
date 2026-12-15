"""Investor map: which pins are drawn, the counter and overlay text, the view model, and the static wiring.

- Pin selection is pure (app/investors/map_pins.py): matched pins when any matched opportunity is located,
  otherwise the nearest located opportunities in the secondary colour with the overlay message.
- The endpoint carries the same decision, plus the view model (app/investors/map_view.py) the browser draws.
- The map draws on the geo-map engine (app/static/geo-map.js core), with no tile server, no external request
  and no Leaflet on this view.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select

from app.investors import map_pins
from app.investors.map_pins import COUNTER_NONE, OVERLAY_FALLBACK, OVERLAY_NONE, select_pins
from app.investors.towns import TOWN_CENTRES
from app.models import Opportunity
from tests.test_alert_sound_stream import client_and_factory  # noqa: F401  (fixture)
from tests.test_investor_accounts import _seed_questionnaire, fresh_rate_limits, flag_on  # noqa: F401
from tests.test_investor_location_sections import _key, _publish_towns
from tests.test_investor_workspace import _add_opportunity, _day, _investor

_ROOT = Path(__file__).resolve().parents[1]
_INV_JS = (_ROOT / "app" / "static" / "investor.js").read_text(encoding="utf-8")
_INV_CSS = (_ROOT / "app" / "static" / "investor.css").read_text(encoding="utf-8")
_INDEX = (_ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")


def _row(op_id, *, located=True, score=50):
    opportunity = SimpleNamespace(id=op_id, latitude=25.36 if located else None, longitude=49.58 if located else None)
    return {"opportunity": opportunity, "score": score}


def _pin(row, source):
    return {"id": row["opportunity"].id, "source": source}


# ---------- pure pin selection ----------
def test_matched_pins_are_used_when_a_matched_opportunity_is_located():
    matched = [_row(1), _row(2), _row(3, located=False)]
    other = [_row(10), _row(11)]
    out = select_pins(matched, other, make_point=_pin, fallback_limit=12, max_points=1000)
    assert out["mode"] == "matched"
    assert [p["id"] for p in out["points"]] == [1, 2]
    assert all(p["source"] == "matched" for p in out["points"])
    assert out["overlay"] is None
    assert out["counter"] == "على الخريطة 2 من 3 فرصة مطابقة · 1 بدون إحداثيات (ترى بطاقاتها في عرض البطاقات)"


def test_matched_counter_has_no_coordinates_note_when_every_match_is_located():
    out = select_pins([_row(1), _row(2)], [], make_point=_pin, fallback_limit=12, max_points=1000)
    assert out["counter"] == "على الخريطة 2 من 2 فرصة مطابقة"


def test_fallback_pins_are_the_located_nearest_opportunities_with_the_overlay_message():
    matched = [_row(1, located=False)]
    nearest = [_row(10, located=False), _row(11), _row(12), _row(13)]
    out = select_pins(matched, nearest, make_point=_pin, fallback_limit=12, max_points=1000)
    assert out["mode"] == "fallback"
    assert [p["id"] for p in out["points"]] == [11, 12, 13]
    assert all(p["source"] == "fallback" for p in out["points"])
    assert out["overlay"] == OVERLAY_FALLBACK == "لا توجد فرص مطابقة على الخريطة — نعرض أقرب الفرص لاهتماماتك"
    assert out["counter"] == "على الخريطة 3 من أقرب الفرص لاهتماماتك"


def test_fallback_keeps_the_display_order_and_is_capped_at_the_limit():
    nearest = [_row(i) for i in range(1, 30)]
    out = select_pins([], nearest, make_point=_pin, fallback_limit=12, max_points=1000)
    assert [p["id"] for p in out["points"]] == list(range(1, 13))
    assert out["counter"] == "على الخريطة 12 من أقرب الفرص لاهتماماتك"


def test_nothing_located_gives_no_pins_and_the_none_text():
    out = select_pins([_row(1, located=False)], [_row(2, located=False)], make_point=_pin,
                      fallback_limit=12, max_points=1000)
    assert out["mode"] == "none" and out["points"] == []
    assert out["counter"] == COUNTER_NONE == "لا توجد فرص معروضة على الخريطة"
    assert out["overlay"] == OVERLAY_NONE == "لا توجد فرص مطابقة على الخريطة"


def test_matched_pins_are_capped_at_max_points_but_the_counter_counts_what_is_drawn():
    matched = [_row(i) for i in range(1, 6)]
    out = select_pins(matched, [], make_point=_pin, fallback_limit=12, max_points=3)
    assert len(out["points"]) == 3
    assert out["counter"] == "على الخريطة 3 من 5 فرصة مطابقة"


def test_the_none_counter_does_not_claim_anything_is_shown():
    assert "على الخريطة 0" not in map_pins.COUNTER_NONE


# ---------- the endpoint, for the two profiles the owner checks ----------
def _answers(factory, *, sector, kind, location_label):
    return {"investor_type": [_key(factory, "investor_type", "فرد")],
            "budget": [_key(factory, "budget", "500 ألف – 5 مليون ريال")],
            "opportunity_kind": [_key(factory, "opportunity_kind", kind)],
            "sectors": [_key(factory, "sectors", sector)],
            "location": [_key(factory, "location", location_label)],
            "timeline": [_key(factory, "timeline", "لاحقاً")]}


def _locate(factory, opportunity_id, latitude, longitude):
    with factory.begin() as db:
        row = db.scalar(select(Opportunity).where(Opportunity.id == opportunity_id))
        row.latitude, row.longitude = latitude, longitude


def test_the_agriculture_long_term_profile_falls_back_to_the_nearest_located_opportunities(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    located = []
    for number in range(14):  # untyped in the chosen sector: first in the nearest order, located
        op_id = _add_opportunity(factory, canonical=f"MAP-F{number}", sector="الزراعة", opportunity_type=None,
                                 deadline=_day(20))
        _locate(factory, op_id, 25.36 + number * 0.001, 49.58)
        located.append(op_id)
    cookies = _investor(client, factory, flag_on, "map-fallback@example.test")
    assert client.put("/api/investor/answers", json={"answers": _answers(
        factory, sector="الزراعة", kind="استثمار طويل الأمد", location_label="لا فرق")},
        cookies=cookies).status_code == 200
    data = client.get("/api/investor/workspace", cookies=cookies).json()
    assert data["items"] == []
    chart = data["map"]
    assert chart["mode"] == "fallback"
    assert chart["overlay"] == OVERLAY_FALLBACK
    assert chart["counter"] == "على الخريطة 12 من أقرب الفرص لاهتماماتك"
    assert len(chart["points"]) == 12 and all(p["source"] == "fallback" for p in chart["points"])
    view = chart["view"]
    assert [p["colour"] for p in view["pillars"]] == ["fallback"] * 12
    assert view["filters"]["matched"] == [] and len(view["filters"]["all"]) == 12
    assert len(view["arc_ids"]) == 5 and view["arc_sources"][0]["name"] == "مركز الواحة"


def test_the_matched_profile_draws_its_matched_pins_and_the_chosen_town_ring(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    near = _add_opportunity(factory, canonical="MAP-M1", sector="الزراعة", opportunity_type="استثمار", deadline=_day(20))
    _locate(factory, near, 25.3650, 49.5880)
    _add_opportunity(factory, canonical="MAP-M2", sector="الزراعة", opportunity_type="استثمار", deadline=_day(20))
    cookies = _investor(client, factory, flag_on, "map-matched@example.test")
    assert client.put("/api/investor/answers", json={"answers": _answers(
        factory, sector="الزراعة", kind="استثمار طويل الأمد", location_label="الهفوف")},
        cookies=cookies).status_code == 200
    chart = client.get("/api/investor/workspace", cookies=cookies).json()["map"]
    assert chart["mode"] == "matched"
    assert [p["id"] for p in chart["points"]] == [near]
    assert chart["overlay"] is None
    assert chart["counter"].startswith("على الخريطة 1 من 2 فرصة مطابقة")
    assert chart["radius_km"] == 10.0
    towns = {t["name"]: t for t in chart["towns"]}
    assert set(towns) == set(TOWN_CENTRES) and len(towns) == 5
    for name, (lat, lon) in TOWN_CENTRES.items():
        assert (towns[name]["latitude"], towns[name]["longitude"]) == (lat, lon)
    assert [name for name, t in towns.items() if t["chosen"]] == ["الهفوف"]
    assert chart["boundary_url"] == "/static/geo/alahsa-governorate.geojson"
    view = chart["view"]
    assert [p["id"] for p in view["pillars"]] == [near] and view["pillars"][0]["colour"] in ("high", "mid", "low")
    assert view["arc_sources"] == [{"x": view["arc_sources"][0]["x"], "y": view["arc_sources"][0]["y"], "name": "الهفوف"}]
    assert view["radius_km"] == 10.0


def test_no_location_answer_marks_no_town_as_chosen(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    cookies = _investor(client, factory, flag_on, "map-any@example.test")
    assert client.put("/api/investor/answers", json={"answers": _answers(
        factory, sector="الزراعة", kind="استثمار طويل الأمد", location_label="لا فرق")},
        cookies=cookies).status_code == 200
    chart = client.get("/api/investor/workspace", cookies=cookies).json()["map"]
    assert not any(t["chosen"] for t in chart["towns"])


# ---------- static wiring: the investor map is drawn on the geo-map engine, no tiles, no Leaflet on this view ----------
_MAP_JS = (_ROOT / "app" / "static" / "investor-map.js").read_text(encoding="utf-8")
_MAP_SECTION = _INV_JS[_INV_JS.index("// ================= map:"):_INV_JS.index("// ================= cards: save")]


def test_the_map_makes_no_request_to_a_tile_server_or_any_outside_host():
    for source in (_MAP_JS, _INV_CSS, _MAP_SECTION):
        assert "http://" not in source and "https://" not in source
        assert "{z}" not in source and "tile.openstreetmap" not in source
    assert "tileLayer" not in _MAP_JS


def test_the_investor_map_view_uses_no_leaflet():
    assert "window.L" not in _MAP_SECTION and "L.map" not in _MAP_JS
    assert "L.marker" not in _MAP_JS and "L.geoJSON" not in _MAP_JS
    # The application-wide Leaflet scripts stay for other pages; the investor map view does not depend on them.
    assert "window.InvestorMap" in _INV_JS and "GeoMap.core" in _MAP_JS


def test_the_map_draws_on_the_geo_map_engine_core_and_loads_after_it():
    geo = (_ROOT / "app" / "static" / "geo-map.js").read_text(encoding="utf-8")
    for name in ("fitScale", "projector", "clusterItems", "planeOfBoundary", "CAMERA_D"):
        assert name in geo.split("global.GeoMap = {")[1]
        assert f"core.{name}" in _MAP_JS
    assert _INDEX.index("/static/geo-map.js") < _INDEX.index("/static/investor-map.js") < _INDEX.index("/static/investor.js")


def test_the_map_gets_a_view_before_anything_projects_a_point_and_loads_the_local_boundary():
    assert "S.view.oasis.bounds" in _MAP_JS
    assert "/static/geo/alahsa-governorate.geojson" in _MAP_JS or "boundary_url" in _MAP_JS
    assert (_ROOT / "app" / "static" / "geo" / "alahsa-governorate.geojson").exists()


def test_the_tour_is_disabled_under_reduced_motion_and_the_radar_and_pulses_stand_still():
    assert "prefers-reduced-motion" in _MAP_JS
    assert "reduce || !S.view.tour_ids.length" in _MAP_JS and "S.reduce" in _MAP_JS
    assert "if (S.reduce || ms === 0)" in _MAP_JS
    assert "prefers-reduced-motion" in _INV_CSS


def test_the_drawer_reuses_the_card_actions_and_the_list_is_synced_with_the_pillars():
    assert "function drawerFor(id)" in _INV_JS and "cardHTML(card)" in _INV_JS
    assert "mapHost.addEventListener(\"click\"" in _INV_JS
    assert "data-fav" in _INV_JS and "imap-steps-" in _INV_JS
    assert "is-hot" in _MAP_JS and "pointerover" in _MAP_JS and "is-selected" in _MAP_JS
    assert "refreshDrawer" in _MAP_JS and "investorMap.refreshDrawer" in _INV_JS


def test_the_filter_chips_and_the_mobile_layout_are_wired():
    for label in ("الكل", "مطابقة لاهتماماتي", "تغلق قريباً", "قائمتي"):
        assert label in _MAP_JS
    assert "@media (max-width: 720px)" in _INV_CSS
    assert "matchMedia" in _MAP_JS and "min-width: 721px" in _MAP_JS
    assert "عرض المحافظة كاملة" in _MAP_JS and "العودة إلى الواحة" in _MAP_JS


def test_the_page_loads_the_investor_map_script_and_the_map_block_has_no_legacy_leaflet_markup():
    assert "/static/investor-map.js?v=investor-map-5" in _INDEX
    assert "invMapOverlay" not in _INDEX and "invMapKey" not in _INDEX and "invMapPop" not in _INV_JS
    assert 'id="invMap"' in _INDEX


def _css_block(selector):
    start = _INV_CSS.index(selector + " {")
    return _INV_CSS[start:_INV_CSS.index("}", start)]


def _token(name):
    theme = (_ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    return re.search(r"--" + name + r":\s*(#[0-9a-fA-F]{6})", theme).group(1)


def _luminance(hex_colour):
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    channels = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_drawer_body_and_secondary_text_meet_wcag_aa_on_the_drawer_background():
    background = _token("ui-card")
    assert _contrast(_token("ui-text"), background) >= 4.5
    assert _contrast(_token("ui-muted"), background) >= 4.5
    drawer = _css_block(".imap-drawer")
    assert "background: var(--ui-card" in drawer and "color: var(--ui-text" in drawer
    assert "opacity" not in drawer
    secondary = _INV_CSS[_INV_CSS.index(".imap-drawer .inv-deadline"):_INV_CSS.index("}", _INV_CSS.index(".imap-drawer .inv-deadline"))]
    assert "--ui-muted" in secondary and "--ui-dim" not in secondary


def test_the_legend_sits_below_the_stage_and_never_over_the_pillars_or_the_oasis():
    legend = _css_block(".imap-legend")
    assert "position" not in legend and "absolute" not in legend
    assert _MAP_JS.index('class="imap-legend"') > _MAP_JS.index('class="imap-drawer"')
    assert _MAP_JS.index('class="imap-main"') < _MAP_JS.index('class="imap-stage"')
    # the stage's own markup is closed before the legend (a missing </div> once put the legend inside the stage)
    assert 'class="imap-tip" role="status" hidden></div>' in _MAP_JS
    assert _MAP_JS.index('class="imap-drawer"') < _MAP_JS.index('</aside>\n      </div>\n      <details class="imap-legend">')


def test_chosen_town_labels_are_always_drawn_while_other_clashing_labels_are_left_out():
    assert "if (clash && !label.chosen) return;" in _MAP_JS
    assert "order.forEach(label => {" in _MAP_JS
    assert "placed.push({ x0: bx" in _MAP_JS and _MAP_JS.index("placed.push({ x0: bx") > _MAP_JS.index("if (clash && !label.chosen) return;")
