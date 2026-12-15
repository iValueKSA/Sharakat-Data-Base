"""Excel data appendix (ملحق البيانات) and the shared rules: sheets, RTL, styling, Arabic labels only,
visible-source rows, the 32-column contract, anonymous 401; owner normalization; sector rows; typography."""
from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path

from openpyxl import load_workbook

from app import data_appendix as da
from app.owner_entities import UNSPECIFIED_OWNER, canonical_owner_name

ROOT = Path(__file__).resolve().parents[1]
HEADER = [f"عمود قياسي {i}" for i in range(1, 33)]
SHEETS = ["الفرص", "المصادر", "قاموس البيانات", "قواعد التصنيف", "التعريفات"]


def _master(i, *, title, kind, authority, owner, days, assets="", booklet=""):
    std = [title] + [""] * 31
    return std, {"id": i, "title": title, "deadline": "" if days is None else "2026-12-15", "kind": kind,
                 "authority": authority, "rule": "R13" if authority == "تجاري" else "SOURCE", "source_sector": authority,
                 "owner": owner, "assets": assets, "platform_id": f"AH-{i}", "booklet": booklet, "days": days}


def _dataset():
    rows = [
        _master(1, title="مستودع أ", kind="منافسة", authority="الخدمات اللوجستية", owner="أمانة محافظة الأحساء", days=10, assets="المباني"),
        _master(2, title="شاطئ ب", kind="فرصة ترويجية", authority="السياحة", owner="أمانة محافظة الأحساء", days=None,
                assets="الشواطئ والواجهات", booklet="https://example.test/booklet-2"),
        _master(3, title="مصنع ج", kind="منافسة", authority="صناعي", owner="وزارة الاستثمار", days=45),
        _master(4, title="تجاري د", kind="قيد التحقق", authority="تجاري", owner=UNSPECIFIED_OWNER, days=25, assets="الحدائق"),
        _master(5, title="حديقة هـ", kind="منافسة", authority="السياحة", owner="أمانة محافظة الأحساء", days=3, assets="الحدائق"),
    ]
    return [r[0] for r in rows], [r[1] for r in rows]


SOURCES = [
    {"name": "منصة مختبرة", "org": "جهة", "type": "منصة فرص منظمة", "url": "https://example.test", "enabled": "نعم",
     "coverage": "مكتمل ضمن النطاق المحدد", "health": "سليم"},
]


def _appendix(std_rows, masters, sources=None):
    sources = sources if sources is not None else [
        ["منصة مختبرة", "جهة", "منصة فرص منظمة", "https://example.test", "نعم", "مكتمل ضمن النطاق المحدد", "سليم"]]
    data = da.assemble(header=HEADER, std_rows=std_rows, masters=masters, sources=sources)
    return load_workbook(io.BytesIO(data))


# ----------------------------------------------------------------- structure
def test_sheets_are_the_five_appendix_sheets_and_there_is_no_dashboard():
    wb = _appendix(*_dataset())
    assert wb.sheetnames == SHEETS
    assert all(ws.sheet_state == "visible" for ws in wb.worksheets)
    assert "لوحة البيانات" not in wb.sheetnames and "قوائم" not in wb.sheetnames
    assert not wb.defined_names


def test_every_sheet_is_rtl_without_gridlines_and_frozen_below_the_header():
    wb = _appendix(*_dataset())
    for ws in wb.worksheets:
        assert ws.sheet_view.rightToLeft is True, ws.title
        assert ws.sheet_view.showGridLines is False, ws.title
        assert ws.freeze_panes == "A4", ws.title


def test_header_rows_use_depth_with_white_text_and_body_rows_stay_light():
    wb = _appendix(*_dataset())
    ws = wb["الفرص"]
    header = ws["A3"]
    assert header.fill.fgColor.rgb[-6:] == "124E5C" and header.font.color.rgb[-6:] == "FFFFFF"
    body_colors = {ws.cell(row=r, column=1).fill.fgColor.rgb[-6:] for r in range(4, 4 + 5)}
    assert body_colors <= {"FFFFFF", "F6F3EC"}
    body_font = ws["A4"].font.color.rgb[-6:]
    assert body_font == "124E5C"


def test_opportunity_table_row_count_equals_available_masters_and_32_standard_columns_come_first():
    std_rows, masters = _dataset()
    wb = _appendix(std_rows, masters)
    ws = wb["الفرص"]
    table = ws.tables["tblOpportunities"]
    first, last = table.ref.split(":")
    assert int(re.sub(r"\D", "", last)) - int(re.sub(r"\D", "", first)) == len(masters)
    header = [c.value for c in ws[3]]
    assert header[:32] == HEADER
    assert len(header) == 32 + len(da.EXTRA_COLUMNS)


# ----------------------------------------------------------------- Arabic labels only
def test_no_raw_codes_remain_in_any_appendix_cell():
    wb = _appendix(*_dataset())
    code = re.compile(r"^[A-Z][A-Z0-9_]{3,}$|^[a-z]+(_[a-z]+)+$")
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for value in row:
                if isinstance(value, str):
                    assert not code.match(value.strip()), (ws.title, value)
                    assert not value.startswith(("sector:", "owner:", "asset_type:", "unmapped:")), (ws.title, value)
                    assert value != "None", ws.title


def test_rule_identifiers_keep_their_id_with_an_arabic_label():
    assert da.rule_label("R13").endswith("[R13]") and "كلمات تجارية" in da.rule_label("R13")
    assert da.rule_label("SOURCE") == "القطاع المحدد في المصدر [SOURCE]"
    assert da.rule_label("OWNER-1").startswith("قرار المالك") and da.rule_label("OWNER-1").endswith("[OWNER-1]")


def test_source_codes_map_to_arabic_labels():
    assert da.arabic_coverage("PUBLIC_COVERAGE_LIMITED") == "تغطية عامة محدودة"
    assert da.arabic_coverage("COMPLETE_FOR_DEFINED_SCOPE") == "مكتمل ضمن النطاق المحدد"
    assert da.arabic_health("HEALTHY") == "سليم" and da.arabic_health("WARNING") == "تحذير"
    assert da.arabic_source_type("national_opportunity_platform") == "منصة فرص وطنية"
    assert da.arabic_source_type("") == "" and da.arabic_coverage("") == ""


def test_sources_sheet_holds_exactly_the_rows_it_is_given_in_arabic():
    wb = _appendix(*_dataset(), sources=[["منصة", "جهة", "منصة فرص وطنية", "https://x", "نعم", "تغطية عامة محدودة", "سليم"]])
    ws = wb["المصادر"]
    assert ws.max_row - 3 == 1
    assert ws["F4"].value == "تغطية عامة محدودة" and ws["G4"].value == "سليم"


# ----------------------------------------------------------------- data dictionary and rules sheets
def test_dictionary_lists_every_column_with_coverage_and_the_missing_elements():
    wb = _appendix(*_dataset())
    values = [c.value for c in wb["قاموس البيانات"]["B"]]
    assert "الارتباط الاستراتيجي" in values and "نموذج الشراكة المقترح" in values
    assert "عناصر متوفرة جزئيًا" in values and "تاريخ الإغلاق (آخر موعد للتقديم)" in values


def test_rules_sheet_lists_the_rules_and_the_owner_decisions():
    wb = _appendix(*_dataset())
    labels = [c.value for c in wb["قواعد التصنيف"]["A"]][3:]
    assert any(v.endswith("[R01]") for v in labels) and any(v.endswith("[R13]") for v in labels)
    assert any(v.endswith("[OWNER-1]") for v in labels) and any(v.endswith("[OWNER-5]") for v in labels)


# ----------------------------------------------------------------- endpoint access
def test_anonymous_appendix_request_is_401_on_both_paths():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    assert client.get("/api/export/data-appendix.xlsx").status_code == 401
    assert client.get("/api/export/dashboard.xlsx").status_code == 401


# ----------------------------------------------------------------- owner normalization (display only)
def test_exact_owner_aliases_map_to_the_canonical_name():
    assert canonical_owner_name("أمانة محافظة الأحساء") == "أمانة الأحساء"
    assert canonical_owner_name("أمانة الاحساء") == "أمانة الأحساء"
    assert canonical_owner_name("  أمانة محافظة الأحساء  ") == "أمانة الأحساء"


def test_empty_owner_is_one_unspecified_entity_and_unknown_names_are_kept():
    assert canonical_owner_name(None) == UNSPECIFIED_OWNER
    assert canonical_owner_name("") == UNSPECIFIED_OWNER
    # No fuzzy matching: only the spellings registered in CANONICAL_OWNER_ALIASES are mapped (2026-12-08 the
    # municipality's own spellings were registered, so an unrelated name is still kept exactly as it is).
    assert canonical_owner_name("أمانة الأحساء التجارية") == "أمانة الأحساء التجارية"
    assert canonical_owner_name("وزارة الاستثمار") == "وزارة الاستثمار"


# ----------------------------------------------------------------- sector chart rules (static)
def test_sector_rows_script_never_uses_the_bare_other_label_for_the_bucket():
    script = (ROOT / "app" / "static" / "sector-rows.js").read_text(encoding="utf-8")
    assert '"قطاعات أخرى"' in script
    assert '"أخرى"' not in script
    assert "sector:unclassified" in script and "sector:other" in script  # multi_sector has data: its own bar


# ----------------------------------------------------------------- typography (A3)
def _tokens():
    css = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    return {name: value for name, value in re.findall(r"--(fs-[a-z]+):\s*([0-9.]+)px", css)}


def test_type_scale_matches_the_owner_decision():
    tokens = _tokens()
    assert tokens["fs-display"] == "32" and tokens["fs-title"] == "24" and tokens["fs-lead"] == "20"
    assert tokens["fs-body"] == "16" and tokens["fs-label"] == "16" and tokens["fs-caption"] == "14"
    assert tokens["fs-card"] == "18"   # card titles, visual round 2026-12-14
    assert tokens["fs-nav"] == "17"


def test_nothing_in_the_static_stylesheets_is_smaller_than_14px():
    for css in (ROOT / "app" / "static").glob("*.css"):
        if css.name == "pdf-print.css":
            continue   # the print template has its own 9 pt (12 px) minimum, see tests/test_executive.py
        for match in re.findall(r"font-size:\s*([0-9.]+)px", css.read_text(encoding="utf-8")):
            assert float(match) >= 14, (css.name, match)


def test_arabic_line_height_is_one_point_seven():
    css = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    assert "--lh-body: 1.6" in css and "--lh-body" in css   # Arabic body line-height, visual round 2026-12-14
