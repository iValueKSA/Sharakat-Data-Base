"""Interactive dashboard PDF: summary and insight rules, removal of the executive page, the 401 checks, the
print document (sections, link targets, dark-theme tokens) and, when Chrome is installed, a real PDF render."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from app import executive_pdf
from app.executive_summary import share_words, summarize

ROOT = Path(__file__).resolve().parents[1]
PDF_CSS = (ROOT / "app" / "static" / "pdf-print.css").read_text(encoding="utf-8")


def _row(i, *, authority, owner, kind="منافسة", days=None, assets="", booklet="", url="", reference="", deadline="2026-12-15"):
    return {"id": i, "title": f"فرصة {i}", "deadline": "" if days is None else deadline, "kind": kind,
            "authority": authority, "owner": owner, "assets": assets, "days": days, "booklet": booklet,
            "url": url, "reference": reference}


def _rows():
    return [
        _row(1, authority="السياحة", owner="أمانة محافظة الأحساء", days=3, assets="الحدائق",
             booklet="https://example.test/booklet-1", url="https://example.test/opp-1", reference="R-1"),
        _row(2, authority="السياحة", owner="أمانة محافظة الأحساء", kind="فرصة مفتوحة", days=None, assets="الحدائق",
             url="https://example.test/opp-2"),
        _row(3, authority="الخدمات اللوجستية", owner="وزارة الاستثمار", days=20, assets="المباني"),
        _row(4, authority="تجاري", owner="أمانة محافظة الأحساء", days=40, assets="الحدائق"),
    ]


# ----------------------------------------------------------------- summary and insight rules
def test_totals_split_and_priority_tiles_always_present():
    s = summarize(_rows())
    assert s["total"] == 4 and s["kinds"] == {"tender": 3, "open": 1, "uncertain": 0}
    assert [p["sector"] for p in s["priority"]] == ["السياحة", "الخدمات اللوجستية", "الزراعة", "الثقافة"]
    assert [p["count"] for p in s["priority"]] == [2, 1, 0, 0]


def test_deadline_buckets_closing_and_booklets():
    s = summarize(_rows())
    assert s["deadline_buckets"] == {"d7": 1, "d14": 0, "d30": 1, "later": 1, "undated": 1}
    assert s["closing_30"] == 2 and s["booklets"] == 1 and s["booklet_share"] == 25.0


def test_r1_names_each_empty_priority_sector_as_a_gap():
    gaps = [i for i in summarize(_rows(), sector="السياحة")["insights"] if i["rule"] == "R1"]
    assert len(gaps) == 3 and all(g["gap"] for g in gaps)


def test_r2_ladder_and_r3_words_or_percentage():
    assert share_words(0.5) == "نحو النصف" and share_words(0.75) == "ثلاثة أرباع" and share_words(0.49) == ""
    spread = [_row(1, authority="السياحة", owner="أ"), _row(2, authority="السياحة", owner="ب"), _row(3, authority="السياحة", owner="ج")]
    assert [i for i in summarize(spread)["insights"] if i["rule"] == "R3"][0]["text"] == "الجهة الأكثر طرحًا: أ (33.3%)."


def test_r4_only_when_a_deadline_falls_within_30_days():
    r4 = [i for i in summarize(_rows())["insights"] if i["rule"] == "R4"][0]["text"]
    assert r4 == "2 فرصة تنتهي خلال 30 يومًا، أقربها بتاريخ 2026-12-15."
    assert not [i for i in summarize([_row(9, authority="الثقافة", owner="x", days=90)])["insights"] if i["rule"] == "R4"]


def test_summary_is_deterministic():
    assert summarize(_rows(), sector="السياحة") == summarize(_rows(), sector="السياحة")


# ----------------------------------------------------------------- removal of the executive page
def test_the_executive_page_and_its_menu_item_are_removed():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-view="executive"' not in html and 'id="view-executive"' not in html
    assert "executive.js" not in html and "executive.css" not in html
    assert "تنزيل اللوحة (HTML تفاعلي)" not in html
    assert not (ROOT / "app" / "static" / "executive.js").exists()
    assert not (ROOT / "app" / "executive_export.py").exists()


def test_old_executive_links_redirect_to_the_overview():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'executive: ["overview"]' in js
    assert 'if (initialView === "executive") history.replaceState' in js and '?view=overview' in js


def test_the_html_export_endpoint_is_removed():
    from app.main import app
    paths = {getattr(r, "path", "") for r in app.routes}
    assert "/api/export/executive.html" not in paths
    assert "/api/export/executive.pdf" in paths and "/api/export/executive-print.html" in paths


# ----------------------------------------------------------------- anonymous access
def test_anonymous_pdf_and_print_view_are_401():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    assert client.get("/api/export/executive.pdf").status_code == 401
    assert client.get("/api/export/executive-print.html").status_code == 401
    assert client.get("/api/executive").status_code == 401


# ----------------------------------------------------------------- the print document
def _document():
    logo = executive_pdf.logo_inline()
    return executive_pdf.build_html(_rows(), as_of="2026-11-30", last_update="2026/11/29 11:29", logo=logo)


def test_sections_exist_in_the_expected_order():
    html = _document()
    ids = re.findall(r'<section class="page[^"]*" id="([^"]+)"', html)
    assert ids == ["dashboard", "sector-tourism", "sector-logistics", "sector-agriculture", "sector-culture",
                   "closing-30", "booklets", "open"]


def test_every_internal_link_has_a_target_and_external_links_are_https():
    html = _document()
    ids = set(re.findall(r'\sid="([^"]+)"', html))
    targets = re.findall(r'href="#([^"]+)"', html)
    assert targets, "the document has internal links"
    missing = [t for t in targets if t not in ids]
    assert not missing, missing
    external = re.findall(r'href="([^"]+)"', html)
    external = [u for u in external if not u.startswith("#")]
    assert external and all(u.startswith("https://") for u in external)


def test_numbers_in_the_document_come_from_the_summary_function():
    html = _document()
    s = summarize(_rows())
    assert f'<b>{s["total"]:,}</b>' in html
    assert f'<b>{s["closing_30"]:,}</b>' in html or f">{s['closing_30']:,}<" in html
    assert f'{s["priority"][0]["count"]:,}' in html


def test_the_gap_message_is_shown_for_an_empty_priority_sector():
    html = _document()
    assert "فجوة: لا توجد فرص متاحة" in html


def test_document_has_no_external_stylesheet_or_script_and_no_forms_or_javascript():
    html = _document()
    assert not re.search(r'<link[^>]+href=', html)
    assert not re.search(r'<script', html)
    assert "<form" not in html and "<input" not in html


def test_the_print_template_has_a_page_number_margin_box_and_a4_landscape():
    assert "@page {" in PDF_CSS and "size: A4 landscape" in PDF_CSS
    assert "counter(page)" in PDF_CSS and "counter(pages)" in PDF_CSS


# ----------------------------------------------------------------- dark theme (print tokens)
def test_print_colors_are_the_platform_dark_tokens_and_brand_accents():
    assert "#07080d" in PDF_CSS and "#0b0d15" in PDF_CSS and "#161a2b" in PDF_CSS
    assert "print-color-adjust: exact" in PDF_CSS
    for accent in ("#124E5C", "#C39853", "#378AA4", "#006E61", "#58A645", "#9B7A5A", "#AC1F25"):
        assert accent in PDF_CSS, accent


def test_print_text_is_at_least_nine_points():
    sizes = [float(v) for v in re.findall(r"font-size:\s*([0-9.]+)px", PDF_CSS)]
    assert sizes and min(sizes) >= 12   # 9 pt = 12 px


def test_page_one_uses_fixed_rows_that_fit_the_usable_height():
    rows = re.search(r"grid-template-rows:\s*([0-9px\s]+);", PDF_CSS).group(1).split()
    heights = [int(h.rstrip("px")) for h in rows]
    gaps = 5 * 8
    assert sum(heights) + gaps <= 718   # 190 mm usable height in px


# ----------------------------------------------------------------- a real PDF, when Chrome is installed
@pytest.mark.skipif(executive_pdf.chrome_path() is None, reason="no Chrome or Chromium on this machine")
def test_chrome_renders_a_pdf_with_the_expected_pages_and_links(tmp_path):
    pdf = executive_pdf.render_pdf(_document())
    assert pdf.startswith(b"%PDF")
    pages = len(re.findall(rb"/Type\s*/Page[^s]", pdf))
    assert pages >= 8                       # dashboard + four sectors + 30-day + booklets + open (plus overflow pages)
    assert b"/URI" in pdf                   # external links survive printing
    assert b"/Dest" in pdf                  # internal links survive printing


def test_chrome_is_reported_unavailable_when_no_binary_exists(monkeypatch):
    monkeypatch.setattr(executive_pdf, "chrome_path", lambda: None)
    with pytest.raises(executive_pdf.ChromeUnavailable):
        executive_pdf.render_pdf("<html></html>")
