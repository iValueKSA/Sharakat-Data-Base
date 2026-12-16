"""Owner rule (2026-12-16): the owner is set only from an explicit statement in the opportunity's own text."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.explicit_owner import choose_owner, explicit_owner_from_text
from app.models import AuditEvent, Base, Opportunity, Source, SourceOpportunity, SyncJob
from scripts import backfill_explicit_owners as backfill

M327_SENTENCE = ("تحت إشراف هيئة تطوير الأحساء تُعلن شركة واحة للتنمية والتطوير عن طرح فرصة استثمارية "
                 "لتطوير مركز لوجستي متكامل")


def test_announcement_pattern_captures_the_entity_not_the_supervisor():
    owner, phrase = explicit_owner_from_text(M327_SENTENCE)
    assert owner == "شركة واحة للتنمية والتطوير"
    assert phrase == "تُعلن شركة واحة للتنمية والتطوير عن طرح"


def test_supervision_alone_never_makes_the_supervisor_the_owner():
    assert explicit_owner_from_text("تحت إشراف هيئة تطوير الأحساء") is None
    assert explicit_owner_from_text("يتم التنفيذ تحت إشراف وزارة الاستثمار") is None


def test_beneficiary_phrases_without_an_organisation_word_never_produce_an_owner():
    assert explicit_owner_from_text("فرصة لصالح المستثمر في القطاع الصناعي") is None
    assert explicit_owner_from_text("مشروع لصالح المجتمع المحلي") is None


@pytest.mark.parametrize("text,owner", [
    ("تطرح وزارة السياحة فرصة استثمارية في الأحساء", "وزارة السياحة"),
    ("مقدمة من أمانة الأحساء للمستثمرين", "أمانة الأحساء"),
    ("لصالح شركة الصحة القابضة في مجال الرعاية", "شركة الصحة القابضة"),
    ("الجهة المالكة: جامعة الملك فيصل", "جامعة الملك فيصل"),
])
def test_each_explicit_form_is_captured(text, owner):
    assert explicit_owner_from_text(text)[0] == owner


def test_a_structured_owner_always_wins_over_text():
    assert choose_owner("وزارة الاستثمار", [M327_SENTENCE]) == ("وزارة الاستثمار", None)
    assert choose_owner("", [M327_SENTENCE])[0] == "شركة واحة للتنمية والتطوير"
    assert choose_owner(None, ["لا يوجد ذكر للمالك هنا"]) == (None, None)


# ---------------------------------------------------------------- backfill (temporary SQLite database)

def _session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed(factory, *, sync_state=None, structured_owner=None):
    now = datetime.now(timezone.utc)
    common = dict(primary_publication_platform="fixture", location_confidence_score=0.9,
                  location_detection_method="fixture", location_evidence="fixture", data_quality_score=0.8,
                  manual_review_required=False, first_seen_at=now, last_seen_at=now, last_updated_at=now,
                  created_at=now, updated_at=now)
    with factory() as db:
        source = Source(source_key="ahda", source_name_ar="هيئة تطوير الأحساء", organization_name="هيئة تطوير الأحساء",
                        base_url="https://ahda.test", opportunities_url="https://ahda.test/list",
                        technical_health="HEALTHY", coverage_status="COMPLETE_PUBLIC_SOURCE", enabled=True, priority=1)
        db.add(source); db.flush()
        explicit = Opportunity(canonical_id="EXP-1", title_ar="فرصة لوجستية", normalized_title="فرصة لوجستية",
                               status="غير محددة", **common)
        background = Opportunity(canonical_id="BG-1", title_ar="فرصة عامة", normalized_title="فرصة عامة",
                                 status="غير محددة", **common)
        owned = Opportunity(canonical_id="OWN-1", title_ar="فرصة لها مالك", normalized_title="فرصة لها مالك",
                            status="غير محددة", opportunity_owner="وزارة الاستثمار", **common)
        db.add_all([explicit, background, owned]); db.flush()
        db.add_all([
            SourceOpportunity(source_id=source.id, master_opportunity_id=explicit.id, source_opportunity_id="x-1",
                              source_title="فرصة لوجستية", normalized_source_title="فرصة لوجستية",
                              source_url="https://ahda.test/x-1", source_owner=structured_owner,
                              content_hash="a" * 64, parser_version="fixture", first_seen_at=now, last_seen_at=now,
                              raw_data_json={"raw_text": M327_SENTENCE}),
            SourceOpportunity(source_id=source.id, master_opportunity_id=background.id, source_opportunity_id="x-2",
                              source_title="فرصة عامة", normalized_source_title="فرصة عامة",
                              source_url="https://ahda.test/x-2", content_hash="b" * 64, parser_version="fixture", first_seen_at=now, last_seen_at=now,
                              raw_data_json={"raw_text": "تحت إشراف هيئة تطوير الأحساء"}),
            SourceOpportunity(source_id=source.id, master_opportunity_id=owned.id, source_opportunity_id="x-3",
                              source_title="فرصة لها مالك", normalized_source_title="فرصة لها مالك",
                              source_url="https://ahda.test/x-3", content_hash="c" * 64, parser_version="fixture", first_seen_at=now, last_seen_at=now,
                              raw_data_json={"raw_text": M327_SENTENCE}),
        ])
        if sync_state:
            db.add(SyncJob(source_id=source.id, started_at=now, status="RUNNING", job_state=sync_state,
                           pages_scanned=0, raw_count=0))
        db.commit()
        return explicit.id, background.id, owned.id


def test_backfill_dry_run_selects_only_the_explicit_master_and_writes_nothing():
    factory = _session_factory()
    explicit_id, background_id, owned_id = _seed(factory)
    result = backfill.run(apply=False, session_factory=factory)
    assert [item["master_id"] for item in result["items"]] == [explicit_id]
    assert result["items"][0]["owner"] == "شركة واحة للتنمية والتطوير"
    with factory() as db:
        assert db.get(Opportunity, explicit_id).opportunity_owner is None
        assert db.scalars(select(AuditEvent)).all() == []


def test_backfill_apply_sets_owner_audits_the_phrase_and_is_idempotent():
    factory = _session_factory()
    explicit_id, background_id, owned_id = _seed(factory)
    result = backfill.run(apply=True, session_factory=factory)
    assert result["applied"] == 1
    with factory() as db:
        master = db.get(Opportunity, explicit_id)
        assert master.opportunity_owner == "شركة واحة للتنمية والتطوير"
        assert db.get(Opportunity, background_id).opportunity_owner is None
        assert db.get(Opportunity, owned_id).opportunity_owner == "وزارة الاستثمار"
        audit = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "OWNER_SET_FROM_EXPLICIT_TEXT")).all()
        assert len(audit) == 1
        assert audit[0].after_json["evidence_phrase"] == "تُعلن شركة واحة للتنمية والتطوير عن طرح"
    again = backfill.run(apply=False, session_factory=factory)
    assert again["selected"] == 0


def test_backfill_never_overrides_an_owner_stated_by_the_source_record():
    factory = _session_factory()
    _seed(factory, structured_owner="وزارة الاستثمار")
    assert backfill.run(apply=False, session_factory=factory)["selected"] == 0


def test_backfill_refuses_while_a_sync_is_running():
    factory = _session_factory()
    _seed(factory, sync_state="RUNNING")
    with pytest.raises(backfill.SyncRunning):
        backfill.run(apply=True, session_factory=factory)
