"""Normalized, token-based Arabic search (Part 0: master 224 was not found by its full title)."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import _opportunity_search_condition, normalize_search_text, search_tokens
from app.models import Base, Opportunity

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)
STORED = 'مزايدة تقديم الخدمات الغذائية والعامة ( مطاعم ومتاجر عامة) إضافة "مزايدة تقديم الخدمات الغذائية والعامة ( مطاعم ومتاجر عامة ) بمباني كليات الجامعة".'


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    for key, title in (("A", STORED), ("B", "تأجير موقع تجاري في الأحساء"), ("C", "إنشاء مستشفى خاص")):
        session.add(Opportunity(canonical_id=key, title_ar=title, normalized_title=title, status="متاحة",
                                primary_publication_platform="منصة", opportunity_owner="جامعة الملك فيصل" if key == "A" else "أمانة الأحساء",
                                first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW))
    session.commit()
    yield session
    session.close(); engine.dispose()


def _found(db, q):
    return sorted(row.canonical_id for row in db.scalars(select(Opportunity).where(_opportunity_search_condition(q))))


@pytest.mark.parametrize("q", [
    "مزايدة تقديم الخدمات الغذائية والعامة (مطاعم ومتاجر عامة)…",      # full title as displayed, with ellipsis
    "مزايدة تقديم الخدمات الغذائية والعامة ( مطاعم ومتاجر عامة)",      # exact stored spacing
    "مطاعم ومتاجر",                                                       # partial words
    "متاجر مطاعم",                                                        # any order
    "الخدمات الغذائيه",                                                   # ه for ة
    "مزايده",                                                             # ه for ة
    "مُزَايَدَة",                                                         # tashkeel
    "«مطاعم» - متاجر!",                                                   # punctuation and quotes
    "كليات الجامعة",                                                      # later part of the title
    "جامعة الملك فيصل",                                                   # owner field
])
def test_master_224_style_title_is_found(db, q):
    assert _found(db, q) == ["A"]


def test_alef_and_ya_variants_match():
    assert normalize_search_text("الأحساء") == normalize_search_text("الاحساء") == normalize_search_text("الإحساء")
    assert normalize_search_text("مستشفى") == normalize_search_text("مستشفي")


def test_alef_variant_query_finds_the_record(db):
    assert _found(db, "الاحساء تأجير") == ["B"]
    assert _found(db, "انشاء مستشفي") == ["C"]


def test_tokens_drop_punctuation_and_single_letters():
    assert search_tokens("(مطاعم) و … متاجر!") == ["مطاعم", "متاجر"]
    assert search_tokens("   ") == [] and search_tokens("…") == []


def test_unrelated_words_do_not_match(db):
    assert _found(db, "مطاعم مستشفى") == []                               # every token must match
