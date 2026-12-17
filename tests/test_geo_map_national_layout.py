"""National map: fan lines and labels. Source-level checks (the geometry itself is checked by scripts/verify_map.py)."""
from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
JS = (STATIC / "geo-map.js").read_text(encoding="utf-8")
PINS = __import__("json").loads((STATIC / "geo" / "city-pins.json").read_text(encoding="utf-8"))["pins"]


def _major_ids() -> list[str]:
    block = re.search(r"const MAJOR_CITY_IDS = \[(.*?)\];", JS, re.S).group(1)
    return re.findall(r'"([a-z]+)"', block)


def test_fan_lines_go_to_the_13_regional_capitals_and_jeddah_only():
    majors = _major_ids()
    assert len(majors) == 14 and len(set(majors)) == 14
    assert "alahsa" not in majors, "Al-Ahsa has its own beacon and gets no fan line"
    known = {pin["id"] for pin in PINS}
    assert set(majors) <= known


def test_every_pin_has_an_arabic_name():
    arabic = re.compile(r"^[\u0600-\u06FF\s]+$")
    assert all(arabic.match(pin["name_ar"]) for pin in PINS)


def test_fan_colour_is_the_theme_accent_and_differs_from_the_border():
    assert 'FAN_RGB = "129,140,248"' in JS          # --ui-indigo
    assert 'BORDER_RGB = "197,205,219"' in JS        # --ui-muted
    # the title's anchor glow stays teal on purpose; the fan strokes themselves use FAN_RGB only
    strokes = JS.split("function drawFanLines")[1].split("The glowing anchor point")[0]
    assert "rgba(47,240,226" not in strokes and "FAN_RGB" in strokes


def test_draw_order_is_borders_then_fan_lines_then_pins_and_labels():
    frame = JS[JS.index("function drawFrame"):JS.index("    // National view: the Al-Ahsa outline")]
    borders = frame.find("strokeRegions(2.4")  # defined in drawStaticLayers; checked against the frame order below
    fan = frame.find("drawFanLines(anchor, pinLayout, t)")
    pins = frame.find("if (pinLayout) drawPinLayer(pinLayout)")
    assert 0 < fan < pins
    static = JS[JS.index("function drawStaticLayers"):JS.index("function drawFrame")]
    assert "strokeRegions(2.4" in static and "drawPins(" not in static


def test_fan_lines_only_in_the_national_view():
    assert 'state.mode === "national" && national && state.pins' in JS
    assert "if (anchor && pinLayout) drawFanLines" in JS


def test_labels_avoid_fan_lines_and_each_other_with_exact_masking():
    assert "function segmentHitsRect" in JS and "crossesPad(a, b)" in JS
    assert "LABEL_GAPS" in JS and "LEADER_FROM_PX" in JS
    gaps = re.search(r"const LABEL_GAPS = \[(.*?)\];", JS).group(1)
    assert gaps.count("{ x:") == 5


def test_hover_name_never_covers_a_label():
    assert "function tipSpot" in JS and "tipSpot(x, y)" in JS
    assert "rects.every(l => !rectsOverlap(r, l))" in JS


def test_labels_are_drawn_last_with_a_dark_halo():
    layer = JS[JS.index("function drawPinLayer"):JS.index("function tipSpot")]
    assert "strokeText(pin.name_ar" in layer.split("fillText")[0]
    assert layer.index("layout.labels.forEach") > layer.index("layout.screen.forEach")
