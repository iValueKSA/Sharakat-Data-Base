"""Strategy houses (phases 1–2): seed command, permissions, endpoints, counts, edits, reproducibility.
Owner request, 2026-12-17. Fresh SQLite database per test; no runtime AI; the seed command is the only writer of defaults."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, permissions, security, strategy
from app.models import AuditEvent, Base, Opportunity, SystemSetting, User
from scripts import seed_role_features

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def _opportunity(session, key, sector, status="متاحة"):
    row = Opportunity(canonical_id=f"ST-{key}", title_ar=f"فرصة {key}", normalized_title=f"فرصة {key}",
                      primary_publication_platform="fixture", status=status, sector=sector,
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    session.add(row)
    session.flush()
    return row


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    people = {}
    with factory() as db:
        for key, role in (("admin", "admin"), ("exec", "exec-vp"), ("gm", "general-director"),
                          ("staff", "general-staff"), ("it", "it")):
            user = User(email=f"{key}@example.test", display_name=key, role=role, password_hash="", is_active=True)
            db.add(user)
            db.flush()
            people[key] = {"id": user.id, "cookie": security.new_session(db, user)}
        db.commit()
    return TestClient(main.app), people, factory


def as_(people, key):
    return {security.SESSION_COOKIE: people[key]["cookie"]}


def seed(factory):
    with factory() as db:
        report = seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    return report


def settings_snapshot(factory):
    with factory() as db:
        return {row.key: row.value for row in db.scalars(select(SystemSetting)).all()}


# ---- seed command

def test_dry_run_writes_nothing_and_prints_the_mapping_table(env):
    _client, _people, factory = env
    report = seed_role_features.run(apply=False, session_factory=factory)
    assert settings_snapshot(factory) == {}
    assert {row["sector_id"] for row in report["sector_mapping"]} >= {"sector:tourism", "sector:agriculture", "sector:education"}
    assert all("ahda" in row and "alahsa" in row for row in report["sector_mapping"])
    assert report["available_total"] == 0 and report["ahda_sum_incl_unlinked"] == 0


def test_apply_is_idempotent_and_a_second_run_changes_nothing(env):
    _client, _people, factory = env
    seed(factory)
    before = settings_snapshot(factory)
    again = seed_role_features.run(apply=True, session_factory=factory)
    assert settings_snapshot(factory) == before
    assert again.get("written") == [] and again.get("grants") == []


@pytest.mark.parametrize("job_state", ["RUNNING", "RETRYING"])
def test_seed_refuses_while_a_real_sync_job_is_running_or_retrying(env, job_state):
    from app.models import Source, SyncJob
    _client, _people, factory = env
    with factory() as db:
        source = Source(source_key="test-source", source_name_ar="اختبار", organization_name="اختبار",
                        base_url="https://example.test", opportunities_url="https://example.test/list")
        db.add(source)
        db.flush()
        db.add(SyncJob(source_id=source.id, started_at=NOW, status="running", job_state=job_state))
        db.commit()
    report = seed_role_features.run(apply=True, session_factory=factory)
    assert report["refused"] and report["exit_code"] == seed_role_features.EXIT_REFUSED_SYNC
    assert settings_snapshot(factory) == {}


def test_a_finished_sync_job_does_not_block_the_seed(env):
    from app.models import Source, SyncJob
    _client, _people, factory = env
    with factory() as db:
        source = Source(source_key="test-source", source_name_ar="اختبار", organization_name="اختبار",
                        base_url="https://example.test", opportunities_url="https://example.test/list")
        db.add(source)
        db.flush()
        db.add(SyncJob(source_id=source.id, started_at=NOW, status="completed", job_state="COMPLETED"))
        db.commit()
    report = seed_role_features.run(apply=True, session_factory=factory)
    assert not report.get("refused")


def test_admin_edit_survives_a_reseed(env):
    client, people, factory = env
    seed(factory)
    content = client.get("/api/strategy", cookies=as_(people, "admin")).json()["content"]
    content["alahsa"]["vision"] = "نص عدّله المشرف"
    assert client.put("/api/strategy/content", json={"content": content}, cookies=as_(people, "admin")).status_code == 200
    seed(factory)
    assert client.get("/api/strategy", cookies=as_(people, "admin")).json()["content"]["alahsa"]["vision"] == "نص عدّله المشرف"


def test_seed_grants_the_two_strategy_permissions_to_their_default_roles_only(env):
    _client, _people, factory = env
    seed(factory)
    with factory() as db:
        matrix = permissions.load_matrix(db)
    assert "strategy_view" in matrix["roles"]["exec-vp"]["permissions"]
    assert "strategy_view" in matrix["roles"]["general-director"]["permissions"]
    assert "strategy_view" not in matrix["roles"]["general-staff"]["permissions"]
    assert "strategy_manage" not in matrix["roles"]["general-director"]["permissions"]
    assert "strategy_manage" in permissions.role_permissions("admin", matrix)  # the locked admin holds every permission


def test_seed_never_regrants_a_permission_an_admin_removed(env):
    _client, _people, factory = env
    seed(factory)
    with factory() as db:
        matrix = permissions.load_matrix(db)
        roles = [{"key": k, "label": v["label"], "description": v["description"], "permissions": [p for p in v["permissions"] if p != "strategy_view"]}
                 for k, v in matrix["roles"].items() if k != "admin"]
        roles.append({"key": "admin", "label": "مشرف", "description": "", "permissions": sorted(permissions.ALL_PERMISSIONS)})
        permissions.save_matrix(db, None, matrix["version"], roles, {})
        db.commit()
    seed(factory)
    with factory() as db:
        assert "strategy_view" not in permissions.load_matrix(db)["roles"]["exec-vp"]["permissions"]


# ---- permissions and endpoints (server-side, from day one)

def test_every_new_permission_has_an_arabic_label_help_and_a_matrix_entry():
    for key in ("strategy_view", "strategy_manage"):
        assert key in permissions.ALL_PERMISSIONS
        labels = {k: label for k, label, _g in permissions.PERMISSIONS}
        assert any(ch for ch in labels[key] if "\u0600" <= ch <= "\u06ff")
        assert key in permissions.PERMISSION_HELP


def test_visitors_and_users_without_the_permission_get_403_with_no_data(env):
    client, people, factory = env
    seed(factory)
    assert client.get("/api/strategy").status_code == 403
    for who in ("staff", "it"):
        response = client.get("/api/strategy", cookies=as_(people, who))
        assert response.status_code == 403 and "counts" not in response.text and "content" not in response.text
    assert client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}).status_code == 403


def test_exec_can_view_but_cannot_edit_and_general_director_cannot_edit_by_default(env):
    client, people, factory = env
    seed(factory)
    assert client.get("/api/strategy", cookies=as_(people, "exec")).status_code == 200
    assert client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}, cookies=as_(people, "exec")).status_code == 403
    assert client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}, cookies=as_(people, "gm")).status_code == 403
    assert client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}, cookies=as_(people, "admin")).status_code == 200


def test_the_approval_tick_is_stored_and_audited(env):
    client, people, factory = env
    seed(factory)
    client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}, cookies=as_(people, "admin"))
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    assert state["approved"] == {"alahsa": False, "ahda": True} and state["can_manage"] is True
    with factory() as db:
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == "STRATEGY_APPROVAL_CHANGED")) is not None


# ---- counts: the overview's definition, one count per house, sums equal the available total

def _seed_opportunities(factory):
    with factory() as db:
        _opportunity(db, "t1", "السياحة")
        _opportunity(db, "t2", "السياحة")
        _opportunity(db, "e1", "التعليم")
        _opportunity(db, "none", None)
        _opportunity(db, "gone", "السياحة", status="منتهية")
        db.commit()


def test_counts_sum_to_the_overview_available_total_for_both_houses(env):
    client, people, factory = env
    seed(factory)
    _seed_opportunities(factory)
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    overview = client.get("/api/visitor/overview").json()
    total = state["counts"]["available_total"]
    assert total == overview["available"] == 4
    assert state["counts"]["ahda"]["sum"] == total
    assert state["counts"]["alahsa"]["sum"] == total
    assert state["counts"]["ahda"]["objectives"]["3.2"] == 2      # tourism → 3.2, once
    assert state["counts"]["ahda"]["objectives"]["2.2"] == 1      # education → 2.2
    assert state["counts"]["ahda"]["unlinked"] == 1                # no sector → غير مرتبط (no mapping row)
    assert state["counts"]["ahda"]["no_direct"] == 0
    assert state["counts"]["alahsa"]["items"]["tourism"] == 2
    assert state["counts"]["alahsa"]["no_direct"] == 1             # education: mapped on purpose to no pillar → لا ركيزة مباشرة
    assert state["counts"]["alahsa"]["unlinked"] == 1              # no sector → غير مرتبط


def test_editing_the_mapping_changes_the_counts_and_keeps_the_sums(env):
    client, people, factory = env
    seed(factory)
    _seed_opportunities(factory)
    mapping = client.get("/api/strategy", cookies=as_(people, "admin")).json()["mapping"]
    for row in mapping["rows"]:
        if row["sector_id"] == "sector:tourism":
            row["ahda_objective"] = "3.1"
    assert client.put("/api/strategy/mapping", json=mapping, cookies=as_(people, "admin")).status_code == 200
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    assert state["counts"]["ahda"]["objectives"]["3.1"] == 2 and state["counts"]["ahda"]["objectives"]["3.2"] == 0
    assert state["counts"]["ahda"]["sum"] == state["counts"]["available_total"]


def test_mapping_rejects_unknown_objectives_items_and_bad_sector_ids(env):
    client, people, factory = env
    seed(factory)
    base = client.get("/api/strategy", cookies=as_(people, "admin")).json()["mapping"]
    bad = [
        {"rows": [{"sector_id": "sector:tourism", "ahda_objective": "9.9", "alahsa_item": None}]},
        {"rows": [{"sector_id": "sector:tourism", "ahda_objective": None, "alahsa_item": "nope"}]},
        {"rows": [{"sector_id": "tourism", "ahda_objective": None, "alahsa_item": None}]},
        {"rows": [{"sector_id": "sector:tourism"}, {"sector_id": "sector:tourism"}]},
    ]
    for payload in bad:
        assert client.put("/api/strategy/mapping", json=payload, cookies=as_(people, "admin")).status_code == 422
    assert client.put("/api/strategy/mapping", json=base, cookies=as_(people, "admin")).status_code == 200


def test_content_edits_keep_ids_and_reject_markup_and_additions(env):
    client, people, factory = env
    seed(factory)
    content = client.get("/api/strategy", cookies=as_(people, "admin")).json()["content"]
    markup = json.loads(json.dumps(content))
    markup["ahda"]["vision"] = "<b>x</b>"
    assert client.put("/api/strategy/content", json={"content": markup}, cookies=as_(people, "admin")).status_code == 422
    added = json.loads(json.dumps(content))
    added["ahda"]["pillars"].append({"id": "07", "title": "جديد", "objectives": []})
    assert client.put("/api/strategy/content", json={"content": added}, cookies=as_(people, "admin")).status_code == 422
    assert client.put("/api/strategy/content", json={"content": content}, cookies=as_(people, "admin")).status_code == 200


# ---- reproducibility: fresh database, seed, then the expected state

def test_fresh_database_seed_gives_the_expected_state_and_a_second_run_changes_nothing(env):
    client, people, factory = env
    seed(factory)
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    assert state["seeded"] is True and state["approved"] == {"alahsa": False, "ahda": False}
    assert state["numbering"] == {"alahsa": False, "ahda": True}
    assert len(state["mapping"]["rows"]) == 11
    assert len(state["content"]["ahda"]["pillars"]) == 3 and len(state["content"]["ahda"]["enablers"]) == 3
    assert [i["id"] for i in state["content"]["alahsa"]["pillars"]] == ["tourism", "agriculture", "culture", "oasis-city"]
    with factory() as db:
        matrix = permissions.load_matrix(db)
    assert "strategy_view" in matrix["roles"]["exec-vp"]["permissions"]
    before = settings_snapshot(factory)
    seed(factory)
    assert settings_snapshot(factory) == before




# ---- labels, match keys, remainders, the form editor, export display, and the reproducibility run on alembic

def test_display_labels_are_arabic_and_match_keys_resolve_to_their_ids():
    from app.standardization import canonical_id
    rows = strategy.load_seed("strategy.json")["mapping"]["rows"]
    for row in rows:
        assert canonical_id("sector", row["match_key"]) == row["sector_id"], row
        assert not re.search(r"[A-Za-z]", row["sector_label"]), row
    by_id = {row["sector_id"]: row for row in rows}
    assert by_id["sector:real_estate"]["sector_label"] == "العقارات والإنشاءات" and by_id["sector:real_estate"]["match_key"] == "real_estate"
    assert by_id["sector:sports"]["alahsa_item"] == "tourism" and by_id["sector:sports"]["ahda_objective"] == "3.2"


def test_no_english_text_on_the_strategy_page_or_in_its_editor():
    html = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    start = html.index('<section class="page-view" id="view-strategy"')
    section = html[start:html.index('</section>\n', html.index('id="strategyEditor"')) + len('</section>\n')]
    visible = re.sub(r"<[^>]+>", " ", section)
    assert not re.search(r"\b[a-z_]{4,}\b", visible.replace("strategy", "")), re.findall(r"\b[a-z_]{4,}\b", visible)[:5]


def test_a_stored_raw_sector_key_is_displayed_as_its_canonical_arabic_label(env):
    from app.authority_sector import authority_label_for
    from app.models import Opportunity, OpportunityAuthoritySector
    from app.standardization import canonical_value
    _client, _people, factory = env
    with factory() as db:
        opp = _opportunity(db, "re1", "real_estate")
        db.add(OpportunityAuthoritySector(opportunity_id=opp.id, sector="real_estate", rule_id="TEST", decided_by="test",
                                          reason="", classifier_version="test", decided_at=NOW))
        db.commit()
        assert authority_label_for(db.get(Opportunity, opp.id)) == "العقارات والإنشاءات"
        assert canonical_value("sector", "real_estate") == "العقارات والإنشاءات"


def test_the_content_editor_is_a_form_with_fixed_ids_and_no_raw_json_box():
    html = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    assert "strategyContentJson" not in html and 'id="strategyContentForm"' in html
    assert "function stBuildContentForm" in js and "function stReadContentForm" in js
    assert 'data-path' in js and "JSON.parse(JSON.stringify(base))" in js


def test_remainders_are_shown_as_two_lines_in_both_houses():
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    assert '"لا ركيزة مباشرة"' in js and '"لا هدف مباشر"' in js and js.count('"غير مرتبط"') >= 2


def test_reproducibility_on_a_fresh_temporary_database_via_alembic(tmp_path, monkeypatch):
    """Fresh SQLite file -> alembic upgrade head -> seed --apply -> expected state; a second run changes nothing;
    an admin edit survives a re-run."""
    import os
    import subprocess
    import sys
    from sqlalchemy import create_engine as make_engine
    url = f"sqlite:///{(tmp_path / 'repro.db').as_posix()}"
    # A subprocess: migrations build their engine from DATABASE_URL at import, so the test process must not reuse one.
    env = {**os.environ, "DATABASE_URL": url, "ENVIRONMENT": "test", "PYTHONIOENCODING": "utf-8"}
    completed = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=str(ROOT), env=env,
                               capture_output=True, text=True, timeout=600)
    assert completed.returncode == 0, completed.stderr[-800:]
    engine = make_engine(url, connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    with factory() as db:
        for key, role in (("admin", "admin"), ("exec", "exec-vp")):
            user = User(email=f"{key}@example.test", display_name=key, role=role, password_hash="", is_active=True)
            db.add(user); db.flush()
            security.new_session(db, user)
        db.commit()
        cookie = security.new_session(db, db.scalar(select(User).where(User.email == "admin@example.test")))
        db.commit()
    client = TestClient(main.app)
    seed_role_features.run(apply=True, session_factory=factory)
    state = client.get("/api/strategy", cookies={security.SESSION_COOKIE: cookie}).json()
    assert state["seeded"] is True and len(state["mapping"]["rows"]) == 11
    assert state["counts"]["ahda"]["sum"] == state["counts"]["available_total"] == 0
    before = settings_snapshot(factory)
    seed_role_features.run(apply=True, session_factory=factory)
    assert settings_snapshot(factory) == before
    content = state["content"]
    content["alahsa"]["vision"] = "تعديل المشرف على الرؤية"
    assert client.put("/api/strategy/content", json={"content": content}, cookies={security.SESSION_COOKIE: cookie}).status_code == 200
    seed_role_features.run(apply=True, session_factory=factory)
    assert client.get("/api/strategy", cookies={security.SESSION_COOKIE: cookie}).json()["content"]["alahsa"]["vision"] == "تعديل المشرف على الرؤية"
    engine.dispose()


# ---- design round 2026-12-19: tabs, optional mission/values/objectives, description fill, admin-edit tracking, layout

def _content_payload(client, people, key):
    return client.get("/api/strategy", cookies=as_(people, key)).json()["content"]


def test_admin_save_with_optional_alahsa_fields_round_trips_and_validates(env):
    client, people, factory = env
    seed(factory)
    content = _content_payload(client, people, "admin")
    content["alahsa"]["mission"] = "رسالة تجريبية للبيت"
    content["alahsa"]["values"] = ["قيمة أولى", "", "", ""]
    content["alahsa"]["pillars"][0]["objectives"][0]["text"] = "هدف تجريبي"
    ok = client.put("/api/strategy/content", json={"content": content}, cookies=as_(people, "admin"))
    assert ok.status_code == 200 and ok.json()["changed_fields"] >= 3
    stored = client.get("/api/strategy", cookies=as_(people, "admin")).json()["content"]["alahsa"]
    assert stored["mission"] == "رسالة تجريبية للبيت" and stored["values"][0] == "قيمة أولى"
    assert stored["pillars"][0]["objectives"][0]["text"] == "هدف تجريبي"
    bad = _content_payload(client, people, "admin")
    bad["alahsa"]["values"] = ["a", "b", "c", "d", "e"]
    assert client.put("/api/strategy/content", json={"content": bad}, cookies=as_(people, "admin")).status_code == 422
    bad = _content_payload(client, people, "admin")
    bad["alahsa"]["pillars"][1]["objectives"].append({"id": "2.9", "text": "هدف مضاف"})
    assert client.put("/api/strategy/content", json={"content": bad}, cookies=as_(people, "admin")).status_code == 422


def test_old_stored_content_is_completed_from_the_seed_structure_on_read(env):
    client, people, factory = env
    seed(factory)
    with factory() as db:
        stored = strategy.read_envelope(db, strategy.CONTENT_KEY)["data"]
        for key in ("mission",):
            stored["alahsa"].pop(key, None)
        stored["alahsa"].pop("values", None)
        for pillar in stored["alahsa"]["pillars"]:
            pillar.pop("objectives", None)
        strategy.write_envelope(db, strategy.CONTENT_KEY, stored, actor_id=None, event="TEST_OLD_SHAPE", now=NOW)
        db.commit()
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    alahsa = state["content"]["alahsa"]
    assert alahsa["mission"] == "" and alahsa["values"] == ["", "", "", ""]
    assert [len(p["objectives"]) for p in alahsa["pillars"]] == [3, 3, 3, 3]


def test_seed_fills_only_empty_alahsa_descriptions_and_never_refills_an_admin_edit(env):
    client, people, factory = env
    seed(factory)
    with factory() as db:
        stored = strategy.read_envelope(db, strategy.CONTENT_KEY)["data"]
        stored["alahsa"]["pillars"][0]["description"] = ""          # empty: the seed may fill it
        stored["alahsa"]["enablers"][0]["description"] = "نص قديم"   # has text: kept
        stored["alahsa"]["enablers"][1]["description"] = ""          # an admin cleared it: kept empty
        strategy.write_envelope(db, strategy.CONTENT_KEY, stored, actor_id=None, event="TEST_SETUP", now=NOW)
        strategy.write_envelope(db, strategy.EDITS_KEY, {"paths": ["alahsa.enablers.1.description"]}, actor_id=None, event="TEST_SETUP", now=NOW)
        db.commit()
    with factory() as db:
        plan = {item["target"]: item for item in strategy.seed_description_plan(db)}
        assert plan["strategy.content:alahsa.pillars.0.description"]["action"] == "fill"
        assert plan["strategy.content:alahsa.enablers.0.description"]["action"] == "skip"
        assert plan["strategy.content:alahsa.enablers.1.description"]["action"] == "skip"
        assert not any(".objectives." in target for target in plan)
    report = seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    assert not report.get("refused")
    with factory() as db:
        after = strategy.read_envelope(db, strategy.CONTENT_KEY)["data"]["alahsa"]
    assert after["pillars"][0]["description"] == strategy.load_seed("strategy.json")["content"]["alahsa"]["pillars"][0]["description"]
    assert after["enablers"][0]["description"] == "نص قديم"
    assert after["enablers"][1]["description"] == ""
    again = seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    assert all(item["action"] != "fill" for item in again["plan"] if item["target"].startswith("strategy.content:"))


def test_an_admin_save_is_recorded_so_the_seed_keeps_it(env):
    client, people, factory = env
    seed(factory)
    content = _content_payload(client, people, "admin")
    content["alahsa"]["pillars"][0]["description"] = "وصف يكتبه المشرف"
    assert client.put("/api/strategy/content", json={"content": content}, cookies=as_(people, "admin")).status_code == 200
    with factory() as db:
        edits = strategy.read_envelope(db, strategy.EDITS_KEY)["data"]["paths"]
    assert "alahsa.pillars.0.description" in edits
    seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    assert state["content"]["alahsa"]["pillars"][0]["description"] == "وصف يكتبه المشرف"


def test_state_gives_canonical_sector_names_matching_the_lists(env):
    client, people, factory = env
    seed(factory)
    names = client.get("/api/strategy", cookies=as_(people, "admin")).json()["sector_names"]
    assert names["sector:tourism"] == "السياحة"
    assert names["sector:real_estate"] == "العقارات والإنشاءات"


def _strategy_js():
    return (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")


def _strategy_css():
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    return css[css.index("«الاستراتيجية»"):]


def test_tabs_default_to_alahsa_first_and_the_url_keeps_them():
    html = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    assert html.index('id="stTab-alahsa"') < html.index('id="stTab-ahda"')
    assert 'data-tab-link="strategy" data-tab-name="alahsa"' in html and 'data-tab-link="strategy" data-tab-name="ahda"' in html
    js = _strategy_js()
    assert 'return ST_TAB_KEYS.includes(tab) ? tab : "alahsa";' in js
    app_js = (ROOT / "app/static/app.js").read_text(encoding="utf-8")
    assert 'PAGE_TABS = { strategy: ["alahsa", "ahda"]' in app_js


def test_tabs_are_keyboard_accessible():
    html = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    assert 'role="tablist"' in html and html.count('role="tab"') >= 2 and '"tabpanel"' in _strategy_js()
    js = _strategy_js()
    for key in ("ArrowLeft", "ArrowRight", "Home", "End"):
        assert key in js


def test_mission_and_values_boxes_render_only_when_filled_and_the_band_only_when_both_are_empty():
    js = _strategy_js()
    assert 'if (house.mission && house.mission.trim()) article.append(stBox("flag", "الرسالة"' in js
    assert "if (values.length) article.append(stValues(values));" in js
    assert "if (!(house.mission && house.mission.trim()) && !values.length) {" in js


def test_counts_and_chips_only_on_mapped_pillars_and_objectives_and_buttons_only_when_mapped():
    js = _strategy_js()
    assert "if (sectorIds.length) card.append(stChip(count, total));" in js
    assert "if (mapped && spec.count > 0) {" in js and js.index("if (mapped && spec.count > 0) {") < js.index('"عرض الفرص ←"')
    assert "لا ترتبط بقطاعات الفرص حالياً" in js
    assert "stListHref(spec.sectorIds)" in js and "sector_values=${encodeURIComponent(JSON.stringify(sectorIds))}" in js


def test_pillars_are_placed_in_source_order_and_the_grid_follows_the_screen_width():
    js = _strategy_js()
    assert "house.pillars.forEach((pillar, index) => {" in js and "columns.append(stColumn(" in js
    css = _strategy_css()
    assert "grid-template-columns: repeat(var(--cols), minmax(0, 1fr));" in css and "--cols: 1;" in css
    assert "@media (max-width: 1199px)" in css and "@media (max-width: 767px)" in css


def test_strategy_styles_use_size_tokens_of_at_least_14px_only():
    css = _strategy_css()
    tokens_css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    sizes = {name: int(value) for name, value in re.findall(r"--(fs-[a-z]+):\s*(\d+)px", tokens_css)}
    assert sizes and min(sizes.values()) >= 14
    values = [value.strip() for value in re.findall(r"font-size:\s*([^;}]+)", css)]
    assert values and all(value.startswith("var(--fs-") for value in values), [v for v in values if not v.startswith("var(--fs-")]


def _lum(hex_color):
    channels = [int(hex_color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    channels = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(a, b):
    light, dark = sorted([_lum(a), _lum(b)], reverse=True)
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("house", ["alahsa", "ahda"])
def test_each_house_palette_keeps_text_contrast_at_least_4_5(house):
    css = _strategy_css()
    block = re.search(rf"\.st-house-{house} \{{([^}}]*)\}}", css).group(1)
    palette = dict(re.findall(r"--h-([a-z-]+):\s*(#[0-9A-Fa-f]{6})", block))
    surfaces = ["#0F1224", "#171A30", "#1E2238"]
    texts = ["#F8FAFC", "#C5CDDB", "#AEB7C8"]
    worst = min(_contrast(text, surface) for text in texts for surface in surfaces)
    for role in ("primary", "light", "gold", "gold-light", "count"):
        for surface in surfaces:
            worst = min(worst, _contrast(palette[role], surface))
    assert worst >= 4.5, (house, worst)
    assert _contrast("#0F1224", palette["primary"]) >= 4.5


def test_data_colours_are_unchanged_and_the_houses_never_use_the_sector_colour():
    tokens = (ROOT / "app/static/brand-tokens.css").read_text(encoding="utf-8").lower()
    assert "--type-investment: #4a9fd8" in tokens and "--type-temporary-rental: #e3c98a" in tokens
    assert "--type-missing: #8a94a6" in tokens and "--sector-accent: #378aa4" in tokens
    css = _strategy_css().lower()
    assert "#378aa4" not in css and "#4a9fd8" not in css
    assert "var(--sector-accent)" not in css


def test_strategy_ui_strings_are_arabic_only():
    js = _strategy_js()
    literals = re.findall(r'"([^"\n]*)"|`([^`\n]*)`', js)
    flagged = []
    for double, template in literals:
        text = re.sub(r"\$\{[^}]*\}", "", double or template)
        if re.search(r"[\u0600-\u06FF]", text) and re.search(r"[A-Za-z]{2,}", text):
            flagged.append(text)
    assert flagged == [], flagged
    html = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    section = html[html.index('<section class="page-view" id="view-strategy"'):html.index('id="strategyContentSave"')]
    assert not re.search(r">[^<]*[A-Za-z]{3,}[^<]*<", section)


# ---- round 2026-12-19 (second): labels, seed change rule, zero-count states, petrol text, reads never write

OLD_BUSINESS = "الخدمات اللوجستية وقطاعات التصنيع"


def _set_business_description(factory, text, *, edited=False):
    with factory() as db:
        stored = strategy.read_envelope(db, strategy.CONTENT_KEY)["data"]
        index = next(i for i, e in enumerate(stored["alahsa"]["enablers"]) if e["id"] == "business")
        stored["alahsa"]["enablers"][index]["description"] = text
        strategy.write_envelope(db, strategy.CONTENT_KEY, stored, actor_id=None, event="TEST_SETUP", now=NOW)
        if edited:
            strategy.write_envelope(db, strategy.EDITS_KEY, {"paths": [f"alahsa.enablers.{index}.description"]},
                                    actor_id=None, event="TEST_SETUP", now=NOW)
        db.commit()


def _business_description(factory):
    with factory() as db:
        data = strategy.read_envelope(db, strategy.CONTENT_KEY)["data"]
    return next(e["description"] for e in data["alahsa"]["enablers"] if e["id"] == "business")


def test_seed_change_replaces_the_old_text_only_on_an_exact_match(env):
    _client, _people, factory = env
    seed(factory)
    new = strategy.load_seed("strategy_changes.json")["changes"][0]["new"]
    _set_business_description(factory, OLD_BUSINESS)
    plan = {i["change_id"]: i for i in strategy.seed_change_plan(factory().__enter__()) if "change_id" in i}
    assert plan["alahsa-business-description-2026-12-19"]["action"] == "change"
    report = seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    assert not report.get("refused")
    assert _business_description(factory) == new
    seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    assert _business_description(factory) == new  # second run changes nothing


@pytest.mark.parametrize("current, edited", [
    (OLD_BUSINESS + " ", False),      # one character different: not an exact match
    ("نص يكتبه المشرف", False),       # any other text: kept
    (OLD_BUSINESS, True),              # exact match but an admin edited the field: kept
])
def test_seed_change_leaves_every_other_text_alone_and_reports_it(env, current, edited):
    _client, _people, factory = env
    seed(factory)
    _set_business_description(factory, current, edited=edited)
    seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    assert _business_description(factory) == current
    with factory() as db:
        plan = [i for i in strategy.seed_change_plan(db) if i.get("change_id") == "alahsa-business-description-2026-12-19"]
    assert plan and plan[0]["action"] == "skip" and plan[0]["reason"]


def test_stored_real_estate_label_is_replaced_by_the_canonical_label_through_the_seed(env):
    _client, _people, factory = env
    seed(factory)
    with factory() as db:
        mapping = strategy.read_envelope(db, strategy.MAPPING_KEY)["data"]
        for row in mapping["rows"]:
            if row["sector_id"] == "sector:real_estate":
                row["sector_label"] = "عقاري"
        strategy.write_envelope(db, strategy.MAPPING_KEY, mapping, actor_id=None, event="TEST_SETUP", now=NOW)
        db.commit()
    seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    with factory() as db:
        rows = strategy.read_envelope(db, strategy.MAPPING_KEY)["data"]["rows"]
    assert next(r for r in rows if r["sector_id"] == "sector:real_estate")["sector_label"] == "العقارات والإنشاءات"


def test_client_label_is_never_stored_and_every_sector_name_is_canonical(env):
    client, people, factory = env
    seed(factory)
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    body = {"rows": [dict(r, sector_label="عقاري") for r in state["mapping"]["rows"]], "version": state["mapping_version"]}
    assert client.put("/api/strategy/mapping", json=body, cookies=as_(people, "admin")).status_code == 200
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    from app.standardization import canonical_value
    for row in state["mapping"]["rows"]:
        key = row["sector_id"].split(":", 1)[1]
        assert row["sector_label"] == canonical_value("sector", key)
        assert state["sector_names"][row["sector_id"]] == canonical_value("sector", key)
    assert state["sector_names"]["sector:real_estate"] == "العقارات والإنشاءات"
    js = _strategy_js()
    assert 'stEl("td", "", row.sector_label)' not in js and "names[row.sector_id] || row.sector_id" in js


def test_mapped_zero_count_says_so_without_bar_or_link_and_unmapped_keeps_its_text():
    js = _strategy_js()
    assert 'const ST_EMPTY_TEXT = "لا توجد فرص مطروحة حالياً";' in js
    assert "if (mapped && spec.count > 0) {" in js and "else if (mapped) {" in js
    assert "metric.append(stEl(\"p\", \"st-unmapped\", ST_EMPTY_TEXT));" in js
    assert '"لا ترتبط بقطاعات الفرص حالياً"' in js
    assert "if (!count) return stEl(\"p\", \"st-chip st-chip-empty\", ST_EMPTY_TEXT);" in js


def test_petrol_is_text_only_in_the_light_token_and_the_house_text_passes_contrast():
    css = re.sub(r"\.st-motif \{[^}]*\}", "", _strategy_css())  # the motif is decoration, not text
    assert "color: var(--h-primary)" not in css
    block = re.search(r"\.st-house-ahda \{([^}]*)\}", css).group(1)
    assert "--h-text: #8FD0D4" in block and "--h-primary: #3A9AA3" in block
    surfaces = ["#0F1224", "#171A30", "#1E2238"]
    worst = min(_contrast(text, surface) for text in ("#8FD0D4", "#F8FAFC", "#C5CDDB", "#AEB7C8", "#D4B07A") for surface in surfaces)
    assert worst >= 4.5, worst


def test_reading_the_strategy_page_writes_nothing_even_when_the_stored_content_is_an_old_shape(env):
    client, people, factory = env
    seed(factory)
    with factory() as db:
        stored = strategy.read_envelope(db, strategy.CONTENT_KEY)["data"]
        stored["alahsa"].pop("values", None)
        stored["alahsa"].pop("mission", None)
        for pillar in stored["alahsa"]["pillars"]:
            pillar.pop("objectives", None)
        strategy.write_envelope(db, strategy.CONTENT_KEY, stored, actor_id=None, event="TEST_OLD_SHAPE", now=NOW)
        db.commit()
    before = settings_snapshot(factory)  # stored values, including each envelope's version and timestamp
    for _ in range(2):
        assert client.get("/api/strategy", cookies=as_(people, "admin")).status_code == 200
        assert client.get("/api/strategy", cookies=as_(people, "exec")).status_code == 200
    assert settings_snapshot(factory) == before


# ---- phase 3: role themes, CI seed step, the seed command's --fail-if-pending

def test_theme_defaults_seed_only_roles_without_a_stored_choice_and_an_admin_choice_survives(env):
    client, people, factory = env
    seed(factory)
    from app import themes
    with factory() as db:
        stored = themes.role_theme_map(db)
    defaults = strategy.load_seed("role_features.json")["role_themes"]["defaults"]
    assert stored == defaults
    assert client.get("/api/auth/me", cookies=as_(people, "exec")).json()["theme"] == "luxury"
    assert client.get("/api/auth/me", cookies=as_(people, "staff")).json()["theme"] == "analysis"
    saved = client.put("/api/admin/role-themes", json={"roles": {"general-staff": "tech"}}, cookies=as_(people, "admin"))
    assert saved.status_code == 200
    seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    with factory() as db:
        assert themes.role_theme_map(db)["general-staff"] == "tech"
    assert client.get("/api/auth/me", cookies=as_(people, "staff")).json()["theme"] == "tech"


def test_role_themes_are_admin_only_and_reject_unknown_roles_or_themes(env):
    client, people, factory = env
    seed(factory)
    assert client.get("/api/admin/role-themes", cookies=as_(people, "exec")).status_code == 403
    assert client.put("/api/admin/role-themes", json={"roles": {"it": "tech"}}, cookies=as_(people, "exec")).status_code == 403
    assert client.put("/api/admin/role-themes", json={"roles": {"nope": "tech"}}, cookies=as_(people, "admin")).status_code == 422
    assert client.put("/api/admin/role-themes", json={"roles": {"it": "neon"}}, cookies=as_(people, "admin")).status_code == 422
    data = client.get("/api/admin/role-themes", cookies=as_(people, "admin")).json()
    assert {t["key"] for t in data["themes"]} == {"rasd", "luxury", "command", "analysis", "tech"}
    assert all(row["passes"] for row in data["contrast"]) and len(data["contrast"]) == 5


def test_every_theme_keeps_text_contrast_at_least_4_5():
    from app import themes
    for row in themes.contrast_report():
        assert row["passes"], row


def test_theme_css_changes_chrome_only_and_app_applies_the_theme():
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    blocks = re.findall(r'html\[data-theme="(\w+)"\] \{([^}]*)\}', css)
    assert {name for name, _ in blocks} == {"luxury", "command", "analysis", "tech"}
    # Experiences change the page palette, the card look and a few layout settings. Data and status colours never appear here.
    allowed = {"--ui-bg", "--ui-bg-rgb", "--ui-sidebar", "--ui-card", "--ui-raised", "--ui-text", "--ui-muted", "--ui-dim",
               "--ui-accent", "--radius-card", "--ui-card-border", "--ui-status-amber", "--sidebar-width"}
    for _name, body in blocks:
        assert {prop for prop in re.findall(r"(--[a-z-]+):", body)} <= allowed
    app_js = (ROOT / "app/static/app.js").read_text(encoding="utf-8")
    assert "document.documentElement.dataset.theme = experience;" in app_js and "document.body.dataset.experience = experience;" in app_js
    index = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    assert 'id="roleThemeCards"' in index and 'id="roleThemesSave"' in index and "role-themes.js" in index


def test_ci_seeds_a_clean_postgres_and_fails_if_anything_is_pending():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "scripts/seed_role_features.py --apply --database-from-env" in workflow
    assert "scripts/seed_role_features.py --database-from-env --fail-if-pending" in workflow
    assert workflow.index("alembic heads") < workflow.index("seed_role_features.py --apply")
    runbook = (ROOT / "docs/runbooks/strategy-houses-2026-12-17.md").read_text(encoding="utf-8")
    assert "--fail-if-pending" in runbook and "مظهر الأدوار" in runbook and "«تحرير»" in runbook


def test_seed_command_exits_4_while_pending_and_0_once_applied(tmp_path):
    import os
    import subprocess
    import sys
    from sqlalchemy import create_engine as make_engine
    url = f"sqlite:///{(tmp_path / 'cli.db').as_posix()}"
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    engine.dispose()
    env = {**os.environ, "DATABASE_URL": url, "ENVIRONMENT": "test", "PYTHONIOENCODING": "utf-8", "SYNC_ON_STARTUP": "false", "CI": "true"}
    script = str(ROOT / "scripts" / "seed_role_features.py")
    pending = subprocess.run([sys.executable, script, "--database-from-env", "--fail-if-pending"], cwd=str(ROOT), env=env,
                             capture_output=True, text=True, timeout=300)
    assert pending.returncode == 4, pending.stderr[-400:]
    applied = subprocess.run([sys.executable, script, "--apply", "--database-from-env"], cwd=str(ROOT), env=env,
                             capture_output=True, text=True, timeout=300)
    assert applied.returncode == 0, applied.stderr[-400:]
    clean = subprocess.run([sys.executable, script, "--database-from-env", "--fail-if-pending"], cwd=str(ROOT), env=env,
                           capture_output=True, text=True, timeout=300)
    assert clean.returncode == 0, clean.stderr[-400:]


def test_database_from_env_is_refused_outside_github_actions(tmp_path):
    import os
    import subprocess
    import sys
    url = f"sqlite:///{(tmp_path / 'refuse.db').as_posix()}"
    env = {k: v for k, v in os.environ.items() if k != "CI"}
    env.update({"DATABASE_URL": url, "ENVIRONMENT": "test", "PYTHONIOENCODING": "utf-8", "SYNC_ON_STARTUP": "false"})
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "seed_role_features.py"), "--database-from-env", "--apply"],
                            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
    assert result.returncode == 5, result.stderr[-400:]
    assert "GitHub Actions only" in result.stderr
    assert not (tmp_path / "refuse.db").exists() or (tmp_path / "refuse.db").stat().st_size == 0


def test_ci_workflow_contains_no_database_password():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "ci-only" not in workflow and "ci:" not in workflow.replace("POSTGRES_USER: ci", "")
    assert "POSTGRES_HOST_AUTH_METHOD: trust" in workflow


def test_seed_plan_reports_each_enabler_once_and_names_the_old_seed_change(env):
    client, people, factory = env
    seed(factory)
    with factory() as db:
        content = strategy.read_envelope(db, strategy.CONTENT_KEY)
        data = strategy.normalize_content(content["data"])
        data["alahsa"]["enablers"][0]["description"] = "الخدمات اللوجستية وقطاعات التصنيع"
        strategy.write_envelope(db, strategy.CONTENT_KEY, data, actor_id=None, event="TEST_SETUP")
        db.commit()
        from app import permissions
        plan = strategy.seed_plan(db, permissions.load_matrix)
    rows = [item for item in plan["items"] if item["target"].endswith("enablers.0.description")]
    assert len(rows) == 1 and rows[0]["action"] == "change", rows


# ---- restore one edited field, and the audit origin tag (editor / script / seed)

EDITOR = {"X-Sharakat-Client": "editor"}


def _admin_edit(client, people, path_key, text):
    content = _content_payload(client, people, "admin")
    content["alahsa"][path_key] = text
    return client.put("/api/strategy/content", json={"content": content}, cookies=as_(people, "admin"), headers=EDITOR)


def _edit_record(factory):
    with factory() as db:
        return set((strategy.read_envelope(db, strategy.EDITS_KEY) or {}).get("data", {}).get("paths", []) or [])


def _events(factory, event_type):
    from sqlalchemy import select
    with factory() as db:
        return db.scalars(select(AuditEvent).where(AuditEvent.event_type == event_type).order_by(AuditEvent.id)).all()


def test_restore_sets_the_seed_value_and_leaves_the_edit_record(env):
    client, people, factory = env
    seed(factory)
    seed_vision = strategy.load_seed("strategy.json")["content"]["alahsa"]["vision"]
    assert _admin_edit(client, people, "vision", "نص مختلف").status_code == 200
    assert "alahsa.vision" in _edit_record(factory)
    response = client.post("/api/strategy/content/restore", json={"path": "alahsa.vision"}, cookies=as_(people, "admin"), headers=EDITOR)
    assert response.status_code == 200, response.text
    assert response.json()["value"] == seed_vision
    assert client.get("/api/strategy", cookies=as_(people, "admin")).json()["content"]["alahsa"]["vision"] == seed_vision
    assert "alahsa.vision" not in _edit_record(factory)
    assert _events(factory, "STRATEGY_FIELD_RESTORED"), "restore is audited"


def test_restoring_an_empty_seed_value_empties_the_field_and_hides_its_box(env):
    client, people, factory = env
    seed(factory)
    assert _admin_edit(client, people, "mission", "رسالة من المحرر").status_code == 200
    response = client.post("/api/strategy/content/restore", json={"path": "alahsa.mission"}, cookies=as_(people, "admin"), headers=EDITOR)
    assert response.status_code == 200
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    assert state["content"]["alahsa"]["mission"] == ""
    assert "alahsa.mission" not in state["edited_paths"]


def test_restore_refuses_ids_names_and_unknown_paths_and_needs_strategy_manage(env):
    client, people, factory = env
    seed(factory)
    for path in ["alahsa.pillars.0.id", "alahsa.name", "alahsa.pillars.0.objectives.0.id", "ahda.values", "../x", ""]:
        assert client.post("/api/strategy/content/restore", json={"path": path}, cookies=as_(people, "admin")).status_code == 422, path
    assert client.post("/api/strategy/content/restore", json={"path": "alahsa.vision"}, cookies=as_(people, "exec")).status_code == 403
    assert client.post("/api/strategy/content/restore", json={"path": "alahsa.vision"}, cookies=as_(people, "staff")).status_code == 403


def test_audit_tags_editor_script_and_seed_origins(env):
    client, people, factory = env
    seed(factory)
    # editor: the platform page's own request
    assert _admin_edit(client, people, "vision", "نص من المحرر").status_code == 200
    editor_events = _events(factory, "STRATEGY_CONTENT_UPDATED")
    assert editor_events[-1].request_metadata["client"] == "editor"
    assert editor_events[-1].request_metadata["route"] == "/api/strategy/content"
    assert editor_events[-1].request_metadata["method"] == "PUT"
    # script: any caller without the header
    content = _content_payload(client, people, "admin")
    content["alahsa"]["vision"] = "نص من سكربت"
    assert client.put("/api/strategy/content", json={"content": content}, cookies=as_(people, "admin")).status_code == 200
    assert _events(factory, "STRATEGY_CONTENT_UPDATED")[-1].request_metadata["client"] == "script"
    # seed: the seed command's writes
    with factory() as db:
        strategy.seed_apply(db, actor_id=None)
        db.commit()
    seed_events = [e for e in _events(factory, "SEED_STRATEGY_CHANGE")] + _events(factory, "SEED_ROLE_GRANTS")
    assert seed_events, "the seed writes audited events" 
    assert all(e.request_metadata.get("client") == "seed" for e in seed_events)
    assert all(e.request_metadata.get("route") == "scripts/seed_role_features.py" for e in seed_events)


def test_permissions_save_is_tagged_with_its_origin(env):
    client, people, factory = env
    seed(factory)
    matrix = client.get("/api/admin/permissions", cookies=as_(people, "admin")).json()
    roles = [{"key": r["key"], "label": r["label"], "description": r["description"],
              "permissions": sorted(set(r["permissions"]) | {"strategy_view"}) if r["key"] == "viewer" else r["permissions"]} for r in matrix["roles"]]
    response = client.put("/api/admin/permissions", json={"base_version": matrix["version"], "roles": roles},
                          cookies=as_(people, "admin"), headers=EDITOR)
    assert response.status_code == 200, response.text
    assert _events(factory, "PERMISSIONS_MATRIX_SAVED")[-1].request_metadata["client"] == "editor"


EXPORT_COLUMNS = ["التاريخ والوقت (بتوقيت السعودية)", "المستخدم", "الدور", "القسم", "ما الذي تغيّر",
                  "القيمة السابقة", "القيمة الجديدة", "المصدر"]


def _export(client, people, key="admin"):
    return client.get("/api/admin/strategy-audit.xlsx", cookies=as_(people, key))


def _sheet(response):
    from io import BytesIO
    from openpyxl import load_workbook
    return load_workbook(BytesIO(response.content)).active


def _export_rows(sheet):
    return [[cell.value for cell in row] for row in sheet.iter_rows(min_row=5, max_col=8) if row[0].value]


def test_export_is_admin_only_and_downloads_the_named_file(env):
    import re
    from urllib.parse import unquote
    client, people, factory = env
    seed(factory)
    response = _export(client, people)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")
    name = unquote(response.headers["content-disposition"])
    assert re.search(r"سجل-التغييرات-\d{4}-\d{2}-\d{2}\.xlsx", name), name
    assert _export(client, people, "exec").status_code == 403
    assert _export(client, people, "staff").status_code == 403
    assert client.get("/api/admin/strategy-audit.xlsx").status_code in (401, 403)


def test_export_sheet_name_columns_order_and_look_match_the_opportunities_export(env):
    from app import excel_export
    client, people, factory = env
    seed(factory)
    sheet = _sheet(_export(client, people))
    assert sheet.title == "سجل التغييرات"
    assert [cell.value for cell in sheet[4]][:8] == EXPORT_COLUMNS
    assert sheet.sheet_view.rightToLeft is True
    assert sheet.freeze_panes == "A5"
    assert sheet.auto_filter.ref and sheet.auto_filter.ref.startswith("A4:H")
    header = sheet["A4"]
    assert header.font.name == "Ahda Text" and header.font.bold
    assert header.fill.fgColor.rgb.endswith(excel_export.BRAND["depth"].lstrip("#").upper())
    assert sheet.column_dimensions["E"].width == 60


def test_export_is_newest_first_and_a_restore_is_its_own_plain_row(env):
    from app import themes  # noqa: F401  (imports the module used by the export)
    client, people, factory = env
    seed(factory)
    first = _export(client, people)
    assert _admin_edit(client, people, "vision", "نص للتجربة").status_code == 200
    assert client.post("/api/strategy/content/restore", json={"path": "alahsa.vision"}, cookies=as_(people, "admin"), headers=EDITOR).status_code == 200
    rows = _export_rows(_sheet(_export(client, people)))
    restore = next(row for row in rows if row[4].startswith("تم استرجاع النص الافتراضي"))
    assert restore[4] == "تم استرجاع النص الافتراضي لـرؤية الأحساء"
    assert restore[5] == "نص للتجربة" and restore[7] == "من المنصة" and restore[3] == "الاستراتيجية"
    stamps = [row[0] for row in rows]
    assert stamps == sorted(stamps, reverse=True), "newest first"
    assert len(_export_rows(_sheet(first))) < len(rows), "a fresh export shows the restore that came after an earlier one"


def test_export_cells_are_plain_arabic_without_codes(env):
    import re
    client, people, factory = env
    seed(factory)
    assert _admin_edit(client, people, "vision", "نص عادي").status_code == 200
    client.post("/api/strategy/content/restore", json={"path": "alahsa.vision"}, cookies=as_(people, "admin"), headers=EDITOR)
    rows = _export_rows(_sheet(_export(client, people)))
    assert rows
    for row in rows:
        for index in (2, 3, 4, 5, 6, 7):  # الدور، القسم، ما الذي تغيّر، القيمة السابقة، القيمة الجديدة، المصدر
            text = str(row[index])
            assert not re.search(r"[A-Za-z]", text), text
            assert not re.search(r"[{}\[\]_/]|strategy\.|permissions\.|\d+\.\d+\.\d+\.\d+", text), text
        assert row[3] in {"الصلاحيات", "الاستراتيجية", "مظهر الأدوار"}
        assert row[7] in {"من المنصة", "من خارج المنصة", "تهيئة تلقائية", "غير مسجَّل"}


def test_theme_and_permission_changes_are_plain_rows(env):
    client, people, factory = env
    seed(factory)
    assert client.put("/api/admin/role-themes", json={"roles": {"it": "command"}}, cookies=as_(people, "admin")).status_code == 200
    matrix = client.get("/api/admin/permissions", cookies=as_(people, "admin")).json()
    roles = [{"key": r["key"], "label": r["label"], "description": r["description"],
              "permissions": sorted(set(r["permissions"]) | {"strategy_view"}) if r["key"] == "viewer" else r["permissions"]} for r in matrix["roles"]]
    assert client.put("/api/admin/permissions", json={"base_version": matrix["version"], "roles": roles}, cookies=as_(people, "admin")).status_code == 200
    rows = _export_rows(_sheet(_export(client, people)))
    texts = [row[4] for row in rows]
    assert any(text.startswith("تم تغيير تجربة دور «") and row[5] == "تقني" and row[6] == "قيادة" for text, row in zip(texts, rows))
    assert any(text.startswith("تم منح صلاحية «") and "لدور «" in text for text in texts), texts
    assert any(row[3] == "مظهر الأدوار" for row in rows) and any(row[3] == "الصلاحيات" for row in rows)


def test_permissions_tab_is_back_to_its_layout_and_the_theme_tab_holds_the_cards(env):
    index = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    perm_start = index.index('id="permissionsPanel"')
    perm_end = index.index('data-tab-name="role-themes"')
    permissions = index[perm_start:perm_end]
    assert "roleThemes" not in permissions and "strategyAudit" not in permissions
    assert 'id="permAuditExport"' in index[index.index('id="permissionsPanel"'):index.index('id="permAuditExport"') + 200]
    assert "تصدير سجل التغييرات (Excel)" in index
    panel_at = index.index('<div class="tab-panel" data-tab-group="admin" data-tab-name="role-themes"')
    theme_tab = index[panel_at:panel_at + 900]
    assert 'data-perm="permissions_manage"' in theme_tab and 'id="roleThemeCards"' in theme_tab and 'id="roleThemesSave"' in theme_tab
    assert "التباين" not in index[index.index('id="roleThemesPanel"'):index.index('id="roleThemesPanel"') + 900]
    app_js = (ROOT / "app/static/app.js").read_text(encoding="utf-8")
    assert '"role-themes"' in app_js and 'window.loadRoleThemes?.()' in app_js


# ---- standing rule: bars fill from the right (RTL start); box titles sit at the right, content is centred

BAR_CLASS = re.compile(r"\.(vo-bar[\w-]*|ov-bar|ov-seg[\w-]*|ov-split|vs-bar|sector-line|st-share[\w-]*|rd-hbar[\w-]*|rd-rank[\w-]*|rd-deadline[\w-]*|rd-source[\w-]*|inv-progress|rtl-bar[\w-]*|[\w-]*-(?:fill|track))\b")
LEFT_ANCHOR = re.compile(r"inset-inline-end|float\s*:\s*left|margin-left\s*:\s*auto|(?<![-\w])left\s*:\s*0|justify-content\s*:\s*flex-end|direction\s*:\s*ltr")


def test_the_shared_bar_class_anchors_the_fill_to_the_right_and_every_bar_uses_it():
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    helper = re.search(r"\.rtl-bar-fill \{([^}]*)\}", css)
    assert helper and "position: absolute" in helper.group(1) and "inset-inline-start: 0" in helper.group(1)
    usages = {
        "app/static/app.js": ['vo-bar-track rtl-bar', 'vo-bar-fill rtl-bar-fill', 'ov-bar rtl-bar', 'sector-line rtl-bar'],
        "app/static/data-dashboard.js": ['rd-hbar-track rtl-bar', 'rd-rank-track rtl-bar'],
        "app/static/strategy-houses.js": ['st-share rtl-bar', 'st-share-fill rtl-bar-fill'],
        "app/static/index.html": ['inv-progress rtl-bar', 'id="invProgressBar" class="rtl-bar-fill"'],
    }
    for path, needles in usages.items():
        text = (ROOT / path).read_text(encoding="utf-8")
        for needle in needles:
            assert needle in text, (path, needle)


def test_no_bar_rule_anchors_a_fill_to_the_left():
    offenders = []
    for path in sorted((ROOT / "app/static").glob("*.css")):
        css = path.read_text(encoding="utf-8")
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if not BAR_CLASS.search(selector):
                continue
            if LEFT_ANCHOR.search(body):
                offenders.append((path.name, selector.strip()[:80], body.strip()[:80]))
    assert offenders == [], offenders


def test_strategy_box_title_is_rightmost_and_content_is_centred():
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    head_line = next(line for line in js.splitlines() if 'head.append(' in line)
    assert head_line.index('stEl("h3", "st-label", label)') < head_line.index("stIcon(iconName")
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    assert re.search(r"\.st-box-head \{[^}]*justify-content: flex-start", css)
    assert re.search(r"\.st-box-text \{[^}]*text-align: center", css)
    assert re.search(r"\.st-pills \{[^}]*display: grid", css)


# ---- follow-up: the export's role column is the role at the time of the change; staff display names

def _add_event(factory, event_type, user_id, metadata):
    from app.models import AuditEvent as Event
    with factory() as db:
        db.add(Event(user_id=user_id, event_type=event_type, entity_type="strategy", entity_id="x",
                     request_metadata=metadata, created_at=NOW))
        db.commit()


def test_export_role_column_is_the_role_at_the_time_and_old_rows_say_not_recorded(env):
    from app.permissions import load_matrix
    client, people, factory = env
    seed(factory)
    assert _admin_edit(client, people, "vision", "نص بتاريخ الدور").status_code == 200
    with factory() as db:
        labels = {key: value.get("label") for key, value in load_matrix(db)["roles"].items()}
        second = User(email="second-admin@example.test", display_name="second", role="admin", password_hash="", is_active=True)
        db.add(second)
        db.flush()
        people["second"] = {"id": second.id, "cookie": security.new_session(db, second)}
        db.get(User, people["admin"]["id"]).role = "it"   # the first admin's role changes AFTER the edit
        db.commit()
    _add_event(factory, "STRATEGY_MAPPING_UPDATED", people["admin"]["id"], {"client": "editor"})  # an old row: no stored role
    rows = _export_rows(_sheet(_export(client, people, key="second")))
    edit = next(row for row in rows if row[4] == "تم تعديل رؤية الأحساء")
    assert edit[2] == labels["admin"], "the role the admin had when the edit was made, not the new one"
    assert edit[2] != labels["it"]
    old = next(row for row in rows if row[4] == "تم تعديل ربط القطاعات بأهداف الاستراتيجية")
    assert old[2] == "غير مسجل"


def test_staff_display_name_needs_users_manage_validates_is_audited_and_shows_in_export(env):
    client, people, factory = env
    seed(factory)
    url = f"/api/admin/users/{people['staff']['id']}/display-name"
    denied = client.post(url, json={"display_name": "اسم"}, cookies=as_(people, "gm"))
    assert denied.status_code == 403
    assert client.post(url, json={"display_name": "   "}, cookies=as_(people, "admin")).status_code == 422
    assert client.post(url, json={"display_name": "أ" * 201}, cookies=as_(people, "admin")).status_code == 422
    ok = client.post(url, json={"display_name": "خالد السعدي"}, cookies=as_(people, "admin"))
    assert ok.status_code == 200, ok.text
    with factory() as db:
        assert db.get(User, people["staff"]["id"]).display_name == "خالد السعدي"
    event = _events(factory, "USER_DISPLAY_NAME_CHANGED")[-1]
    assert event.before_json == {"display_name": "staff"} and event.after_json == {"display_name": "خالد السعدي"}
    assert event.request_metadata.get("actor_role") == "admin"
    rows = _export_rows(_sheet(_export(client, people)))
    change = next(row for row in rows if row[3] == "الحسابات")
    assert change[2] == "مشرف" and change[5] == "staff" and change[6] == "خالد السعدي"
    assert change[4] == "تم تغيير الاسم الظاهر لأحد الحسابات"


def test_deleted_account_cannot_be_renamed(env):
    client, people, factory = env
    seed(factory)
    with factory() as db:
        user = db.get(User, people["staff"]["id"])
        user.email = f"deleted-{user.id}@deleted.invalid"
        db.commit()
    response = client.post(f"/api/admin/users/{people['staff']['id']}/display-name", json={"display_name": "اسم"}, cookies=as_(people, "admin"))
    assert response.status_code == 404


def test_staff_rows_have_a_rename_control_and_the_dialog_saves_with_the_plain_label():
    js = (ROOT / "app/static/app.js").read_text(encoding="utf-8")
    assert 'data-rename-user="${user.id}"' in js and "تعديل الاسم" in js
    assert 'confirmText: "حفظ"' in js and 'label: "الاسم الظاهر"' in js
    assert "/api/admin/users/${id}/display-name" in js


# ---- strategy page polish: mission, values grid, per-house editor, aligned pillar columns, heading band

def _css_rule(css, selector):
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert match, selector
    return match.group(1)


def test_mission_text_is_larger_centred_and_limited_in_line_length():
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    body = _css_rule(css, ".st-mission .st-box-text")
    assert "font-size: var(--fs-mission)" in body and "line-height: 1.8" in body and "color: #F8FAFC" in body
    assert re.search(r"--fs-mission:\s*20px", css) and "font-size: 20px" not in body
    assert "text-align: center" in body and "max-width: 70ch" in body and "margin-inline: auto" in body
    mobile = re.search(r"@media \(max-width: 767px\) \{(.*?)\n\}", css, re.S)
    assert mobile and ":root { --fs-mission: 18px; }" in mobile.group(1)
    head = _css_rule(css, ".st-box-head")
    assert "justify-content: flex-start" in head, "title and icon stay at the right (RTL start)"


def test_values_fill_the_box_as_equal_cells_with_one_cell_per_value():
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    grid = _css_rule(css, ".st-pills")
    assert "display: grid" in grid and "grid-template-columns: repeat(var(--n), minmax(0, 1fr))" in grid and "gap: 12px" in grid
    pill = _css_rule(css, ".st-pill")
    assert "min-height: 48px" in pill and "font-size: var(--fs-pill)" in pill and "text-align: center" in pill and "place-items: center" in pill
    assert re.search(r"--fs-pill:\s*17px", css)
    mobile = re.search(r"@media \(max-width: 767px\) \{(.*?)\n\}", css, re.S).group(1)
    assert ".st-pills { grid-template-columns: repeat(2, minmax(0, 1fr)); }" in mobile
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    assert 'list.style.setProperty("--n", String(values.length));' in js


def test_editor_builds_only_the_active_house_fields_and_mapping_column():
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    build = js[js.index("function stBuildContentForm(content, house)"):js.index("// Writes the form values back")]
    assert "stHouseFieldset(house, content[house])" in build and "content.ahda" not in build and "content.alahsa" not in build
    rows = js[js.index("function stEditorRows(state, house)"):js.index("let stCurrentContent")]
    assert 'const field = house === "ahda" ? "ahda_objective" : "alahsa_item";' in rows
    assert "row[field]" in rows and "ركيزة الأحساء" in rows and "هدف البيت الاستراتيجي" in rows
    assert "المعرّف" not in rows, "no internal ids in the editor"
    assert 'ahda_objective: stEditorHouse === "ahda" ? (select.value || null) : (row.ahda_objective || null)' in js
    loader = js[js.index("async function loadStrategyPage()"):js.index("// A house tab clicked while the drawer is open")]
    assert "stEditorHouse = active;" in loader
    assert "تحرير البيت الاستراتيجي للأحساء" in loader and "تحرير البيت الاستراتيجي لهيئة تطوير الأحساء" in loader
    assert "stBuildContentForm(state.content, active)" in loader and "stEditorRows(state, active)" in loader


def test_drawer_closes_on_tab_switch_and_asks_first_when_there_are_unsaved_changes():
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    guard = js[js.index("// A house tab clicked while the drawer is open"):js.index("// Tabs: arrow keys")]
    assert '.st-tabs [data-tab-link]' in guard and "}, true);" in guard, "runs before the page's own tab handler"
    assert "if (!editor || !editor.open) return;" in guard
    assert "stDirty && !await appConfirm(" in guard and "لديك تغييرات في المحرر لم تُحفظ" in guard
    assert "editor.open = false;" in guard and 'view("strategy", tab.dataset.tabName);' in guard
    assert 'addEventListener("input", event => { if (!event.target.closest("[data-nodirty]")) stDirty = true; })' in js


def test_pillar_columns_share_six_aligned_rows_with_a_fallback():
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    assert "@supports (grid-template-rows: subgrid)" in css
    assert ".st-columns { grid-template-rows: auto auto auto 1fr auto auto; }" in css
    assert ".st-col { grid-row: 1 / span 6; grid-template-rows: subgrid; }" in css
    fallback = css[css.index("@supports not (grid-template-rows: subgrid)"):]
    assert ".st-col-head { min-height: 104px; }" in fallback and ".st-metric { min-height: 176px; }" in fallback
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    column = js[js.index("function stColumn(spec)"):js.index("// Enabler block in the foundation band")]
    assert "col.append(cap, head, metric, body, sectors, base);" in column, "capital, head, metric, body, sectors, base: six rows"
    assert 'stEl("div", "st-metric")' in column and "ST_EMPTY_TEXT" in column
    assert 'stEl("ul", "st-sector-list")' in column and "st-sector-chip" in column


def test_house_heading_has_its_own_band_above_the_roof_and_the_roof_does_not_clip():
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    house = js[js.index("function stHouse("):js.index("// Editor (strategy_manage)")]
    band = house.index("headBand.append(title, badge);")
    assert band < house.index("article.append(headBand);") < house.index("article.append(roof);")
    assert "roof.append(roofBody)" in house and "headBand" not in house[house.index("const roof = stEl"):house.index("article.append(roof);")]
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    assert "overflow" not in _css_rule(css, ".st-roof")
    assert "padding-block: 4px" in _css_rule(css, ".st-house-name")
