"""Overview and PDF clean-up (owner decisions D1-D7), the Al-Ahsa entity map and the link filter mapping.
Static checks read the shipped files; the behaviour checks use the summary engine directly."""
from __future__ import annotations

import re
from pathlib import Path

from app.asset_display import asset_chart_rows
from app.executive_summary import summarize

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
UI = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
TOKENS = (STATIC / "brand-tokens.css").read_text(encoding="utf-8")
PDF_CSS = (STATIC / "pdf-print.css").read_text(encoding="utf-8")
MAP_JS = (STATIC / "geo-map.js").read_text(encoding="utf-8")
MAP_CSS = (STATIC / "geo-map.css").read_text(encoding="utf-8")
PDF_PY = (ROOT / "app" / "executive_pdf.py").read_text(encoding="utf-8")


def _row(i, *, kind="منافسة", days=None, deadline="2026-12-15", assets="الحدائق", authority="السياحة"):
    return {"id": i, "title": f"t{i}", "deadline": "" if days is None else deadline, "kind": kind, "authority": authority,
            "owner": "x", "assets": assets, "days": days, "booklet": "", "url": "", "reference": ""}


# ---------------------------------------------------------------- D1 gold and brand tokens
def test_one_gold_value_and_brand_tokens_no_theme_overrides():
    assert "--brand-gold: #D4B07A" in TOKENS and "--ahda-gold: var(--brand-gold)" in TOKENS
    for leftover in ("#C39853", "#E0C892"):
        assert leftover not in TOKENS and leftover not in PDF_CSS and leftover not in UI
    assert "--brand-depth: #124E5C" in TOKENS
    for theme in ("styles.css", "ui-theme.css"):   # no theme redefines the brand tokens
        assert "--brand-depth:" not in (STATIC / theme).read_text(encoding="utf-8")
        assert "--brand-gold:" not in (STATIC / theme).read_text(encoding="utf-8")


def test_export_buttons_use_the_brand_tokens_not_literal_colours():
    block = re.search(r"\.button-dark \{[^}]*\}", UI).group(0)
    assert "var(--brand-depth)" in block and "var(--brand-gold)" in block
    assert "#124e5c" not in block.lower()


# ---------------------------------------------------------------- D2 and D3 removed text
def test_export_helper_text_and_legend_line_are_removed_but_buttons_keep_their_names():
    assert "اللوحة التفاعلية بصيغة PDF" not in INDEX and "overview-export-note" not in INDEX
    assert "المربعات ذات الإطار الذهبي" not in INDEX and "المربعات ذات الإطار الذهبي" not in APP_JS
    assert "المربعات ذات الإطار الذهبي" not in PDF_PY
    assert "تصدير لوحة البيانات (PDF)" in INDEX and "ملحق البيانات (Excel)" in INDEX


# ---------------------------------------------------------------- D4 insights removed
def test_insight_callouts_are_gone_from_overview_and_pdf():
    assert "ovInsights" not in INDEX and "renderOverviewInsights" not in APP_JS
    assert "_insights" not in PDF_PY and "share_words" not in PDF_PY
    assert ".insights" not in PDF_CSS
    assert "grid-template-rows: 56px 116px 120px 364px 24px" in PDF_CSS


# ---------------------------------------------------------------- D5 promotional rename
def test_open_kind_is_displayed_as_promotional_and_the_code_is_unchanged():
    from app.opportunity_kind import KIND_LABELS
    assert KIND_LABELS["open"] == "فرصة ترويجية" and KIND_LABELS["tender"] == "منافسة"
    assert '"open": "فرصة ترويجية"' in (ROOT / "app" / "executive_summary.py").read_text(encoding="utf-8")
    labels = (STATIC / "labels.js").read_text(encoding="utf-8")
    assert '"opportunity_kind"' in labels and '"open": "فرصة ترويجية"' in labels


def test_no_display_string_still_calls_the_non_tender_kind_open():
    for text in (APP_JS, PDF_PY, INDEX, (ROOT / "app" / "dashboard_workbook.py").read_text(encoding="utf-8")):
        assert "فرصة مفتوحة" not in text and "فرص مفتوحة" not in text and "فرص استثمارية مفتوحة" not in text


# ---------------------------------------------------------------- D6 split bar
def test_pdf_split_is_exact_with_the_minimum_taken_from_the_large_segment():
    assert "open_pct = max(4.0, opened / split * 100) if opened else 0.0" in PDF_PY
    assert "tender_pct = 100.0 - open_pct" in PDF_PY
    assert ".split .seg-open { display: flex; align-items: center; justify-content: center; background: var(--gold); min-width: 0;" in PDF_CSS


def test_overview_split_widths_sum_to_the_full_track():
    # Staff split by opportunity type: three segments whose widths are shares of the same total.
    block = APP_JS[APP_JS.index("function renderOverviewHero(exec)"):]
    block = block[:block.index("\n}\n")]
    assert "const total = types.investment + types.temporary_rental + types.missing;" in block
    assert block.count("segment(\"ov-seg-") == 3  # three segments, one helper, widths from the same total


# ---------------------------------------------------------------- D7 six-month panel
def test_six_month_keys_start_with_the_current_month_and_include_zero_months():
    assert "function overviewMonthKeys(todayKey)" in APP_JS and "length: 6" in APP_JS
    assert "الموعد غير محدد" in APP_JS and "countedNoun(undated" in APP_JS
    assert "${year}" in APP_JS and "toLocaleString" not in APP_JS.split("function renderDeadlineMonths")[1].split("async function loadDashboard")[0].split("const rowsMarkup")[0].split("OVERVIEW_MONTHS")[0]


def test_summary_months_are_counted_only_for_known_future_deadlines():
    rows = [_row(1, days=10, deadline="2026-12-12"), _row(2, days=40, deadline="2027-01-10"), _row(3, days=None), _row(4, days=-3, deadline="2026-11-28")]
    s = summarize(rows)
    assert s["months"] == [{"month": "2026-12", "count": 1}, {"month": "2027-01", "count": 1}]
    assert s["deadline_buckets"]["undated"] == 1


# ---------------------------------------------------------------- asset-type filters for the links
def test_asset_rows_keep_the_stored_label_for_the_list_filter():
    named, _grouped = asset_chart_rows([("الاراضي", 9), ("الحدائق", 27)])
    assert [item["values"] for item in named if item["name"] == "الأراضي"] == [["الاراضي"]]


def test_list_filter_matches_spelling_variants_of_an_arabic_label():
    assert 'const spelled = text => String(text).replace(/[أإآ]/g, "ا");' in APP_JS


# ---------------------------------------------------------------- Al-Ahsa entity map
def test_entity_map_is_configured_in_one_place_with_the_local_boundary_only():
    assert "const ENTITY = {" in MAP_JS and "alahsa: {" in MAP_JS
    assert '"/static/geo/alahsa-governorate.geojson"' in MAP_JS and '"/static/map/terrain-2560.webp"' in MAP_JS
    assert "tile.openstreetmap" not in MAP_JS and "https://" not in MAP_JS and "http://" not in MAP_JS
    # Every request is local: the boundary, the terrain still and the same-origin API reads.
    fetched = re.findall(r"fetch\(([^,)]*)", MAP_JS)
    local = ("config.boundaryUrl", "NATIONAL_URL", "PINS_URL", "REGIONS_URL")
    assert fetched and all(any(name in f for name in local) or ("`/api/" in f) for f in fetched), fetched
    assert "CC BY-SA 2.0" in MAP_JS


def test_map_points_carry_kinds_from_the_same_rule_as_the_list():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert 'item_kinds=[kind_for(item.submission_deadline,item.status,' in main and '"kinds":sorted(set(item_kinds)),' in main


def test_map_clusters_link_to_the_list_by_map_ids_and_single_points_open_the_detail():
    assert "map_ids=${ids.join" in MAP_JS and "tab=list" in MAP_JS
    assert "?view=opportunities&id=${id}" in MAP_JS and "عرض الفرصة" in MAP_JS


def test_overview_map_and_hero_have_no_runtime_script_and_show_the_unmapped_note():
    assert "hero-map/runtime.js" not in INDEX and "hero-map/hero.css" not in INDEX
    assert "geo-map.js" in INDEX and "geo-map.css" in INDEX and "بدون موقع على الخريطة" in APP_JS
    assert "counts.unmapped" in APP_JS


# ---------------------------------------------------------------- stale sources note
def test_stale_source_note_is_muted_and_links_to_the_sources_page():
    assert "بعض المصادر غير محدّثة · أقدمها:" in APP_JS and "?view=sources" in APP_JS
    assert 'id="staleSourceNote"' in INDEX
    assert "age > 7" in APP_JS
