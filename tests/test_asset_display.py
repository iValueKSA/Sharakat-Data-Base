"""Display rules for asset types: the source value "أخرى" joins the grouped row "أنواع أخرى" (always last),
"الاراضي" is shown as "الأراضي", and the total never changes. Stored data is not touched."""
from __future__ import annotations

from pathlib import Path

from app.asset_display import GROUP_LABEL, asset_chart_rows, display_asset_label
from app.executive_summary import summarize

ROOT = Path(__file__).resolve().parents[1]

# The live counts from the data appendix (before the change): العربات 325, الحدائق 27, أخرى 10, الاراضي 9,
# الشواطئ والواجهات 6, الساحات الميادين 3, الطرق والارصفة 2, المباني 1 (غير محدد 106 is not an asset row).
LIVE_PAIRS = [("العربات المتنقلة", 325), ("الحدائق", 27), ("أخرى", 10), ("الاراضي", 9),
              ("الشواطئ والواجهات", 6), ("الساحات الميادين", 3), ("الطرق والارصفة", 2), ("المباني", 1)]


def test_spelling_is_fixed_at_the_display_layer_only():
    assert display_asset_label("الاراضي") == "الأراضي"
    assert display_asset_label("الحدائق") == "الحدائق"


def test_source_other_is_merged_into_the_grouped_row_and_the_group_is_last():
    named, grouped = asset_chart_rows(LIVE_PAIRS)
    assert [n["name"] for n in named] == ["العربات المتنقلة", "الحدائق", "الأراضي", "الشواطئ والواجهات"]
    assert grouped == 3 + 2 + 1 + 10          # ساحات + طرق + مباني + أخرى
    assert all(n["name"] != "أخرى" for n in named)


def test_group_is_not_reordered_when_it_is_larger_than_named_rows():
    named, grouped = asset_chart_rows([("أخرى", 50), ("الحدائق", 5)])
    assert [(n["name"], n["count"]) for n in named] == [("الحدائق", 5)] and grouped == 50


def test_total_is_unchanged_before_and_after_the_grouping():
    named, grouped = asset_chart_rows(LIVE_PAIRS)
    assert sum(n["count"] for n in named) + grouped == sum(c for _l, c in LIVE_PAIRS) == 383


def test_summary_engine_uses_the_same_rule_for_the_api_and_the_pdf():
    rows = [{"id": i, "title": f"t{i}", "deadline": "", "kind": "منافسة", "authority": "السياحة", "owner": "أ",
             "assets": label, "days": None, "booklet": "", "url": "", "reference": ""}
            for i, (label, count) in enumerate(LIVE_PAIRS) for _ in range(count)]
    s = summarize(rows)
    names = [a["name"] for a in s["assets"]["top"]]
    assert "أخرى" not in names and "الأراضي" in names
    assert s["assets"]["other"]["count"] == 16          # ساحات 3 + طرق 2 + مباني 1 + أخرى 10
    assert sum(a["count"] for a in s["assets"]["top"]) + s["assets"]["other"]["count"] == 383


def test_overview_chart_script_has_the_asset_rule_and_the_group_label():
    js = (ROOT / "app" / "static" / "data-dashboard.js").read_text(encoding="utf-8")
    assert '"أنواع الأصول"' in js and f'name: "{GROUP_LABEL}"' in js
    assert 'row.name === "أخرى"' in js
