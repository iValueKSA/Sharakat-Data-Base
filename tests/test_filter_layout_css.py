"""Layout guard for the opportunity filter bar: every select keeps a readable minimum width.

A CSS-rule check (no browser): it fails if a .filter-select rule is narrower than the minimum, or if the
legacy grid rules that once overrode the new filter layout come back in styles.css.
"""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
MIN_SELECT_WIDTH_PX = 176
UI_THEME = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
STYLES = (STATIC / "styles.css").read_text(encoding="utf-8")
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")


def _min_widths(css: str, selector: str):
    pattern = re.escape(selector) + r"\s*\{([^}]*)\}"
    values = []
    for block in re.findall(pattern, css):
        for match in re.finditer(r"min-width\s*:\s*(\d+)px", block):
            values.append(int(match.group(1)))
    return values


def test_filter_select_min_width_is_at_least_the_minimum_in_every_rule():
    widths = _min_widths(UI_THEME, "#view-opportunities .filter-select")
    assert widths, "no min-width declared for #view-opportunities .filter-select"
    # the last declaration wins in the cascade, so it must also satisfy the minimum
    assert widths[-1] >= MIN_SELECT_WIDTH_PX, widths
    assert all(width >= MIN_SELECT_WIDTH_PX for width in widths), widths


def test_legacy_filter_bar_grid_does_not_override_the_layout_again():
    # styles.css must not re-declare a grid on the opportunity filter bar (it squeezed the selects to ~22px).
    # only real rule selectors count (a comment in styles.css mentions the selector by name)
    css_without_comments = re.sub(r"/\*.*?\*/", "", STYLES, flags=re.S)
    rule_selectors = re.findall(r"([^{}]*#view-opportunities[^{}]*\.filter-bar[^{}]*)\{", css_without_comments)
    assert rule_selectors == [], rule_selectors


def test_ui_theme_loads_after_styles_so_the_filter_rules_win():
    styles_at = INDEX.index("styles.css")
    theme_at = INDEX.index("ui-theme.css")
    assert styles_at < theme_at
