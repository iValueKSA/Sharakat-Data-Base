"""Visitor dashboard round: chart slices (grouping rules and totals equal to the KPIs), the public payloads, the counter
wording, the single registration call to action, the zero-source section, and the font-size floor (nothing below 14px)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security, service
from app.models import Base
from app.main import VISITOR_PRIORITY_SECTORS, visitor_slices
from test_visitor_sources_area_new_why import _master, world  # noqa: F401  (shared fixture: temp SQLite, seeded sources)

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"


def _items(counts):
    return [{"key": f"k{index}", "label": f"L{index}", "count": count} for index, count in enumerate(counts)]


# ---- Slice grouping rules --------------------------------------------------------------------------------------------

def test_no_chart_has_more_than_six_slices_and_the_slices_add_up():
    chart = visitor_slices(_items([50, 40, 30, 20, 10, 8, 6, 5, 1, 1, 1, 1]), max_big=5)
    assert len(chart["slices"]) <= 6
    assert sum(slice_["count"] for slice_ in chart["slices"]) == chart["total"] == 173


def test_the_tail_beyond_the_top_slices_is_merged_into_the_combined_slice():
    chart = visitor_slices(_items([50, 40, 30, 20, 10, 8, 6, 5, 1]), max_big=5)
    other = [s for s in chart["slices"] if s["key"] == "other"][0]
    assert other["count"] == 8 + 6 + 5 + 1 and len(other["members"]) == 4
    assert [s["count"] for s in chart["slices"] if s["key"] != "other"] == [50, 40, 30, 20, 10]


def test_a_slice_under_three_percent_is_merged_into_the_combined_slice():
    chart = visitor_slices(_items([100, 100, 2]), max_big=5, min_pct=3.0)     # 2 of 202 = 0.99%
    assert [s["key"] for s in chart["slices"]] == ["k0", "k1", "other"]
    assert chart["slices"][-1]["count"] == 2


def test_sources_pie_has_at_most_three_slices_and_lists_the_rest():
    chart = visitor_slices(_items([540, 83, 20, 15, 8]), max_big=2, other_label="مصادر أخرى")
    assert len(chart["slices"]) == 3
    assert chart["slices"][-1]["label"] == "مصادر أخرى"
    assert [m["count"] for m in chart["slices"][-1]["members"]] == [20, 15, 8]
    assert sum(s["count"] for s in chart["slices"]) == chart["total"] == 666


def test_zero_counts_are_not_slices_and_percentages_are_shown():
    chart = visitor_slices(_items([0, 5]), max_big=5)
    assert [s["count"] for s in chart["slices"]] == [5] and chart["slices"][0]["pct"] == 100.0


# ---- Payloads and KPI totals ---------------------------------------------------------------------------------------

def test_public_sources_payload_fields_are_unchanged(world):   # noqa: F811
    client, _ = world
    body = client.get("/api/visitor/sources").json()
    assert set(body) == {"sources", "with_opportunities", "official_total", "available_total"}
    assert all(set(item) == {"name", "url", "available_count"} for item in body["sources"])


def test_chart_totals_equal_the_kpi_totals(world):   # noqa: F811
    client, factory = world
    with factory() as db:
        _master(db, "V-1", sector="السياحة", opp_type="استثمار", publication="2026-01-01")
        _master(db, "V-2", sector="الزراعة", opp_type="تأجير مؤقت", source_key="furas")
        _master(db, "V-3", sector="التعليم", opp_type=None, source_key="alahsa-opportunities")
        db.commit()
    body = client.get("/api/visitor/overview").json()
    available = body["available"]
    assert available == 3
    for name in ("sector_slices", "type_slices", "deadline_slices", "platform_slices"):
        assert body[name]["total"] == available, name
        assert sum(s["count"] for s in body[name]["slices"]) == available, name
    closing = next((s["count"] for s in body["deadline_slices"]["slices"] if s["key"] == "closing_30"), 0)
    assert body["closing_30"] == closing


def test_teaser_samples_come_from_the_priority_sectors_only(world):   # noqa: F811
    client, factory = world
    with factory() as db:
        _master(db, "T-EDU", sector="التعليم")
        _master(db, "T-TOUR", sector="السياحة")
        _master(db, "T-AGRI", sector="الزراعة")
        _master(db, "T-LOG", sector="الخدمات اللوجستية")
        db.commit()
    teaser = client.get("/api/visitor/overview").json()["teaser"]
    assert len(teaser) == 3
    assert all(item["sector_id"] in VISITOR_PRIORITY_SECTORS for item in teaser)


# ---- Static rules ----------------------------------------------------------------------------------------------------

def test_font_sizes_never_go_below_14px_in_any_stylesheet_or_inline_style():
    for path in list(STATIC.glob("*.css")) + list(STATIC.glob("*.js")) + list(STATIC.glob("*.html")):
        text = path.read_text(encoding="utf-8")
        for value in re.findall(r"font-size:\s*([0-9.]+)px", text):
            assert float(value) >= 14, (path.name, value)


def test_the_counter_says_13_sources_and_never_the_5_of_13_wording():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "مصدراً رسمياً" in html
    assert "من ${voInt(data.official_total)}" not in app_js and "من 13" not in html and "من 13" not in app_js


def test_one_registration_call_to_action_on_the_overview():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    overview = html[html.index('id="visitorOverview"'):html.index('class="vo-block vo-why-staff"')]
    assert overview.count("سجّل كمستثمر") == 1
    assert 'id="voTeaserCta" hidden' in overview
    assert "visitor-cta" not in overview
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert '$("voTeaserCta").hidden = !data.registration_enabled;' in app_js


def test_teaser_cards_use_a_lock_icon_with_an_aria_label_not_repeated_text():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'role="img" aria-label="سجّل لتفاصيل الفرصة"' in app_js
    assert '<span class="vo-tlock" role="img"' in app_js and "سجّل لتفاصيل الفرصة</span>" not in app_js


def test_zero_count_sources_are_one_compact_section_on_the_sources_page():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "مصادر نرصدها باستمرار" in html and "تُضاف فرصها تلقائياً عند نشرها" in html
    assert 'id="vsZeroChips"' in html and "vsZeroChips" in app_js


def test_donuts_are_accessible_and_link_only_where_a_filter_exists():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'role="img" aria-label="${safe(`${title}: الإجمالي' in app_js
    assert '<div class="sr-only"><table>' in app_js
    assert 'TYPE_KEYS.includes(slice.key)' in app_js   # all three type groups link (missing via __none__)
    assert '<details class="vo-members">' in app_js
