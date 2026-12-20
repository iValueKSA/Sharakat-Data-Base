"""Strategy structure (owner request, 2026-12-20): add, delete and reorder pillars, enablers, objectives and values; limits;
mapped deletes with a choice; versions and restore; approval reset; seed never re-adds; change-log sentences.
Fresh SQLite database per test; deterministic code only."""
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import audit_export, main, security, strategy, strategy_structure as ss
from app.models import AuditEvent, Base, Opportunity, User
from scripts import seed_role_features

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def _opportunity(session, key, sector, status="متاحة"):
    row = Opportunity(canonical_id=f"SS-{key}", title_ar=f"فرصة {key}", normalized_title=f"فرصة {key}",
                      primary_publication_platform="fixture", status=status, sector=sector,
                      location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                      data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                      last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    session.add(row)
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
        for key, role in (("admin", "admin"), ("exec", "exec-vp"), ("staff", "general-staff")):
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


def _state(client, people):
    return client.get("/api/strategy", cookies=as_(people, "admin")).json()


def _change(client, people, house, body, *, key="admin", confirm=False, resolution=None):
    payload = {"house": house, **body}
    if confirm:
        payload["confirm_reset"] = True
    if resolution is not None:
        payload["resolution"] = resolution
    return client.post("/api/strategy/structure", json=payload, cookies=as_(people, key))


def _sums_match(state):
    total = state["counts"]["available_total"]
    return state["counts"]["ahda"]["sum"] == total and state["counts"]["alahsa"]["sum"] == total


# ---- add, delete, reorder for every item type

def test_pillars_enablers_objectives_and_values_can_be_added_moved_and_deleted(env):
    client, people, _factory = env
    r = _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة تجريبية"})
    assert r.status_code == 200, r.text
    state = _state(client, people)
    assert [p["title"] for p in state["content"]["ahda"]["pillars"]][-1] == "ركيزة تجريبية"
    new_pillar = state["content"]["ahda"]["pillars"][-1]
    assert _change(client, people, "ahda", {"op": "move", "block": "pillars", "id": new_pillar["id"], "direction": "up"}).status_code == 200
    moved = _state(client, people)["content"]["ahda"]["pillars"]
    assert moved[2]["id"] == new_pillar["id"], "moved up one place"
    assert _change(client, people, "ahda", {"op": "add_objective", "pillar_id": new_pillar["id"], "text": "هدف تجريبي"}).status_code == 200
    state = _state(client, people)
    added = [p for p in state["content"]["ahda"]["pillars"] if p["id"] == new_pillar["id"]][0]["objectives"]
    assert added[-1]["text"] == "هدف تجريبي"
    assert _change(client, people, "ahda", {"op": "move_objective", "pillar_id": new_pillar["id"], "id": added[-1]["id"], "direction": "up"}).status_code == 422, "one objective: cannot move"
    assert _change(client, people, "ahda", {"op": "add", "block": "enablers", "title": "ممكّن تجريبي"}).status_code == 200
    assert _change(client, people, "alahsa", {"op": "add_value", "text": "قيمة تجريبية"}).status_code == 200
    state = _state(client, people)
    assert state["content"]["alahsa"]["values"][-1] == "قيمة تجريبية"
    assert _change(client, people, "alahsa", {"op": "move_value", "index": 4, "direction": "up"}).status_code == 200
    assert _change(client, people, "alahsa", {"op": "delete_value", "index": 3}).status_code == 200
    assert _change(client, people, "ahda", {"op": "delete", "block": "enablers", "id": [e for e in state["content"]["ahda"]["enablers"] if e["title"] == "ممكّن تجريبي"][0]["id"]}).status_code == 200
    assert _change(client, people, "ahda", {"op": "delete", "block": "pillars", "id": new_pillar["id"]}).status_code == 200
    assert "ركيزة تجريبية" not in [p["title"] for p in _state(client, people)["content"]["ahda"]["pillars"]]


def test_al_ahsa_pillars_keep_their_optional_objectives_and_enablers_have_none(env):
    client, people, _factory = env
    assert _change(client, people, "alahsa", {"op": "add_objective", "pillar_id": "tourism", "text": "هدف للأحساء"}).status_code == 200
    assert _change(client, people, "alahsa", {"op": "add_objective", "pillar_id": "business", "text": "x"}).status_code == 422


# ---- numbering follows the order

def test_numbering_is_recomputed_from_the_order_after_reorder_and_delete(env):
    client, people, _factory = env
    state = _state(client, people)
    ahda = state["content"]["ahda"]
    assert ss.codes("ahda", ahda)["pillars"][ahda["pillars"][0]["id"]] == "01"
    assert ss.codes("ahda", ahda)["enablers"][ahda["enablers"][0]["id"]] == "04"
    first = ahda["pillars"][0]["id"]
    assert _change(client, people, "ahda", {"op": "move", "block": "pillars", "id": first, "direction": "down"}).status_code == 200
    ahda = _state(client, people)["content"]["ahda"]
    codes = ss.codes("ahda", ahda)
    assert codes["pillars"][first] == "02", "the moved pillar is now second"
    assert codes["objectives"][ahda["pillars"][1]["objectives"][0]["id"]] == "2.1"
    # Objective numbers follow the pillar; the stored text keeps its own id, not the number.
    assert ahda["pillars"][1]["objectives"][0]["id"] != "2.1"


def test_deleting_a_pillar_renumbers_the_enablers_for_the_foundation(env):
    client, people, _factory = env
    pillar = _state(client, people)["content"]["ahda"]["pillars"][0]["id"]
    assert _change(client, people, "ahda", {"op": "delete", "block": "pillars", "id": pillar}, resolution={"mode": "unlink"}).status_code == 200
    ahda = _state(client, people)["content"]["ahda"]
    assert list(ss.codes("ahda", ahda)["enablers"].values())[0] == "03"


# ---- limits

def test_limits_are_enforced_on_the_server(env):
    client, people, _factory = env
    while len(_state(client, people)["content"]["ahda"]["pillars"]) < 6:
        assert _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة"}).status_code == 200
    assert _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة سابعة"}).status_code == 422
    pillar = _state(client, people)["content"]["ahda"]["pillars"][3]["id"]
    while len(_state(client, people)["content"]["ahda"]["pillars"][3]["objectives"]) < 6:
        assert _change(client, people, "ahda", {"op": "add_objective", "pillar_id": pillar, "text": "هدف"}).status_code == 200
    assert _change(client, people, "ahda", {"op": "add_objective", "pillar_id": pillar, "text": "هدف سابع"}).status_code == 422
    while len(_state(client, people)["content"]["alahsa"]["values"]) < 8:
        assert _change(client, people, "alahsa", {"op": "add_value", "text": "قيمة"}).status_code == 200
    assert _change(client, people, "alahsa", {"op": "add_value", "text": "تاسعة"}).status_code == 422


def test_the_last_pillar_cannot_be_deleted(env):
    client, people, _factory = env
    pillars = _state(client, people)["content"]["alahsa"]["pillars"]
    for pillar in pillars[1:]:
        assert _change(client, people, "alahsa", {"op": "delete", "block": "pillars", "id": pillar["id"]}, resolution={"mode": "unlink"}).status_code == 200
    r = _change(client, people, "alahsa", {"op": "delete", "block": "pillars", "id": pillars[0]["id"]}, resolution={"mode": "unlink"})
    assert r.status_code == 422 and "آخر ركيزة" in r.json()["detail"]


def test_the_icon_must_come_from_the_fixed_set(env):
    client, people, _factory = env
    pillar = _state(client, people)["content"]["ahda"]["pillars"][0]["id"]
    assert _change(client, people, "ahda", {"op": "set_icon", "pillar_id": pillar, "icon": "https://x.example/a.svg"}).status_code == 422
    assert _change(client, people, "ahda", {"op": "set_icon", "pillar_id": pillar, "icon": "spark"}).status_code == 200
    assert _state(client, people)["content"]["ahda"]["pillars"][0]["icon"] == "spark"
    assert len(ss.ICON_KEYS) == 12


# ---- mapped deletes: a choice first, then move or leave unlinked; counts stay right

def test_deleting_a_mapped_objective_asks_for_a_choice_then_moves_the_sectors(env):
    client, people, _factory = env
    state = _state(client, people)
    assert state["counts"]["ahda"]["objectives"]["3.2"] == 2
    r = _change(client, people, "ahda", {"op": "delete_objective", "pillar_id": "03", "id": "3.2"})
    assert r.status_code == 409 and r.json()["needs_choice"]["count"] >= 1
    choice = r.json()["needs_choice"]
    assert "sector:tourism" in choice["sector_ids"] and all(t["id"] != "3.2" for t in choice["targets"])
    assert _state(client, people)["content"]["ahda"]["pillars"][2]["objectives"][1]["id"] == "3.2", "nothing deleted silently"
    assert _change(client, people, "ahda", {"op": "delete_objective", "pillar_id": "03", "id": "3.2"}, resolution={"mode": "move", "target": "3.1"}).status_code == 200
    after = _state(client, people)
    assert after["counts"]["ahda"]["objectives"]["3.1"] == 2
    assert _sums_match(after)


def test_deleting_a_mapped_objective_can_leave_the_sectors_unlinked(env):
    client, people, _factory = env
    assert _change(client, people, "ahda", {"op": "delete_objective", "pillar_id": "03", "id": "3.2"}, resolution={"mode": "unlink"}).status_code == 200
    after = _state(client, people)
    assert "3.2" not in after["counts"]["ahda"]["objectives"]
    assert after["counts"]["ahda"]["no_direct"] == 2, "tourism is linked to no objective now"
    assert _sums_match(after)


def test_deleting_a_pillar_checks_each_of_its_objectives_and_moves_them_together(env):
    client, people, _factory = env
    r = _change(client, people, "ahda", {"op": "delete", "block": "pillars", "id": "03"})
    assert r.status_code == 409 and r.json()["needs_choice"]["count"] >= 1
    assert all(t["id"] not in {"3.1", "3.2", "3.3"} for t in r.json()["needs_choice"]["targets"])
    assert _change(client, people, "ahda", {"op": "delete", "block": "pillars", "id": "03"}, resolution={"mode": "move", "target": "2.1"}).status_code == 200
    after = _state(client, people)
    assert after["counts"]["ahda"]["objectives"]["2.1"] == 2 and _sums_match(after)
    assert "3.2" not in after["counts"]["ahda"]["objectives"]


def test_deleting_a_mapped_al_ahsa_pillar_moves_its_sectors_to_another_item(env):
    client, people, _factory = env
    r = _change(client, people, "alahsa", {"op": "delete", "block": "pillars", "id": "tourism"})
    assert r.status_code == 409
    assert _change(client, people, "alahsa", {"op": "delete", "block": "pillars", "id": "tourism"}, resolution={"mode": "move", "target": "agriculture"}).status_code == 200
    after = _state(client, people)
    assert after["counts"]["alahsa"]["items"]["agriculture"] == 2 and _sums_match(after)


def test_the_house_sum_equals_the_available_total_after_each_change(env):
    client, people, _factory = env
    assert _sums_match(_state(client, people))
    _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة"})
    assert _sums_match(_state(client, people))
    _change(client, people, "ahda", {"op": "delete_objective", "pillar_id": "01", "id": "1.1"}, resolution={"mode": "unlink"})
    assert _sums_match(_state(client, people))


# ---- approval: structural changes reset it after a confirmation; text edits keep it

def test_a_structural_change_on_an_approved_strategy_asks_first_and_then_resets_the_approval(env):
    client, people, _factory = env
    assert client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}, cookies=as_(people, "admin")).status_code == 200
    r = _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة"})
    assert r.status_code == 409 and r.json()["needs_confirm"] is True
    assert "سيعود البيت إلى حالة بانتظار اعتماد الهيئة. متابعة؟" in r.json()["detail"]
    assert _state(client, people)["approved"]["ahda"] is True, "nothing changed before the confirmation"
    assert _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة"}, confirm=True).status_code == 200
    assert _state(client, people)["approved"]["ahda"] is False


def test_value_and_icon_changes_and_text_edits_keep_the_approval(env):
    client, people, _factory = env
    client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}, cookies=as_(people, "admin"))
    assert _change(client, people, "alahsa", {"op": "add_value", "text": "قيمة"}).status_code == 200
    assert _change(client, people, "ahda", {"op": "set_icon", "pillar_id": "01", "icon": "eye"}).status_code == 200
    state = _state(client, people)
    assert state["approved"]["ahda"] is True
    content = state["content"]
    content["ahda"]["vision"] = content["ahda"]["vision"] + " نص"
    assert client.put("/api/strategy/content", json={"content": content}, cookies=as_(people, "admin")).status_code == 200
    assert _state(client, people)["approved"]["ahda"] is True


# ---- versions: every save is a version; restore is a new version

def test_every_save_is_a_version_and_a_restore_is_a_new_version(env):
    client, people, _factory = env
    # The seed records the baseline («نسخة البداية») first; every later save adds one more version.
    assert [v["summary"] for v in client.get("/api/strategy/versions?house=ahda", cookies=as_(people, "admin")).json()["versions"]] == ["نسخة البداية"]
    _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة أولى"})
    _change(client, people, "ahda", {"op": "delete", "block": "pillars", "id": _state(client, people)["content"]["ahda"]["pillars"][-1]["id"]}, resolution={"mode": "unlink"})
    listing = client.get("/api/strategy/versions?house=ahda", cookies=as_(people, "admin")).json()["versions"]
    assert len(listing) == 3
    assert listing[0]["summary"].startswith("حذف الركيزة") and listing[1]["summary"] == "إضافة ركيزة: ركيزة أولى"
    assert listing[0]["by"] == "اسم admin" and listing[-1]["summary"] == "نسخة البداية"
    restore_id = listing[1]["id"]
    r = client.post("/api/strategy/versions/restore", json={"event_id": restore_id}, cookies=as_(people, "admin"))
    assert r.status_code == 200, r.text
    titles = [p["title"] for p in _state(client, people)["content"]["ahda"]["pillars"]]
    assert "ركيزة أولى" in titles
    after = client.get("/api/strategy/versions?house=ahda", cookies=as_(people, "admin")).json()["versions"]
    assert len(after) == 4, "the restore is saved as a new version"


def test_restoring_a_structure_on_an_approved_strategy_asks_first(env):
    client, people, _factory = env
    _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة"})
    client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}, cookies=as_(people, "admin"))
    event_id = client.get("/api/strategy/versions?house=ahda", cookies=as_(people, "admin")).json()["versions"][0]["id"]
    _change(client, people, "ahda", {"op": "delete", "block": "pillars", "id": _state(client, people)["content"]["ahda"]["pillars"][-1]["id"]}, confirm=True, resolution={"mode": "unlink"})
    client.put("/api/strategy/approval", json={"approved": True, "house": "ahda"}, cookies=as_(people, "admin"))
    r = client.post("/api/strategy/versions/restore", json={"event_id": event_id}, cookies=as_(people, "admin"))
    assert r.status_code == 409 and r.json()["needs_confirm"] is True
    r = client.post("/api/strategy/versions/restore", json={"event_id": event_id, "confirm_reset": True}, cookies=as_(people, "admin"))
    assert r.status_code == 200 and _state(client, people)["approved"]["ahda"] is False


def test_the_change_log_writes_each_structural_change_as_one_plain_sentence(env):
    client, people, factory = env
    _change(client, people, "ahda", {"op": "add", "block": "pillars", "title": "ركيزة للتقرير"})
    _change(client, people, "ahda", {"op": "delete_objective", "pillar_id": "03", "id": "3.2"}, resolution={"mode": "unlink"})
    with factory() as db:
        whats = [row["what"] for row in audit_export.build_rows(db)]
    assert "إضافة ركيزة: ركيزة للتقرير" in whats
    assert any(w.startswith("حذف هدف من «") and "بقيت" in w and "قطاعات غير مرتبطة" in w for w in whats)
    assert not any("ركيزة للتقرير" in w and "STRATEGY" in w for w in whats)


# ---- seed never re-adds a deleted item

def test_the_seed_never_re_adds_a_deleted_item(env):
    client, people, factory = env
    assert _change(client, people, "ahda", {"op": "delete_objective", "pillar_id": "03", "id": "3.3"}, resolution={"mode": "unlink"}).status_code == 200
    with factory() as db:
        plan = seed_role_features.run(apply=False, session_factory=factory)
    assert not [item for item in plan.get("plan", []) if item.get("action") == "add" and "content" in str(item.get("target", ""))]
    seed_role_features.run(apply=True, session_factory=factory, actor_id=None)
    objectives = _state(client, people)["content"]["ahda"]["pillars"][2]["objectives"]
    assert "3.3" not in [o["id"] for o in objectives]


# ---- access

def test_visitors_and_other_roles_are_refused(env):
    client, people, _factory = env
    assert client.post("/api/strategy/structure", json={"house": "ahda", "op": "add", "block": "pillars", "title": "x"}).status_code == 403
    assert client.get("/api/strategy/versions?house=ahda").status_code == 403
    assert client.post("/api/strategy/versions/restore", json={"event_id": 1}).status_code == 403
    assert client.post("/api/strategy/structure", json={"house": "ahda", "op": "add", "block": "pillars", "title": "x"}, cookies=as_(people, "staff")).status_code == 403
    assert client.get("/api/strategy/versions?house=ahda", cookies=as_(people, "staff")).status_code == 403


# ---- editor wording: no ids, no English labels, the fixed buttons exist

def test_the_editor_uses_plain_arabic_labels_and_never_shows_ids():
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    for label in ("إضافة ركيزة", "إضافة ممكّن", "إضافة قيمة", "إضافة هدف", "حذف", "النسخ السابقة", "استرجاع هذه النسخة", "تأكيد الحذف"):
        assert label in js or label in (ROOT / "app/static/index.html").read_text(encoding="utf-8"), label
    assert "if (objective.code) card.append" in js and "objective.id)" not in js.split("function stObjective")[1].split("}")[0], "objective numbers are computed, not shown as ids"
    # Icon keys are internal; only the Arabic labels are shown.
    labels = re.findall(r':\s*"([^"]+)"', js[js.index("const ST_ICON_LABEL"):js.index("};", js.index("const ST_ICON_LABEL"))])
    assert len(labels) == 12 and all(not re.search(r"[A-Za-z]", label) for label in labels)
    assert not re.search(r"textContent = [^;]*\.id\b", js)


def test_the_structure_editor_keeps_the_same_numbers_as_the_server():
    """The client numbering rule must match the server (same codes for the same content)."""
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    assert "padStart(2, \"0\")" in js and "`${n}.${k + 1}`" in js
    data = {"pillars": [{"id": "a", "objectives": [{"id": "o1"}, {"id": "o2"}]}, {"id": "b", "objectives": []}],
            "enablers": [{"id": "e", "objectives": [{"id": "e1"}]}]}
    codes = ss.codes("ahda", data)
    assert codes["pillars"] == {"a": "01", "b": "02"} and codes["enablers"] == {"e": "03"}
    assert codes["objectives"] == {"o1": "1.1", "o2": "1.2", "e1": "3.1"}


def test_the_house_view_numbers_and_icons_come_from_the_structure():
    js = (ROOT / "app/static/strategy-houses.js").read_text(encoding="utf-8")
    assert "stPillarIcon(key, pillar, index)" in js
    assert "code: pillarCode ? `الركيزة ${pillarCode}` : \"\"" in js
    assert "code: codes.objectives[objective.id]" in js
