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
from app.models import Base, Opportunity, Source, SourceOpportunity
from app.opportunity_kind import KINDS, OPEN, TENDER, UNCERTAIN, kind_condition, kind_for
from app.status_lifecycle import local_today

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=timezone.utc)
TODAY = local_today()
FUTURE = (TODAY + timedelta(days=20)).isoformat()

# key: (status, deadline, source keys)
MASTERS = {
    "furas_open": ("متاحة", None, ["furas"]),
    "invest_open": ("متاحة", None, ["invest-saudi"]),
    "invest_unknown": ("غير محددة", None, ["invest-saudi"]),       # uncertain: status not confirmed
    "kfu_uncertain": ("حالة غير معروفة", None, ["kfu"]),           # Master 326 type: never open
    "ahda_unknown": ("غير محددة", None, ["ahda"]),                 # uncertain: publisher, not promotion
    "alahsa_tender": ("متاحة", FUTURE, ["alahsa-opportunities"]),   # tender: has a deadline
    "furas_tender": ("متاحة", FUTURE, ["furas"]),                   # tender: deadline wins over source
    "double_open": ("متاحة", None, ["ahda", "furas"]),              # open through its promotion link
}
SOURCE_TYPES = {
    "furas": "structured_opportunity_platform",
    "invest-saudi": "national_opportunity_platform",
    "kfu": "announcement_driven_local_source",
    "ahda": "unstructured_opportunity_publisher",
    "alahsa-opportunities": "local_opportunity_platform",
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
    return kind_for(deadline, status, [SOURCE_TYPES[k] for k in source_keys])


# ------------------------------------------------------------------ the rule
@pytest.mark.parametrize("key,expected", [
    ("furas_open", OPEN), ("invest_open", OPEN), ("double_open", OPEN),
    ("invest_unknown", UNCERTAIN), ("kfu_uncertain", UNCERTAIN), ("ahda_unknown", UNCERTAIN),
    ("alahsa_tender", TENDER), ("furas_tender", TENDER),
])
def test_python_rule_per_source_type(key, expected):
    assert _python_kind(key) == expected


def test_a_deadline_makes_a_tender_regardless_of_source():
    assert kind_for("2026-12-20", "متاحة", ["structured_opportunity_platform"]) == TENDER
    assert kind_for("", "متاحة", ["structured_opportunity_platform"]) == OPEN
    assert kind_for("not-a-date", "متاحة", ["structured_opportunity_platform"]) == OPEN


def test_an_uncertain_record_is_never_labelled_open():
    for key, (status, deadline, source_keys) in MASTERS.items():
        if _python_kind(key) == UNCERTAIN:
            assert status not in ("متاحة",) or not any(SOURCE_TYPES[k] in
                   ("structured_opportunity_platform", "national_opportunity_platform") for k in source_keys), key


def test_master_326_shape_is_uncertain_not_open():
    # A KFU tender with an unknown status and no deadline (Master 326 in the dev data).
    assert kind_for(None, "حالة غير معروفة", ["announcement_driven_local_source"]) == UNCERTAIN


# ------------------------------------------------------------------ SQL form agrees with Python form
def test_sql_and_python_forms_agree_and_counts_sum_to_available(db):
    with db() as session:
        visible = [Opportunity.merged_into_id.is_(None), archive_condition("current")]
        counts = {}
        for kind in KINDS:
            counts[kind] = session.scalar(select(func.count(Opportunity.id)).where(
                *visible, kind_condition(kind, Opportunity, SourceOpportunity, Source))) or 0
        total = session.scalar(select(func.count(Opportunity.id)).where(*visible))
        ids_by_kind = {kind: set(session.scalars(select(Opportunity.canonical_id).where(
            *visible, kind_condition(kind, Opportunity, SourceOpportunity, Source))).all()) for kind in KINDS}
    assert sum(counts.values()) == total == len(MASTERS)
    for key in MASTERS:
        expected = _python_kind(key)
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
            assert titles == {f"فرصة {k}" for k in MASTERS if _python_kind(k) == kind}, kind
            assert all(item["kind"] == kind for item in body["items"])
        open_card = next(item for item in client.get("/api/opportunities", params={"kind": OPEN, "limit": 200}).json()["items"])
        assert open_card["kind_label"] == "فرصة مفتوحة"
        assert client.get("/api/opportunities", params={"kind": "everything"}).status_code == 422


def test_dashboard_and_list_kind_counts_match(db):
    with _client() as client:
        dashboard_kinds = {kind: client.get("/api/data-dashboard", params={"kind": kind}).json()["kpis"]["total"] for kind in KINDS}
        list_kinds = {kind: client.get("/api/opportunities", params={"kind": kind, "limit": 1}).json()["total"] for kind in KINDS}
    assert dashboard_kinds == list_kinds
    assert sum(list_kinds.values()) == len(MASTERS)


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
    assert '(item.kind === "open" ? "مفتوحة لإبداء الاهتمام" : "الموعد غير محدد — قيد التحقق")' in deadline
