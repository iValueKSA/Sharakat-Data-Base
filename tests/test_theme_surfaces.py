"""Surface theme: the tokens live in one place, the surfaces keep a step-up hierarchy from the sidebar to hover, the body
text tokens meet WCAG AA on every surface they sit on, the active nav item stays visible on the sidebar, and no page
keeps the old near-black surfaces. The tests check relations, not the exact colour values, so the owner can make the
platform darker or lighter by changing the tokens only."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
THEME = (STATIC / "ui-theme.css").read_text(encoding="utf-8")

# Near-black values from earlier palettes. None may appear in any static file (the token file is the one place for
# surfaces, and it no longer holds any of these).
OLD_BLACKS = ["#07080d", "#0b0d15", "#111426", "#161a2b", "#15182a", "#171a2c", "#0f2230", "#112234", "#0a1420",
              "#05080e", "rgba(7,14,24", "rgba(9,18,27", "rgba(11,20,32",
              "rgba(7,8,13", "rgba(9,12,21", "rgba(2,3,8", "rgba(4,10,16", "rgba(5,8,12", "rgba(7,10,17"]

SURFACES = ["--ui-bg", "--ui-sidebar", "--ui-card", "--ui-raised", "--ui-hover"]
TEXT_TOKENS = ["--ui-text", "--ui-muted", "--ui-dim", "--ui-indigo-text"]


def _root_value(name: str) -> str:
    match = re.search(rf"{re.escape(name)}:\s*([^;]+);", THEME)
    assert match, f"token {name} missing from ui-theme.css"
    return match.group(1).strip()


def _hex(value: str) -> tuple[int, int, int]:
    value = value.strip().lstrip("#")
    assert re.fullmatch(r"[0-9a-fA-F]{6}", value), f"not a 6-digit hex colour: {value}"
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _rgba(value: str) -> tuple[float, float, float, float]:
    numbers = [float(p) for p in re.findall(r"[\d.]+", value)]
    assert len(numbers) == 4, f"not an rgba colour: {value}"
    return tuple(numbers)


def _lum(rgb):
    channels = []
    for c in rgb:
        c = c / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _ratio(a, b) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _over(fg_rgba, bg_rgb):
    r, g, b, a = fg_rgba
    return tuple(a * c + (1 - a) * o for c, o in zip((r, g, b), bg_rgb))


@pytest.mark.parametrize("token", SURFACES + TEXT_TOKENS + ["--ui-nav-active-from", "--ui-nav-active-to",
                                                              "--ui-nav-active-border"])
def test_surface_tokens_exist_in_the_theme_root(token):
    _root_value(token)


def test_the_surfaces_step_up_from_sidebar_to_hover():
    lum = {name: _lum(_hex(_root_value(name))) for name in ["--ui-sidebar", "--ui-bg", "--ui-card", "--ui-raised", "--ui-hover"]}
    assert lum["--ui-sidebar"] < lum["--ui-bg"] < lum["--ui-card"] < lum["--ui-raised"] < lum["--ui-hover"]


def test_the_page_is_a_navy_tint_not_pure_black():
    # Blue is the strongest channel (a slight navy tint), and the page is not pure black.
    r, g, b = _hex(_root_value("--ui-bg"))
    assert b > r and b > g, "the page must keep the indigo hue family"
    assert max(r, g, b) >= 12, "the page must not be pure black"


def test_the_overlay_rgb_token_matches_the_page_colour():
    # Translucent overlays (map chips, backdrops, scrims) read --ui-bg-rgb, so it must be the page colour.
    assert tuple(int(p) for p in re.findall(r"\d+", _root_value("--ui-bg-rgb"))) == _hex(_root_value("--ui-bg"))


def test_overlays_use_the_token_not_a_literal_navy():
    for path in list(STATIC.glob("*.css")) + list(STATIC.glob("*.js")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not re.search(r"37\s*,\s*42\s*,\s*76|47\s*,\s*52\s*,\s*84", text), f"{path.name} keeps a literal navy overlay"


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("text", TEXT_TOKENS)
def test_body_text_tokens_meet_wcag_aa_on_every_surface(text, surface):
    assert _ratio(_hex(_root_value(text)), _hex(_root_value(surface))) >= 4.5


def test_the_active_nav_item_is_visible_on_the_sidebar():
    sidebar = _hex(_root_value("--ui-sidebar"))
    border = _over(_rgba(_root_value("--ui-nav-active-border")), sidebar)
    fill = _over(_rgba(_root_value("--ui-nav-active-from")), sidebar)
    assert _ratio(border, sidebar) >= 3.0, "the active item's border is a UI boundary and needs 3:1"
    assert _ratio(fill, sidebar) > 1.4, "the active item's fill must be clearly distinct from the sidebar"
    text = _hex(_root_value("--ui-text"))
    assert _ratio(text, fill) >= 4.5, "the label on the active item must meet AA"


def test_the_active_nav_item_reads_its_colours_from_the_tokens():
    assert re.search(r"\.nav-item\.active\s*\{[^}]*border-color:\s*var\(--ui-nav-active-border\)", THEME)
    assert re.search(r"\.nav-item\.active\s*\{[^}]*linear-gradient\(100deg,\s*var\(--ui-nav-active-from\),\s*var\(--ui-nav-active-to\)\)", THEME)


def test_the_gold_accent_is_kept():
    assert _root_value("--ahda-bisht") == "var(--ui-amber)"
    assert _hex(_root_value("--ui-amber")) == (0xfb, 0xbf, 0x24)


def test_the_map_overlays_read_the_token_in_css_and_js():
    for name in ["investor.css", "geo-map.css", "ui-theme.css"]:
        text = (STATIC / name).read_text(encoding="utf-8")
        assert "var(--ui-bg-rgb)" in text, f"{name} must use the overlay token"
    for name in ["investor-map.js", "geo-map.js"]:
        text = (STATIC / name).read_text(encoding="utf-8")
        assert "overlayRgb()" in text and "--ui-bg-rgb" in text, f"{name} must read the overlay token"


def test_no_static_file_keeps_the_old_black_surfaces():
    offenders = []
    for path in list(STATIC.glob("*.css")) + list(STATIC.glob("*.js")) + list(STATIC.glob("*.html")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for value in OLD_BLACKS:
            if value.lower() in text.lower():
                offenders.append(f"{path.name}: {value}")
    assert not offenders, offenders


def test_the_theme_stylesheet_carries_a_cache_version():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.search(r"ui-theme\.css\?v=ui-theme-[a-z0-9-]+", html), "ui-theme.css must carry a cache version"
