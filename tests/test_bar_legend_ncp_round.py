"""Bars (one shared helper), legend and map type colours (one token per type), and NCP news not being opportunities.
Checks are read from the shipped files, so they run without a browser."""
import re
from pathlib import Path

from app.record_class import NEWS_ARTICLE, classify_record

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def read(name):
    return (STATIC / name).read_text(encoding="utf-8")


# ---- bars --------------------------------------------------------------------------------------------------------

def test_one_bar_helper_is_shipped_and_loaded_before_the_page_scripts():
    helper = read("bar-helper.js")
    assert "RasdBar" in helper and "percent" in helper
    html = read("index.html")
    assert html.index("bar-helper.js") < html.index("app.js?") < html.index("data-dashboard.js?")


def test_the_staff_dashboard_and_overview_bars_use_the_helper_and_no_raw_division_remains():
    dashboard = read("data-dashboard.js")
    app = read("app.js")
    assert "RasdBar.percent(value, maximum)" in dashboard and "RasdBar.percent(row.count, max)" in dashboard
    assert "value / maximum * 100" not in dashboard and "Number(row.count) / max * 100" not in dashboard
    assert "return RasdBar.percent(count, max);" in app and "Math.round(count / max * 10000)" not in app


def test_bar_helper_rule_is_proportional_and_safe():
    # Same rule as the helper, written out: share of the group's maximum, clamped, zero for missing values.
    helper = read("bar-helper.js")
    assert "Math.min(100, (v / m) * 100)" in helper
    assert "v <= 0 || m <= 0) return 0" in helper


# ---- legend and map type colours ------------------------------------------------------------------------------------

def test_one_colour_token_per_type_is_defined():
    tokens = read("brand-tokens.css")
    assert "--type-investment: #4A9FD8;" in tokens
    assert "--type-temporary-rental: #E3C98A;" in tokens
    assert "--type-missing: #8A94A6;" in tokens


def test_the_map_pins_use_the_same_values_as_the_type_tokens():
    palette = read("geo-map.js")
    assert 'investment: "#4A9FD8"' in palette and 'goldSoft: "#E3C98A"' in palette
    assert "PALETTE.investment" in palette   # the tender pillars use the type token, not the accent teal


def test_legend_and_overview_read_the_tokens_and_the_old_blue_is_gone():
    css = read("ui-theme.css")
    # The retired blue is gone from this stylesheet; the sector data colour is declared once, in brand-tokens.css.
    assert "#378aa4" not in css.lower()
    tokens = read("brand-tokens.css").lower()
    assert tokens.count("--sector-accent: #378aa4") == 1
    for selector in (".em-dot-tender", ".em-dot-open", ".em-dot-missing", ".ov-seg-tender", ".ov-seg-open",
                     ".ov-seg-missing", ".ov-dot-tender", ".ov-dot-open", ".ov-dot-missing", ".ov-legend .ov-dot-open"):
        rules = re.findall(re.escape(selector) + r"\s*\{[^}]*\}", css)
        assert rules, selector
        assert all("var(--type-" in rule for rule in rules), (selector, rules)


def test_the_missing_type_has_a_legend_dot():
    html = read("index.html")
    assert re.search(r'<i class="em-dot em-dot-missing"[^>]*></i>غير محدد', html)


# ---- NCP news articles are not opportunities ---------------------------------------------------------------------------

def test_ncp_news_pages_are_classified_as_news_in_both_languages():
    assert classify_record("ncp", "https://ncp.gov.sa/en/MediaCenter/News/Pages/FoodSafetyLabs.aspx") == NEWS_ARTICLE
    assert classify_record("ncp", "https://ncp.gov.sa/ar/MediaCenter/News/Pages/x.aspx") == NEWS_ARTICLE


def test_ncp_projects_and_other_sources_are_not_classified_as_news():
    assert classify_record("ncp", "https://investors.ncp.gov.sa/project/abc") is None
    assert classify_record("ncp", "https://ncp.gov.sa/en/Pages/default.aspx") is None
    assert classify_record("furas", "https://ncp.gov.sa/en/MediaCenter/News/Pages/x.aspx") is None


def test_a_news_article_is_counted_as_raw_and_never_stored_by_the_sync():
    from types import SimpleNamespace
    from app.service import _safe_record
    news = SimpleNamespace(url="https://ncp.gov.sa/en/MediaCenter/News/Pages/FoodSafetyLabs.aspx", title="خبر", owner=None)
    counts = {}
    # The news check runs before any database access, so no session is needed.
    assert _safe_record(None, SimpleNamespace(source_key="ncp"), news, counts) is None
    assert counts == {"raw_count": 1, "news_article_count": 1}
