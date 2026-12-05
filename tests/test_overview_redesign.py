"""Overview redesign (2026-12-05): the Al-Ahsa beacon and alignment, clickable beacon, towers and labels, the right-hand
card and the KPI row. Static guards only: the drawing is checked in the browser (GeoMap.selfTest and the captures)."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
MAP_JS = (STATIC / "geo-map.js").read_text(encoding="utf-8")
MAP_CSS = (STATIC / "geo-map.css").read_text(encoding="utf-8")
RAIL_CSS = (STATIC / "overview-rail.css").read_text(encoding="utf-8")
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")


def _const(name: str) -> float:
    return float(re.search(rf"const {name} = ([0-9.]+)", MAP_JS).group(1))


def _rings(geometry: dict) -> list[list[tuple[float, float]]]:
    polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    return [[(c[0], c[1]) for c in poly[0]] for poly in polygons]


def _plane(rings, lon0, lat0):
    kx = _const("KM_PER_DEG_LON") * math.cos(math.radians(lat0))
    ky = _const("KM_PER_DEG_LAT")
    return [[((lon - lon0) * kx, (lat - lat0) * ky) for lon, lat in ring] for ring in rings]


def _inside(point, ring) -> bool:
    x, y = point
    inside = False
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % len(ring)]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            inside = not inside
    return inside


def _distance_to_ring(point, ring) -> float:
    px, py = point
    best = math.inf
    for i in range(len(ring)):
        (ax, ay), (bx, by) = ring[i], ring[(i + 1) % len(ring)]
        dx, dy = bx - ax, by - ay
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def test_alahsa_plateau_lies_inside_the_kingdom_outline_within_two_pixels_on_a_1440x900_stage():
    """Both outlines use one plane (origin lon 45, lat 24; the same km scale) and the national fit at 1440x900.
    Every governorate vertex outside the kingdom outline must be at most 2 px from it on screen (the coast differs)."""
    assert "const PLANE_ORIGIN = { lon: 45, lat: 24 }" in MAP_JS
    national = json.loads((STATIC / "geo" / "saudi-arabia-national.geojson").read_text(encoding="utf-8"))["features"][0]["geometry"]
    alahsa = json.loads((STATIC / "geo" / "alahsa-governorate.geojson").read_text(encoding="utf-8"))["features"][0]["geometry"]
    nat = _plane(_rings(national), 45, 24)
    ahs = _plane(_rings(alahsa), 45, 24)
    xs = [x for ring in nat for x, _ in ring]; ys = [y for ring in nat for _, y in ring]
    span_x, span_y = max(xs) - min(xs), (max(ys) - min(ys)) * math.cos(math.radians(58))
    width, height = 1440, 900
    scale = min(width * 0.72 / span_x, height * 0.6 / max(span_y, 0.5))           # px per km: fitScale() in geo-map.js
    worst_px = 0.0
    for ring in ahs:
        for point in ring:
            if any(_inside(point, outer) for outer in nat):
                continue
            distance_km = min(_distance_to_ring(point, outer) for outer in nat)
            worst_px = max(worst_px, distance_km * scale)
    assert worst_px <= 2.0, f"the governorate lies {worst_px:.2f} px outside the kingdom outline"


def test_the_separate_teal_outline_is_gone_and_the_beacon_is_drawn_on_the_national_plane():
    assert "rgba(47,240,226,0.55)" not in MAP_JS          # the old separate outline
    assert "function drawBeacon(project)" in MAP_JS and "drawBeacon(project); drawPins(project);" in MAP_JS
    assert "const plane = state.boundary" in MAP_JS       # the same boundary plane as the Al-Ahsa view
    for part in ("ellipse(pts.base.x", "BEACON_BEAM_PX", "BEACON_CYL_PX", "BEACON_PLATE_PX"):
        assert part in MAP_JS
    assert re.search(r"const GOLD = \"#D4B07A\"", MAP_JS)


def test_the_whole_beacon_is_the_active_pin_hit_area_and_it_is_focusable():
    assert "function beaconBox(project)" in MAP_JS
    assert "beaconBox(project)" in MAP_JS and "pinButton.style.width" in MAP_JS and "pinButton.style.height" in MAP_JS
    assert "y0: pts.top.y - BEACON_BEAM_PX - 44" in MAP_JS      # the label above the beam is inside the box
    assert "gm-pin-dot" not in MAP_JS and "gm-pin-dot" not in MAP_CSS
    assert 'class="gm-pin" hidden>' in MAP_JS                 # a real button: keyboard focusable
    assert ".gm-pin { position: absolute; left: 0; top: 0; width: 168px; height: 200px;" in MAP_CSS


def test_muted_pins_are_not_clickable_and_hover_only_highlights():
    drawn = MAP_JS[MAP_JS.index("function drawPins(project)"):MAP_JS.index("// National view: Al-Ahsa as a raised")]
    assert "addEventListener" not in drawn and ".onclick" not in drawn
    assert "const hot = state.hoverPin === pin.id;" in MAP_JS
    hover = MAP_JS[MAP_JS.index("const setHoverPin"):MAP_JS.index('container.addEventListener("pointerleave"')]
    assert "if (pin.active) return" in hover                   # the active pin is never the hover target


def test_locality_names_are_a_fixed_list_and_the_governorate_name_never_labels_a_tower():
    names = re.search(r"const LOCALITY_NAMES = \[(.*?)\];", MAP_JS).group(1)
    assert names.count('"') == 2 * 8                             # exactly eight fixed localities
    assert '"الأحساء"' not in names
    assert 'const OTHER_LOCALITY = "مواقع أخرى";' in MAP_JS
    assert "const GAZETTEER = [];" in MAP_JS                    # no town centres until the owner verifies them
    tower = MAP_JS[MAP_JS.index("function towerLabel(cluster)"):MAP_JS.index("function showTip(c, top)")]
    assert "let best = OTHER_LOCALITY" in tower                 # fallback is the other-localities label


def test_label_collisions_are_checked_for_muted_pins_and_for_towers():
    assert "boxes.some(o => x0 < o.x1 && x0 + w > o.x0" in MAP_JS            # muted city pin labels
    assert "nodeBoxes.some(o => o.key !== key && hit(o))" in MAP_JS          # tower labels against every other tower
    assert "const text = `${towerLabel(c)} · ${c.count.toLocaleString" in MAP_JS


def test_the_governorate_name_is_never_the_text_of_a_tower_or_its_tip():
    """Tower text, tips, aria labels and drill breadcrumbs use towerLabel; topLocation (raw source text) is not used."""
    assert "topLocation(c)" not in MAP_JS
    assert "towerLabel(c)" in MAP_JS



def test_the_kpi_row_sits_directly_under_the_map_hero():
    hero_end = INDEX.index('<section class="map-hero"')
    kpi = INDEX.index('<nav class="kpi-tiles"')
    overview_hero = INDEX.index('<section class="ov-hero"')
    assert hero_end < kpi < overview_hero
    assert '<div class="overview-content">' in INDEX[hero_end:kpi]   # the KPI row is in the overview, after the map


def test_rail_values_are_written_from_the_api_and_never_typed_in_the_markup():
    for value_id in ("railAvailable", "railClosing", "railBooklet"):
        block = re.search(rf'<b id="{value_id}">(.*?)</b>', INDEX).group(1)
        assert block == "—", f"{value_id} must be a placeholder until the API answers"
    assert "show(\"railAvailable\", available); show(\"railClosing\", closingCount); show(\"railBooklet\", withBooklet);" in APP_JS
    assert "renderRailSectors(dashboard?.sectors || []);" in APP_JS
    assert "renderRailLocalities(heroMap.localities());" in APP_JS
    for function in ("function renderRailSectors", "function renderRailLocalities"):
        body = APP_JS[APP_JS.index(function):APP_JS.index("\n}\n", APP_JS.index(function))]
        assert not re.search(r"<[a-z][^>]*>\s*\d", body), f"{function} contains a typed number"


def test_no_invented_placeholder_figures_in_the_overview_markup():
    for placeholder in ("+18%", "120+", "مستثمر محتمل", "مبادرة نوعية", "نمو الفرص"):
        assert placeholder not in INDEX and placeholder not in APP_JS and placeholder not in MAP_JS


def test_no_bouncy_or_elastic_motion_and_reduced_motion_is_respected():
    for source in (MAP_JS, MAP_CSS, RAIL_CSS):
        assert not re.search(r"bounce|elastic|cubic-bezier\(0?\.6[0-9]", source, re.I)
    assert "@media (prefers-reduced-motion: reduce)" in RAIL_CSS
    assert "reduce" in MAP_JS and "prefers-reduced-motion" in MAP_JS


def test_app_js_has_no_duplicate_top_level_declarations():
    """A repeated top-level const/let/function name is a SyntaxError that stops the whole page (2026-12-05)."""
    names = re.findall(r"^(?:const|let|function|async function) ([A-Za-z_$][\w$]*)", APP_JS, re.M)
    duplicates = sorted({name for name in names if names.count(name) > 1})
    assert not duplicates, f"duplicate top-level declarations in app.js: {duplicates}"


def test_desktop_widths_keep_the_figures_column_beside_the_map():
    assert "@media (min-width: 1100px)" in RAIL_CSS
    assert "grid-template-columns: minmax(260px, 300px) minmax(0, 1fr);" in RAIL_CSS
    assert ".mh-side { grid-column: 1; grid-row: 1; }" in RAIL_CSS and ".mh-canvas { grid-column: 2; grid-row: 1;" in RAIL_CSS
    assert RAIL_CSS.index("@media (min-width: 1100px)") > 0   # loaded after ui-theme.css (index.html order)
    assert INDEX.index("ui-theme.css") < INDEX.index("overview-rail.css")
