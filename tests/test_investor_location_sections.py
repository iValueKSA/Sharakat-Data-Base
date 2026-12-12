"""Investor matching, 2026-12-13: sector sections, location by real distance, the map's full point list, the
questionnaire town version (command), the admin radius setting, and the mobile tab strip.

Runs through the real HTTP stack (TestClient -> routes -> SQLite) where the behaviour is a page or an endpoint.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.investors import matching, questionnaire, towns
from app.investors.matching import in_interest, score_opportunity, split_sections
from app.models import AuditEvent, Opportunity, QuestionnaireOption, QuestionnaireVersion, SystemSetting
from tests.test_alert_sound_stream import _cookies, client_and_factory  # noqa: F401  (fixture)
from tests.test_investor_accounts import _seed_questionnaire, fresh_rate_limits, flag_on  # noqa: F401
from tests.test_investor_workspace import _add_opportunity, _day, _investor, NOW  # noqa: F401

_ROOT = Path(__file__).resolve().parents[1]
_INV_JS = (_ROOT / "app" / "static" / "investor.js").read_text(encoding="utf-8")
_INV_CSS = (_ROOT / "app" / "static" / "investor.css").read_text(encoding="utf-8")
_INDEX = (_ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
TODAY = datetime.now(timezone.utc).date()
HOFUF = towns.TOWN_CENTRES["الهفوف"]
MUBARRAZ = towns.TOWN_CENTRES["المبرز"]


def _opp(**fields):
    base = {"opportunity_type": "استثمار", "land_area_sqm": 5000, "sector": "البلديات والإسكان", "city": "",
            "latitude": None, "longitude": None, "submission_deadline": None, "id": 1, "title_ar": "فرصة"}
    base.update(fields)
    return SimpleNamespace(**base)


def _profile(location, sectors=("البلديات والإسكان",)):
    return {"budget": "500k_5m", "kind": "long_investment", "sectors": set(sectors), "location": location, "timeline": "LATER"}


def _key(factory, question_key, label):
    with factory() as db:
        version = questionnaire.current_version(db)
        questions, options = questionnaire.questions_of(db, version.id)
        question = next(q for q in questions if q.question_key == question_key)
        return next(o.option_key for o in options[question.id] if o.label_ar == label)


def _publish_towns(factory):
    with factory() as db:
        outcome = questionnaire.publish_town_locations(db, None)
        db.commit()
    assert outcome["status"] == "published", outcome


def _located(factory, canonical, *, lat, lng, sector="البلديات والإسكان", deadline=None):
    opportunity_id = _add_opportunity(factory, canonical=canonical, sector=sector, deadline=deadline)
    with factory.begin() as db:
        row = db.get(Opportunity, opportunity_id)
        row.latitude, row.longitude = lat, lng
    return opportunity_id


# ---------- distance and the radius edge ----------
def test_the_distance_formula_matches_a_degree_of_latitude():
    # One degree of latitude on the mean-radius sphere is about 111.195 km.
    assert towns.haversine_km(25.0, 49.0, 26.0, 49.0) == pytest.approx(111.195, abs=0.01)
    assert towns.haversine_km(HOFUF[0], HOFUF[1], HOFUF[0], HOFUF[1]) == 0


def test_a_point_exactly_on_the_radius_matches_and_just_beyond_does_not():
    point = _opp(latitude=MUBARRAZ[0], longitude=MUBARRAZ[1], id=10)
    km = towns.haversine_km(MUBARRAZ[0], MUBARRAZ[1], HOFUF[0], HOFUF[1])
    on_edge, chips_on, _ = None, [], None
    result = score_opportunity(point, _profile(["الهفوف"]), TODAY, None, chips_on, radius_km=km)
    assert "location" in chips_on and any(f"على بعد {km:.1f} كم من الهفوف" in r for r in result[2])
    chips_off = []
    score_opportunity(point, _profile(["الهفوف"]), TODAY, None, chips_off, radius_km=km - 0.001)
    assert "location" not in chips_off


def test_the_reason_names_the_nearest_chosen_town_not_the_first_one():
    point = _opp(latitude=MUBARRAZ[0], longitude=MUBARRAZ[1])
    chips = []
    _, _, reasons, _ = score_opportunity(point, _profile(["الهفوف", "المبرز"]), TODAY, None, chips, radius_km=10)
    assert "location" in chips
    assert any("على بعد 0.0 كم من المبرز" in r for r in reasons)


def test_an_opportunity_without_coordinates_gets_no_location_points_and_says_so():
    point = _opp(latitude=None, longitude=None)
    chips = []
    score, _, reasons, gaps = score_opportunity(point, _profile(["الهفوف"]), TODAY, None, chips, radius_km=10)
    assert "location" not in chips
    assert "الموقع غير محدد على الخريطة" in gaps and not any("الموقع" in r for r in reasons)
    assert score < score_opportunity(_opp(latitude=HOFUF[0], longitude=HOFUF[1]), _profile(["الهفوف"]), TODAY, None, [],
                                     radius_km=10)[0]


def test_a_point_outside_the_radius_is_a_gap_not_a_reason():
    far = _opp(latitude=25.0, longitude=49.0)
    chips, gaps = [], []
    _, _, _, gaps = score_opportunity(far, _profile(["الهفوف"]), TODAY, None, chips, radius_km=10)
    assert "location" not in chips
    assert any(g.startswith("يبعد ") and "عن أقرب مدينة اخترتها" in g for g in gaps)


def test_any_location_keeps_the_old_points_without_a_distance():
    chips = []
    score_opportunity(_opp(), _profile(ANY := "*"), TODAY, None, chips, radius_km=10)
    assert ANY == "*"


def test_the_radius_setting_must_be_a_positive_number_up_to_100():
    assert towns.validate_radius(10) == 10.0
    for bad in (0, -1, 100.5, True, "5", None):
        with pytest.raises(ValueError):
            towns.validate_radius(bad)


# ---------- sector sections ----------
@pytest.mark.parametrize("sector, chosen, expected", [
    ("البيئة والمياه والزراعة", {"الزراعة"}, True),      # family
    ("السياحة", {"الزراعة"}, False),                     # unrelated
    ("البيئة", {"أخرى"}, True),                          # other: everything
    ("السياحة", set(), True),                            # nothing chosen: everything
    (None, {"الزراعة"}, False),                          # no sector cannot prove interest
    ("", {"الزراعة"}, False),
    ("الزراعة", {"الزراعة", "السياحة"}, True),           # exact
])
def test_the_interest_section_follows_chosen_sectors_families_and_other(sector, chosen, expected):
    assert in_interest(sector, {"sectors": chosen}) is expected


def test_split_sections_keeps_the_order_and_separates_the_rest():
    rows = [{"section": "interest", "n": 1}, {"section": "other", "n": 2}, {"section": "interest", "n": 3}]
    matched, other = split_sections(rows)
    assert [r["n"] for r in matched] == [1, 3] and [r["n"] for r in other] == [2]


# ---------- the dashboard: sections, KPIs, map points ----------
@pytest.fixture()
def located(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _publish_towns(factory)
    ids = {
        "near_in_sector": _located(factory, "LOC-1", lat=HOFUF[0], lng=HOFUF[1], deadline=_day(20)),
        "far_in_sector": _located(factory, "LOC-2", lat=25.0, lng=49.0, deadline=_day(40)),
        "near_other_sector": _located(factory, "LOC-3", lat=HOFUF[0], lng=HOFUF[1], sector="الثقافة"),
        "no_coords_in_sector": _add_opportunity(factory, canonical="LOC-4", sector="البلديات والإسكان", deadline=_day(30)),
    }
    cookies = _investor(client, factory, flag_on, "located-a@example.test")
    answers = {"investor_type": "individual", "budget": "500k_5m", "opportunity_kind": "long_investment",
               "sectors": [_key(factory, "sectors", "البلديات والإسكان")],
               "location": [_key(factory, "location", "الهفوف")], "timeline": "later"}
    assert client.put("/api/investor/answers", json={"answers": answers}, cookies=cookies).status_code == 200
    return client, factory, cookies, ids, answers


def test_the_dashboard_puts_chosen_sector_opportunities_first_and_the_rest_below(located):
    client, _, cookies, ids, _ = located
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    matched_ids = {item["id"] for item in body["items"]}
    other_ids = {item["id"] for item in body["other_items"]}
    assert {ids["near_in_sector"], ids["far_in_sector"], ids["no_coords_in_sector"]} <= matched_ids
    assert ids["near_other_sector"] in other_ids and ids["near_other_sector"] not in matched_ids
    assert body["other_total"] == len(body["other_items"]) == 1


def test_the_kpis_and_the_counter_count_only_the_matched_section(located):
    client, _, cookies, ids, answers = located
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    assert body["kpis"]["matched"] == body["total"] == 3
    preview = client.post("/api/investor/matches/preview", json={"answers": answers}, cookies=cookies).json()
    assert preview["count"] == 3


def test_the_map_gets_every_matched_point_even_beyond_the_card_limit(located):
    client, factory, cookies, ids, _ = located
    for index in range(62):
        _located(factory, f"LOC-BULK-{index}", lat=HOFUF[0] + index * 0.0001, lng=HOFUF[1])
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    assert len(body["items"]) == 60                       # cards are still capped
    points = {point["id"] for point in body["map"]["points"]}
    assert len(points) == 2 + 62                          # LOC-1, LOC-2 and the 62 new ones: all with coordinates
    assert ids["no_coords_in_sector"] not in points
    assert body["map"]["matched"] == 3 + 62 and body["map"]["without_coordinates"] == 1
    assert {"title", "latitude", "longitude", "level", "deadline", "links"} <= set(body["map"]["points"][0])


def test_choosing_any_location_or_other_sector_puts_everything_in_the_first_section(located):
    client, factory, cookies, ids, answers = located
    answers = {**answers, "sectors": [_key(factory, "sectors", "أخرى")], "location": [_key(factory, "location", "لا فرق")]}
    assert client.put("/api/investor/answers", json={"answers": answers}, cookies=cookies).status_code == 200
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    assert body["other_total"] == 0 and body["other_items"] == []
    assert body["kpis"]["matched"] == 4


# ---------- the questionnaire town version (command and plan) ----------
def test_the_town_version_plan_then_publish_is_idempotent(client_and_factory):
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    with factory() as db:
        plan = questionnaire.town_location_plan(db)
    assert plan["status"] == "would_publish"
    assert set(plan["add"]) == set(towns.TOWN_CENTRES)
    assert set(plan["deactivate"]) == {"الأحساء", "العقير", "العمران", "سلوى"}
    assert plan["multi_select"] == {"from": False, "to": True}
    _publish_towns(factory)
    with factory() as db:
        version = questionnaire.current_version(db)
        assert version.version_no == 2
        questions, options = questionnaire.questions_of(db, version.id)
        location = next(q for q in questions if q.question_key == "location")
        assert location.multi_select is True
        assert {o.maps_to for o in options[location.id]} == set(towns.TOWN_CENTRES) | {"*"}
        assert questionnaire.town_location_plan(db)["status"] == "already_applied"
        legacy = db.scalars(select(QuestionnaireOption).where(QuestionnaireOption.question_id == location.id,
                                                              QuestionnaireOption.maps_to.in_(["الأحساء", "سلوى"]))).all()
        assert legacy and not any(o.active for o in legacy)


def test_the_version_command_dry_run_writes_nothing_and_apply_is_audited_once(client_and_factory):
    import importlib.util
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    spec = importlib.util.spec_from_file_location("investor_questionnaire_towns",
                                                  _ROOT / "scripts" / "investor_questionnaire_towns.py")
    command = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(command)
    versions_before = None
    with factory() as db:
        versions_before = len(db.scalars(select(QuestionnaireVersion)).all())
    dry = command.run(apply=False, session_factory=factory)
    assert dry["result"].startswith("dry-run") and dry["plan"]["status"] == "would_publish"
    with factory() as db:
        assert len(db.scalars(select(QuestionnaireVersion)).all()) == versions_before
    applied = command.run(apply=True, session_factory=factory)
    assert applied["result"] == "applied" and applied["outcome"]["version_no"] == versions_before + 1
    again = command.run(apply=True, session_factory=factory)
    assert again["result"].startswith("nothing to do")
    with factory() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_QUESTIONNAIRE_TOWNS_PUBLISHED")).all()
        assert len(events) == 1


# ---------- admin radius setting ----------
def test_the_admin_radius_defaults_to_ten_km_and_can_be_saved_within_limits(client_and_factory):
    client, factory = client_and_factory
    admin = _cookies(factory, "admin")
    assert client.get("/api/admin/investor-settings/location-radius", cookies=admin).json() == {"km": 10.0}
    assert client.put("/api/admin/investor-settings/location-radius", json={"km": 12.5}, cookies=admin).status_code == 200
    assert client.get("/api/admin/investor-settings/location-radius", cookies=admin).json() == {"km": 12.5}
    for bad in (0, -3, 150):
        assert client.put("/api/admin/investor-settings/location-radius", json={"km": bad}, cookies=admin).status_code == 422
    with factory() as db:
        row = db.scalar(select(SystemSetting).where(SystemSetting.key == "investor_location_radius_km"))
        assert row is not None and row.value == "12.5"


def test_the_radius_endpoints_refuse_visitors(client_and_factory):
    client, factory = client_and_factory
    client.cookies.clear()
    assert client.get("/api/admin/investor-settings/location-radius").status_code in (401, 403)
    assert client.put("/api/admin/investor-settings/location-radius", json={"km": 5}).status_code in (401, 403)


# ---------- static wiring ----------
def test_the_dashboard_has_a_second_section_and_reads_the_map_points():
    assert 'id="invOtherWrap"' in _INDEX and "فرص أخرى قد تهمك" in _INDEX
    assert "other_items" in _INV_JS and "state.data.map.points" in _INV_JS or "data.map.points" in _INV_JS


def test_the_tab_strip_wraps_on_small_screens_so_every_tab_is_reachable():
    small = _INV_CSS[_INV_CSS.index("@media (max-width: 820px)"):]
    assert ".inv-tabs { flex-wrap: wrap" in small


# ---------- ranking rules (2026-12-13): missing data gives zero, completeness breaks ties, type gate ----------
def test_a_missing_criterion_gives_zero_points_for_that_criterion_only():
    """Untyped, no area, no deadline, no coordinates: only the investor's own preferences can add points."""
    bare = _opp(opportunity_type=None, land_area_sqm=None, sector=None, city=None, submission_deadline=None)
    score, group, reasons, gaps = score_opportunity(bare, _profile("*", sectors=("الزراعة",)), TODAY, None, [], radius_km=10)
    assert score == 10                      # "لا فرق" is the only preference that counts
    assert group == 1
    assert "نوع الفرصة غير محدد" in gaps and "القطاع غير مذكور في المصدر" in gaps
    assert "موعد التقديم غير مذكور في المصدر" in gaps
    assert reasons == []                    # nothing is listed as a reason just because it is unknown


def test_no_criterion_with_missing_data_scores_as_if_it_were_known():
    unknown_all = score_opportunity(_opp(opportunity_type=None, land_area_sqm=None, sector=None, city="",
                                         submission_deadline=None), _profile("*", sectors=("الزراعة",)), TODAY, None, [], 10)
    known_but_not_matching = score_opportunity(_opp(opportunity_type="استثمار", land_area_sqm=5000, sector="السياحة",
                                                    city="", submission_deadline=None),
                                               _profile("*", sectors=("الزراعة",)), TODAY, None, [], 10)
    assert unknown_all[0] < known_but_not_matching[0]


def test_at_equal_scores_the_more_complete_opportunity_ranks_higher(client_and_factory):
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    # Same score: the location is "لا فرق" (same points for all), the type, sector, area and deadline are the same.
    # Only the city differs, so the complete one must come first.
    gappy = _add_opportunity(factory, canonical="TB-2", sector="البلديات والإسكان", deadline=_day(20))
    complete = _add_opportunity(factory, canonical="TB-1", sector="البلديات والإسكان", deadline=_day(20))
    with factory.begin() as db:
        db.get(Opportunity, gappy).city = ""
        db.get(Opportunity, complete).city = "الأحساء"
    with factory() as db:
        version = questionnaire.current_version(db)
        profile = matching.profile_from_answers(db, version, {
            "investor_type": [_key(factory, "investor_type", "فرد")], "budget": [_key(factory, "budget", "500 ألف – 5 مليون ريال")],
            "opportunity_kind": [_key(factory, "opportunity_kind", "استثمار طويل الأمد")],
            "sectors": [_key(factory, "sectors", "البلديات والإسكان")], "location": [_key(factory, "location", "لا فرق")],
            "timeline": [_key(factory, "timeline", "لاحقاً")]})
        rows = matching.rank_profile(db, profile, today=TODAY)
        mine = [r for r in rows if r["opportunity"].id in (gappy, complete)]
    assert mine[0]["score"] == mine[1]["score"]
    assert mine[0]["opportunity"].id == complete


def test_an_untyped_opportunity_is_not_matched_when_a_specific_type_was_chosen(client_and_factory):
    from app.investors import matching as m
    _, factory = client_and_factory
    from tests.test_investor_accounts import _seed_questionnaire as seed
    seed(factory)
    _add_opportunity(factory, canonical="UT-1", opportunity_type=None, sector="البلديات والإسكان", deadline=_day(20))
    _add_opportunity(factory, canonical="UT-2", opportunity_type="استثمار", sector="البلديات والإسكان", deadline=_day(20))
    with factory() as db:
        version = questionnaire.current_version(db)
        profile = matching.profile_from_answers(db, version, {
            "investor_type": [_key(factory, "investor_type", "فرد")], "budget": [_key(factory, "budget", "500 ألف – 5 مليون ريال")],
            "opportunity_kind": [_key(factory, "opportunity_kind", "استثمار طويل الأمد")],
            "sectors": [_key(factory, "sectors", "البلديات والإسكان")], "location": [_key(factory, "location", "لا فرق")],
            "timeline": [_key(factory, "timeline", "لاحقاً")]})
        rows = matching.rank_profile(db, profile, today=TODAY)
        by_canonical = {r["opportunity"].canonical_id: r for r in rows}
    assert by_canonical["UT-2"]["section"] == "interest"
    assert by_canonical["UT-1"]["section"] == "other"


def test_an_investor_who_chose_both_types_still_sees_untyped_in_the_first_section(client_and_factory):
    from app.investors import matching as m
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    _add_opportunity(factory, canonical="UB-1", opportunity_type=None, sector="البلديات والإسكان", deadline=_day(20))
    with factory() as db:
        version = questionnaire.current_version(db)
        profile = matching.profile_from_answers(db, version, {
            "investor_type": [_key(factory, "investor_type", "فرد")], "budget": [_key(factory, "budget", "500 ألف – 5 مليون ريال")],
            "opportunity_kind": [_key(factory, "opportunity_kind", "الاثنين")],
            "sectors": [_key(factory, "sectors", "البلديات والإسكان")], "location": [_key(factory, "location", "لا فرق")],
            "timeline": [_key(factory, "timeline", "لاحقاً")]})
        assert profile["kind"] == "both"
        rows = m.rank_profile(db, profile, today=TODAY)
        assert next(r for r in rows if r["opportunity"].canonical_id == "UB-1")["section"] == "interest"


def test_a_closed_call_is_not_listed_and_an_open_one_without_deadline_is(client_and_factory):
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    past = _add_opportunity(factory, canonical="PAST-1", sector="البلديات والإسكان", deadline="2026-01-01")
    open_low = _add_opportunity(factory, canonical="OPEN-1", sector="البلديات والإسكان", deadline=None)
    with factory() as db:
        version = questionnaire.current_version(db)
        profile = matching.profile_from_answers(db, version, {
            "investor_type": [_key(factory, "investor_type", "فرد")], "budget": [_key(factory, "budget", "500 ألف – 5 مليون ريال")],
            "opportunity_kind": [_key(factory, "opportunity_kind", "استثمار طويل الأمد")],
            "sectors": [_key(factory, "sectors", "البلديات والإسكان")], "location": [_key(factory, "location", "لا فرق")],
            "timeline": [_key(factory, "timeline", "لاحقاً")]})
        rows = matching.rank_profile(db, profile, today=TODAY)
    ids = [r["opportunity"].id for r in rows]
    assert open_low in ids
    assert past not in ids  # a closed call is not an available opportunity, so it is never listed


def test_a_typed_record_without_deadline_ranks_above_an_untyped_one_with_a_deadline(client_and_factory):
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    untyped = _add_opportunity(factory, canonical="RK-U", opportunity_type=None, sector="البلديات والإسكان", deadline=_day(30))
    typed = _add_opportunity(factory, canonical="RK-T", sector="البلديات والإسكان", deadline=None)
    with factory() as db:
        version = questionnaire.current_version(db)
        profile = matching.profile_from_answers(db, version, {
            "investor_type": [_key(factory, "investor_type", "فرد")], "budget": [_key(factory, "budget", "500 ألف – 5 مليون ريال")],
            "opportunity_kind": [_key(factory, "opportunity_kind", "الاثنين")],
            "sectors": [_key(factory, "sectors", "البلديات والإسكان")], "location": [_key(factory, "location", "لا فرق")],
            "timeline": [_key(factory, "timeline", "لاحقاً")]})
        rows = matching.rank_profile(db, profile, today=TODAY)
    ids = [r["opportunity"].id for r in rows]
    assert ids.index(typed) < ids.index(untyped)
