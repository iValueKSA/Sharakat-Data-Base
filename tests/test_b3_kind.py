"""Round B-3: opportunity kind rule (Python and SQL forms agree), uncertain never open, filters, analysis booklet."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.archive_rule import archive_condition
from app.availability import available_condition
from app.models import Base, Opportunity, Source, SourceOpportunity
from app.opportunity_kind import KINDS, OPEN, TENDER, UNCERTAIN, kind_condition, kind_for
from app.status_lifecycle import local_today

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=timezone.utc)
TODAY = local_today()
FUTURE = (TODAY + timedelta(days=20)).isoformat()

# key: (status, deadline, source keys) -- expectations follow the B-4 per-source rule
MASTERS = {
    "furas_no_deadline": ("متاحة", None, ["furas"]),                 # tender source: always a tender
    "invest_open": ("متاحة", None, ["invest-saudi"]),                # promotion, no deadline, not closed -> open
    "invest_unknown": ("غير محددة", None, ["invest-saudi"]),         # promotion, unknown status (not closed) -> open
    "invest_closed": ("ملغاة", None, ["invest-saudi"]),              # promotion but explicitly cancelled -> uncertain
    "ahda_unknown": ("غير محددة", None, ["ahda"]),                   # promotion, unknown status -> open
    "kfu_uncertain": ("حالة غير معروفة", None, ["kfu"]),             # Master 326 shape: tender, shown as unverified
    "alahsa_tender": ("متاحة", FUTURE, ["alahsa-opportunities"]),    # tender with a deadline
    "promotion_dated": ("متاحة", FUTURE, ["invest-saudi"]),          # promotion record with a deadline -> tender
    "mixed_tender_wins": ("متاحة", None, ["ahda", "furas"]),         # mixed tender + promotion -> tender
    "unlisted_source": ("متاحة", None, ["unlisted-portal"]),         # unclassified source -> uncertain
    "no_source": ("متاحة", None, []),                                # no linked source -> uncertain
}
# Closed fixtures are outside the available set (archive rule); their kind is still checked by the rule.
# UNKNOWN status is not available (owner decision 2026-12-03): kfu_uncertain goes to the admin review list instead.
AVAILABLE_KEYS = [key for key, (status, _d, _s) in MASTERS.items()
                  if status not in ("ملغاة", "منتهية", "تمت الترسية", "حالة غير معروفة")]
EXPECTED = {
    "furas_no_deadline": TENDER, "invest_open": OPEN, "invest_unknown": OPEN, "invest_closed": UNCERTAIN,
    "ahda_unknown": OPEN, "kfu_uncertain": TENDER, "alahsa_tender": TENDER, "promotion_dated": TENDER,
    "mixed_tender_wins": TENDER, "unlisted_source": UNCERTAIN, "no_source": UNCERTAIN,
}
SOURCE_TYPES = {
    "furas": "structured_opportunity_platform",
    "invest-saudi": "national_opportunity_platform",
    "kfu": "announcement_driven_local_source",
    "ahda": "unstructured_opportunity_publisher",
    "alahsa-opportunities": "local_opportunity_platform",
    "unlisted-portal": "unstructured_opportunity_publisher",
}


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    with factory.begin() as session:
        sources = {}
        for key, stype in SOURCE_TYPES.items():
            source = Source(source_key=key, source_name_ar=key, organization_name=key, base_url=f"https://{key}.test",
                            opportunities_url=f"https://{key}.test/o", source_type=stype, enabled=True)
            session.add(source); session.flush(); sources[key] = source.id
        ids = {}
        for index, (key, (status, deadline, source_keys)) in enumerate(MASTERS.items()):
            row = Opportunity(canonical_id=f"KIND-{key}", title_ar=f"فرصة {key}", normalized_title=key,
                              primary_publication_platform="fixture", status=status, submission_deadline=deadline,
                              location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                              data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                              last_updated_at=NOW, created_at=NOW, updated_at=NOW)
            session.add(row); session.flush(); ids[key] = row.id
            for source_key in source_keys:
                session.add(SourceOpportunity(
                    source_id=sources[source_key], master_opportunity_id=row.id, source_opportunity_id=f"{key}-{source_key}",
                    source_title=row.title_ar, normalized_source_title=key, source_url="https://x.test/1", raw_dates={},
                    raw_data_json={}, standardized_data_json={}, first_seen_at=NOW, last_seen_at=NOW,
                    content_hash="0" * 64, parser_version="fixture"))
    return factory


@contextmanager
def _client():
    client = TestClient(main.app)
    try:
        yield client
    finally:
        client.close()


def _python_kind(key):
    status, deadline, source_keys = MASTERS[key]
    return kind_for(deadline, status, source_keys)


# ------------------------------------------------------------------ the rule (per-source configuration)
@pytest.mark.parametrize("key", sorted(MASTERS))
def test_python_rule_matches_the_documented_expectation(key):
    assert _python_kind(key) == EXPECTED[key], key


def test_per_source_configuration_is_explicit():
    from app.opportunity_kind import SOURCE_KIND_CONFIG, TENDER_SOURCES, PROMOTION_SOURCES
    # The two new online tender sources (ZATCA Elan, Umm Al-Qura watchlist) are tenders, not promotions.
    assert set(TENDER_SOURCES) == {"furas", "alahsa-opportunities", "kfu", "zatca-elan", "umm-al-qura-watchlist"}
    assert set(PROMOTION_SOURCES) == {"invest-saudi", "ahda"}
    assert SOURCE_KIND_CONFIG == {"furas": "tender", "alahsa-opportunities": "tender", "kfu": "tender",
                                  "zatca-elan": "tender", "umm-al-qura-watchlist": "tender",
                                  "invest-saudi": "promotion", "ahda": "promotion"}


def test_a_tender_source_is_never_labelled_open():
    for status in ("متاحة", "غير محددة", "حالة غير معروفة", "ملغاة", None):
        for deadline in (None, "2026-12-20"):
            for key in ("furas", "alahsa-opportunities", "kfu"):
                assert kind_for(deadline, status, [key]) == TENDER, (key, status, deadline)


def test_a_mixed_source_master_is_a_tender():
    assert kind_for(None, "متاحة", ["invest-saudi", "furas"]) == TENDER
    assert kind_for(None, "متاحة", ["ahda", "kfu"]) == TENDER


def test_an_unclassified_source_is_uncertain_until_configured():
    assert kind_for(None, "متاحة", ["unlisted-portal"]) == UNCERTAIN
    assert kind_for(None, "متاحة", ["invest-saudi", "unlisted-portal"]) == UNCERTAIN
    assert kind_for(None, "متاحة", []) == UNCERTAIN


def test_closed_promotion_record_is_not_open():
    for status in ("ملغاة", "منتهية", "تمت الترسية"):
        assert kind_for(None, status, ["invest-saudi"]) == UNCERTAIN, status


# ------------------------------------------------------------------ SQL form agrees with Python form
def test_sql_and_python_forms_agree_and_counts_sum_to_available(db):
    with db() as session:
        visible = [Opportunity.merged_into_id.is_(None), available_condition()]
        counts = {}
        for kind in KINDS:
            counts[kind] = session.scalar(select(func.count(Opportunity.id)).where(
                *visible, kind_condition(kind, Opportunity, SourceOpportunity, Source))) or 0
        total = session.scalar(select(func.count(Opportunity.id)).where(*visible))
        ids_by_kind = {kind: set(session.scalars(select(Opportunity.canonical_id).where(
            *visible, kind_condition(kind, Opportunity, SourceOpportunity, Source))).all()) for kind in KINDS}
    assert sum(counts.values()) == total == len(AVAILABLE_KEYS)
    for key in AVAILABLE_KEYS:
        expected = EXPECTED[key]
        assert f"KIND-{key}" in ids_by_kind[expected], key
        for other in KINDS:
            if other != expected:
                assert f"KIND-{key}" not in ids_by_kind[other], (key, other)


# ------------------------------------------------------------------ API: filter, badge, consistency
def test_list_filter_by_kind_and_card_badges(db):
    with _client() as client:
        for kind in KINDS:
            body = client.get("/api/opportunities", params={"kind": kind, "limit": 200}).json()
            titles = {item["title"] for item in body["items"]}
            assert titles == {f"فرصة {k}" for k in AVAILABLE_KEYS if EXPECTED[k] == kind}, kind
            assert all(item["kind"] == kind for item in body["items"])
        open_card = next(item for item in client.get("/api/opportunities", params={"kind": OPEN, "limit": 200}).json()["items"])
        assert open_card["kind_label"] == "فرصة ترويجية"
        assert client.get("/api/opportunities", params={"kind": "everything"}).status_code == 422


def test_dashboard_and_list_kind_counts_match(db):
    with _client() as client:
        dashboard_kinds = {kind: client.get("/api/data-dashboard", params={"kind": kind}).json()["kpis"]["total"] for kind in KINDS}
        list_kinds = {kind: client.get("/api/opportunities", params={"kind": kind, "limit": 1}).json()["total"] for kind in KINDS}
    assert dashboard_kinds == list_kinds
    assert sum(list_kinds.values()) == len(AVAILABLE_KEYS)


# ------------------------------------------------------------------ analysis follows the booklet filter
def test_analysis_endpoint_applies_the_booklet_filter(db, monkeypatch):
    monkeypatch.setattr(main, "_published_booklet_opportunities", lambda level: [])   # no booklets in this fixture
    with _client() as client:
        assert client.get("/api/data-dashboard", params={"booklet": "any"}).json()["kpis"]["total"] == 0
        assert client.get("/api/opportunities", params={"booklet": "any", "limit": 1}).json()["total"] == 0
        assert client.get("/api/data-dashboard", params={"booklet": "nope"}).status_code == 422


def test_analysis_script_sends_the_list_filters_including_kind_and_booklet():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    block = js[js.index("const ANALYSIS_FILTERS = ["):js.index("function readDashFilters()")]
    assert '["kind", "kindFilter"]' in block and '["booklet", "bookletFilter"]' in block


def test_sources_note_is_computed_live_from_both_numbers():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    block = js[js.index("const appearances = state.sources.reduce"):js.index('$("sourceCards").innerHTML = state.sources.map(')]
    assert "available_count" in block and 'listTotal("")' in block and '$("sourcesNote")' in block
    assert "بعض الفرص منشورة في أكثر من مصدر، لذلك مجموع أعداد المصادر (${dashNum(appearances)}) أكبر من عدد الفرص الفعلي (${dashNum(total)})." in block


def test_uncertain_card_never_shows_an_open_label():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")
    deadline = js[js.index('${field("deadline", item.kind === "open"'):][:260]
    assert "item.deadline_label" in deadline

pytestmark = pytest.mark.usefixtures("staff_analytics")  # staff analytics view; see tests/conftest.py
