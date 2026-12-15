"""Investor answers after a questionnaire version change, the empty "مطابقة لاهتماماتك" state, the remap command,
and the demand table "اهتمامات بلا فرص" (2026-12-13).

Runs through the real HTTP stack (TestClient -> routes -> SQLite) where the behaviour is an endpoint.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.investors import demand, matching, questionnaire, towns, workspace
from app.investors.matching import score_opportunity
from app.investors.questionnaire import STALE_MESSAGE
from app.models import AuditEvent, InvestorProfileAnswer, Opportunity, QuestionnaireOption, QuestionnaireQuestion, SyncJob
from scripts import investor_answers_remap as remap_cli
from tests.test_alert_sound_stream import client_and_factory  # noqa: F401  (fixture)
from tests.test_investor_accounts import _seed_questionnaire, fresh_rate_limits, flag_on  # noqa: F401
from tests.test_investor_location_sections import _key, _publish_towns
from tests.test_investor_workspace import NOW, _add_opportunity, _day, _investor, _investor_login  # noqa: F401

_ROOT = Path(__file__).resolve().parents[1]
_INV_JS = (_ROOT / "app" / "static" / "investor.js").read_text(encoding="utf-8")
_ADMIN_JS = (_ROOT / "app" / "static" / "investor-admin.js").read_text(encoding="utf-8")
TODAY = datetime.now(timezone.utc).date()
MATCHING_ANSWERS = ("investor_type", "budget", "opportunity_kind", "sectors", "location", "timeline")


def _answers(factory, *, location_label="الهفوف", sector="الزراعة", kind="استثمار طويل الأمد"):
    return {"investor_type": [_key(factory, "investor_type", "فرد")],
            "budget": [_key(factory, "budget", "500 ألف – 5 مليون ريال")],
            "opportunity_kind": [_key(factory, "opportunity_kind", kind)],
            "sectors": [_key(factory, "sectors", sector)],
            "location": [_key(factory, "location", location_label)],
            "timeline": [_key(factory, "timeline", "لاحقاً")]}


def _legacy_city_key(factory, label="العمران"):
    """The option key of a legacy city in the version before the towns version (read before publishing)."""
    return _key(factory, "location", label)


def _retire_in_new_version(factory, question_key: str, label: str) -> None:
    """Publish a new version where one option is inactive: the editor's change, without a route call."""
    with factory.begin() as db:
        source = questionnaire.current_version(db)
        new = questionnaire._copy_version(db, source, None, "اختبار: إيقاف خيار")
        question = db.scalar(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == new.id,
                                                                QuestionnaireQuestion.question_key == question_key))
        option = db.scalar(select(QuestionnaireOption).where(QuestionnaireOption.question_id == question.id,
                                                            QuestionnaireOption.label_ar == label))
        option.active = False


def _answer_as_version_one(client, factory, cookies, *, location_label="العمران"):
    answers = _answers(factory, location_label=location_label)
    assert client.put("/api/investor/answers", json={"answers": answers}, cookies=cookies).status_code == 200
    return answers


# ---------- 1. stale answers: not sent back, not saved, not matched ----------
def test_a_retired_answer_is_not_sent_back_to_the_wizard_and_is_listed_as_stale(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    cookies = _investor(client, factory, flag_on, "stale-a@example.test")
    _answer_as_version_one(client, factory, cookies, location_label="العمران")
    _publish_towns(factory)  # the legacy city option is retired in version 2
    data = client.get("/api/investor/questionnaire", cookies=cookies).json()
    assert data["stale"] == ["location"]
    assert "location" not in data["answers"]
    assert data["answers"]["budget"]  # the other answers are still offered


def test_the_dashboard_chip_shows_the_choose_again_message_not_the_old_value(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    cookies = _investor(client, factory, flag_on, "stale-chip@example.test")
    _answer_as_version_one(client, factory, cookies, location_label="العمران")
    _publish_towns(factory)
    chips = {chip["key"]: chip for chip in client.get("/api/investor/workspace", cookies=cookies).json()["chips"]}
    assert chips["location"]["stale"] is True
    assert chips["location"]["message"] == STALE_MESSAGE
    assert chips["location"]["values"] == []


def test_saving_a_retired_pick_is_refused_with_the_clear_message_and_nothing_changes(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    cookies = _investor(client, factory, flag_on, "stale-save@example.test")
    _answer_as_version_one(client, factory, cookies, location_label="العمران")
    _publish_towns(factory)
    retired = _answers(factory, location_label="الهفوف")
    with factory() as db:
        version = questionnaire.current_version(db)
        questions, options = questionnaire.questions_of(db, version.id)
        location = next(q for q in questions if q.question_key == "location")
        old_key = _legacy_city_key_from_v1(factory)
    retired["location"] = [old_key]
    response = client.put("/api/investor/answers", json={"answers": retired}, cookies=cookies)
    assert response.status_code == 422
    assert STALE_MESSAGE in response.json()["detail"]


def _legacy_city_key_from_v1(factory):
    with factory() as db:
        v1 = db.scalar(select(QuestionnaireQuestion).where(QuestionnaireQuestion.question_key == "location")
                       .order_by(QuestionnaireQuestion.version_id)).version_id
        question = db.scalar(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == v1,
                                                                QuestionnaireQuestion.question_key == "location"))
        return db.scalar(select(QuestionnaireOption.option_key).where(QuestionnaireOption.question_id == question.id,
                                                                     QuestionnaireOption.label_ar == "العمران"))


def test_the_wizard_saves_after_the_version_change_with_current_options(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    cookies = _investor(client, factory, flag_on, "stale-ok@example.test")
    _answer_as_version_one(client, factory, cookies, location_label="العمران")
    _publish_towns(factory)
    fresh = _answers(factory, location_label="الهفوف")
    response = client.put("/api/investor/answers", json={"answers": fresh}, cookies=cookies)
    assert response.status_code == 200
    assert client.get("/api/investor/questionnaire", cookies=cookies).json()["stale"] == []


def test_a_future_version_that_retires_a_current_answer_is_handled_the_same_way(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    cookies = _investor(client, factory, flag_on, "stale-future@example.test")
    assert client.put("/api/investor/answers", json={"answers": _answers(factory, location_label="الهفوف")},
                      cookies=cookies).status_code == 200
    _retire_in_new_version(factory, "location", "الهفوف")
    data = client.get("/api/investor/questionnaire", cookies=cookies).json()
    assert data["stale"] == ["location"]
    assert "location" not in data["answers"]


def test_matching_treats_a_retired_location_as_no_answer_not_as_any_location(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    cookies = _investor(client, factory, flag_on, "stale-match@example.test")
    _answer_as_version_one(client, factory, cookies, location_label="العمران")
    _publish_towns(factory)
    with factory() as db:
        version, values, stale = questionnaire.usable_answers(db, _investor_id(factory, "stale-match@example.test"))
        profile = matching.profile_from_answers(db, version, values)
    assert "location" in stale
    assert profile is not None
    assert profile["location"] is None


def test_no_location_points_and_no_location_filter_when_the_answer_is_retired():
    opp = SimpleNamespace(opportunity_type="استثمار", land_area_sqm=5000, sector="الزراعة", city="",
                          latitude=None, longitude=None, submission_deadline=None, id=1, title_ar="فرصة")
    profile = {"budget": "500k_5m", "kind": "long_investment", "sectors": {"الزراعة"}, "location": None, "timeline": "LATER"}
    any_profile = dict(profile, location="*")
    without = score_opportunity(opp, profile, TODAY, None, [], radius_km=10)
    with_any = score_opportunity(opp, any_profile, TODAY, None, [], radius_km=10)
    assert without is not None  # not filtered out
    assert with_any[0] - without[0] == 10  # "لا فرق" keeps its 10 points; no answer gives none


def _investor_id(factory, email):
    from app.models import InvestorAccount
    with factory() as db:
        return db.scalar(select(InvestorAccount.id).where(InvestorAccount.email == email))


# ---------- 2. empty state for مطابقة لاهتماماتك ----------
def test_the_empty_state_names_the_choice_and_lists_untyped_opportunities_in_the_sector_first(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    _add_opportunity(factory, canonical="EMP-1", sector="الزراعة", opportunity_type="تأجير مؤقت", deadline=_day(20))
    _add_opportunity(factory, canonical="EMP-2", sector="الثقافة", opportunity_type="استثمار", deadline=_day(20))
    _add_opportunity(factory, canonical="EMP-3", sector="الزراعة", opportunity_type=None, deadline=_day(20))
    cookies = _investor(client, factory, flag_on, "empty-a@example.test")
    assert client.put("/api/investor/answers", json={"answers": _answers(factory, location_label="لا فرق")},
                      cookies=cookies).status_code == 200
    data = client.get("/api/investor/workspace", cookies=cookies).json()
    assert data["items"] == []
    block = data["empty"]
    assert block["message"] == "لا توجد حالياً فرص استثمار طويل الأمد في قطاع الزراعة."
    assert block["nearest_title"] == "أقرب الفرص لاهتماماتك:"
    first = block["nearest"][0]
    assert first["type_note"] == workspace.TYPE_UNKNOWN_NOTE
    assert first["sector"] == "الزراعة"
    assert "نوع الفرصة غير محدد" in first["data_gaps"]
    assert block["notify_soon"] == {"label": "نبّهني عند توفر فرصة مطابقة — قريباً", "enabled": False}


def test_the_empty_state_is_absent_when_something_matches(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    _add_opportunity(factory, canonical="EMP-M", sector="الزراعة", opportunity_type="استثمار", deadline=_day(20))
    cookies = _investor(client, factory, flag_on, "empty-b@example.test")
    assert client.put("/api/investor/answers", json={"answers": _answers(factory, location_label="لا فرق")},
                      cookies=cookies).status_code == 200
    data = client.get("/api/investor/workspace", cookies=cookies).json()
    assert data["items"] and "empty" not in data


def test_the_static_page_renders_the_disabled_phase_two_button():
    assert "inv-notify" in _INV_JS and 'disabled aria-disabled="true"' in _INV_JS
    assert "STALE_TEXT" in _INV_JS and "هذا الخيار لم يعد متاحاً، يرجى الاختيار من جديد" in _INV_JS.replace("‏", "")


# ---------- 3. remap command ----------
def test_the_remap_moves_the_equivalent_answer_drops_the_rest_and_is_idempotent(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    keep_cookies = _investor(client, factory, flag_on, "remap-keep@example.test")
    drop_cookies = _investor(client, factory, flag_on, "remap-drop@example.test")
    _answer_as_version_one(client, factory, keep_cookies, location_label="العمران")
    _answer_as_version_one(client, factory, drop_cookies, location_label="الأحساء")
    _publish_towns(factory)

    dry = remap_cli.run(apply=False, session_factory=factory)
    assert dry["result"] == "dry-run: nothing written"
    assert dry["plan"]["investors_to_move"] == 2
    assert dry["plan"]["answers_remapped"] == 1 and dry["plan"]["answers_dropped"] == 1
    with factory() as db:
        assert db.query(AuditEvent).filter(AuditEvent.event_type == "INVESTOR_ANSWERS_REMAPPED").count() == 0

    applied = remap_cli.run(apply=True, actor_user_id=None, session_factory=factory)
    assert applied["result"] == "applied" and applied["investors_moved"] == 2
    keep_id = _investor_id(factory, "remap-keep@example.test")
    drop_id = _investor_id(factory, "remap-drop@example.test")
    with factory() as db:
        version, values = questionnaire.latest_answers(db, keep_id)
        assert values["location"] == [_key(factory, "location", "العمران")]
        version, values = questionnaire.latest_answers(db, drop_id)
        assert "location" not in values and values["budget"]
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_ANSWERS_REMAPPED")).all()
        assert len(events) == 2
        dropped = [e.request_metadata["dropped"] for e in events if e.entity_id == str(drop_id)][0]
        assert dropped == [{"question_key": "location", "option_key": dropped[0]["option_key"]}]
    again = remap_cli.run(apply=True, session_factory=factory)
    assert again["result"] == "nothing to do" and again["plan"]["investors_to_move"] == 0


def test_the_remap_keeps_the_old_rows_and_deletes_nothing(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    cookies = _investor(client, factory, flag_on, "remap-keep-rows@example.test")
    _answer_as_version_one(client, factory, cookies, location_label="العمران")
    before = _count_answers(factory)
    _publish_towns(factory)
    remap_cli.run(apply=True, session_factory=factory)
    assert _count_answers(factory) > before  # copies were added, nothing removed


def _count_answers(factory):
    with factory() as db:
        return len(db.scalars(select(InvestorProfileAnswer.id)).all())


def test_the_remap_refuses_while_a_source_sync_is_running(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    cookies = _investor(client, factory, flag_on, "remap-sync@example.test")
    _answer_as_version_one(client, factory, cookies, location_label="العمران")
    _publish_towns(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=1, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    result = remap_cli.run(apply=True, session_factory=factory)
    assert result["sync_running"] is True
    assert result["result"].startswith("refused")
    with factory() as db:
        assert db.query(AuditEvent).filter(AuditEvent.event_type == "INVESTOR_ANSWERS_REMAPPED").count() == 0


# ---------- 4. demand: اهتمامات بلا فرص ----------
def test_the_demand_table_counts_investors_and_available_opportunities_per_cell(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    _add_opportunity(factory, canonical="DEM-1", sector="الزراعة", opportunity_type="استثمار", area=5000, deadline=_day(20))
    for email in ("dem-a@example.test", "dem-b@example.test"):
        cookies = _investor(client, factory, flag_on, email)
        assert client.put("/api/investor/answers", json={"answers": _answers(factory, location_label="لا فرق")},
                          cookies=cookies).status_code == 200
    with factory() as db:
        summary = demand.demand_summary(db, today=TODAY)
    rows = {(r["sector"], r["kind"], r["budget"]): r for r in summary["interest_gaps"]}
    cell = rows[("الزراعة", "استثمار طويل الأمد", "500 ألف – 5 مليون")]
    assert cell["investors"] == "أقل من 5"  # two investors: masked
    assert cell["available"] == 1
    assert cell["flag"] == "فرص قليلة (أقل من 5)"  # one opportunity is below the small-cell line


def test_a_demand_cell_with_no_opportunities_is_flagged_first(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    cookies = _investor(client, factory, flag_on, "dem-zero@example.test")
    assert client.put("/api/investor/answers", json={"answers": _answers(factory, sector="الزراعة", location_label="لا فرق")},
                      cookies=cookies).status_code == 200
    with factory() as db:
        summary = demand.demand_summary(db, today=TODAY)
    first = summary["interest_gaps"][0]
    assert first["available"] == 0 and first["flag"] == "لا توجد فرص متاحة"


def test_the_demand_table_never_names_an_investor(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    cookies = _investor(client, factory, flag_on, "dem-private@example.test")
    assert client.put("/api/investor/answers", json={"answers": _answers(factory, location_label="لا فرق")},
                      cookies=cookies).status_code == 200
    with factory() as db:
        text = str(demand.demand_summary(db, today=TODAY))
    assert "dem-private@example.test" not in text


def test_the_demand_endpoint_refuses_anonymous_visitors(client_and_factory):
    client, _factory = client_and_factory
    assert client.get("/api/admin/investors/demand").status_code in (401, 403)


def test_the_admin_page_renders_the_interest_gap_table():
    assert "اهتمامات بلا فرص" in _ADMIN_JS and "d.interest_gaps" in _ADMIN_JS
    assert "gap-flag" in _ADMIN_JS
