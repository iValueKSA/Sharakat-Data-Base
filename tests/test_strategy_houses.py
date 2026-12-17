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
    assert client.put("/api/strategy/approval", json={"approved": True}).status_code == 403


def test_exec_can_view_but_cannot_edit_and_general_director_cannot_edit_by_default(env):
    client, people, factory = env
    seed(factory)
    assert client.get("/api/strategy", cookies=as_(people, "exec")).status_code == 200
    assert client.put("/api/strategy/approval", json={"approved": True}, cookies=as_(people, "exec")).status_code == 403
    assert client.put("/api/strategy/approval", json={"approved": True}, cookies=as_(people, "gm")).status_code == 403
    assert client.put("/api/strategy/approval", json={"approved": True}, cookies=as_(people, "admin")).status_code == 200


def test_the_approval_tick_is_stored_and_audited(env):
    client, people, factory = env
    seed(factory)
    client.put("/api/strategy/approval", json={"approved": True}, cookies=as_(people, "admin"))
    state = client.get("/api/strategy", cookies=as_(people, "admin")).json()
    assert state["approved"] is True and state["can_manage"] is True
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
    assert state["seeded"] is True and state["approved"] is False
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
    assert by_id["sector:real_estate"]["sector_label"] == "عقاري" and by_id["sector:real_estate"]["match_key"] == "real_estate"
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
