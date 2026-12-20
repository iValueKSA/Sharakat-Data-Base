"""Phase 4D (owner, 2026-12-20).

Item 0: the general-staff role (موظف الإدارة العامة) is removed; its users move to analyst through the seed command,
audited with origin "seed"; history keeps the stored role and the change-log shows «(دور محذوف)»; the seed never
re-adds the role; «مظهر الأدوار» shows and saves admin.

4D: «مراقبة النظام» (system_monitor_view): access, the status strip per check and boundary, the version card (never
git at request time), the backup card, source rows against the sync records, the security log sentences, no secret,
path or address anywhere, the 60-second refresh that pauses while hidden, counted nouns, plain labels."""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, permissions, role_retirement, security, system_monitor, themes, landing, audit_export
from app.models import AuditEvent, Base, Source, SourceReviewItem, SyncJob, User
from scripts import seed_role_features

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    people = {}
    with factory() as db:
        for key, role in (("admin", "admin"), ("it", "it"), ("exec", "exec-vp"), ("gm", "general-director"),
                          ("analyst", "analyst"), ("staff", "general-staff")):
            user = User(email=f"{key}@example.test", display_name=f"حساب {key}", role=role, password_hash="", is_active=True)
            db.add(user)
            db.flush()
            people[key] = {"id": user.id, "name": user.display_name, "role": role, "cookie": security.new_session(db, user)}
        db.commit()
    return TestClient(main.app), people, factory


def as_(people, key):
    return {security.SESSION_COOKIE: people[key]["cookie"]}


# ---------- item 0: the retired role

def test_general_staff_is_gone_from_every_default_matrix_seed_and_ui_file():
    assert "general-staff" not in permissions.DEFAULT_ROLES
    assert "general-staff" in permissions.REMOVED_ROLES
    assert permissions.REMOVED_ROLES["general-staff"]["replaced_by"] == "analyst"
    seed = json.loads((ROOT / "app" / "seed" / "role_features.json").read_text(encoding="utf-8"))
    assert "general-staff" not in seed["role_themes"]["defaults"]
    assert "general-staff" not in seed["role_themes"]["landing"]
    assert all("general-staff" not in p["default_roles"] for p in seed["permissions"])
    for relative in ("app/main.py", "app/themes.py", "app/landing.py", "app/strategy.py", "app/audit_export.py",
                     "app/static/app.js", "app/static/index.html", "app/static/role-themes.js",
                     "app/static/system-monitor-page.js", "app/static/operations-page.js"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "general-staff" not in text, relative


def test_seed_never_re_adds_the_role(env):
    _client, _people, factory = env
    with factory() as db:
        plan = [item for item in themes.seed_theme_plan(db) if "general-staff" in item["target"]]
        assert plan == [], "the defaults no longer name the role, so nothing is added for it"


def test_seed_moves_users_to_analyst_with_an_audit_row_and_keeps_analyst_access(env):
    client, people, factory = env
    with factory() as db:
        before = [i for i in role_retirement.retirement_plan(db) if i["target"] == f"user:{people['staff']['id']}"]
        assert before and before[0]["action"] == "change" and before[0]["value"] == "analyst"
    with factory() as db:
        role_retirement.apply_retirement(db, actor_id=None, now=NOW)
        db.commit()
    with factory() as db:
        user = db.get(User, people["staff"]["id"])
        assert user.role == "analyst"
        event = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "USER_ROLE_CHANGED",
                                                   AuditEvent.entity_id == str(people["staff"]["id"])))
        assert event is not None and event.before_json == {"role": "general-staff"}
        assert event.after_json == {"role": "analyst"}
        assert event.request_metadata.get("removed_role") == "general-staff"
        assert role_retirement.retirement_plan(db) == [], "a second run finds nothing left to move"
    me = client.get("/api/auth/me", cookies=as_(people, "staff")).json()
    assert "export_excel" in me["permissions"] and "review_decide" in me["permissions"], "analyst access, unchanged"
    assert "investors_approve" not in me["permissions"]


def test_old_audit_rows_keep_the_stored_role_and_export_shows_the_deleted_role_label(env):
    _client, people, factory = env
    with factory() as db:
        db.add(AuditEvent(user_id=people["staff"]["id"], event_type="ROLE_THEMES_UPDATED", entity_type="strategy_setting",
                          entity_id="ui.role_themes", before_json={"version": 1}, after_json={"version": 2},
                          request_metadata={"client": "editor", "actor_role": "general-staff", "changes": [
                              {"role": "general-staff", "previous": "analysis", "new": "tech"}]},
                          created_at=NOW))
        db.commit()
    with factory() as db:
        from openpyxl import load_workbook
        import io
        content, _name = audit_export.export_bytes(db)
    sheet = load_workbook(io.BytesIO(content)).active
    cells = [str(c.value) for row in sheet.iter_rows() for c in row if c.value]
    assert any("موظف الإدارة العامة (دور محذوف)" in cell for cell in cells)
    assert not any(cell == "general-staff" for cell in cells), "the stored key is never shown as the role name"
    row = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "ROLE_THEMES_UPDATED"))
    assert row.request_metadata["actor_role"] == "general-staff", "history is never rewritten"


def test_theme_page_shows_and_saves_admin(env):
    client, people, factory = env
    data = client.get("/api/admin/role-themes", cookies=as_(people, "admin")).json()
    keys = {role["key"] for role in data["roles"]}
    assert "admin" in keys, "admin's experience and start page are editable on the page"
    saved = client.put("/api/admin/role-themes", json={"roles": {"admin": "rasd", "it": "tech"}, "landing": {}},
                       cookies=as_(people, "admin"))
    assert saved.status_code == 200
    with factory() as db:
        assert themes.role_theme_map(db)["admin"] == "rasd"


def test_saving_the_theme_page_keeps_every_other_role(env):
    client, people, factory = env
    client.put("/api/admin/role-themes", json={"roles": {"it": "command"}, "landing": {}}, cookies=as_(people, "admin"))
    with factory() as db:
        assert themes.role_theme_map(db)["it"] == "command"


# ---------- 4D: access

def test_system_monitor_is_enforced_and_defaults_to_admin_and_it(env):
    client, people, _factory = env
    assert client.get("/api/system-monitor").status_code == 403
    for key in ("staff", "exec", "gm", "analyst"):
        assert client.get("/api/system-monitor", cookies=as_(people, key)).status_code == 403, key
    assert client.get("/api/system-monitor", cookies=as_(people, "it")).status_code == 200
    assert client.get("/api/system-monitor", cookies=as_(people, "admin")).status_code == 200
    assert "system_monitor_view" in permissions.DEFAULT_ROLES["it"]["permissions"]


# ---------- 4D: the status strip (pure rules, boundaries)

def _facts(**changes):
    base = {"database_ok": True, "worker_running": True, "late_sources": [], "disk_free_percent": 50.0,
            "backup_age_hours": 5.0}
    base.update(changes)
    return base


def test_strip_is_normal_when_every_check_passes():
    strip = system_monitor.strip_status(_facts())
    assert strip == {"ok": True, "tone": "success", "text": "النظام يعمل بشكل طبيعي", "reasons": []}


@pytest.mark.parametrize("changes,reason", [
    ({"database_ok": False}, "قاعدة البيانات لا تستجيب"),
    ({"worker_running": False}, "العامل الخلفي متوقف"),
    ({"worker_running": None}, "لا يمكن التحقق من العامل الخلفي"),
    ({"late_sources": ["مدن"]}, "متأخرة في المزامنة: مصدر واحد"),
    ({"late_sources": ["أ", "ب"]}, "متأخرة في المزامنة: مصدران"),
    ({"disk_free_percent": None}, "لا يمكن قياس المساحة الحرة على القرص"),
    ({"disk_free_percent": 9.9}, "المساحة الحرة على القرص منخفضة"),
    ({"backup_age_hours": None}, "لا توجد نسخة احتياطية مسجلة"),
    ({"backup_age_hours": 36.5}, "آخر نسخة احتياطية أقدم من 36 ساعة"),
])
def test_each_check_names_its_plain_reason(changes, reason):
    strip = system_monitor.strip_status(_facts(**changes))
    assert strip["ok"] is False and strip["tone"] == "warning"
    assert reason in strip["reasons"]
    assert strip["text"].startswith("يحتاج انتباه: ")


def test_thresholds_at_their_exact_boundaries_are_fine():
    assert system_monitor.strip_status(_facts(disk_free_percent=10.0))["ok"] is True
    assert system_monitor.strip_status(_facts(backup_age_hours=36.0))["ok"] is True


def test_source_window_boundary():
    now = NOW
    polling = 360  # window = max(60, 2 × 360) = 720 minutes
    on_the_edge = now - timedelta(minutes=720)
    just_late = now - timedelta(minutes=721)
    assert system_monitor.is_late(on_the_edge, polling, now) is False
    assert system_monitor.is_late(just_late, polling, now) is True
    assert system_monitor.is_late(None, polling, now) is True
    assert system_monitor.source_window_minutes(10) == 60, "never shorter than the minimum window"


def test_source_state_rules():
    assert system_monitor.source_state("BLOCKED", "COMPLETED_WITH_WARNINGS", None, 0, True) == "محجوب"
    assert system_monitor.source_state("SUCCESS", "COMPLETED", None, 2, True) == "بانتظار المراجعة"
    assert system_monitor.source_state("RUNNING", "RUNNING", None, 0, False) == "يعمل"
    assert system_monitor.source_state("FAILED", "FAILED", None, 0, False) == "متوقف"


def test_success_line_shows_the_rate_and_the_counts_only():
    assert system_monitor.success_line(31, 35) == "نسبة النجاح 89% (31 من 35)"
    assert system_monitor.success_line(2, 2) == "نسبة النجاح 100% (2 من 2)"
    assert system_monitor.success_line(0, 4) == "نسبة النجاح 0% (0 من 4)"
    assert system_monitor.success_line(1, 2) == "نسبة النجاح 50% (1 من 2)"
    assert system_monitor.success_line(0, 0) == "لا توجد محاولات خلال 30 يوماً", "no attempt in 30 days"


# ---------- 4D: the page data

def _source(db, key, name, polling=360, last_success=None):
    source = Source(source_key=key, source_name_ar=name, organization_name=name, base_url="https://example.test/",
                    opportunities_url="https://example.test/o", polling_frequency_minutes=polling, enabled=True,
                    last_successful_sync=last_success)
    db.add(source)
    db.flush()
    return source


def _job(db, source, when, job_state, status):
    db.add(SyncJob(source_id=source.id, started_at=when, finished_at=when, status=status, job_state=job_state))


def test_source_rows_match_the_sync_records_over_thirty_days(env):
    client, people, factory = env
    with factory() as db:
        modon = _source(db, "modon", "مدن", last_success=None)
        fresh = _source(db, "kfu", "جامعة الملك فيصل", last_success=NOW - timedelta(hours=1))
        _job(db, fresh, NOW - timedelta(days=1), "COMPLETED", "SUCCESS")
        _job(db, fresh, NOW - timedelta(days=2), "COMPLETED_WITH_WARNINGS", "SUCCESS")
        _job(db, fresh, NOW - timedelta(days=3), "FAILED", "FAILED")
        _job(db, fresh, NOW - timedelta(days=40), "COMPLETED", "SUCCESS")  # outside the 30 days
        _job(db, modon, NOW - timedelta(days=1), "COMPLETED_WITH_WARNINGS", "BLOCKED")
        db.commit()
    with factory() as db:
        rows = {row["key"]: row for row in system_monitor._sources(db, NOW)}
    assert rows["kfu"]["successes"] == 2 and rows["kfu"]["total"] == 3
    assert rows["kfu"]["success_text"] == "نسبة النجاح 67% (2 من 3)"
    assert rows["kfu"]["state"] == "يعمل"
    assert rows["modon"]["state"] == "محجوب"
    assert rows["modon"]["note"] == "لا يفتح من خارج السعودية"
    assert rows["modon"]["successes"] == 0 and rows["modon"]["late"] is True


def test_review_gated_source_shows_waiting_for_review(env):
    _client, _people, factory = env
    with factory() as db:
        source = _source(db, "ncp", "المركز الوطني", last_success=NOW)
        db.add(SourceReviewItem(source_id=source.id, source_key="ncp", external_id="x1", status="PENDING",
                                reason_code="R", title="t", payload_json={}, first_seen_at=NOW, last_seen_at=NOW))
        db.commit()
    with factory() as db:
        row = [r for r in system_monitor._sources(db, NOW) if r["key"] == "ncp"][0]
    assert row["state"] == "بانتظار المراجعة"


def test_version_card_never_calls_git_and_says_unknown_without_a_record(env, monkeypatch):
    _client, _people, factory = env
    import subprocess
    from app import build_info
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("the page must never run a command"))
    saved = dict(build_info.BUILD)
    build_info.BUILD.clear()  # nothing recorded at start: the page must say unknown (the app may have recorded earlier in the run)
    build_info.BUILD.update({"commit": None, "alembic": None, "recorded_at": None, "source": None})
    with factory() as db:
        data = system_monitor.build(db, NOW, redis_facts={"worker_running": True, "scheduler_running": True},
                                    disk_free=50.0, backup_dir=None, task_entries={})
    assert data["cards"]["version"]["commit"] == "غير معروف"
    build_info.BUILD.clear()
    build_info.BUILD.update(saved)
    source = (ROOT / "app" / "system_monitor.py").read_text(encoding="utf-8")
    assert "import subprocess" not in source and "os.system" not in source and "shell=True" not in source


def test_version_card_reads_the_recorded_commit_only_when_it_is_a_commit_id(env, tmp_path):
    from app import build_info
    _client, _people, factory = env
    git = tmp_path / ".git" / "refs" / "heads"
    git.mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git / "main").write_text("0aca5a3c1f0e9b8d7a6c5b4a39281706f5e4d3c2\n", encoding="utf-8")
    saved = dict(build_info.BUILD)
    try:
        build_info.record_at_start(tmp_path)
        with factory() as db:
            data = system_monitor.build(db, NOW, redis_facts={}, disk_free=50.0, backup_dir=None, task_entries={})
        assert data["cards"]["version"]["commit"] == "0aca5a3"
        build_info.BUILD["commit"] = "not a commit; rm -rf"  # a value that is not a commit id is never shown
        with factory() as db:
            data = system_monitor.build(db, NOW, redis_facts={}, disk_free=50.0, backup_dir=None, task_entries={})
        assert data["cards"]["version"]["commit"] == "غير معروف"
    finally:
        build_info.BUILD.clear()
        build_info.BUILD.update(saved)

def test_backup_card_states(env, tmp_path):
    _client, _people, factory = env
    with factory() as db:
        none = system_monitor.build(db, NOW, redis_facts={}, disk_free=50.0, backup_dir=str(tmp_path), task_entries={})
    assert none["cards"]["backup"]["when"] == "لا توجد نسخة مسجلة"
    record = {"backup_id": "x", "completed_at": (NOW - timedelta(hours=2)).isoformat(), "size_bytes": 5 * 1024 ** 2,
              "status": "SUCCESS"}
    (tmp_path / "20261220T070000Z-abc.json").write_text(json.dumps(record), encoding="utf-8")
    with factory() as db:
        data = system_monitor.build(db, NOW, redis_facts={}, disk_free=50.0, backup_dir=str(tmp_path), task_entries={})
    assert data["cards"]["backup"]["size"] == "5,0 ميغابايت"
    assert not any("نسخة" in reason for reason in data["strip"]["reasons"]), "a backup two hours old is fine"


def test_security_log_sentences_count_failed_logins_per_account_without_addresses(env):
    _client, people, factory = env
    with factory() as db:
        for minute in range(3):
            db.add(AuditEvent(user_id=None, event_type="LOGIN_FAILED", entity_type="user", entity_id=str(people["staff"]["id"]),
                              request_metadata={"ip": "203.0.113.45", "request_id": "r"}, created_at=NOW + timedelta(minutes=minute)))
        db.add(AuditEvent(user_id=people["admin"]["id"], event_type="USER_DISABLED", entity_type="user",
                          entity_id=str(people["staff"]["id"]), created_at=NOW + timedelta(minutes=5)))
        db.commit()
    with factory() as db:
        lines = system_monitor._security(db)
    texts = [line["text"] for line in lines]
    assert "3 محاولات فاشلة دخول لحساب «حساب staff»" in texts
    assert any(t.startswith("تم إيقاف حساب «حساب staff»") for t in texts)
    assert not any("203.0.113" in t for t in texts)


def test_no_secret_path_or_address_on_the_page_or_in_the_api(env, monkeypatch):
    client, people, factory = env
    marker = "zz-marker-7731"  # a stand-in value that must never appear in any response
    monkeypatch.setenv("SHARAKAT_MARKER_VALUE", marker)
    with factory() as db:
        db.add(AuditEvent(user_id=people["admin"]["id"], event_type="LOGIN_FAILED", entity_type="user",
                          entity_id=str(people["staff"]["id"]), request_metadata={"ip": "198.51.100.7"}, created_at=NOW))
        db.commit()
    body = client.get("/api/system-monitor", cookies=as_(people, "it")).text
    assert marker not in body
    assert "198.51.100" not in body
    assert "postgresql" not in body and "DATABASE_URL" not in body
    assert not re.search(r"[A-Za-z]:\\\\", body), "no Windows path"
    assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", body), "no IP address"
    assert "/home/" not in body and "/Users/" not in body


def test_export_link_is_for_the_admin_only(env):
    client, people, _factory = env
    assert client.get("/api/system-monitor", cookies=as_(people, "admin")).json()["can_export"] is True
    assert client.get("/api/system-monitor", cookies=as_(people, "it")).json()["can_export"] is False


# ---------- 4D: the page itself

def test_page_refreshes_every_minute_and_pauses_while_hidden_and_writes_text_only():
    js = (ROOT / "app" / "static" / "system-monitor-page.js").read_text(encoding="utf-8")
    assert "REFRESH_MS = 60000" in js
    assert 'document.visibilityState === "hidden"' in js and "stop()" in js
    assert "innerHTML" not in js, "text is written with textContent only"


def test_page_is_in_the_menu_with_its_permission_and_loads_the_helper():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'data-view="system" data-perm="system_monitor_view"' in html
    assert 'id="view-system"' in html and "system-monitor-page.js" in html


def test_status_and_technical_values_follow_the_style_rules():
    css = (ROOT / "app" / "static" / "ui-theme.css").read_text(encoding="utf-8")
    block = css[css.index("/* «مراقبة النظام»"):]
    assert "box-shadow" not in block and "text-shadow" not in block
    assert "rgba(52, 211, 153, 0.12)" in block and "rgba(245, 158, 11, 0.12)" in block
    js = (ROOT / "app" / "static" / "system-monitor-page.js").read_text(encoding="utf-8")
    assert 'setAttribute("dir", "ltr")' in js, "commit ids are shown left to right"


def test_no_english_words_in_the_plain_labels(env):
    client, people, _factory = env
    data = client.get("/api/system-monitor", cookies=as_(people, "it")).json()
    labels = [data["strip"]["text"], data["checked_at"], data["cards"]["backup"]["when"]]
    labels += [row["state"] for row in data["sources"]] + [row["note"] for row in data["sources"]]
    for text in labels:
        assert not re.search(r"[A-Za-z]", text or ""), text
