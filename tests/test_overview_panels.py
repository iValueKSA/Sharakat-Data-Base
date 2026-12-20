"""Overview panels: years without a thousands separator, the month distribution and the undated note, the sector
rule (top five, the four priority sectors, one grouped row last), the source KPI wording, the shared gold token,
and the overview panels reading the same summary engine as the PDF."""
from __future__ import annotations

import re
from pathlib import Path

from app.executive_summary import summarize

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
INDEX = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
UI = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")


def _row(i, *, authority="السياحة", owner="x", days=None, deadline="2026-12-15", assets="", kind="منافسة"):
    return {"id": i, "title": f"t{i}", "deadline": "" if days is None else deadline, "kind": kind, "authority": authority,
            "owner": owner, "assets": assets, "days": days, "booklet": "", "url": "", "reference": ""}


def test_years_are_written_without_a_thousands_separator():
    body = APP_JS[APP_JS.index("function renderDeadlineMonths"):APP_JS.index("async function loadDashboard")]
    assert "toLocaleString" not in body.split("const rowsMarkup")[0].split("OVERVIEW_MONTHS")[0]
    assert "${OVERVIEW_MONTHS[Number(month) - 1]} ${year}" in APP_JS


def test_month_distribution_and_undated_count_come_from_the_summary():
    rows = [_row(1, days=10, deadline="2026-12-11"), _row(2, days=40, deadline="2027-01-09"),
            _row(3, days=None), _row(4, days=None)]
    s = summarize(rows)
    assert s["months"] == [{"month": "2026-12", "count": 1}, {"month": "2027-01", "count": 1}]
    assert s["deadline_buckets"]["undated"] == 2


def test_no_asset_count_is_live_and_the_note_is_under_the_chart():
    rows = [_row(1, assets="الحدائق"), _row(2, assets=""), _row(3, assets="")]
    s = summarize(rows)
    assert s["no_asset"] == 2
    assert "لا يشمل" in APP_JS and "بدون نوع أصل محدد" in APP_JS and "countedNoun(exec.no_asset" in APP_JS


def test_asset_rows_carry_the_stored_labels_for_the_list_filter():
    rows = [_row(1, assets="الاراضي"), _row(2, assets="أخرى"), _row(3, assets="المباني")]
    top = summarize(rows)["assets"]["top"]
    land = next(item for item in top if item["name"] == "الأراضي")
    assert land["values"] == ["الاراضي"]
    assert all(item["name"] != "أخرى" for item in top)


def test_sector_rule_is_two_percent_plus_priority_plus_last_group():
    """Owner decision (2026-12-05): named at 2% or more, the four priority sectors always, the rest in one folded row."""
    SECTOR_ROWS = (ROOT / "app" / "static" / "sector-rows.js").read_text(encoding="utf-8")
    assert "window.AHDA_sectorChartRows" in APP_JS and "function overviewSectorRows" not in APP_JS
    assert '"sector:tourism": "السياحة"' in SECTOR_ROWS and '"sector:culture": "الثقافة"' in SECTOR_ROWS
    assert '"قطاعات أخرى"' in SECTOR_ROWS and "const SECTOR_MIN_SHARE = 0.02;" in SECTOR_ROWS
    assert "القطاعات التي تبلغ 2% من الفرص المتاحة فأكثر" in INDEX and "أكبر خمسة قطاعات" not in INDEX


def test_zero_count_rows_have_no_fill_and_the_gap_badge_is_shown():
    # Proportional width; the 4px floor is a pixel minimum (not a percentage), and zero rows get no minimum.
    assert "const width = count ? share : 0;" in APP_JS and "min-width:${count ? 4 : 0}px" in APP_JS
    assert "فجوة" in APP_JS and "gap ? ' <small class=\"ov-gap\">فجوة</small>'" in APP_JS


def test_source_kpi_states_healthy_of_enabled_and_the_note_counts_the_rest():
    assert "المصادر السليمة تقنيًا" in INDEX
    assert 'freshness_status === "STALE"' in APP_JS and "تحتاج متابعة" in APP_JS


def test_clickable_items_use_the_gold_border_arrow_and_hint_and_statics_do_not():
    assert "function ovClickable" in APP_JS and "function ovStatic" in APP_JS
    assert "اضغط للتفاصيل" in APP_JS and 'class="ov-arrow"' in APP_JS
    static_block = APP_JS[APP_JS.index("function ovStatic"):APP_JS.index("function ovStatic") + 120]
    assert "ov-hint" not in static_block and "ov-arrow" not in static_block


def test_overview_uses_the_shared_gold_token_and_the_brand_button():
    tokens = (ROOT / "app" / "static" / "brand-tokens.css").read_text(encoding="utf-8")
    assert "--brand-gold: #D4B07A" in tokens and "--ahda-gold: var(--brand-gold)" in tokens
    assert "brand-tokens.css" in INDEX and INDEX.index("brand-tokens.css") < INDEX.index("styles.css")
    assert re.search(r"\.button-dark \{[^}]*var\(--brand-depth\)", UI)   # brand token: no theme redefines it
    dark_rule = re.search(r"\.button-dark \{[^}]*\}", UI).group(0)
    assert "#6257d9" not in dark_rule and "linear-gradient" not in dark_rule


def test_overview_font_sizes_are_tokens_with_the_minimum_of_14px():
    block = UI[UI.index("/* ---- Overview lower part"):]
    sizes = re.findall(r"font-size:\s*([^;}]+)", block)
    assert sizes and all("var(--fs-" in value for value in sizes), sizes
    tokens = dict(re.findall(r"--(fs-[a-z]+):\s*([0-9.]+)px", UI))
    assert float(tokens["fs-caption"]) >= 14 and float(tokens["fs-label"]) >= 15 and float(tokens["fs-body"]) >= 16 and float(tokens["fs-card"]) >= 18
