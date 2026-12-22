"""«المتابعة التشغيلية» (phase 4C, owner request 2026-12-20): ops_view enforced; banner equals the open review items;
the 0-state; card numbers equal their lists and the review/verifier definitions; age buckets at 7 and 30 days; the five
oldest in order; funnel stages and «غير متاح بعد»; the week boundary (Sunday to Saturday, Saudi time); the weekly PDF
numbers equal the page; NO staff names or per-person numbers on the page or in the PDF; sidebar badges hidden at 0;
the counted-noun helper; one outlined CTA; plain Arabic, no ids. Fresh SQLite database per test; no runtime AI."""
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import availability, briefing, landing, main, operations, operations_pdf, security, strategy
from app.models import (AuditEvent, Base, DuplicateCandidate, InvestorAccount, LocationReview, Opportunity,
                        OpportunityConflict, QualificationReview, SystemSetting, User)
from scripts import seed_role_features
from tests.managed_defaults import seed_for_tests

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)  # Sunday 20 Dec 2026, 12:00 in Riyadh

class _FrozenDatetime(datetime):
    """The page reads the clock at request time. Freeze it at NOW so these tests do not depend on the real day."""
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

ROOT = Path(__file__).resolve().parents[1]


def _master(session, key, *, owner="جهة", area=10.0, city="الأحساء", sector="السياحة", kind="استثمار",
            deadline=None, first_seen=NOW, status="متاحة", merged=None):
    row = Opportunity(canonical_id=f"OPS-{key}", title_ar=f"فرصة {key}", normalized_title=f"فرصة {key}",
                      primary_publication_platform="منصة فرص", status=status, sector=sector, city=city,
                      opportunity_owner=owner, land_area_sqm=area, opportunity_type=kind,
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=first_seen, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW, submission_deadline=deadline,
                      merged_into_id=merged)
    session.add(row)
    session.flush()
    return row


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
            user = User(email=f"{key}@example.test", display_name=f"سعد{key}", role=role, password_hash="", is_active=True)
            db.add(user)
            db.flush()
            people[key] = {"id": user.id, "name": user.display_name, "cookie": security.new_session(db, user)}
        db.commit()
    with factory() as db:
        seed_for_tests(factory, actor_id=None)
        db.commit()
    return TestClient(main.app), people, factory


def as_(people, key):
    return {security.SESSION_COOKIE: people[key]["cookie"]}


def _briefing(client, people, key="gm"):
    return client.get("/api/operations-briefing", cookies=as_(people, key) if key else None)


def _add_open_items(factory, *, count_dup=0, count_conflict=0, count_loc=0, count_qual=0, created=NOW, status="PENDING"):
    with factory() as db:
        a = _master(db, f"a{count_dup}{count_conflict}{count_loc}{count_qual}-{created.day}{status}")
        b = _master(db, f"b{count_dup}{count_conflict}{count_loc}{count_qual}-{created.day}{status}")
        for _ in range(count_dup):
            db.add(DuplicateCandidate(left_opportunity_id=a.id, right_opportunity_id=b.id, confidence_score=0.9,
                                      status=status, created_at=created))
        for _ in range(count_conflict):
            db.add(OpportunityConflict(opportunity_id=a.id, field_name="opportunity_owner", selected_value="x",
                                       conflicting_value="y", source_id=1, source_record_id=1, detected_at=created,
                                       status="OPEN"))
        for i in range(count_loc):
            db.add(LocationReview(source_id=1, external_id=f"L{i}-{created.day}", title="موقع", evidence="",
                                  confidence_score=0.5, reason="", status=status, created_at=created))
        for i in range(count_qual):
            db.add(QualificationReview(source_id=1, external_id=f"Q{i}-{created.day}", title="تأهيل",
                                       source_url="https://example.test/q", reason="", status=status, created_at=created))
        db.commit()


# ---- access

def test_ops_view_is_enforced(env):
    client, people, _factory = env
    assert _briefing(client, people, key=None).status_code == 403, "a visitor gets no data"
    assert _briefing(client, people, "staff").status_code == 403
    assert _briefing(client, people, "exec").status_code == 403, "the executive VP is not the operations user by default"
    assert _briefing(client, people, "gm").status_code == 200
    assert _briefing(client, people, "admin").status_code == 200


def test_ops_view_is_a_catalog_permission_with_the_default():
    from app import permissions
    assert "ops_view" in permissions.PERMISSION_KEYS
    assert "ops_view" in permissions.DEFAULT_ROLES["general-director"]["permissions"]
    assert "ops_view" not in permissions.DEFAULT_ROLES["analyst"]["permissions"]


# ---- the decision banner and the queue

def test_banner_zero_state_has_no_button(env):
    client, people, _factory = env
    data = _briefing(client, people).json()
    assert data["banner"]["count"] == 0 and data["banner"]["button"] is None
    assert data["banner"]["text"] == "لا توجد عناصر بانتظار قرارك"
    assert data["banner"]["tone"] == "success"


def test_banner_counts_the_open_review_items_of_the_four_tables(env):
    client, people, factory = env
    _add_open_items(factory, count_dup=2, count_conflict=1, count_loc=1, count_qual=1)
    _add_open_items(factory, count_dup=1, status="RESOLVED")  # resolved: not counted
    data = _briefing(client, people).json()
    assert data["banner"]["count"] == 5
    assert data["banner"]["text"] == "يحتاج قرارك الآن: 5 عناصر"
    assert data["banner"]["button"] == "ابدأ المراجعة" and data["banner"]["href"] == "?view=review"
    assert data["cards"][0]["number"] == "5"


def test_banner_uses_the_counted_noun_helper_for_one_item(env):
    client, people, factory = env
    _add_open_items(factory, count_dup=1)
    assert _briefing(client, people).json()["banner"]["text"] == "يحتاج قرارك الآن: عنصر واحد"


def test_age_tones_at_seven_and_thirty_days():
    assert operations.age_tone(0) == "success" and operations.age_tone(6) == "success"
    assert operations.age_tone(7) == "warning" and operations.age_tone(30) == "warning"
    assert operations.age_tone(31) == "danger"


def test_queue_card_is_danger_only_with_five_items_older_than_thirty_days(env):
    client, people, factory = env
    old = NOW - timedelta(days=40)
    _add_open_items(factory, count_dup=4, created=old)
    assert _briefing(client, people).json()["cards"][0]["tone"] == "warning"
    _add_open_items(factory, count_dup=1, created=old)
    card = _briefing(client, people).json()["cards"][0]
    assert card["tone"] == "danger" and card["sub"] == "منها 5 عناصر أقدم من 30 يوماً"


def test_five_oldest_items_come_oldest_first(env):
    client, people, factory = env
    for days in (3, 50, 12, 90, 7, 20, 1):
        _add_open_items(factory, count_loc=1, created=NOW - timedelta(days=days))
    rows = _briefing(client, people).json()["oldest"]
    assert len(rows) == 5
    ages = [row["age"] for row in rows]
    assert ages == sorted(ages, reverse=True) and ages[0] == 90
    assert {row["type"] for row in rows} == {"بانتظار الاعتماد"}


def test_zero_queue_counts_are_zero():
    assert operations.decision_queue([]) == {"open": 0, "old": 0}


# ---- cards equal their lists and the verifier definitions

def test_quality_card_counts_available_opportunities_with_an_issue(env):
    client, people, factory = env
    with factory() as db:
        _master(db, "no-owner", owner="")
        _master(db, "no-area", area=None)
        _master(db, "clean")
        _master(db, "old-merged", merged=1)  # merged: not available, not counted
        db.commit()
    data = _briefing(client, people).json()
    quality = data["cards"][1]
    assert quality["number"] == "2"
    assert "بلا جهة مالكة: 1" in quality["sub"] and "بلا مساحة: 1" in quality["sub"]
    total = data["details"]["quality_total"]
    assert total["owner"] == 1 and total["area"] == 1 and total["dead_link"] == 0
    assert len(data["details"]["quality"]["owner"]) == 1


def test_rental_with_unstated_duration_is_a_quality_issue(env):
    client, people, factory = env
    with factory() as db:
        _master(db, "rent", kind="تأجير مؤقت")
        db.commit()
    data = _briefing(client, people).json()
    assert data["details"]["quality_total"]["rental_duration"] == 1


def test_deadline_card_uses_the_briefing_rule_and_states_the_coverage(env):
    client, people, factory = env
    with factory() as db:
        _master(db, "d-today", deadline="2026-12-20")
        _master(db, "d-plus14", deadline="2027-01-03")
        _master(db, "d-plus15", deadline="2027-01-04")
        _master(db, "d-none", deadline=None)
        db.commit()
    card = _briefing(client, people).json()["cards"][2]
    assert card["number"] == "2"
    assert card["sub"] == "حسب نص المصدر · التغطية: 3 من 4"
    assert card["title"] == "تواريخ إغلاق خلال 14 يوماً"


def test_investor_card_counts_only_pending_approvals(env):
    client, people, factory = env
    with factory() as db:
        db.add(InvestorAccount(email="a@example.test", display_name="م", mobile="1", password_hash="x",
                               status="PENDING_APPROVAL"))
        db.add(InvestorAccount(email="b@example.test", display_name="ن", mobile="1", password_hash="x",
                               status="PENDING_VERIFICATION"))
        db.add(InvestorAccount(email="c@example.test", display_name="س", mobile="1", password_hash="x", status="ACTIVE"))
        db.commit()
    card = _briefing(client, people).json()["cards"][3]
    assert card["number"] == "1" and card["tone"] == "warning"


# ---- the funnel

def test_funnel_stages_and_not_available_yet(env):
    client, people, factory = env
    with factory() as db:
        _master(db, "f1")
        _master(db, "f2")
        db.commit()
    stages = _briefing(client, people).json()["funnel"]
    assert [s["label"] for s in stages] == ["مرصودة", "قيد المراجعة", "معتمدة", "منشورة", "عليها اهتمام", "مطروحة / مرساة"]
    by_key = {s["key"]: s for s in stages}
    assert by_key["approved"]["text"] == "غير متاح بعد" and by_key["approved"]["count"] is None
    assert by_key["offered"]["text"] == "غير متاح بعد" and by_key["offered"]["count"] is None
    assert by_key["published"]["count"] == 2
    assert by_key["seen"]["count"] == 2 and by_key["seen"]["share"] == 100.0
    assert by_key["published"]["conversion"] is None, "no conversion across a stage that has no source field"
    assert by_key["interest"]["conversion"] == 0.0, "favourites are measured against the published count (2)"


# ---- the week (Sunday to Saturday, Saudi time)

def test_week_window_runs_from_sunday_to_saturday_in_saudi_time():
    sunday_noon = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    saturday_late = datetime(2026, 12, 26, 20, 30, tzinfo=timezone.utc)  # Saturday 23:30 Riyadh
    monday = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
    assert operations.week_window(sunday_noon)["start"].isoformat() == "2026-12-20"
    assert operations.week_window(saturday_late)["start"].isoformat() == "2026-12-20"
    assert operations.week_window(saturday_late)["end"].isoformat() == "2026-12-26"
    assert operations.week_window(monday)["start"].isoformat() == "2026-12-20"


def test_weekly_decisions_count_one_total_inside_the_week(env):
    client, people, factory = env
    inside = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)
    outside = datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)
    with factory() as db:
        db.add(AuditEvent(user_id=people["gm"]["id"], event_type="REVIEW_FIELD_KEEP", created_at=inside))
        db.add(AuditEvent(user_id=people["admin"]["id"], event_type="REVIEW_FIELD_KEEP", created_at=inside))
        db.add(AuditEvent(user_id=people["admin"]["id"], event_type="REVIEW_FIELD_KEEP", created_at=outside))
        db.commit()
    weekly = _briefing(client, people).json()["weekly"]
    assert weekly["decisions"] == 2
    assert isinstance(weekly["decisions"], int)


def test_new_this_week_counts_available_opportunities_first_seen_in_the_week(env):
    client, people, factory = env
    with factory() as db:
        _master(db, "w-in", first_seen=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc))
        _master(db, "w-out", first_seen=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
        db.commit()
    weekly = _briefing(client, people).json()["weekly"]
    assert weekly["new_total"] == 1
    assert weekly["by_source"] == [["منصة فرص", 1]]


# ---- the PDF equals the page, and no staff name appears anywhere

def test_weekly_pdf_numbers_equal_the_page(env, monkeypatch):
    client, people, factory = env
    _add_open_items(factory, count_dup=3)
    with factory() as db:
        _master(db, "p1", first_seen=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc))
        db.commit()
    captured = {}

    def fake_render(html_text, **_kwargs):
        captured["html"] = html_text
        return b"%PDF-1.4 test"

    import app.executive_pdf as executive_pdf
    monkeypatch.setattr(executive_pdf, "render_pdf", fake_render)
    response = client.get("/api/operations-weekly.pdf", cookies=as_(people, "gm"))
    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    page = _briefing(client, people).json()
    html_text = captured["html"]
    assert f'<b>{page["weekly"]["new_total"]}</b>' in html_text
    assert f'<b>{page["weekly"]["decisions"]}</b>' in html_text
    assert f'<b>{page["weekly"]["older"]}</b>' in html_text
    assert page["weekly"]["label"] in html_text


def test_no_staff_name_or_per_person_number_on_the_page_or_the_pdf(env, monkeypatch):
    client, people, factory = env
    _add_open_items(factory, count_dup=1)
    with factory() as db:
        db.add(AuditEvent(user_id=people["staff"]["id"], event_type="REVIEW_FIELD_KEEP",
                          created_at=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)))
        db.commit()
    page_text = json.dumps(_briefing(client, people).json(), ensure_ascii=False)
    import app.executive_pdf as executive_pdf
    captured = {}
    monkeypatch.setattr(executive_pdf, "render_pdf", lambda html_text, **_k: captured.setdefault("html", html_text) and b"%PDF")
    client.get("/api/operations-weekly.pdf", cookies=as_(people, "gm"))
    for key in ("admin", "exec", "gm", "staff"):
        name = people[key]["name"]
        assert name not in page_text, "a staff name must not appear on the page"
        assert name not in captured["html"], "a staff name must not appear in the PDF"


def test_the_pdf_has_no_user_breakdown_source():
    source = (ROOT / "app" / "operations.py").read_text(encoding="utf-8")
    pdf_source = (ROOT / "app" / "operations_pdf.py").read_text(encoding="utf-8")
    assert "user_id" not in re.sub(r"#.*", "", pdf_source), "the PDF never reads who made a decision"
    assert "display_name" not in source and "display_name" not in pdf_source


# ---- sidebar badges

def test_nav_badges_show_only_what_the_user_may_see(env):
    client, people, factory = env
    _add_open_items(factory, count_dup=2)
    gm = client.get("/api/nav-badges", cookies=as_(people, "gm")).json()
    assert {k: gm[k] for k in ("review", "investors")} == {"review": 2, "investors": 0}
    staff = client.get("/api/nav-badges", cookies=as_(people, "staff")).json()
    assert {k: staff[k] for k in ("review", "investors")} == {"review": 2, "investors": None}, \
        "general staff may decide reviews but not approve investors"
    exec_user = client.get("/api/nav-badges", cookies=as_(people, "exec")).json()
    assert {k: exec_user[k] for k in ("review", "investors")} == {"review": None, "investors": None}
    assert "alerts" in exec_user, "the alert count key is always present (null when the user may not see alerts)"


def test_nav_badges_are_hidden_at_zero_in_the_page_script():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "node.hidden = !shown;" in js and "setNavBadge(\"reviewCount\", counts.review)" in js
    assert 'setNavBadge("investorsCount", counts.investors)' in js


# ---- the start page (the change rule)

def test_the_general_director_start_page_moves_only_from_the_review_page(env):
    _client, _people, factory = env
    with factory() as db:
        strategy.write_envelope(db, landing.LANDING_KEY, {"roles": {"general-director": {"page": "review", "fallback": None}}},
                                actor_id=None, event="TEST_LANDING")
        db.commit()
    with factory() as db:
        item = [i for i in landing.seed_landing_plan(db) if i["target"] == "role_landing:general-director"][0]
        assert item["action"] == "change" and item["value"] == {"page": "ops", "fallback": None}
    with factory() as db:
        strategy.write_envelope(db, landing.LANDING_KEY, {"roles": {"general-director": {"page": "overview", "fallback": None}}},
                                actor_id=None, event="TEST_LANDING")
        db.commit()
    with factory() as db:
        item = [i for i in landing.seed_landing_plan(db) if i["target"] == "role_landing:general-director"][0]
        assert item["action"] == "skip"


# ---- markup, copy and colour

def test_the_page_is_in_the_menu_and_writes_text_only():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-view="ops" data-perm="ops_view"' in html and 'id="view-ops"' in html
    assert 'data-view="review"' in html and 'id="reviewCount"' in html
    js = (ROOT / "app" / "static" / "operations-page.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js, "text is set with textContent only"


def test_counted_noun_helper_is_used_by_the_operations_code():
    source = (ROOT / "app" / "operations.py").read_text(encoding="utf-8")
    assert "from .arabic_count import counted" in source and "counted(" in source
    briefing_source = (ROOT / "app" / "briefing.py").read_text(encoding="utf-8")
    assert "from .arabic_count import counted" in briefing_source


def test_no_english_or_internal_ids_in_the_page_text(env):
    client, people, factory = env
    _add_open_items(factory, count_dup=1, count_loc=1)
    data = _briefing(client, people).json()
    texts = [data["header"], data["title"], data["banner"]["text"], data["banner"]["sub"], data["weekly"]["label"]]
    texts += [c["title"] + " " + c["sub"] for c in data["cards"]]
    texts += [row["type"] for row in data["oldest"]] + [s["label"] for s in data["funnel"]]
    for text in texts:
        assert not re.search(r"[A-Za-z_]", text), text
        assert not re.search(r"\b(?:review|opportunity|status|id)\b", text), text


def test_one_outlined_cta_and_no_glow_in_the_ops_styles():
    css = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    block = css[css.index("/* «المتابعة التشغيلية»"):]
    assert "box-shadow" not in block and "text-shadow" not in block
    outline = re.search(r"\.ops-outline-button \{([^}]*)\}", block).group(1)
    assert "background: transparent" in outline
    assert "border-right: 4px solid" in block, "status is a 4px border on the right"
    assert "rgba(245, 158, 11, 0.12)" in block or "rgba(52, 211, 153, 0.12)" in block


def test_the_funnel_and_quality_bars_use_the_shared_rtl_helper():
    js = (ROOT / "app" / "static" / "operations-page.js").read_text(encoding="utf-8")
    assert "rtl-bar" in js and "rtl-bar-fill" in js
    assert "rtl-bar-fill" in (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
