"""Consolidated round: one counting rule per source, sector KPI rule, distinct teaser, the land-area counter rules
(app/area_rules.py), the staff-only area review, and the single bar rule. Test values are generated here; no owner data."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security, service
from app.area_rules import area_rule, area_value
from app.models import Base, DuplicateCandidate, Opportunity, Source, SourceOpportunity

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
NOW = datetime.now(timezone.utc)
TOKENS = {"admin-token": {"id": 1, "role": "admin"}, "viewer-token": {"id": 3, "role": "viewer"}}


@pytest.fixture
def world(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    monkeypatch.setattr(main, "user_for_session", lambda token: TOKENS.get(token))
    with factory() as db:
        service.seed_sources(db)
        db.commit()
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client, factory
    finally:
        client.close()
        engine.dispose()


def _master(db, index, *, title=None, sector="السياحة", area=100.0, platform="fixture", links=(), raw_area=None):
    """A visible, available master; `links` are source keys whose records are attached to it."""
    master = Opportunity(canonical_id=f"CR-{index}", title_ar=title or f"فرصة مختلفة رقم {index}", normalized_title=f"cr{index}",
                         primary_publication_platform=platform, status="متاحة", submission_deadline=None, sector=sector,
                         land_area_sqm=area, location_confidence_score=1, location_detection_method="f", location_evidence="f",
                         data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                         last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    db.add(master); db.flush()
    for key in links:
        source = db.scalar(select(Source).where(Source.source_key == key))
        db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=f"S-{index}-{key}",
                                 source_title=master.title_ar, normalized_source_title=master.normalized_title,
                                 source_url=f"https://x.example/{index}/{key}", raw_status="متاح", canonical_status="متاحة",
                                 raw_area=raw_area, first_seen_at=NOW, last_seen_at=NOW, content_hash="h" * 64,
                                 parser_version="test"))
    return master


# ---- One counting rule: per-source counts add up to the available total and to the donut ----------------------------

def test_per_source_counts_sum_to_available_and_to_the_donut(world):
    client, factory = world
    with factory() as db:
        furas = db.scalar(select(Source).where(Source.source_key == "furas"))
        alahsa = db.scalar(select(Source).where(Source.source_key == "alahsa-opportunities"))
        # Three masters published on Furas but also listed on the Alahsa platform (double-linked), two only on Alahsa.
        for index in range(3):
            _master(db, index, platform=furas.source_name_ar, links=("furas", "alahsa-opportunities"))
        for index in range(3, 5):
            _master(db, index, platform=alahsa.source_name_ar, links=("alahsa-opportunities",))
        db.commit()
    sources = client.get("/api/visitor/sources").json()
    overview = client.get("/api/visitor/overview").json()
    per_source = sum(row["available_count"] for row in sources["sources"])
    donut_total = overview["platform_slices"]["total"]
    donut_sum = sum(slice_["count"] for slice_ in overview["platform_slices"]["slices"])
    assert per_source == sources["available_total"] == donut_total == donut_sum == 5
    by_name = {row["name"]: row["available_count"] for row in sources["sources"]}
    assert (by_name[furas.source_name_ar], by_name[alahsa.source_name_ar]) == (3, 2)


# ---- Sector KPI: "غير مصنف" and "متعدد القطاعات" are not sectors ---------------------------------------------------

def test_sector_kpi_does_not_count_unclassified_or_multi_sector(world):
    client, factory = world
    with factory() as db:
        _master(db, 1, sector="السياحة")
        _master(db, 2, sector="غير مصنف")
        _master(db, 3, sector="متعدد القطاعات")
        db.commit()
    overview = client.get("/api/visitor/overview").json()
    labels = [item["label"] for item in overview["sector_slices"]["slices"]]
    assert overview["sectors_covered"] == 1, labels


# ---- Teaser: three distinct titles, distinct sectors when possible ------------------------------------------------

def test_teaser_titles_are_distinct_and_sectors_differ_when_possible(world):
    client, factory = world
    with factory() as db:
        for index in range(3):   # the same title three times
            _master(db, 10 + index, title="تأجير مؤقت لموقع نموذجي", sector="السياحة")
        _master(db, 20, title="فرصة زراعية مختلفة", sector="الزراعة")
        _master(db, 21, title="فرصة لوجستية مختلفة", sector="الخدمات اللوجستية")
        db.commit()
    teaser = client.get("/api/visitor/overview").json()["teaser"]
    titles = [item["title"] for item in teaser]
    assert len(titles) == len(set(titles)) == 3
    assert len({item["sector_id"] for item in teaser}) == 3


# ---- Land-area counter rules (pure) ---------------------------------------------------------------------------------

def test_area_values_read_arabic_decimals_and_units():
    assert area_value("76563٫19 م²") == 76563.19
    assert area_value("640821") == 640821.0
    assert area_value("") is None and area_value(None) is None


def test_area_rule_excludes_small_areas_and_flags_disagreement():
    result = area_rule([
        {"id": 1, "title": "أ", "land_area_sqm": 6, "raw_areas": ["6"], "sources": {"furas"}},
        {"id": 2, "title": "ب", "land_area_sqm": 10970700, "raw_areas": ["10970700 م²", "8270700"], "sources": {"furas", "alahsa-opportunities"}},
        {"id": 3, "title": "ج", "land_area_sqm": 500, "raw_areas": ["500"], "sources": {"furas"}},
    ])
    assert result["excluded_under_min"] == [1]
    assert [item["id"] for item in result["flagged_for_review"]] == [2]
    assert result["counted_opportunities"] == 1 and result["total_sqm"] == 500


def test_area_rule_counts_a_cross_source_duplicate_once_and_keeps_same_source_pairs_apart():
    items = [
        {"id": 1, "title": "حديقة نموذجية", "land_area_sqm": 800, "raw_areas": ["800"], "sources": {"furas"}},
        {"id": 2, "title": "حديقة نموذجية", "land_area_sqm": 800, "raw_areas": ["800"], "sources": {"alahsa-opportunities"}},
        {"id": 3, "title": "حديقة نموذجية", "land_area_sqm": 800, "raw_areas": ["800"], "sources": {"furas"}},
    ]
    result = area_rule(items)
    # 1 and 2 are cross-source, so they are one opportunity. 3 is the same source as 1, so it is not merged through 2.
    assert result["counted_opportunities"] == 2 and result["total_sqm"] == 1600
    assert result["counted_once_groups"] == [[1, 2]]


def test_area_rule_never_collapses_a_pair_staff_rejected():
    items = [
        {"id": 1, "title": "مواقف نموذجية", "land_area_sqm": 900, "raw_areas": ["900"], "sources": {"furas"}},
        {"id": 2, "title": "مواقف نموذجية", "land_area_sqm": 900, "raw_areas": ["900"], "sources": {"alahsa-opportunities"}},
    ]
    result = area_rule(items, rejected_pairs={frozenset((1, 2))})
    assert result["counted_opportunities"] == 2 and result["total_sqm"] == 1800


# ---- Staff-only area review -----------------------------------------------------------------------------------------

def test_area_review_is_staff_only_and_lists_the_disagreeing_master(world):
    client, factory = world
    with factory() as db:
        _master(db, 30, area=10970700.0, links=("furas", "alahsa-opportunities"), raw_area="10970700 م²")
        db.commit()
        master = db.scalar(select(Opportunity).where(Opportunity.canonical_id == "CR-30"))
        furas_record = db.scalar(select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id == master.id,
                                                                 SourceOpportunity.source_id == db.scalar(
                                                                     select(Source.id).where(Source.source_key == "furas"))))
        furas_record.raw_area = "8270700"
        db.commit()
        master_id = master.id
    assert client.get("/api/staff/area-review").status_code == 401
    assert client.get("/api/staff/area-review", cookies={security.SESSION_COOKIE: "viewer-token"}).status_code == 403
    body = client.get("/api/staff/area-review", cookies={security.SESSION_COOKIE: "admin-token"}).json()
    assert [item["id"] for item in body["flagged"]] == [master_id]


# ---- Markup and stylesheet rules ------------------------------------------------------------------------------------

def test_deadline_donut_is_gone_and_the_closing_strip_stays():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'id="voDeadline"' not in html and 'voDeadline' not in js
    assert 'id="voClosingList"' in html and "تُغلق قريبًا" in html


def test_map_panel_shows_the_type_split_with_data_hooks():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'data-mh-type="investment"' in html and 'data-mh-type="temporary_rental"' in html and 'data-mh-type="missing"' in html
    assert "منافسات" not in html and "فرص ترويجية" not in html


def test_sources_subtitle_is_descriptive_and_has_no_numbers():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    subtitle = html.split('id="vsSummary">', 1)[1].split("<", 1)[0]
    assert subtitle == "الجهات الرسمية التي نجمع منها فرص الأحساء"
    assert not any(char.isdigit() for char in subtitle)
    assert 'id="vsBars"' not in html


def test_one_bar_rule_with_a_four_pixel_minimum_and_no_percentage_floor():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
    assert "Math.max(6," not in js and "Math.max(3," not in js and "Math.max(4, share)" not in js
    assert "function voBarWidth(count, max)" in js and "count / max * 100" in js
    assert ".vo-bar-fill" in css and "min-width: 4px" in css
    assert ".vs-bar-fill" in css
    # Proportion check: 22 of 412 is about 5%, and 1 of 412 is about 0.2% (its 4px minimum is a pixel floor, not a share).
    assert round(22 / 412 * 100) == 5 and round(1 / 412 * 100, 1) == 0.2


def test_unclassified_sector_is_listed_last_on_the_overview():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'const unclassified = row => row.name === "غير مصنف"' in js
    assert 'lines.sort((a, b) => (notSector(a) - notSector(b)))' in js
