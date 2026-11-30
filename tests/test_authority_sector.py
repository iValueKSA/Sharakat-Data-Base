"""Authority sector: rules (whole tokens, normalized), generic-only policy, template exclusion,
owner decisions, source sector untouched, idempotent classification, migration 0031 up/down."""
from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import authority_sector as asec
from app.models import AuditEvent, Base, Opportunity, OpportunityAuthoritySector, Source
from app.normalization import normalize_arabic
from app.standardization import canonical_id, canonical_value

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)
TEMPLATE = "تاجير مؤقت لموقع من نوع {asset} بحي {district}"


def _classify(title, source="تجاري", assets=(), master_id=1):
    return asec.classify(master_id, title, source, list(assets))


# ----------------------------------------------------------------- rules: whole tokens, normalized
def test_keyword_matches_a_whole_normalized_token():
    assert _classify("انشاء و تشغيل و صيانة مستودع بالقطعة رقم 484")["sector"] == "الخدمات اللوجستية"
    assert _classify("انشاء مستودع")["rule_id"] == "R06"


def test_conjunction_prefix_and_ta_marbuta_are_normalized():
    # "وسياحية" carries the conjunction; the token still matches the keyword سياحية
    assert _classify("وجهه وسياحية متعددة")["sector"] == "السياحة"
    # "وتجاريه" (with ه) matches the commercial keyword تجارية
    assert _classify("مركز وتجاريه للبيع")["rule_id"] == "R13"


def test_substring_inside_another_word_does_not_match():
    # "نقل" is inside "متنقلة": a logistics or transport keyword must not fire from it
    result = _classify("عربات متنقلة للبيع", source="تجاري")
    assert result["rule_id"] == "SOURCE" and result["sector"] == "تجاري"


def test_district_word_does_not_make_a_farm_or_tourism_opportunity():
    # "التمور" is a district name, not an agricultural activity
    assert _classify("خدمة بمدينة التمور")["rule_id"] == "SOURCE"


def test_asset_type_rules_match_the_exact_label():
    assert _classify("تأجير موقع", assets=["الشواطئ والواجهات"])["sector"] == "السياحة"
    assert _classify("تأجير موقع", assets=["الحدائق"])["rule_id"] == "R03"


# ----------------------------------------------------------------- generic-only policy
def test_a_specific_source_sector_is_never_overridden():
    result = _classify("انشاء مستودع", source="صناعي")
    assert result == {"sector": "صناعي", "rule_id": "SOURCE", "decided_by": "source",
                      "reason": "القطاع محدد في المصدر"}


def test_a_generic_commercial_source_is_moved_by_a_clear_rule():
    assert _classify("انشاء مستودع", source="تجاري")["sector"] == "الخدمات اللوجستية"


# ----------------------------------------------------------------- template titles
def test_template_titles_use_asset_type_only():
    title = TEMPLATE.format(asset="العربات المتنقلة", district="حديقة المحدود")
    result = _classify(title, source="تجاري", assets=["العربات المتنقلة"])
    assert result["sector"] == "تجاري" and result["rule_id"] == "SOURCE"   # the park name is not a signal


def test_template_asset_rule_still_applies():
    title = TEMPLATE.format(asset="الحدائق", district="منتزه جبل الشعبة")
    assert _classify(title, assets=["الحدائق"])["rule_id"] == "R03"


# ----------------------------------------------------------------- ambiguity and fallbacks
def test_an_ambiguous_title_is_not_moved_automatically():
    title = "انشاء وتشغيل وصيانة وجهه سياحية وتجارية وصحية متعددة"
    result = _classify(title, source="تجاري")
    assert result["sector"] == "تجاري" and result["rule_id"] == "SOURCE"
    assert "أكثر من قطاع" in result["reason"]


def test_source_other_maps_to_unclassified():
    result = _classify("عنوان بلا كلمات مفتاحية", source="أخرى")
    assert result["sector"] == "غير مصنف" and result["rule_id"] == "SOURCE-OTHER"


def test_empty_source_stays_unspecified():
    assert _classify("عنوان بلا كلمات", source=None)["sector"] == "غير محدد"


# ----------------------------------------------------------------- owner decisions
@pytest.mark.parametrize("master_id,sector,rule", [
    (587, "السياحة", "OWNER-1"), (605, "السياحة", "OWNER-2"), (691, "الزراعة", "OWNER-3"),
    (595, "متعدد القطاعات", "OWNER-4"), (611, "متعدد القطاعات", "OWNER-5"),
])
def test_owner_decisions_are_explicit_and_win(master_id, sector, rule):
    result = asec.classify(master_id, "عنوان أي", "تجاري", [])
    assert result["sector"] == sector and result["rule_id"] == rule and result["decided_by"] == "owner"


# ----------------------------------------------------------------- registry
def test_new_registry_values_are_distinct_and_other_is_unchanged():
    assert canonical_id("sector", "غير مصنف") == "sector:unclassified"
    assert canonical_id("sector", "متعدد القطاعات") == "sector:multi_sector"
    assert canonical_id("sector", "أخرى") == "sector:other"
    assert canonical_id("sector", "غير محدد") == "sector:unspecified"
    assert canonical_value("sector", "غير مصنف") == "غير مصنف"


# ----------------------------------------------------------------- database behaviour
@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        session.add(Source(source_key="furas", source_name_ar="فرص", organization_name="فرص", base_url="https://f.test",
                           opportunities_url="https://f.test/o", source_type="structured_opportunity_platform", enabled=True))
        session.flush()
        yield session
        session.rollback()
    finally:
        session.close()


def _master(session, key, title, sector):
    row = Opportunity(canonical_id=f"AS-{key}", title_ar=title, normalized_title=normalize_arabic(title),
                      primary_publication_platform="fixture", status="متاحة", sector=sector,
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    session.add(row)
    session.flush()
    return row


def test_the_source_sector_is_never_overwritten(db):
    master = _master(db, "keep", "انشاء مستودع للقطعة", "تجاري")
    db.commit()
    asec.classify_all(db, now=NOW)
    db.commit()
    db.expire_all()
    assert db.get(Opportunity, master.id).sector == "تجاري"
    assert db.scalar(select(OpportunityAuthoritySector.sector).where(OpportunityAuthoritySector.opportunity_id == master.id)) == "الخدمات اللوجستية"


def test_classify_all_is_idempotent_and_audited_once(db):
    _master(db, "a", "انشاء مستودع", "تجاري")
    _master(db, "b", "عنوان عام", "أخرى")
    db.commit()
    first = asec.classify_all(db, now=NOW)
    db.commit()
    audits = db.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.event_type == "AUTHORITY_SECTOR_SET"))
    second = asec.classify_all(db, now=NOW)
    db.commit()
    assert first["created"] == 2 and second == {"masters": 2, "created": 0, "updated": 0, "unchanged": 2}
    assert db.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.event_type == "AUTHORITY_SECTOR_SET")) == audits


def test_a_new_master_is_classified_when_created(db):
    master = _master(db, "new", "انشاء مصنع للقطعة", "تجاري")
    db.commit()
    asec.classify_all(db, now=NOW)
    db.commit()
    row = db.scalar(select(OpportunityAuthoritySector).where(OpportunityAuthoritySector.opportunity_id == master.id))
    assert row.sector == "صناعي" and row.rule_id == "R08" and row.classifier_version == asec.CLASSIFIER_VERSION


def test_the_column_falls_back_to_the_source_sector_without_a_row(db):
    master = _master(db, "bare", "عنوان", "صناعي")
    db.commit()
    value = db.scalar(select(asec.AUTHORITY_SECTOR).where(Opportunity.id == master.id))
    assert value == "صناعي"


def test_a_changed_source_sector_does_not_move_a_recorded_rule_silently(db):
    master = _master(db, "chg", "انشاء مستودع", "تجاري")
    db.commit()
    asec.classify_all(db, now=NOW)
    db.commit()
    master.title_ar = "عنوان آخر بلا كلمات"
    db.commit()
    result = asec.classify_all(db, now=NOW)
    db.commit()
    assert result["updated"] == 1
    row = db.scalar(select(OpportunityAuthoritySector).where(OpportunityAuthoritySector.opportunity_id == master.id))
    assert row.sector == "تجاري" and row.rule_id == "SOURCE"


# ----------------------------------------------------------------- migration 0031 up and down
def _load_migration():
    spec = importlib.util.spec_from_file_location("mig0031", ROOT / "migrations" / "versions" / "0031_authority_sector.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_0031_upgrades_and_downgrades_on_a_temp_database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'mig.sqlite'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE opportunities (id INTEGER PRIMARY KEY)"))
        migration = _load_migration()
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        names = {row[0] for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
        assert "opportunity_authority_sector" in names
        indexes = {row[1] for row in conn.execute(text("PRAGMA index_list('opportunity_authority_sector')"))}
        assert "ix_opportunity_authority_sector_opportunity_id" in indexes
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
        names = {row[0] for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
        assert "opportunity_authority_sector" not in names and "opportunities" in names


def test_migration_0031_is_the_head_after_0030():
    migration = _load_migration()
    assert migration.revision == "0031_authority_sector"
    assert migration.down_revision == "0030_booklet_coverage_phase1b"
