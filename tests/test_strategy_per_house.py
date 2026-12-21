"""Strategy houses, round 2 (owner request, 2026-12-20): approval per house, numbering on or off per house, and the baseline
version («نسخة البداية») per house. Fresh SQLite database per test; deterministic code only; no runtime AI."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import audit_export, main, security, strategy, strategy_structure as ss
from app.models import AuditEvent, Base, Opportunity, SystemSetting, User
from scripts import seed_role_features
from tests.managed_defaults import seed_for_tests

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def _opportunity(session, key, sector):
    session.add(Opportunity(canonical_id=f"PH-{key}", title_ar=f"فرصة {key}", normalized_title=f"فرصة {key}",
                            primary_publication_platform="fixture", status="متاحة", sector=sector,
                            location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                            data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                            last_updated_at=NOW, created_at=NOW, updated_at=NOW))
    session.flush()


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    people = {}
    with factory() as db:
        for key, role in (("admin", "admin"), ("exec", "exec-vp")):
            user = User(email=f"{key}@example.test", display_name=f"اسم {key}", role=role, password_hash="", is_active=True)
            db.add(user)
            db.flush()
            people[key] = {"id": user.id, "cookie": security.new_session(db, user)}
        db.commit()
    with factory() as db:
        seed_for_tests(factory, actor_id=None)
        _opportunity(db, "t1", "السياحة")
        _opportunity(db, "e1", "التعليم")
        db.commit()
    return TestClient(main.app), people, factory


def as_(people, key):
    return {security.SESSION_COOKIE: people[key]["cookie"]}


def _state(client, people):
    return client.get("/api/strategy", cookies=as_(people, "admin")).json()


def _change(client, people, house, body, *, confirm=False):
    payload = {"house": house, **body}
    if confirm:
        payload["confirm_reset"] = True
    return client.post("/api/strategy/structure", json=payload, cookies=as_(people, "admin"))


def _approve(client, people, house, value=True, key="admin"):
    return client.put("/api/strategy/approval", json={"approved": value, "house": house}, cookies=as_(people, key))


def _numbering(client, people, house, shown, key="admin"):
    return client.put("/api/strategy/numbering", json={"house": house, "shown": shown}, cookies=as_(people, key))


def _versions(client, people, house):
    return client.get(f"/api/strategy/versions?house={house}", cookies=as_(people, "admin")).json()["versions"]


def _baseline_events(factory):
    with factory() as db:
        return [e for e in db.scalars(select(AuditEvent).where(AuditEvent.event_type == strategy.VERSION_EVENT)).all()
                if (e.request_metadata or {}).get("baseline")]


# ---- approval per house

def test_approval_is_per_house_and_a_structural_change_resets_only_its_house(env):
    client, people, _factory = env
    assert _approve(client, people, "ahda").status_code == 200
    assert _approve(client, people, "alahsa").status_code == 200
    assert _state(client, people)["approved"] == {"alahsa": True, "ahda": True}
    r = _change(client, people, "alahsa", {"op": "add", "block": "pillars", "title": "ركيزة"})
    assert r.status_code == 409 and r.json()["needs_confirm"] is True, "the same confirmation as before"
    assert _change(client, people, "alahsa", {"op": "add", "block": "pillars", "title": "ركيزة"}, confirm=True).status_code == 200
    assert _state(client, people)["approved"] == {"alahsa": False, "ahda": True}


def test_a_text_edit_in_one_house_keeps_both_approvals(env):
    client, people, _factory = env
    _approve(client, people, "ahda")
    _approve(client, people, "alahsa")
    content = _state(client, people)["content"]
    content["alahsa"]["vision"] = content["alahsa"]["vision"] + " نص"
    assert client.put("/api/strategy/content", json={"content": content}, cookies=as_(people, "admin")).status_code == 200
    assert _state(client, people)["approved"] == {"alahsa": True, "ahda": True}


def test_the_change_log_names_the_house_for_approval_and_for_the_reset(env):
    client, people, factory = env
    _approve(client, people, "ahda")
    _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة"}, confirm=True)
    with factory() as db:
        whats = [row["what"] for row in audit_export.build_rows(db)]
    assert "تم اعتماد البيت الاستراتيجي لهيئة تطوير الأحساء من الهيئة" in whats
    assert "عاد البيت الاستراتيجي لهيئة تطوير الأحساء إلى حالة بانتظار اعتماد الهيئة بعد تغيير في بنيته" in whats


@pytest.mark.parametrize("value", [True, False])
def test_the_single_flag_migrates_to_both_houses_with_its_value_kept(env, value):
    client, people, factory = env
    with factory() as db:
        row = db.scalar(select(SystemSetting).where(SystemSetting.key == strategy.APPROVAL_KEY))
        row.value = json.dumps({"version": 7, "updated_at": NOW.isoformat(), "updated_by": None, "data": {"approved": value}})
        db.commit()
    assert _state(client, people)["approved"] == {"alahsa": value, "ahda": value}, "an earlier single flag is read for both houses"
    plan = seed_role_features.run(apply=False, session_factory=factory)
    # The approval is a managed setting now: the seed command only reports the migration, it does not write it.
    assert any(item["target"] == strategy.APPROVAL_KEY and item["action"] == "skip" and "managed" in item["reason"] for item in plan["plan"])
    seed_for_tests(factory)
    with factory() as db:
        stored = json.loads(db.scalar(select(SystemSetting.value).where(SystemSetting.key == strategy.APPROVAL_KEY)))
        assert stored["data"] == {"houses": {"alahsa": value, "ahda": value}} and stored["version"] == 8
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == strategy.APPROVAL_MIGRATED_EVENT)) is not None
    again = seed_for_tests(factory)
    assert not any(item["action"] == "migrate" for item in again["plan"]), "a second run has nothing to migrate"


def test_a_fresh_install_starts_with_both_houses_waiting_for_approval(env):
    client, people, _factory = env
    assert _state(client, people)["approved"] == {"alahsa": False, "ahda": False}


# ---- numbering on or off, per house

def test_numbering_defaults_and_is_set_per_house_by_managers_only(env):
    client, people, _factory = env
    assert _state(client, people)["numbering"] == {"alahsa": False, "ahda": True}
    before = len(_versions(client, people, "ahda"))
    assert _numbering(client, people, "alahsa", True).status_code == 200
    assert _state(client, people)["numbering"] == {"alahsa": True, "ahda": True}
    assert _numbering(client, people, "ahda", False).status_code == 200
    assert _state(client, people)["numbering"] == {"alahsa": True, "ahda": False}
    assert len(_versions(client, people, "ahda")) == before, "a display setting is not a house version"
    assert _numbering(client, people, "ahda", True, key="exec").status_code == 403
    assert client.put("/api/strategy/numbering", json={"house": "other", "shown": True}, cookies=as_(people, "admin")).status_code == 422


def test_numbers_in_choice_labels_follow_the_house_setting():
    content = strategy.normalize_content(strategy.load_seed("strategy.json")["content"])
    with_numbers = ss._targets("ahda", content["ahda"], set(), True)
    without = ss._targets("ahda", content["ahda"], set(), False)
    assert any(t["label"].startswith("1.1 ") for t in with_numbers)
    assert not any(re.match(r"^\d", t["label"]) for t in without), "numbering off: names only"


def test_the_page_hides_numbers_for_a_house_whose_numbering_is_off():
    js = (ROOT / "app" / "static" / "strategy-houses.js").read_text(encoding="utf-8")
    assert "if (!stNumbering[house]) return out;" in js, "stCodes returns no codes for a house with numbering off"
    assert "stCodes(house, state.content[house])" in js, "the sector-choice labels use the same numbering rule"
    assert "${o.id} ${o.text" not in js, "internal ids never appear in the editor"


def test_each_house_shows_its_own_badge_and_the_editor_its_own_tick():
    js = (ROOT / "app" / "static" / "strategy-houses.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "state.approved[key]" in js and 'approved ? "st-badge st-badge-ok"' in js
    assert '$("strategyApproved").checked = !!state.approved[active];' in js
    assert "{ house: stEditorHouse, approved:" in js
    assert html.count('id="strategyApproved"') == 1 and html.count('id="strategyNumbering"') == 1


# ---- baseline version per house

def test_the_seed_records_one_baseline_per_house_and_never_a_second(env):
    _client, _people, factory = env
    assert sorted(e.entity_id for e in _baseline_events(factory)) == ["ahda", "alahsa"]
    seed_for_tests(factory)
    assert sorted(e.entity_id for e in _baseline_events(factory)) == ["ahda", "alahsa"]


def test_a_baseline_is_never_created_by_a_read(env):
    client, people, factory = env
    with factory() as db:
        for event in db.scalars(select(AuditEvent).where(AuditEvent.event_type == strategy.VERSION_EVENT)).all():
            if (event.request_metadata or {}).get("baseline"):
                db.delete(event)
        db.commit()
    assert _baseline_events(factory) == []
    _state(client, people)
    _versions(client, people, "ahda")
    assert _baseline_events(factory) == [], "GET creates nothing"
    seed_for_tests(factory)
    assert sorted(e.entity_id for e in _baseline_events(factory)) == ["ahda", "alahsa"]


def test_the_baseline_is_the_oldest_version_and_restores_as_a_new_version(env):
    client, people, _factory = env
    original = [p["title"] for p in _state(client, people)["content"]["ahda"]["pillars"]]
    _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة جديدة"})
    listing = _versions(client, people, "ahda")
    assert listing[-1]["summary"] == "نسخة البداية", "the baseline is the first (oldest) entry"
    r = client.post("/api/strategy/versions/restore", json={"event_id": listing[-1]["id"]}, cookies=as_(people, "admin"))
    assert r.status_code == 200, r.text
    assert [p["title"] for p in _state(client, people)["content"]["ahda"]["pillars"]] == original
    assert len(_versions(client, people, "ahda")) == 3, "the restore is saved as a new version"


def test_the_change_log_names_the_baseline(env):
    _client, _people, factory = env
    with factory() as db:
        whats = [row["what"] for row in audit_export.build_rows(db)]
    assert "تم حفظ «نسخة البداية» لـالبيت الاستراتيجي لهيئة تطوير الأحساء" in whats
