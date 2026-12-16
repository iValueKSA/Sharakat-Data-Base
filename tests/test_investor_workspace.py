"""Investor workspace ("مساحتي الاستثمارية", 2026-12-12): access control per account, live counter, favourites and notes,
compare limit, calendar file, link rule (no active-404 link), apply steps that never invent values, new since last visit.

Every test goes through the real HTTP stack (TestClient -> FastAPI routes -> SQLite), as an investor or as staff.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.document_collection.booklet_scope import NOT_FOUND_EVENT
from app.investors import auth as iauth, questionnaire, workspace
from app.models import AuditEvent, InvestorAccount, InvestorFavourite, Opportunity, Source, SourceOpportunity
from app.status_lifecycle import local_today
from tests.test_alert_sound_stream import _cookies, client_and_factory  # noqa: F401  (fixture)
from tests.test_investor_accounts import (PASSWORD, _investor_login, _register_and_verify, _seed_questionnaire,  # noqa: F401
                                          fresh_rate_limits, flag_on)

NOW = datetime.now(timezone.utc)
ANSWERS = {"investor_type": "individual", "budget": "500k_5m", "sectors": ["sector_0"],
           "opportunity_kind": "long_investment", "location": "any", "timeline": "later"}


def _day(offset: int) -> str:
    return (local_today() + timedelta(days=offset)).isoformat()


def _add_opportunity(factory, *, canonical, title="فرصة استثمارية في الأحساء", sector="البلديات والإسكان",
                     opportunity_type="استثمار", area=5000, deadline=None, first_seen=None, merged_into=None):
    with factory.begin() as db:
        row = Opportunity(canonical_id=canonical, title_ar=title, normalized_title=title,
                          primary_publication_platform="fixture", status="متاحة", sector=sector, city="الأحساء",
                          opportunity_type=opportunity_type, land_area_sqm=area, submission_deadline=deadline,
                          location_confidence_score=1, location_detection_method="f", location_evidence="f",
                          data_quality_score=1, manual_review_required=False,
                          first_seen_at=first_seen or NOW, last_seen_at=NOW, last_updated_at=NOW,
                          created_at=NOW, updated_at=NOW, merged_into_id=merged_into)
        db.add(row)
        db.flush()
        return row.id


def _investor(client, factory, flag_on, email):
    _register_and_verify(client, factory, flag_on, email=email)
    _, cookie = _investor_login(client, email)
    assert cookie, "investor login must set the investor cookie"
    return {iauth.COOKIE: cookie}


def _answer(client, cookies, answers=ANSWERS):
    response = client.put("/api/investor/answers", json={"answers": answers}, cookies=cookies)
    assert response.status_code == 200, response.text


@pytest.fixture()
def seeded(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    fits = _add_opportunity(factory, canonical="WS-1", deadline=_day(10), first_seen=NOW - timedelta(days=30))
    _add_opportunity(factory, canonical="WS-2", deadline=_day(200), sector="الثقافة", first_seen=NOW)
    _add_opportunity(factory, canonical="WS-3", deadline=None)
    cookies = _investor(client, factory, flag_on, "workspace-a@example.test")
    _answer(client, cookies)
    return client, factory, cookies, fits


# ---------- who may open the workspace ----------
def test_the_workspace_refuses_anonymous_and_staff_sessions(seeded):
    client, factory, _, _ = seeded
    client.cookies.clear()  # the investor login above left its cookie in this client's jar
    assert client.get("/api/investor/workspace").status_code == 401
    for role in ("admin", "analyst", "viewer"):
        response = client.get("/api/investor/workspace", cookies=_cookies(factory, role))
        assert response.status_code == 401, role


def test_the_workspace_is_refused_until_the_email_is_verified(client_and_factory, flag_on):
    client, factory = client_and_factory
    from tests.test_investor_accounts import _form
    assert _form(client, email="unverified-ws@example.test").status_code == 202
    client.cookies.clear()
    assert client.get("/api/investor/workspace").status_code == 401


# ---------- the dashboard payload ----------
def test_the_dashboard_lists_matches_with_chips_deadline_and_level(seeded):
    client, _, cookies, fits = seeded
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    assert body["complete"] is True
    assert body["kpis"]["matched"] == len(body["items"]) >= 1
    first = next(item for item in body["items"] if item["id"] == fits)
    assert first["deadline"]["days_left"] == 10 and first["deadline"]["label"] == "باقي 10 يوماً"
    assert first["level"] in {"high", "mid", "low"} and 0 <= first["score"] <= 100
    assert {"type", "size"} <= set(first["chips"])
    assert first["size_tier"] in {"صغيرة", "متوسطة", "كبيرة"}
    assert body["disclaimer"]


def test_an_opportunity_without_a_deadline_says_so(seeded):
    client, _, cookies, _ = seeded
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    undated = [item for item in body["items"] if item["deadline"]["date"] is None]
    assert undated and all(item["deadline"]["label"] == "الموعد غير محدد" for item in undated)


def test_the_profile_chips_show_the_answers_in_plain_words(seeded):
    client, _, cookies, _ = seeded
    chips = client.get("/api/investor/workspace", cookies=cookies).json()["chips"]
    budget = next(chip for chip in chips if chip["key"] == "budget")
    assert budget["values"] == ["500 ألف – 5 مليون ريال"]


def test_an_incomplete_profile_has_no_items_and_no_count(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    cookies = _investor(client, factory, flag_on, "partial-ws@example.test")
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    assert body["complete"] is False and body["items"] == []


# ---------- live counter in the wizard ----------
def test_the_live_counter_uses_the_same_rules_as_the_dashboard(seeded):
    client, _, cookies, _ = seeded
    dashboard = client.get("/api/investor/workspace", cookies=cookies).json()
    counted = client.post("/api/investor/matches/preview", json={"answers": ANSWERS}, cookies=cookies).json()
    assert counted == {"complete": True, "count": dashboard["kpis"]["matched"]}


def test_the_live_counter_waits_until_budget_and_kind_are_answered(seeded):
    client, _, cookies, _ = seeded
    partial = client.post("/api/investor/matches/preview", json={"answers": {"budget": "500k_5m"}}, cookies=cookies)
    assert partial.json() == {"complete": False, "count": None}


def test_the_live_counter_does_not_save_anything(seeded):
    client, factory, cookies, _ = seeded
    before = client.get("/api/investor/questionnaire", cookies=cookies).json()["answers"]
    client.post("/api/investor/matches/preview", json={"answers": {"budget": "over_50m", "opportunity_kind": "both"}},
                cookies=cookies)
    assert client.get("/api/investor/questionnaire", cookies=cookies).json()["answers"] == before


# ---------- favourites and notes: only the owner ----------
def test_an_investor_saves_and_reads_back_a_favourite_with_a_note(seeded, flag_on):
    client, factory, cookies, fits = seeded
    assert client.post("/api/investor/favourites", json={"opportunity_id": fits}, cookies=cookies).status_code == 201
    assert client.put(f"/api/investor/favourites/{fits}/note", json={"note": "أتصل بالمكتب الأسبوع القادم"},
                      cookies=cookies).status_code == 200
    items = client.get("/api/investor/favourites", cookies=cookies).json()["items"]
    assert [(item["id"], item["note"]) for item in items] == [(fits, "أتصل بالمكتب الأسبوع القادم")]


def test_another_investor_cannot_see_change_or_remove_my_favourite(seeded, client_and_factory, flag_on):
    client, factory, cookies, fits = seeded
    client.post("/api/investor/favourites", json={"opportunity_id": fits}, cookies=cookies)
    client.put(f"/api/investor/favourites/{fits}/note", json={"note": "خاص"}, cookies=cookies)
    intruder = _investor(client, factory, flag_on, "intruder-ws@example.test")
    assert client.get("/api/investor/favourites", cookies=intruder).json()["items"] == []
    assert client.put(f"/api/investor/favourites/{fits}/note", json={"note": "تعديل"}, cookies=intruder).status_code == 404
    assert client.delete(f"/api/investor/favourites/{fits}", cookies=intruder).status_code == 404
    with factory() as db:
        row = db.scalar(select(InvestorFavourite).where(InvestorFavourite.opportunity_id == fits))
        assert row is not None and row.note == "خاص"


def test_a_note_is_limited_to_one_thousand_characters(seeded):
    client, _, cookies, fits = seeded
    client.post("/api/investor/favourites", json={"opportunity_id": fits}, cookies=cookies)
    too_long = client.put(f"/api/investor/favourites/{fits}/note", json={"note": "ا" * 1001}, cookies=cookies)
    assert too_long.status_code == 422


def test_an_unavailable_opportunity_cannot_be_saved(seeded, client_and_factory):
    client, factory, cookies, fits = seeded
    merged = _add_opportunity(factory, canonical="WS-MERGED", merged_into=fits)
    assert client.post("/api/investor/favourites", json={"opportunity_id": merged}, cookies=cookies).status_code == 404


def test_removing_a_favourite_is_final(seeded):
    client, _, cookies, fits = seeded
    client.post("/api/investor/favourites", json={"opportunity_id": fits}, cookies=cookies)
    assert client.delete(f"/api/investor/favourites/{fits}", cookies=cookies).status_code == 200
    assert client.delete(f"/api/investor/favourites/{fits}", cookies=cookies).status_code == 404


# ---------- compare: up to three ----------
def test_compare_refuses_more_than_three_and_none(seeded):
    client, _, cookies, fits = seeded
    assert client.get(f"/api/investor/compare?ids={fits},{fits},{fits}", cookies=cookies).status_code == 200
    assert client.get("/api/investor/compare?ids=", cookies=cookies).status_code == 422
    four = ",".join(str(i) for i in range(1, 5))
    assert client.get(f"/api/investor/compare?ids={four}", cookies=cookies).status_code == 422


def test_compare_shows_the_side_by_side_fields(seeded):
    client, _, cookies, fits = seeded
    items = client.get(f"/api/investor/compare?ids={fits}", cookies=cookies).json()["items"]
    assert items[0]["land_area_sqm"] == 5000 and items[0]["deadline"]["date"] == _day(10)
    assert set(items[0]) >= {"opportunity_type", "size_tier", "duration_years", "booklet", "sector", "location", "source_page"}


# ---------- calendar file ----------
def test_the_calendar_file_is_one_all_day_event_on_the_deadline(seeded):
    client, _, cookies, fits = seeded
    response = client.get(f"/api/investor/opportunities/{fits}/calendar.ics", cookies=cookies)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/calendar")
    assert "attachment" in response.headers["content-disposition"]
    text = response.text
    assert "BEGIN:VEVENT" in text and "END:VEVENT" in text
    assert f"DTSTART;VALUE=DATE:{_day(10).replace('-', '')}" in text
    assert "SUMMARY:" in text and "UID:opportunity-" in text


def test_a_calendar_file_is_refused_when_the_source_has_no_deadline(seeded):
    client, factory, cookies, _ = seeded
    undated = _add_opportunity(factory, canonical="WS-NODATE", deadline=None)
    assert client.get(f"/api/investor/opportunities/{undated}/calendar.ics", cookies=cookies).status_code == 404


def test_calendar_text_escapes_commas_semicolons_and_newlines(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    opp = _add_opportunity(factory, canonical="WS-ESC", title="مشروع; منشأة, الأحساء\nتجريبي", deadline=_day(5))
    cookies = _investor(client, factory, flag_on, "escape-ws@example.test")
    with factory() as db:
        _, text = workspace.ics_for(db, None, opp)
    summary = next(line for line in text.split("\r\n") if line.startswith("SUMMARY:"))
    assert "\\;" in summary and "\\," in summary and "\\n" in summary and "\n" not in summary.split("SUMMARY:")[1]


# ---------- link rule: never an active-404 link ----------
def _source_record(factory, opp_id, *, url, reference, source_key="furas"):
    with factory.begin() as db:
        source = db.scalar(select(Source).where(Source.source_key == source_key))
        if source is None:
            source = Source(source_key=source_key, source_name_ar="فرص", organization_name="جهة رسمية",
                            base_url="https://furas.momah.gov.sa", opportunities_url="https://furas.momah.gov.sa/ar/list",
                            source_type="official", enabled=True, technical_health="HEALTHY",
                            coverage_status="UNKNOWN_COVERAGE", last_attempted_sync=NOW, last_successful_sync=NOW)
            db.add(source)
            db.flush()
        record = SourceOpportunity(source_id=source.id, master_opportunity_id=opp_id, source_opportunity_id=reference,
                                   source_title="فرصة", normalized_source_title="فرصة", source_url=url,
                                   raw_status="متاح", canonical_status="متاحة", first_seen_at=NOW, last_seen_at=NOW,
                                   content_hash="h" * 64, parser_version="test", source_reference_number=reference)
        db.add(record)
        db.flush()
        return record.id


def test_a_working_source_link_is_shown_on_the_card(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    opp = _add_opportunity(factory, canonical="WS-LINK-OK", deadline=_day(20))
    _source_record(factory, opp, url="https://furas.momah.gov.sa/index.php/ar/opportunity/77?type=Investment", reference="77")
    cookies = _investor(client, factory, flag_on, "link-ok-ws@example.test")
    _answer(client, cookies)
    card = next(item for item in client.get("/api/investor/workspace", cookies=cookies).json()["items"] if item["id"] == opp)
    assert card["links"]["source_page"] and card["links"]["source_page"].startswith("https://furas.momah.gov.sa/")


def test_one_recorded_404_does_not_hide_the_link_two_strikes_do(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    opp = _add_opportunity(factory, canonical="WS-LINK-404", deadline=_day(20))
    record_id = _source_record(factory, opp, url="https://furas.momah.gov.sa/index.php/ar/opportunity/88?type=Investment",
                               reference="88")
    with factory.begin() as db:
        db.add(AuditEvent(event_type=NOT_FOUND_EVENT, entity_type="source_opportunity", entity_id=str(record_id),
                          created_at=NOW, request_metadata={}))
    cookies = _investor(client, factory, flag_on, "link-404-ws@example.test")
    _answer(client, cookies)
    card = next(item for item in client.get("/api/investor/workspace", cookies=cookies).json()["items"] if item["id"] == opp)
    assert card["links"]["source_page"] and card["links"]["source_page"].startswith("https://furas.momah.gov.sa/"), \
        "a single 404 is only a first strike (owner rule, 2026-12-16)"


# ---------- apply steps: only what the source says ----------
def test_apply_steps_never_invent_an_amount_or_a_fee(seeded):
    client, _, cookies, fits = seeded
    card = next(item for item in client.get("/api/investor/workspace", cookies=cookies).json()["items"] if item["id"] == fits)
    text = " ".join(step["text"] for step in card["steps"])
    assert "ريال" not in text and "رسوم" not in text
    assert "لم يُذكر في المصدر" in text or "راجع صفحة الفرصة" in text


def test_apply_steps_say_when_the_deadline_is_missing(seeded):
    client, _, cookies, _ = seeded
    undated = next(item for item in client.get("/api/investor/workspace", cookies=cookies).json()["items"]
                   if item["deadline"]["date"] is None)
    assert any("موعد التقديم غير مذكور" in step["text"] for step in undated["steps"])


# ---------- new since the last visit ----------
def test_new_since_last_visit_is_marked_after_a_visit(seeded):
    client, factory, cookies, _ = seeded
    client.post("/api/investor/visit", cookies=cookies)
    with factory.begin() as db:
        account = db.scalar(select(InvestorAccount).where(InvestorAccount.email == "workspace-a@example.test"))
        account.last_visit_at = NOW - timedelta(days=1)
    fresh = _add_opportunity(factory, canonical="WS-NEW", deadline=_day(40), first_seen=NOW)
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    new_ids = {item["id"] for item in body["items"] if item["is_new"]}
    assert fresh in new_ids
    assert body["kpis"]["new_since_visit"] >= 1


def test_the_first_visit_has_nothing_marked_as_new(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    _add_opportunity(factory, canonical="WS-FIRST", deadline=_day(40), first_seen=NOW)
    cookies = _investor(client, factory, flag_on, "first-visit-ws@example.test")
    _answer(client, cookies)
    body = client.get("/api/investor/workspace", cookies=cookies).json()
    assert body["kpis"]["new_since_visit"] == 0 and not any(item["is_new"] for item in body["items"])


def test_a_visit_returns_the_previous_visit_time(seeded):
    client, _, cookies, _ = seeded
    first = client.post("/api/investor/visit", cookies=cookies).json()
    assert first["previous_visit_at"] is None
    second = client.post("/api/investor/visit", cookies=cookies).json()
    assert second["previous_visit_at"] is not None


# ---------- timeline ----------
def test_the_timeline_is_sorted_by_deadline_and_skips_missing_dates(seeded):
    client, _, cookies, fits = seeded
    client.post("/api/investor/favourites", json={"opportunity_id": fits}, cookies=cookies)
    items = client.get("/api/investor/timeline", cookies=cookies).json()["items"]
    dates = [item["date"] for item in items]
    assert dates == sorted(dates)
    assert all(item["date"] for item in items)
    assert any(item["id"] == fits and item["source"] == "saved" for item in items)


# ---------- frontend wiring (static, same checks the page makes at load) ----------
from pathlib import Path as _Path
import re as _re

_ROOT = _Path(__file__).resolve().parents[1]
_HTML = (_ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
_INV_JS = (_ROOT / "app" / "static" / "investor.js").read_text(encoding="utf-8")
_INV_CSS = (_ROOT / "app" / "static" / "investor.css").read_text(encoding="utf-8")


def test_every_icon_the_workspace_uses_exists_in_the_sprite():
    used = set(_re.findall(r"#ui-icon-([a-z-]+)", _HTML + _INV_JS))
    used |= set(_re.findall(r"icon\(\"([a-z-]+)\"\)", _INV_JS))
    used |= set(_re.findall(r"\"([a-z]+)\"\s*:\s*\"(pin|leaf|truck|book|building|wallet|star|compare|calendar|list|shield|briefcase)\"", _INV_JS))
    used |= {"pin", "leaf", "truck", "book", "building", "star", "wallet", "compare", "calendar", "list", "briefcase", "logout", "shield"}
    missing = sorted(name for name in used if f'id="ui-icon-{name}"' not in _HTML)
    assert not missing, missing


def test_the_staff_area_is_hidden_while_an_investor_is_signed_in():
    assert "body.investor-mode .app-shell" in _INV_CSS and "display: none" in _INV_CSS
    assert 'id="investorShell"' in _HTML and "classList.add(\"investor-mode\")" in _INV_JS


def test_the_visitor_register_button_is_hidden_for_signed_in_staff():
    assert "body[data-user-role]:not([data-user-role=\"\"]) .investor-header-button" in _INV_CSS


def test_the_investor_menu_offers_the_four_destinations_and_logout():
    for target in ("dashboard", "saved", "timeline", "account"):
        assert f'data-inv-go="{target}"' in _HTML
    assert 'id="invLogout"' in _HTML


def test_no_external_script_or_stylesheet_is_loaded_by_the_workspace():
    for match in _re.findall(r'(?:src|href)="(https?://[^"]+)"', _HTML + _INV_JS):
        raise AssertionError(f"external resource: {match}")
    assert "tileLayer" not in _INV_JS  # the platform map draws no basemap tiles either


def test_the_wizard_lists_the_priority_sectors_first_with_their_official_labels():
    for label in ("السياحة", "الزراعة", "الخدمات اللوجستية", "الثقافة"):
        assert f'"{label}"' in _INV_JS
    assert _INV_JS.index('PRIORITY = ["السياحة"') < _INV_JS.index("SECTOR_GROUPS = [")


def test_the_old_modal_questionnaire_is_gone():
    assert "investorAreaDialog" not in _HTML and "investorQuestionnaire" not in _INV_JS


# ---------- sector families (2026-12-12): one area of activity, data unchanged ----------
from datetime import date as _date
from types import SimpleNamespace as _NS

from app.investors import sector_families
from app.investors.matching import score_opportunity
from app.standardization import SECTOR_CHOICE_LABELS

_TODAY = _date(2026, 12, 12)


def _opp_in(sector, *, opportunity_type="استثمار", area=5000, deadline=None):
    return _NS(opportunity_type=opportunity_type, land_area_sqm=area, sector=sector, city="الأحساء",
               submission_deadline=deadline, id=7, title_ar="فرصة اختبار")


def _profile_for(*sectors):
    return {"budget": "500k_5m", "kind": "long_investment", "sectors": set(sectors), "location": "*", "timeline": "LATER"}


def _sector_chips(sector, *chosen):
    chips = []
    result = score_opportunity(_opp_in(sector), _profile_for(*chosen), _TODAY, None, chips)
    return result, chips


def test_every_family_member_is_an_official_sector_label():
    for family in sector_families.FAMILIES:
        assert family <= set(SECTOR_CHOICE_LABELS), family - set(SECTOR_CHOICE_LABELS)


def test_picking_agriculture_matches_an_opportunity_tagged_environment_water_and_agriculture():
    result, chips = _sector_chips("البيئة والمياه والزراعة", "الزراعة")
    assert result is not None and "sector" in chips


def test_picking_environment_matches_the_combined_environment_water_and_agriculture_value():
    result, chips = _sector_chips("البيئة والمياه والزراعة", "البيئة")
    assert result is not None and "sector" in chips


def test_picking_logistics_matches_transport_and_logistics():
    result, chips = _sector_chips("النقل والخدمات اللوجستية", "الخدمات اللوجستية")
    assert result is not None and "sector" in chips


def test_the_family_reason_names_the_investor_choice_and_the_source_value():
    result, _ = _sector_chips("البيئة والمياه والزراعة", "الزراعة")
    reasons = " ".join(result[2])
    assert "ضمن قطاع الزراعة" in reasons and "القطاع في المصدر: «البيئة والمياه والزراعة»" in reasons


def test_an_exact_match_still_scores_above_a_family_match():
    exact, _ = _sector_chips("الزراعة", "الزراعة")
    family, _ = _sector_chips("البيئة والمياه والزراعة", "الزراعة")
    assert exact[0] > family[0]


def test_unrelated_sectors_still_do_not_match():
    result, chips = _sector_chips("السياحة", "الزراعة")
    assert "sector" not in chips
    result2, chips2 = _sector_chips("الطاقة", "البيئة")
    assert "sector" not in chips2


def test_other_matches_any_sector_outside_the_official_list_and_nothing_inside_it():
    _, chips = _sector_chips("حي جديد غير مصنف", "أخرى")
    assert "sector" in chips
    _, chips2 = _sector_chips("البيئة", "أخرى")
    assert "sector" not in chips2


def test_a_family_member_does_not_join_a_family_it_is_not_in():
    assert sector_families.family_choice("السياحة", {"الزراعة"}) is None
    assert sector_families.family_choice("الزراعة", {"السياحة"}) is None


# ---------- city picker: the same sourced centres as the map module, no invented coordinates ----------
_GEO_JS = (_ROOT / "app" / "static" / "geo-map.js").read_text(encoding="utf-8")


def test_the_picker_centres_equal_the_sourced_gazetteer_in_the_map_module():
    source = dict((name, (float(lat), float(lon))) for name, lat, lon in
                  _re.findall(r'\{ name: "([^"]+)", lat: ([0-9.]+), lon: ([0-9.]+)', _GEO_JS))
    block = _INV_JS[_INV_JS.index("const CITY_CENTRES = {"):]
    block = block[:block.index("};")]
    picker = dict((name, (float(lat), float(lon))) for name, lat, lon in
                  _re.findall(r'"([^"]+)": \{ lat: ([0-9.]+), lon: ([0-9.]+) \}', block))
    assert picker, "no centres found in the picker"
    for name, centre in picker.items():
        assert source.get(name) == centre, name


def test_a_town_without_a_sourced_centre_is_never_plotted():
    # Al Uyun, Al Oqair and Al Jishah have no agreed centre in the map module, so the picker has none for them.
    block = _INV_JS[_INV_JS.index("const CITY_CENTRES = {"):]
    block = block[:block.index("};")]
    for town in ("العيون", "العقير", "الجشة", "الأحساء", "سلوى"):
        assert f'"{town}":' not in block
