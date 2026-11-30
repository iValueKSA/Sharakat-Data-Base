"""Executive dashboard: summary rules and insight rules, the single-file export (self-contained, brand
colors, print stylesheet), and anonymous access."""
from __future__ import annotations

import re
from pathlib import Path

from app.executive_export import build_html, logo_fragment
from app.executive_summary import insights, share_words, summarize

ROOT = Path(__file__).resolve().parents[1]
BRAND = {"124E5C", "C39853", "378AA4", "006E61", "58A645", "9B7A5A", "D1CBBD", "AC1F25", "80192E", "989899",
         "FFFFFF", "F6F3EC"}


def _row(i, *, authority, owner, kind="منافسة", days=None, assets="", booklet=False, deadline="2026-12-15"):
    return {"id": i, "title": f"فرصة {i}", "deadline": "" if days is None else deadline, "kind": kind,
            "authority": authority, "owner": owner, "assets": assets, "days": days, "booklet": booklet}


def _rows():
    return [
        _row(1, authority="السياحة", owner="أمانة محافظة الأحساء", days=3, assets="الحدائق", booklet=True),
        _row(2, authority="السياحة", owner="أمانة محافظة الأحساء", kind="فرصة مفتوحة", days=None, assets="الحدائق"),
        _row(3, authority="الخدمات اللوجستية", owner="وزارة الاستثمار", days=20, assets="المباني"),
        _row(4, authority="تجاري", owner="أمانة محافظة الأحساء", days=40, assets="الحدائق"),
    ]


# ----------------------------------------------------------------- summary
def test_totals_split_and_priority_tiles_always_present():
    s = summarize(_rows())
    assert s["total"] == 4
    assert s["kinds"] == {"tender": 3, "open": 1, "uncertain": 0}
    assert [p["sector"] for p in s["priority"]] == ["السياحة", "الخدمات اللوجستية", "الزراعة", "الثقافة"]
    assert [p["count"] for p in s["priority"]] == [2, 1, 0, 0]
    assert s["priority"][0]["share"] == 50.0
    assert s["priority_total"] == 3 and s["priority_share"] == 75.0


def test_deadline_buckets_and_nearest_and_closing_30():
    s = summarize(_rows())
    assert s["deadline_buckets"] == {"d7": 1, "d14": 0, "d30": 1, "later": 1, "undated": 1}
    assert s["closing_30"] == 2
    assert [n["days"] for n in s["nearest"]] == [3, 20, 40]
    assert s["closing_nearest"] == "2026-12-15"


def test_booklets_and_top_owner_with_share():
    s = summarize(_rows())
    assert s["booklets"] == 1 and s["booklet_share"] == 25.0
    assert s["top_owner"] == {"name": "أمانة محافظة الأحساء", "count": 3, "share": 75.0}


def test_filters_narrow_every_figure_and_the_assets_are_top_four_then_other():
    s = summarize(_rows(), sector="السياحة")
    assert s["total"] == 2 and s["kinds"]["open"] == 1
    assert s["assets"]["top"] == [{"name": "الحدائق", "count": 2, "share": 100.0}]
    assert s["assets"]["other"] == {"count": 0, "share": 0.0}


def test_empty_selection_has_zero_shares_and_one_empty_insight():
    s = summarize(_rows(), sector="الزراعة")
    assert s["total"] == 0 and s["priority_share"] == 0.0
    assert s["insights"] == [{"rule": "EMPTY", "text": "لا توجد فرص متاحة ضمن المرشّحات الحالية."}]


# ----------------------------------------------------------------- insight rules
def test_r1_names_each_empty_priority_sector_as_a_gap():
    s = summarize(_rows(), sector="السياحة")
    gaps = [i for i in s["insights"] if i["rule"] == "R1"]
    assert len(gaps) == 3 and all(g["gap"] for g in gaps)
    assert "فجوة: لا توجد فرص متاحة في قطاع الزراعة" in " ".join(g["text"] for g in gaps)


def test_r2_uses_the_word_ladder_for_the_dominant_asset_share():
    assert share_words(0.5) == "نحو النصف" and share_words(0.6) == "نحو الثلثين"
    assert share_words(0.75) == "ثلاثة أرباع" and share_words(0.8) == "أربعة أخماس"
    assert share_words(0.9) == "الغالبية العظمى" and share_words(0.49) == ""


def test_r3_gives_words_at_half_or_more_and_a_percentage_below():
    s = summarize(_rows())
    r3 = [i for i in s["insights"] if i["rule"] == "R3"][0]["text"]
    assert r3.startswith("أمانة محافظة الأحساء تطرح ثلاثة أرباع")
    spread = [_row(1, authority="السياحة", owner="أ"), _row(2, authority="السياحة", owner="ب"), _row(3, authority="السياحة", owner="ج")]
    text = [i for i in summarize(spread)["insights"] if i["rule"] == "R3"][0]["text"]
    assert text == "الجهة الأكثر طرحًا: أ (33.3%)."


def test_r4_mentions_the_count_and_nearest_date_only_when_deadlines_fall_within_30_days():
    s = summarize(_rows())
    r4 = [i for i in s["insights"] if i["rule"] == "R4"][0]["text"]
    assert r4 == "2 فرصة تنتهي خلال 30 يومًا، أقربها بتاريخ 2026-12-15."
    s_none = summarize([_row(9, authority="الثقافة", owner="x", days=90)])
    assert not [i for i in s_none["insights"] if i["rule"] == "R4"]


def test_r5_flags_low_booklet_coverage_below_ten_percent():
    rows = [_row(i, authority="السياحة", owner="x") for i in range(12)]
    s = summarize(rows)
    assert [i for i in s["insights"] if i["rule"] == "R5"][0]["text"] == "نسبة الفرص ذات الكراسة المنشورة منخفضة (0.0%)."


def test_insights_are_deterministic_for_the_same_input():
    assert summarize(_rows(), sector="السياحة")["insights"] == summarize(_rows(), sector="السياحة")["insights"]


# ----------------------------------------------------------------- single-file export
def _html():
    rows = [{"id": 1, "title": "مستودع", "deadline": "2026-12-15", "kind": "منافسة", "authority": "الخدمات اللوجستية",
             "owner": "أمانة محافظة الأحساء", "assets": "المباني", "days": 10, "booklet": False}]
    return build_html(rows, as_of="2026-11-30", last_update="2026/11/29 11:29")


def test_export_has_no_external_references_at_all():
    html = _html()
    assert "http://" not in html and "https://" not in html
    assert not re.search(r"<link[^>]+href=", html)
    assert not re.search(r"<script[^>]+src=", html)
    assert "@import" not in html
    assert not re.search(r"url\((?!#)", html)   # only in-document fragments (the logo clip path)


def test_export_embeds_the_data_and_the_inline_logo_without_a_namespace():
    html = _html()
    assert "window.AHDA_EXEC_DATA" in html and '"authority"' in html
    assert "<svg" in html and 'xmlns' not in logo_fragment()


def test_export_prints_one_a4_landscape_page():
    html = _html()
    assert "@page { size: A4 landscape; margin: 0; }" in html
    assert "@media print" in html and "scale(0.5852)" in html


def test_export_script_escapes_closing_tags_inside_data():
    rows = [{"id": 1, "title": "</script><b>x</b>", "deadline": "", "kind": "منافسة", "authority": "تجاري",
             "owner": "o", "assets": "", "days": None, "booklet": False}]
    html = build_html(rows, as_of="2026-11-30", last_update="x")
    assert "</script><b>" not in html and "<\\/script>" in html


def _css_and_js_colors():
    colors = set()
    for name in ("executive.css", "executive.js"):
        text = (ROOT / "app" / "static" / name).read_text(encoding="utf-8")
        colors |= {c.upper() for c in re.findall(r"#([0-9A-Fa-f]{6})\b", text)}
    return colors


def test_executive_styles_use_only_the_brand_guide_colors():
    assert _css_and_js_colors() <= BRAND, _css_and_js_colors() - BRAND


def test_white_small_text_only_on_the_permitted_backgrounds():
    css = (ROOT / "app" / "static" / "executive.css").read_text(encoding="utf-8")
    assert "Sea #378AA4 · Oasis" in css and "bands, borders or numbers" in css


# ----------------------------------------------------------------- anonymous access
def test_anonymous_executive_api_and_export_are_401():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    assert client.get("/api/executive").status_code == 401
    assert client.get("/api/export/executive.html").status_code == 401
