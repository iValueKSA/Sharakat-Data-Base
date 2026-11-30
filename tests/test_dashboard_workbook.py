"""Dashboard workbook: sheet order, RTL, dropdowns with "الكل", KPI formulas vs Python, charts on formula
ranges, row count, no unmapped codes, anonymous 401, owner normalization, and typography rules."""
from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path

from openpyxl import load_workbook

from app import dashboard_workbook as dw
from app.owner_entities import UNSPECIFIED_OWNER, canonical_owner_name

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 11, 30)
HEADER = [f"عمود قياسي {i}" for i in range(1, 33)]


def _master(i, *, title, kind, authority, owner, days, assets="", booklet=""):
    std = [title] + [""] * 31
    return std, {"id": i, "title": title, "deadline": "" if days is None else "2026-12-15", "kind": kind,
                 "authority": authority, "rule": "R13" if authority == "تجاري" else "SOURCE", "source_sector": authority,
                 "owner": owner, "assets": assets, "platform_id": f"AH-{i}", "booklet": booklet, "days": days}


def _dataset():
    rows = [
        _master(1, title="مستودع أ", kind="منافسة", authority="الخدمات اللوجستية", owner="أمانة محافظة الأحساء", days=10, assets="المباني"),
        _master(2, title="شاطئ ب", kind="فرصة مفتوحة", authority="السياحة", owner="أمانة محافظة الأحساء", days=None,
                assets="الشواطئ والواجهات", booklet="https://example.test/booklet-2"),
        _master(3, title="مصنع ج", kind="منافسة", authority="صناعي", owner="وزارة الاستثمار", days=45),
        _master(4, title="تجاري د", kind="قيد التحقق", authority="تجاري", owner=UNSPECIFIED_OWNER, days=25, assets="الحدائق"),
        _master(5, title="حديقة هـ", kind="منافسة", authority="السياحة", owner="أمانة محافظة الأحساء", days=3, assets="الحدائق"),
    ]
    std_rows = [r[0] for r in rows]
    masters = [r[1] for r in rows]
    return std_rows, masters


def _workbook(std_rows, masters):
    data = dw.assemble(header=HEADER, std_rows=std_rows, masters=masters,
                       sources=[["مصدر تجريبي", "جهة", "نوع", "https://example.test", "نعم", "مغطى", "سليم"]],
                       now_label="2026/11/30 10:00", last_update_label="2026/11/29 11:29")
    return load_workbook(io.BytesIO(data))


# ----------------------------------------------------------------- structure
def test_sheet_order_is_dashboard_first_and_the_lists_sheet_is_hidden():
    wb = _workbook(*_dataset())
    visible = [ws.title for ws in wb.worksheets if ws.sheet_state == "visible"]
    assert visible == ["لوحة البيانات", "الفرص", "المصادر", "قاموس البيانات", "قواعد التصنيف", "التعريفات"]
    assert wb["قوائم"].sheet_state == "hidden"


def test_every_visible_sheet_is_rtl_with_hidden_gridlines():
    wb = _workbook(*_dataset())
    for name in ["لوحة البيانات", "الفرص", "المصادر", "قاموس البيانات", "قواعد التصنيف", "التعريفات"]:
        assert wb[name].sheet_view.rightToLeft is True, name
        assert wb[name].sheet_view.showGridLines is False, name


def test_dropdowns_offer_all_first_and_point_at_the_lists_sheet():
    wb = _workbook(*_dataset())
    lists = wb["قوائم"]
    assert lists["A2"].value == "الكل" and lists["B2"].value == "الكل" and lists["C2"].value == "الكل"
    validations = {str(dv.sqref): dv.formula1 for dv in wb["لوحة البيانات"].data_validations.dataValidation}
    assert set(validations) == {"C5", "G5", "K5"}
    assert all("'قوائم'!" in formula for formula in validations.values())


def test_opportunity_table_row_count_equals_available_masters():
    std_rows, masters = _dataset()
    wb = _workbook(std_rows, masters)
    table = wb["الفرص"].tables["tblOpportunities"]
    first, last = table.ref.split(":")
    assert int(re.sub(r"\D", "", last)) - int(re.sub(r"\D", "", first)) == len(masters)
    assert wb["الفرص"].max_column == 32 + len(dw.EXTRA_COLUMNS)


def test_standard_columns_are_unchanged_and_come_first():
    wb = _workbook(*_dataset())
    header = [c.value for c in wb["الفرص"][3]]
    assert header[:32] == HEADER
    assert header[32] == "نوع الفرصة (تصنيف المنصة)" and header[33] == "القطاع حسب تصنيف الهيئة"


# ----------------------------------------------------------------- formulas and KPIs
def test_kpi_formulas_read_named_ranges_and_criteria_cells():
    wb = _workbook(*_dataset())
    dash = wb["لوحة البيانات"]
    assert dash["B8"].value.startswith("=COUNTIFS(rngSector,critSector,rngOwner,critOwner,rngKind,critKind")
    assert '"منافسة")' in dash["E8"].value and '"فرصة مفتوحة")' in dash["H8"].value
    assert 'rngDays,">=0",rngDays,"<=30"' in dash["K8"].value
    assert 'rngBooklet,"<>"' in dash["N8"].value
    for name in ["rngSector", "rngOwner", "rngKind", "rngDays", "rngAsset", "rngBooklet", "critSector", "critOwner", "critKind"]:
        assert name in wb.defined_names


def test_filter_criteria_turn_all_into_a_wildcard():
    wb = _workbook(*_dataset())
    lists = wb["قوائم"]
    assert lists["E2"].value == "=IF('لوحة البيانات'!$C$5=\"الكل\",\"*\",'لوحة البيانات'!$C$5)"
    assert "'لوحة البيانات'!$G$5" in lists["E3"].value and "'لوحة البيانات'!$K$5" in lists["E4"].value


def test_python_kpis_for_all_match_the_row_data():
    std_rows, masters = _dataset()
    expected = dw.expected_kpis(masters)
    assert expected == {"available": 5, "tender": 3, "open": 1, "closing_30": 3, "booklet": 1}
    assert dw.expected_kpis(masters, owner="أمانة محافظة الأحساء")["available"] == 3


def test_priority_cards_cover_the_four_priority_sectors_even_at_zero():
    wb = _workbook(*_dataset())
    dash = wb["لوحة البيانات"]
    labels = [dash[f"G{row}"].value for row in (12, 14, 16, 18)]
    assert labels == ["السياحة", "الزراعة", "الخدمات اللوجستية", "الثقافة"]
    assert '"السياحة"' in dash["I12"].value and '"الثقافة"' in dash["I18"].value


# ----------------------------------------------------------------- charts on formula ranges
def test_three_native_charts_reference_formula_cells_on_the_lists_sheet():
    wb = _workbook(*_dataset())
    dash = wb["لوحة البيانات"]
    charts = dash._charts
    assert len(charts) == 3 and {type(c).__name__ for c in charts} == {"DoughnutChart", "BarChart"}
    refs = []
    for chart in charts:
        for series in chart.series:
            refs.append(series.val.numRef.f)
    assert all("'قوائم'!$" in ref for ref in refs)
    lists = wb["قوائم"]
    assert str(lists["L2"].value).startswith("=COUNTIFS") and str(lists["H2"].value).startswith("=COUNTIFS")


# ----------------------------------------------------------------- no unmapped codes
def test_no_raw_codes_or_python_nulls_reach_the_cells():
    wb = _workbook(*_dataset())
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for value in row:
                if isinstance(value, str) and not value.startswith("="):
                    assert not value.startswith(("sector:", "owner:", "asset_type:")), (ws.title, value)
                    assert value != "None", ws.title


def test_kind_and_authority_values_are_from_the_allowed_sets():
    wb = _workbook(*_dataset())
    values = {c.value for c in wb["الفرص"]["AG"][3:]}
    assert values <= {"منافسة", "فرصة مفتوحة", "قيد التحقق", None}


# ----------------------------------------------------------------- owner normalization (display only)
def test_exact_owner_aliases_map_to_the_canonical_name():
    assert canonical_owner_name("أمانة الأحساء") == "أمانة محافظة الأحساء"
    assert canonical_owner_name("أمانة محافظة الأحساء") == "أمانة محافظة الأحساء"
    assert canonical_owner_name("  أمانة الأحساء  ") == "أمانة محافظة الأحساء"


def test_empty_owner_is_one_unspecified_entity_and_unknown_names_are_kept():
    assert canonical_owner_name(None) == UNSPECIFIED_OWNER
    assert canonical_owner_name("") == UNSPECIFIED_OWNER
    assert canonical_owner_name("أمانة الاحساء") == "أمانة الاحساء"   # no fuzzy matching
    assert canonical_owner_name("وزارة الاستثمار") == "وزارة الاستثمار"


# ----------------------------------------------------------------- sector chart rules (static)
def test_sector_rows_script_never_uses_the_bare_other_label_for_the_bucket():
    script = (ROOT / "app" / "static" / "sector-rows.js").read_text(encoding="utf-8")
    assert '"قطاعات أخرى"' in script
    assert '"أخرى"' not in script           # the bare label never names the bucket
    assert "sector:multi_sector" in script and "sector:unclassified" in script


# ----------------------------------------------------------------- typography (A3)
def _tokens():
    css = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    return {name: value for name, value in re.findall(r"--(fs-[a-z]+):\s*([0-9.]+)px", css)}


def test_type_scale_matches_the_owner_decision():
    tokens = _tokens()
    assert tokens["fs-display"] == "32"      # page titles
    assert tokens["fs-title"] == "24"        # section titles
    assert tokens["fs-lead"] == "20"         # card titles
    assert tokens["fs-body"] == "18"         # body and table text
    assert tokens["fs-label"] == "16"        # labels and secondary text
    assert tokens["fs-caption"] == "14"      # badges, captions, footnotes
    assert tokens["fs-nav"] == "17"          # sidebar menu


def test_nothing_in_the_static_stylesheets_is_smaller_than_14px():
    for css in (ROOT / "app" / "static").glob("*.css"):
        for match in re.findall(r"font-size:\s*([0-9.]+)px", css.read_text(encoding="utf-8")):
            assert float(match) >= 14, (css.name, match)
        for match in re.findall(r"font-size:\s*\.?([0-9.]+)rem", css.read_text(encoding="utf-8")):
            assert float(match) * 16 >= 14 or float(match) == 0, (css.name, match)


def test_arabic_line_height_is_one_point_seven():
    css = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    assert "--lh-body: 1.7" in css and "body { line-height: 1.7; }" in css


# ----------------------------------------------------------------- endpoint access
def test_anonymous_workbook_request_is_401(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    response = client.get("/api/export/dashboard.xlsx")
    assert response.status_code == 401


def test_registry_label_for_the_al_ahsa_municipality_is_the_canonical_name():
    from app.standardization import canonical_value
    assert canonical_value("owner", "أمانة الأحساء") == "أمانة محافظة الأحساء"
    assert canonical_value("owner", "أمانة محافظة الأحساء") == "أمانة محافظة الأحساء"
