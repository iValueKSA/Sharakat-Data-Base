"""«الإحاطة التنفيذية» (phase 4B, owner request 2026-12-20): access (exec_view), KPI numbers equal their lists and the
strategy counts, the greeting by Saudi time, each decision rule at its boundary, priority and the maximum of three,
the empty sentence, the start-page change rule, no annual targets, plain Arabic copy, and the colour rules.
Fresh SQLite database per test; deterministic code only; no runtime AI."""
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import availability, briefing, landing, main, permissions, security, strategy
from app.models import Base, DuplicateCandidate, Opportunity, OpportunityConflict, SystemSetting, User
from scripts import seed_role_features

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)

class _FrozenDatetime(datetime):
    """The page reads the clock at request time. Freeze it at NOW so these tests do not depend on the real day."""
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

ROOT = Path(__file__).resolve().parents[1]


def _opportunity(session, key, sector, deadline=None):
    session.add(Opportunity(canonical_id=f"EB-{key}", title_ar=f"فرصة {key}", normalized_title=f"فرصة {key}",
                            primary_publication_platform="fixture", status="متاحة", sector=sector,
                            location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                            data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                            last_updated_at=NOW, created_at=NOW, updated_at=NOW, submission_deadline=deadline))
    session.flush()


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "datetime", _FrozenDatetime)  # the page endpoints read the clock in app/main.py
    monkeypatch.setattr(availability, "local_today", lambda now=None: date(2026, 12, 20))  # "available" uses the Riyadh day
    monkeypatch.setattr(main, "local_today", lambda now=None: date(2026, 12, 20))
    monkeypatch.setattr(security, "SessionLocal", factory)
    people = {}
    with factory() as db:
        for key, role in (("admin", "admin"), ("exec", "exec-vp"), ("gm", "general-director"), ("staff", "analyst")):
            user = User(email=f"{key}@example.test", display_name=f"اسم {key}", role=role, password_hash="", is_active=True)
            db.add(user)
            db.flush()
            people[key] = {"id": user.id, "cookie": security.new_session(db, user)}
        db.commit()
    with factory() as db:
        seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
        _opportunity(db, "t1", "السياحة")
        _opportunity(db, "t2", "السياحة")
        _opportunity(db, "e1", "التعليم")
        _opportunity(db, "none", None)
        db.commit()
    return TestClient(main.app), people, factory


def as_(people, key):
    return {security.SESSION_COOKIE: people[key]["cookie"]}


def _briefing(client, people, key="exec"):
    return client.get("/api/executive-briefing", cookies=as_(people, key) if key else None)


# ---- access

def test_exec_view_is_enforced_visitors_and_others_get_403(env):
    client, people, _factory = env
    assert _briefing(client, people, key=None).status_code == 403, "a visitor gets no data"
    assert _briefing(client, people, "staff").status_code == 403
    assert _briefing(client, people, "gm").status_code == 403, "the general director does not get exec_view by default"
    assert _briefing(client, people, "exec").status_code == 200
    assert _briefing(client, people, "admin").status_code == 200


def test_exec_view_is_a_catalog_permission_with_the_defaults():
    assert "exec_view" in permissions.PERMISSION_KEYS
    labels = {key: label for key, label, _group in permissions.PERMISSIONS}
    assert labels["exec_view"] == "الإحاطة التنفيذية"
    assert "exec_view" in permissions.DEFAULT_ROLES["exec-vp"]["permissions"]
    assert "exec_view" not in permissions.DEFAULT_ROLES["general-director"]["permissions"]


def test_the_executive_page_is_hidden_from_the_others_in_the_markup():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-view="exec" data-perm="exec_view"' in html
    assert 'id="view-exec"' in html and 'id="view-exec" aria-label="الإحاطة التنفيذية" data-perm="exec_view"' in html


# ---- KPI numbers equal their lists and the strategy counts

def test_kpi_numbers_equal_the_strategy_counts_and_their_lists(env):
    client, people, _factory = env
    strat = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    total = strat["counts"]["available_total"]
    data = _briefing(client, people).json()
    available, alignment, concentration = data["kpis"]
    assert available["number"] == str(total) == str(total), "the same available definition as the overview"
    linked = sum(strat["counts"]["ahda"]["objectives"].values())
    assert alignment["number"] == briefing.pct_text(linked / total * 100)
    top = max(strat["content"]["alahsa"]["pillars"], key=lambda p: strat["counts"]["alahsa"]["items"].get(p["id"], 0))
    assert concentration["number"] == briefing.pct_text(strat["counts"]["alahsa"]["items"][top["id"]] / total * 100)
    assert concentration["sentence"] == f"من الفرص ضمن «{top['title']}»"
    assert all(kpi["href"].startswith("?view=") for kpi in data["kpis"]), "every number opens the list behind it"


def test_the_alignment_sentence_names_the_largest_ahda_pillar(env):
    client, people, _factory = env
    data = _briefing(client, people).json()
    assert data["kpis"][0]["sentence"] == "رصيد الأحساء الحالي من الفرص المطروحة عبر جميع المصادر"
    assert "أكبر ركيزة في هيئة التطوير" in data["kpis"][1]["sentence"] or data["kpis"][1]["sentence"] == "لا توجد فرص مرتبطة بركائز الهيئة حالياً"


def test_percentages_drop_a_zero_decimal_and_keep_one_decimal():
    assert briefing.pct_text(50) == "50%"
    assert briefing.pct_text(50.4) == "50.4%"
    assert briefing.pct_text(33.333) == "33.3%"


# ---- greeting by Saudi time (UTC+3): before 12:00 morning, from 12:00 evening

@pytest.mark.parametrize("utc_hour,utc_minute,expected", [(8, 59, "صباح الخير"), (9, 0, "مساء الخير"), (20, 59, "مساء الخير"), (21, 0, "صباح الخير")])
def test_the_greeting_follows_the_saudi_clock(utc_hour, utc_minute, expected):
    local = briefing.saudi_now(datetime(2026, 12, 20, utc_hour, utc_minute, tzinfo=timezone.utc))
    assert briefing.greeting(local) == expected
    assert briefing.title_line(local) == f"{expected}، هذا ما يستحق انتباهك اليوم"


def test_the_header_line_is_in_arabic_with_the_saudi_date():
    local = briefing.saudi_now(datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc))  # Sunday 20 Dec 2026 in Riyadh
    assert briefing.header_line(local) == "الإحاطة التنفيذية · الأحد 20 ديسمبر 2026"


# ---- the decision rules: each at its boundary, in priority order, at most three

def _points(**overrides):
    facts = {"ahda_zero": [], "alahsa_zero": [], "decision_old": 0, "top_pillar": None, "top_share_pct": 0.0, "closing_14": 0}
    facts.update(overrides)
    return briefing.decision_points(**facts)


def test_r1_triggers_for_a_zero_pillar_and_names_both_when_there_are_two():
    one = _points(ahda_zero=["الاستدامة"])
    assert one[0]["text"] == "ركيزة «الاستدامة» بلا أي فرصة مطروحة حالياً" and one[0]["rule"] == "R1"
    assert one[0]["caption"] == briefing.HOUSE_NAME["ahda"]
    two = _points(ahda_zero=["أ", "ب"])
    assert len(two) == 1 and two[0]["text"] == "ركيزتا «أ» و«ب» بلا أي فرصة مطروحة حالياً"


def _al(name, count, sectors):
    return {"name": name, "count": count, "sectors": sectors}


def _ah(name, count, mapped):
    return {"name": name, "count": count, "mapped": mapped}


def test_r1_alahsa_mapped_zero_triggers():
    assert briefing.mapped_zero_pillars({"alahsa": [_al("الصحة", 0, ["الصحة"])], "ahda": []})["alahsa"] == ["الصحة"]


def test_r1_alahsa_unmapped_never_triggers():
    # «التخطيط والتطوير» with no mapped sectors: not an investment gap, even at 0
    assert briefing.mapped_zero_pillars({"alahsa": [_al("التخطيط والتطوير", 0, [])], "ahda": []})["alahsa"] == []


def test_r1_alahsa_mapped_with_some_available_does_not_trigger():
    assert briefing.mapped_zero_pillars({"alahsa": [_al("السياحة", 3, ["السياحة"])], "ahda": []})["alahsa"] == []


def test_r1_ahda_mapped_zero_triggers():
    assert briefing.mapped_zero_pillars({"alahsa": [], "ahda": [_ah("التمكين", 0, True)]})["ahda"] == ["التمكين"]


def test_r1_ahda_unmapped_never_triggers():
    # «التخطيط والتطوير»: no objective of this pillar has a sector in the AHDA mapping
    assert briefing.mapped_zero_pillars({"alahsa": [], "ahda": [_ah("التخطيط والتطوير", 0, False)]})["ahda"] == []


def test_r1_ahda_mapped_with_some_available_does_not_trigger():
    assert briefing.mapped_zero_pillars({"alahsa": [], "ahda": [_ah("التمكين", 2, True)]})["ahda"] == []


def test_r1_unmapped_zero_gives_no_decision_point():
    figures = {"alahsa": [_al("التخطيط والتطوير", 0, [])], "ahda": [_ah("التخطيط والتطوير", 0, False)]}
    gaps = briefing.mapped_zero_pillars(figures)
    assert gaps == {"ahda": [], "alahsa": []}
    assert briefing.decision_points(ahda_zero=gaps["ahda"], alahsa_zero=gaps["alahsa"], decision_old=0, top_pillar=None,
                                    top_share_pct=0.0, closing_14=0) == []


def test_r1_ahda_mapping_is_read_from_the_objectives(env):
    client, people, factory = env
    # the live content: at least the mapped check must be a boolean per AHDA pillar
    from app.main import _visitor_visible_conditions
    with factory() as db:
        facts = briefing.collect_facts(db, _visitor_visible_conditions(), NOW)
    figures = briefing.pillar_figures(facts)
    assert figures["ahda"] and all(isinstance(p["mapped"], bool) for p in figures["ahda"])


def test_r1_gives_at_most_one_point_per_house():
    both = _points(ahda_zero=["أ"], alahsa_zero=["ب"])
    assert [p["caption"] for p in both] == [briefing.HOUSE_NAME["ahda"], briefing.HOUSE_NAME["alahsa"]]
    assert all(p["rule"] == "R1" for p in both)


def test_r2_boundary_is_five_old_items():
    assert _points(decision_old=4) == []
    five = _points(decision_old=5)
    assert five[0]["rule"] == "R2" and five[0]["text"] == "5 عناصر في انتظار قرار منذ أكثر من شهر"


def test_r3_boundary_is_strictly_above_half():
    pillar = {"name": "السياحة", "sectors": []}
    assert _points(top_pillar=pillar, top_share_pct=50.0) == [], "exactly 50% does not trigger"
    above = _points(top_pillar=pillar, top_share_pct=50.1)
    assert above[0]["rule"] == "R3" and above[0]["text"] == "تتركز 50.1% من الفرص في «السياحة»"


def test_r4_triggers_from_one_closing_source_stated_deadline():
    assert _points(closing_14=0) == []
    one = _points(closing_14=1)
    assert one[0]["rule"] == "R4" and one[0]["text"] == "فرصة واحدة تُغلق خلال أسبوعين" and one[0]["caption"] == "حسب نص المصدر"


def test_at_most_three_points_in_priority_order():
    everything = _points(ahda_zero=["أ"], alahsa_zero=["ب"], decision_old=9, top_pillar={"name": "ج", "sectors": []},
                         top_share_pct=60.0, closing_14=2)
    assert [p["rule"] for p in everything] == ["R1", "R1", "R2"]
    assert len(everything) == briefing.MAX_POINTS


def test_r4_counts_available_source_dated_deadlines_from_today_to_plus_14_only(env):
    _client, _people, factory = env
    # Saudi date of NOW (2026-12-20 12:00 Riyadh). Make the boundary rows available and dated.
    with factory() as db:
        _opportunity(db, "d-today", "السياحة", "2026-12-20")       # today: counted
        _opportunity(db, "d-plus14", "السياحة", "2027-01-03")      # +14: counted
        _opportunity(db, "d-plus15", "السياحة", "2027-01-04")      # +15: not counted
        _opportunity(db, "d-past", "السياحة", "2026-12-19")        # past: not counted
        _opportunity(db, "d-none", "السياحة", None)                 # no source date: not counted
        _opportunity(db, "d-text", "السياحة", "قريباً")              # not a calendar date: not counted
        db.commit()
    from app.main import _visitor_visible_conditions
    with factory() as db:
        facts = briefing.collect_facts(db, _visitor_visible_conditions(), NOW)
    assert facts["seeded"] and facts["today"].isoformat() == "2026-12-20"
    assert facts["horizon"].isoformat() == "2027-01-03"
    assert facts["closing_14"] == 2, "only today and +14 count; past, +15, empty and text do not"


def test_none_triggered_gives_the_empty_sentence():
    assert _points() == []
    assert briefing.EMPTY_POINTS_TEXT == "لا توجد نقاط تستدعي قراراً اليوم"


def test_the_thresholds_are_named_constants():
    assert (briefing.DECISION_AGE_DAYS, briefing.DECISION_MIN_COUNT, briefing.CONCENTRATION_PCT, briefing.CLOSING_WINDOW_DAYS) == (30, 5, 50.0, 14)


def test_a_source_stated_deadline_must_be_a_calendar_date():
    assert briefing.deadline_day("2026-12-25") is not None
    assert briefing.deadline_day("") is None and briefing.deadline_day(None) is None
    assert briefing.deadline_day("2026-13-40") is None and briefing.deadline_day("قريبًا") is None


def test_old_decisions_count_only_open_items_older_than_the_cutoff(env):
    _client, _people, factory = env
    cutoff_now = NOW
    with factory() as db:
        db.add(DuplicateCandidate(left_opportunity_id=1, right_opportunity_id=2, confidence_score=0.9, status="PENDING",
                                  created_at=datetime(2026, 11, 1, tzinfo=timezone.utc)))           # old, open: counted
        db.add(DuplicateCandidate(left_opportunity_id=1, right_opportunity_id=2, confidence_score=0.9, status="PENDING",
                                  created_at=datetime(2026, 12, 15, tzinfo=timezone.utc)))          # recent: not counted
        db.add(DuplicateCandidate(left_opportunity_id=1, right_opportunity_id=2, confidence_score=0.9, status="RESOLVED",
                                  created_at=datetime(2026, 10, 1, tzinfo=timezone.utc)))           # resolved: not counted
        db.add(OpportunityConflict(opportunity_id=1, field_name="title_ar", selected_value="a", conflicting_value="b",
                                   source_id=1, source_record_id=1, detected_at=datetime(2026, 10, 20, tzinfo=timezone.utc),
                                   status="OPEN"))                                                  # old, open: counted
        db.commit()
        cutoff = cutoff_now.replace(tzinfo=timezone.utc) - briefing.timedelta(days=briefing.DECISION_AGE_DAYS)
        assert briefing.count_old_decisions(db, cutoff) == 2


# ---- the start page: moves exec-vp from the interim page only while it is still that page

def _set_landing(factory, roles):
    with factory() as db:
        strategy.write_envelope(db, landing.LANDING_KEY, {"roles": roles}, actor_id=None, event="TEST_LANDING")
        db.commit()


def test_the_start_page_moves_only_from_the_interim_page(env):
    _client, _people, factory = env
    _set_landing(factory, {"exec-vp": {"page": "strategy", "fallback": None}})
    with factory() as db:
        plan = [item for item in landing.seed_landing_plan(db) if item["target"] == "role_landing:exec-vp"]
        assert plan and plan[0]["action"] == "change" and plan[0]["value"] == {"page": "exec", "fallback": None}
    seed_role_features.run(apply=True, session_factory=factory)
    with factory() as db:
        stored = db.scalar(select(SystemSetting.value).where(SystemSetting.key == landing.LANDING_KEY))
        assert '"exec-vp": {"page": "exec"' in stored
    again = seed_role_features.run(apply=False, session_factory=factory)
    assert not [i for i in again["plan"] if i["target"] == "role_landing:exec-vp" and i["action"] != "skip"]


@pytest.mark.parametrize("chosen", ["overview", "review", "exec"])
def test_a_start_page_chosen_by_someone_is_never_changed(env, chosen):
    _client, _people, factory = env
    _set_landing(factory, {"exec-vp": {"page": chosen, "fallback": None}})
    with factory() as db:
        item = [i for i in landing.seed_landing_plan(db) if i["target"] == "role_landing:exec-vp"][0]
        assert item["action"] == "skip"


def test_exec_is_a_start_page_only_for_a_role_that_holds_exec_view(env):
    _client, _people, _factory = env
    assert landing.pick_landing({"page": "exec"}, {"exec_view"}) == "exec"
    assert landing.pick_landing({"page": "exec"}, {"view_overview"}) == "overview", "without exec_view the start page falls back"


# ---- copy and colour

def _shown_text(data):
    values = [data["header"], data["title"], data["detail_note"], data["strategy_text"], data["empty_text"]]
    for kpi in data["kpis"]:
        values += [kpi["label"], kpi["number"], kpi["sentence"]]
    for point in data["points"]:
        values += [point["text"], point["caption"]]
    return [value for value in values if value]


def test_no_english_or_internal_ids_on_the_page(env):
    client, people, _factory = env
    data = _briefing(client, people).json()
    for text in _shown_text(data):
        assert not re.search(r"[A-Za-z]", text), f"English on the page: {text}"
        assert not re.search(r"\b(?:sector|ahda|alahsa)[:_]", text), text


def test_no_annual_targets_anywhere():
    files = [ROOT / "app" / "briefing.py", ROOT / "app" / "landing.py", ROOT / "app" / "permissions.py",
             ROOT / "app" / "seed" / "role_features.json", ROOT / "app" / "static" / "executive-briefing.js"]
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"annual|ANNUAL|سنوي|سنوية|target_value|targets_manage|تارجت", text, re.I), path.name
    assert not any("target" in key for key in permissions.PERMISSION_KEYS)


def test_the_eye_comfort_rules_for_the_executive_page():
    css = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    block = css[css.index("/* «الإحاطة التنفيذية»"):]
    assert "box-shadow" not in block, "no glow"
    assert block.count("var(--brand-gold") == 1, "the gold appears once, as a thin line"
    assert "height: 3px" in block
    js = (ROOT / "app" / "static" / "executive-briefing.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js, "text is set with textContent only"
    assert "<button" not in js and "exec-kpi-line" in js
