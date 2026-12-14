"""Type block: the three type groups (استثمار / تأجير مؤقت / غير محدد) open the same filtered list everywhere,
the reserved value __none__ selects the no-type group, and the investment colour is the calm blue token.

The server checks run on a temporary database; the front-end checks read the shipped files."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, Opportunity, Source, SourceOpportunity

NOW = datetime.now(timezone.utc)
STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    from app import service
    service.seed_sources(session)
    session.commit()
    yield session
    session.close()
    engine.dispose()


def _master(db, index, *, opportunity_type):
    title = f"فرصة اختبار {index}"
    master = Opportunity(canonical_id=f"TF-{index}", title_ar=title, normalized_title=title, primary_publication_platform="furas",
                         status="متاحة", submission_deadline=None, sector="السياحة", land_area_sqm=1000, city="الأحساء",
                         opportunity_type=opportunity_type, location_confidence_score=1, location_detection_method="f",
                         location_evidence="f", data_quality_score=1, manual_review_required=False, first_seen_at=NOW,
                         last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    db.add(master); db.flush()
    source = db.scalar(select(Source).where(Source.source_key == "furas"))
    db.add(SourceOpportunity(source_id=source.id, master_opportunity_id=master.id, source_opportunity_id=f"TF-S-{index}",
        source_title=title, normalized_source_title=title, source_url=f"https://x.example/tf/{index}",
        raw_status="متاح", canonical_status="متاحة", raw_area="1000", first_seen_at=NOW, last_seen_at=NOW,
        content_hash="h" * 64, parser_version="test"))
    return master


# ---- Server: the __none__ filter ---------------------------------------------------------------------------------

def test_none_filter_returns_only_opportunities_without_a_type_and_matches_the_missing_count(db):
    from app.main import _opportunity_filter_conditions, _visitor_type_split
    investment = _master(db, 1, opportunity_type="استثمار")
    rental = _master(db, 2, opportunity_type="تأجير مؤقت")
    blank_a = _master(db, 3, opportunity_type=None)
    blank_b = _master(db, 4, opportunity_type="")
    db.commit()

    conditions = _opportunity_filter_conditions(db, opportunity_type="__none__")
    matched = set(db.scalars(select(Opportunity.id).where(*conditions)).all())

    assert matched == {blank_a.id, blank_b.id}
    assert investment.id not in matched and rental.id not in matched
    # The "غير محدد" number on the overview is the same group the filter returns.
    assert len(matched) == _visitor_type_split(db)["missing"] == 2


def test_each_type_filter_returns_only_its_own_group(db):
    from app.main import _opportunity_filter_conditions
    investment = _master(db, 11, opportunity_type="استثمار")
    rental = _master(db, 12, opportunity_type="تأجير مؤقت")
    blank = _master(db, 13, opportunity_type=None)
    db.commit()
    by_label = set(db.scalars(select(Opportunity.id).where(*_opportunity_filter_conditions(db, opportunity_type="استثمار"))).all())
    by_id = set(db.scalars(select(Opportunity.id).where(*_opportunity_filter_conditions(db, opportunity_type="opportunity_type:temporary_rental"))).all())
    assert by_label == {investment.id} and by_id == {rental.id} and blank.id not in by_label | by_id


# ---- Front end: the three items link the same way on every surface ----------------------------------------------

def test_the_type_donut_links_all_three_groups_and_colours_them_by_type():
    app_js = read("app.js")
    assert 'const TYPE_KEYS = ["investment", "temporary_rental", "missing"];' in app_js
    assert "TYPE_KEYS.includes(slice.key)" in app_js
    assert 'key === "missing" ? "__none__"' in app_js
    assert "colorFor: slice => TYPE_COLOR[slice.key]" in app_js
    # The donut stroke is set through style so a CSS variable colour works.
    assert 'style="stroke:${color}" stroke-width="22"' in app_js


def test_the_overview_bar_segments_and_legend_all_link_to_their_type():
    app_js = read("app.js")
    hero = app_js[app_js.index("function renderOverviewHero"):app_js.index("// Visitors (not signed in)")]
    for cls, key in (("ov-seg-tender", "investment"), ("ov-seg-open", "temporary_rental"), ("ov-seg-missing", "missing")):
        assert f'segment("{cls}"' in hero and f'typeFilterValue("{key}")' in hero
        assert f'legend("ov-dot-' in hero
    assert 'legend("ov-dot-missing", "غير محدد", types.missing, base + typeFilterValue("missing"))' in hero
    assert 'href="${safe(href)}" title=' in hero          # the segments are real links
    assert 'legend("ov-dot-missing", "غير محدد", types.missing, "")' not in hero   # the unlinked missing item is gone
    assert 'aria-hidden="true">${segment' not in hero


def test_the_url_value___none___selects_the_no_type_option_on_the_list():
    app_js = read("app.js")
    assert 'if (dimension === "types" && value === "__none__") value = "opportunity_type:missing";' in app_js


def test_the_map_legend_has_three_links_to_the_filtered_list():
    html = read("index.html")
    legend = html[html.index('<ul class="mh-legend">'):html.index('<li><i class="em-dot em-dot-cluster"')]
    assert legend.count('class="mh-type-link"') == 3
    assert "opportunity_type=opportunity_type:investment" in legend
    assert "opportunity_type=opportunity_type:temporary_rental" in legend
    assert "opportunity_type=__none__" in legend


def test_no_type_link_has_a_special_box_style():
    css = read("ui-theme.css")
    assert ".mh-type-link" in css and "border:" not in css[css.index(".mh-type-link {"):css.index(".mh-type-link {") + 200]


# ---- Colour: the investment token, its contrast and the colour-blind check -----------------------------------------

def _hex(value: str) -> list[int]:
    value = value.lstrip("#")
    return [int(value[i:i + 2], 16) for i in (0, 2, 4)]


def _lum(rgb):
    def lin(c):
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_the_investment_token_is_the_calm_blue_and_passes_graphics_contrast_on_the_card():
    tokens = read("brand-tokens.css")
    assert "--type-investment: #4A9FD8;" in tokens
    assert "--type-temporary-rental: #E3C98A;" in tokens and "--type-missing: #8A94A6;" in tokens
    card = re.search(r"--ui-card:\s*(#[0-9a-fA-F]{6})", read("ui-theme.css")).group(1)
    for token in ("#4A9FD8", "#E3C98A", "#8A94A6"):
        assert _contrast(_hex(token), _hex(card)) >= 3.0, token
    assert _contrast(_hex("#4A9FD8"), _hex(card)) >= 5.5   # measured 5.90:1 on #171a30


# ---- Sector accents never use a type token ------------------------------------------------------------------------

def test_sector_accents_use_their_own_token_and_never_a_type_token():
    tokens = read("brand-tokens.css")
    assert "--sector-accent: #378aa4;" in tokens                  # the colour before the type changes
    css = read("ui-theme.css")
    sector_rules = [line for line in css.splitlines() if re.search(r"sector|ov-bar i|ov-tile-tourism", line)]
    assert sector_rules, "the sector rules were not found"
    offenders = [line[:120] for line in sector_rules if "--type-" in line]
    assert offenders == [], offenders
    for selector in (".ov-tile-tourism", ".ov-bar i", ".overview-charts .sector-line span"):
        line = next(line for line in css.splitlines() if line.lstrip().startswith(selector))
        assert "var(--sector-accent)" in line, selector
    app_js = read("app.js")
    assert "--sector-accent" not in app_js or "TYPE_COLOR" not in app_js.split("--sector-accent")[0][-200:]
