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
UI_THEME_CSS = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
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
    assert "function drawBeacon(project)" in MAP_JS and "drawBeacon(project); }" in MAP_JS
    assert "if (pinLayout) drawPinLayer(pinLayout)" in MAP_JS      # pins and labels are drawn above the beacon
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
    drawn = MAP_JS[MAP_JS.index("function drawPinLayer(layout)"):MAP_JS.index("function tipSpot(x, y)")]
    assert "addEventListener" not in drawn and ".onclick" not in drawn
    assert "const hot = state.hoverPin === pin.id;" in MAP_JS
    hover = MAP_JS[MAP_JS.index("const setHoverPin"):MAP_JS.index('container.addEventListener("pointerleave"')]
    assert "if (pin.active) return" in hover                   # the active pin is never the hover target


def test_locality_names_are_a_fixed_list_and_the_governorate_name_never_labels_a_tower():
    names = re.search(r"const LOCALITY_NAMES = \[(.*?)\];", MAP_JS).group(1)
    assert names.count('"') == 2 * 8                             # exactly eight fixed localities
    assert '"الأحساء"' not in names
    assert 'const OTHER_LOCALITY = "مواقع أخرى";' in MAP_JS
    gazetteer = MAP_JS[MAP_JS.index("const GAZETTEER = ["):MAP_JS.index("const GAZETTEER_MAX_KM")]
    centres = re.findall(r'name: "([^"]+)", lat: ([0-9.]+), lon: ([0-9.]+), source: "([^"]+)"', gazetteer)
    assert [c[0] for c in centres] == ["الهفوف", "المبرز", "المنيزلة", "الجفر", "العمران"]
    assert all(len(c[3]) > 10 for c in centres), "every centre documents its source"
    assert "const GAZETTEER_MAX_KM = 12;" in MAP_JS
    tower = MAP_JS[MAP_JS.index("function towerLabel(cluster)"):MAP_JS.index("function showTip(c, top)")]
    assert "let best = OTHER_LOCALITY" in tower                 # fallback is the other-localities label


def test_district_rule_is_unicode_aware_and_matches_the_stated_markers_and_stop_words():
    """The JS rule mirrors the python count (dist3): the same markers and stop words, and Unicode letters are kept."""
    assert 'const DISTRICT_MARKERS = new Set(["بحي", "حي", "بلده", "ضاحيه", "مخطط", "قريه"]);' in MAP_JS
    assert "[^\\p{L}\\p{N}_\\s]" in MAP_JS                      # not [^\w\s]: \w is ASCII in JavaScript
    assert "out.length === 2" in MAP_JS                         # at most two words after the marker
    assert "function districtOf(title)" in MAP_JS and "districtOf," in MAP_JS
    stop = re.search(r"const DISTRICT_STOP = new Set\(\[(.*?)\]\);", MAP_JS).group(1)
    assert '"رقم"' in stop and '"لنشاط"' in stop and '"تجمع"' in stop


def test_one_label_per_tower_the_count_bubble_is_hidden_where_the_pill_is_drawn():
    assert "placed.add(key);" in MAP_JS
    assert 'node.classList.toggle("gm-node-labelled", placed.has(key))' in MAP_JS
    assert ".gm-node-labelled .gm-count { display: none; }" in MAP_CSS


def test_label_collisions_are_checked_for_muted_pins_and_for_towers():
    assert "function layoutNationalLabels(project)" in MAP_JS                # muted city pin labels
    assert "![...placed, ...blockers].some(o => rectsOverlap(r, o))" in MAP_JS   # against earlier labels and active box
    assert "!dots.some(d => d.id !== pin.id && rectsOverlap(r, d))" in MAP_JS    # and other pins' dots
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


def test_the_right_hand_figures_column_is_gone_and_the_map_is_full_width():
    """Owner decision: no data panel beside the map. Numbers live in the lower overview only."""
    for token in ("railAvailable", "railClosing", "railBooklet", "railDonut", "railSectors", "railLocalities", "mh-side rail", "rail-card"):
        assert token not in INDEX and token not in APP_JS, token
    assert "function renderRailSectors" not in APP_JS and "function renderRailLocalities" not in APP_JS
    assert "overview-rail.css" not in INDEX and not (STATIC / "overview-rail.css").exists()
    body = re.search(r"\.mh-body \{[^}]*\}", UI_THEME_CSS).group(0)
    assert "grid-template-columns: minmax(0, 1fr);" in body


def test_each_overview_figure_has_one_home_on_the_page():
    """The KPI row carries the total, closing and booklet counts; the availability panel carries the kinds split only;
    the nearest-deadline link names no count; no priority-sector tile repeats the sector chart."""
    assert 'id="ovPriority"' not in INDEX and "renderOverviewPriority" not in APP_JS
    assert 'id="tileAvailableKinds">غير المنتهية' in INDEX
    assert "عرض كل الفرص التي تنتهي خلال 30 يومًا\"" in APP_JS
    assert "ov-hero-number" not in APP_JS


def test_no_invented_placeholder_figures_in_the_overview_markup():
    for placeholder in ("+18%", "120+", "مستثمر محتمل", "مبادرة نوعية", "نمو الفرص"):
        assert placeholder not in INDEX and placeholder not in APP_JS and placeholder not in MAP_JS


def test_no_bouncy_or_elastic_motion_and_reduced_motion_is_respected():
    for source in (MAP_JS, MAP_CSS):
        assert not re.search(r"bounce|elastic|cubic-bezier\(0?\.6[0-9]", source, re.I)
    assert "reduce" in MAP_JS and "prefers-reduced-motion" in MAP_JS


def test_app_js_has_no_duplicate_top_level_declarations():
    """A repeated top-level const/let/function name is a SyntaxError that stops the whole page (2026-12-05)."""
    names = re.findall(r"^(?:const|let|function|async function) ([A-Za-z_$][\w$]*)", APP_JS, re.M)
    duplicates = sorted({name for name in names if names.count(name) > 1})
    assert not duplicates, f"duplicate top-level declarations in app.js: {duplicates}"




def test_the_map_card_renders_both_booklet_branches_and_the_detail_link():
    """Regression guard for the empty-card report (2026-12-05): the card is built by showSingle, with a booklet line
    for both branches and a 'عرض الفرصة' link to the detail view. A hidden, emptied .gm-card is closeCard, not a bug."""
    show_single = MAP_JS[MAP_JS.index("async function showSingle(c, item)"):MAP_JS.index("async function showList(c)")]
    assert '"الكراسة:</span> غير منشورة' in show_single or "غير منشورة</p>" in show_single
    assert 'class="gm-link" href="${escapeAttr(bookletDoc.link_url)}"' in show_single
    assert show_single.count("عرض الفرصة") >= 2
    assert "?view=opportunities&id=${id}" in show_single
    assert "openCard(node, fallback)" in show_single          # the detail request failing still leaves a card
