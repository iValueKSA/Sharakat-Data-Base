"""Managed settings, published-mode rules, self-check sessions, start-time migration (2026-12-21).

Test data is generated here. Every database is a temporary SQLite file or in-memory database."""
from __future__ import annotations

import json
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import managed_settings as ms
from app import selfcheck, seed_settings, strategy
from app.models import AuditEvent, Base, SystemSetting


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as session:
        yield session
    engine.dispose()


@pytest.fixture
def published(monkeypatch):
    monkeypatch.delenv("SHARAKAT_WORKER_DISABLED", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    monkeypatch.setattr(ms, "is_published", lambda: True)


@pytest.fixture
def authoring(monkeypatch):
    monkeypatch.setenv("SHARAKAT_WORKER_DISABLED", "dev-mode")
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    monkeypatch.setattr(ms, "is_published", lambda: False)


def _envelope(data, version=1):
    return json.dumps({"version": version, "updated_at": "2026-12-20T00:00:00+00:00", "updated_by": 7, "data": data},
                      ensure_ascii=False)


def _seed_db(db, *, content_title="عنوان"):
    db.add(SystemSetting(key="strategy.content", value=_envelope({"ahda": {"name": content_title}})))
    db.add(SystemSetting(key="strategy.mapping", value=_envelope({"rows": []})))
    db.add(SystemSetting(key="strategy.approval", value=_envelope({"houses": {"alahsa": False, "ahda": False}})))
    db.add(SystemSetting(key="strategy.numbering", value=_envelope({"houses": {"alahsa": False, "ahda": True}})))
    db.add(SystemSetting(key="visitor.why_alahsa", value="نص"))
    db.add(SystemSetting(key="visitor.why_alahsa_title", value="عنوان الزائر"))
    db.add(SystemSetting(key="visitor.why_alahsa_tiles", value=json.dumps(["أ", "ب", "ج", "د"], ensure_ascii=False)))
    db.add(SystemSetting(key="permissions.matrix", value=json.dumps({"version": 3, "updated_at": "x",
                                                                       "roles": {"analyst": {"label": "محلل", "description": "", "permissions": ["view_overview"]}}})))
    db.add(SystemSetting(key="ui.role_themes", value=_envelope({"roles": {"it": "rasd"}})))
    db.add(SystemSetting(key="ui.role_landing", value=_envelope({"roles": {"it": {"page": "system"}}})))
    db.add(SystemSetting(key="source_auto_publish:nhc", value="false"))
    db.commit()


def _files_from(values):
    return dict(values)


# ---------------------------------------------------------------- the managed list

def test_managed_list_is_the_explicit_list_and_excludes_the_owner_exclusions():
    assert set(ms.KEYS) == {"strategy.content", "strategy.mapping", "strategy.approval", "strategy.numbering",
                            "visitor.why_alahsa", "visitor.why_alahsa_title", "visitor.why_alahsa_tiles",
                            "permissions.matrix", "ui.role_themes", "ui.role_landing"}
    for excluded in ("source_auto_publish:nhc", "strategy.content_edits", "HUMAN_REVIEW_PILOT_STATUS", "seed.role_features"):
        assert excluded not in ms.KEYS


# ---------------------------------------------------------------- fingerprint and export

def test_fingerprint_is_equal_for_equal_content_and_changes_for_any_change(db):
    _seed_db(db)
    first = ms.fingerprint(ms.canonical_values(db))
    second = ms.fingerprint(ms.canonical_values(db))
    assert first == second and len(first) == 12
    db.query(SystemSetting).filter(SystemSetting.key == "strategy.content").one().value = _envelope({"ahda": {"name": "تغيير"}}, version=9)
    db.commit()
    assert ms.fingerprint(ms.canonical_values(db)) != first


def test_fingerprint_ignores_version_counters_and_editor_ids(db):
    _seed_db(db)
    before = ms.fingerprint(ms.canonical_values(db))
    row = db.query(SystemSetting).filter(SystemSetting.key == "strategy.content").one()
    row.value = _envelope({"ahda": {"name": "عنوان"}}, version=44)   # same data, other version and editor
    db.commit()
    assert ms.fingerprint(ms.canonical_values(db)) == before


def test_export_is_deterministic_and_never_writes_to_the_database(db, tmp_path, monkeypatch):
    _seed_db(db)
    monkeypatch.setattr(ms, "MANAGED_DIR", tmp_path)
    rows_before = db.scalar(select(func.count(SystemSetting.id)))
    audit_before = db.scalar(select(func.count(AuditEvent.id)))
    values = ms.canonical_values(db)
    ms.export_files(values)
    first = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    ms.export_files(values)   # second run: nothing differs, nothing rewritten
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == first
    assert len(first) == len(ms.SPECS)
    assert db.scalar(select(func.count(SystemSetting.id))) == rows_before
    assert db.scalar(select(func.count(AuditEvent.id))) == audit_before


def test_export_files_are_stable_utf8_json_with_sorted_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "MANAGED_DIR", tmp_path)
    ms.export_files({key: "نص" for key in ms.KEYS})
    text = (tmp_path / "visitor-why-text.json").read_text(encoding="utf-8")
    assert "نص" in text and text.endswith("}\n")
    assert json.loads(text) == {"setting": "visitor.why_alahsa", "value": "نص"}


def test_differences_are_plain_arabic_and_empty_when_equal(db):
    _seed_db(db)
    db_values = ms.canonical_values(db)
    assert ms.describe_differences(ms.differences(db_values, dict(db_values))) == [
        "لا يوجد أي اختلاف: الإعدادات المشتركة مطابقة لملفات app/managed."]
    changed = dict(db_values, **{"visitor.why_alahsa": "نص آخر"})
    lines = ms.describe_differences(ms.differences(db_values, changed))
    assert lines == ["- نص «لماذا الأحساء؟»: القيمة مختلفة"]


# ---------------------------------------------------------------- modes

def test_mode_is_authoring_in_dev_mode_and_published_for_other_starts(monkeypatch):
    monkeypatch.setenv("SHARAKAT_WORKER_DISABLED", "dev-mode")
    assert ms.runtime_mode() == "authoring"
    monkeypatch.delenv("SHARAKAT_WORKER_DISABLED")
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    assert ms.runtime_mode() == "published"
    monkeypatch.setenv("ENVIRONMENT", "production")
    assert ms.runtime_mode() == "published"
    monkeypatch.setenv("ENVIRONMENT", "test")
    assert ms.runtime_mode() == "authoring"


def test_published_blocks_writes_to_managed_settings_with_403_and_plain_message(published):
    with pytest.raises(HTTPException) as caught:
        ms.assert_writable("strategy.content")
    assert caught.value.status_code == 403
    assert caught.value.detail == ms.READ_ONLY_MESSAGE
    assert "يتم التعديل من نسخة التطوير" not in caught.value.detail


def test_authoring_allows_writes(authoring):
    ms.assert_writable("strategy.content")   # no error


# ---------------------------------------------------------------- sync at published start

def _files_for_db(db, changes):
    values = ms.canonical_values(db)
    values.update(changes)
    return values


def test_sync_overwrites_differences_audits_with_origin_and_leaves_other_settings(db, published, tmp_path, monkeypatch):
    _seed_db(db)
    target = _files_for_db(db, {"visitor.why_alahsa": "نص من التطوير", "strategy.content": {"ahda": {"name": "من التطوير"}}})
    monkeypatch.setattr(ms, "read_files", lambda: (target, []))
    other_before = db.scalar(select(SystemSetting.value).where(SystemSetting.key == "source_auto_publish:nhc"))
    result = ms.sync_from_files(db)
    db.commit()
    assert set(result["changed"]) == {"visitor.why_alahsa", "strategy.content"}
    assert ms.canonical_values(db)["visitor.why_alahsa"] == "نص من التطوير"
    audits = db.scalars(select(AuditEvent).where(AuditEvent.event_type == ms.SYNC_EVENT)).all()
    assert len(audits) == 2
    assert all(row.request_metadata["origin"] == "مزامنة من نسخة التطوير" for row in audits)
    assert all(row.before_json is not None and row.after_json is not None for row in audits)
    assert db.scalar(select(SystemSetting.value).where(SystemSetting.key == "source_auto_publish:nhc")) == other_before


def test_second_sync_changes_nothing(db, published, monkeypatch):
    _seed_db(db)
    target = _files_for_db(db, {"visitor.why_alahsa": "نص جديد"})
    monkeypatch.setattr(ms, "read_files", lambda: (target, []))
    ms.sync_from_files(db)
    db.commit()
    audits = db.scalar(select(func.count(AuditEvent.id)))
    again = ms.sync_from_files(db)
    db.commit()
    assert again["changed"] == []
    assert db.scalar(select(func.count(AuditEvent.id))) == audits


def test_sync_refuses_while_a_sync_job_runs(db, published, monkeypatch):
    _seed_db(db)
    monkeypatch.setattr(ms, "_sync_running", lambda session: 1)
    with pytest.raises(ms.SyncBusy):
        ms.sync_from_files(db)


def test_authoring_never_overwrites_the_database_from_files(db, authoring, monkeypatch):
    _seed_db(db)
    monkeypatch.setattr(ms, "read_files", lambda: (_files_for_db(db, {"visitor.why_alahsa": "من الملفات"}), []))
    with pytest.raises(RuntimeError):
        ms.sync_from_files(db)
    assert ms.canonical_values(db)["visitor.why_alahsa"] == "نص"


def test_a_missing_file_never_erases_a_stored_value(db, published, monkeypatch):
    _seed_db(db)
    values = _files_for_db(db, {"visitor.why_alahsa": None})
    monkeypatch.setattr(ms, "read_files", lambda: (values, ["الملف غير موجود: visitor-why-text.json"]))
    ms.sync_from_files(db)
    db.commit()
    assert ms.canonical_values(db)["visitor.why_alahsa"] == "نص"


# ---------------------------------------------------------------- seed no longer touches managed keys

def test_seed_settings_never_lists_a_managed_key():
    features = json.loads((ms.MANAGED_DIR.parent / "seed" / "role_features.json").read_text(encoding="utf-8"))
    keys = [key for key, _value in seed_settings._entries(features)]
    assert not (set(keys) & set(ms.KEYS))
    assert "source_auto_publish:nhc" in keys


def test_seed_plan_reports_no_managed_write(db):
    from app import permissions
    _seed_db_without_managed(db)
    plan = strategy.seed_plan(db, permissions.load_matrix)
    writes = [item for item in plan["items"] if item["action"] in ("add", "fill", "change", "mark", "migrate")
              and item["target"].startswith(strategy.MANAGED_TARGET_PREFIXES)]
    assert writes == []


def _seed_db_without_managed(db):
    db.commit()


# ---------------------------------------------------------------- self-check sessions (in-process only)

@pytest.fixture
def selfcheck_store(tmp_path, monkeypatch):
    from app import selfcheck
    selfcheck.set_store(tmp_path / "sessions")
    yield tmp_path / "sessions"
    selfcheck.set_store(None)


def test_selfcheck_token_is_valid_for_five_minutes_only(selfcheck_store):
    token = selfcheck.make_token("analyst", now=1000)
    assert selfcheck.identity_for_token(token, now=1100)["role"] == "analyst"
    assert selfcheck.identity_for_token(token, now=1000 + 301) is None


def test_selfcheck_token_cannot_be_tampered(selfcheck_store):
    token = selfcheck.make_token("admin")
    body, sig = token[len(selfcheck.TOKEN_PREFIX):].rsplit(".", 1)
    forged = selfcheck.TOKEN_PREFIX + body + "." + ("0" * len(sig))
    assert selfcheck.identity_for_token(forged) is None


def test_selfcheck_token_is_single_use_after_revoke(selfcheck_store):
    token = selfcheck.make_token("analyst")
    assert selfcheck.identity_for_token(token) is not None
    assert selfcheck.revoke(token) is True
    assert selfcheck.identity_for_token(token) is None


def test_selfcheck_identity_has_no_user_and_no_password(selfcheck_store):
    identity = selfcheck.identity_for_token(selfcheck.make_token("analyst"))
    assert identity["id"] is None and identity["email"] == "" and identity["selfcheck"] is True


def test_no_http_route_can_create_or_revoke_a_selfcheck_session():
    from app.main import app
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not [p for p in paths if "selfcheck" in p]
    assert not [p for p in paths if "session" in p and "release" in p]


def test_selfcheck_session_creation_endpoint_is_gone_for_every_client():
    from fastapi.testclient import TestClient
    from app.main import app
    for client_host in ("127.0.0.1", "10.0.0.5", "203.0.113.9"):
        client = TestClient(app, raise_server_exceptions=False, client=(client_host, 5555))
        assert client.post("/api/selfcheck/session", json={"role": ""}).status_code == 404
        assert client.post("/api/selfcheck/revoke", json={}).status_code == 404


def test_forwarded_or_local_request_without_a_token_gets_nothing(selfcheck_store):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.security import SESSION_COOKIE
    client = TestClient(app, raise_server_exceptions=False, client=("127.0.0.1", 5555))
    response = client.get("/api/system-monitor", headers={"x-forwarded-for": "203.0.113.9"})
    assert response.status_code in (401, 403)
    response = client.get("/api/system-monitor", cookies={SESSION_COOKIE: "sc1.not-a-real-token.00"})
    assert response.status_code in (401, 403)


def test_selfcheck_is_get_only_through_the_app(selfcheck_store):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.security import SESSION_COOKIE
    client = TestClient(app, raise_server_exceptions=False)
    token = selfcheck.make_token("analyst")
    response = client.post("/api/strategy/numbering", json={}, cookies={SESSION_COOKIE: token})
    assert response.status_code == 403
    assert "لا يكتب بيانات" in response.json()["detail"]


def test_selfcheck_token_cannot_be_used_for_a_write_of_any_kind(selfcheck_store):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.security import SESSION_COOKIE
    client = TestClient(app, raise_server_exceptions=False)
    for method, path in [("put", "/api/admin/permissions"), ("delete", "/api/strategy/numbering"),
                         ("patch", "/api/strategy/numbering")]:
        token = selfcheck.make_token("admin")
        response = client.request(method.upper(), path, json={}, cookies={SESSION_COOKIE: token})
        assert response.status_code == 403, (method, path)


# ---------------------------------------------------------------- start-time migration (published only)

from sharakat_runtime import auto_migrate, migrate  # noqa: E402
from sharakat_runtime.config import Settings  # noqa: E402


class _Settings:
    database_url = "postgresql://x"


def _no_sleep(_seconds):
    return None


def test_authoring_never_migrates_automatically(authoring):
    result = auto_migrate.run_published(None, None, wait_seconds=0, sleep=_no_sleep)
    assert result["status"].startswith("skipped")


def test_refuses_more_than_one_alembic_head(published, monkeypatch):
    monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["a1", "b2"])
    with pytest.raises(auto_migrate.MigrationStop) as caught:
        auto_migrate.run_published(None, None, wait_seconds=0, sleep=_no_sleep)
    assert "تحديثات للمخطط" in str(caught.value)


def test_refuses_while_a_sync_job_runs_and_says_to_retry(published, monkeypatch):
    monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["a1"])
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 1)
    with pytest.raises(auto_migrate.MigrationStop) as caught:
        auto_migrate.run_published(None, None, wait_seconds=0, poll_seconds=0, sleep=_no_sleep)
    assert "أعد التشغيل بعد انتهائها" in str(caught.value)


def test_refuses_a_database_revision_unknown_to_the_code(published, monkeypatch):
    monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["a1"])
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 0)
    monkeypatch.setattr(migrate, "current_revisions", lambda settings: ["zzz9"])
    monkeypatch.setattr(auto_migrate, "_known_revisions", lambda settings: {"a1"})
    with pytest.raises(auto_migrate.MigrationStop) as caught:
        auto_migrate.run_published(None, None, wait_seconds=0, sleep=_no_sleep)
    assert "غير معروف لهذا الكود" in str(caught.value)


def test_backup_comes_before_the_upgrade_and_a_second_start_does_nothing(published, monkeypatch, tmp_path):
    calls = []
    state = {"current": ["old1"]}
    monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["new2"])
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 0)
    monkeypatch.setattr(migrate, "current_revisions", lambda settings: list(state["current"]))
    monkeypatch.setattr(auto_migrate, "_known_revisions", lambda settings: {"old1", "new2"})
    monkeypatch.setattr(migrate, "backup_path", lambda settings, rev, now=None: tmp_path / "b.dump")

    def fake_migration(settings, pg_bin, log=print, dry_run=False):
        calls.append("backup+upgrade")
        (tmp_path / "b.dump").write_bytes(b"x")
        state["current"] = ["new2"]
        return {"status": "migrated", "after": "new2"}

    monkeypatch.setattr(migrate, "run_migration", fake_migration)
    monkeypatch.setattr(auto_migrate, "_audit", lambda *args, **kwargs: True)
    first = auto_migrate.run_published(None, None, wait_seconds=0, sleep=_no_sleep)
    second = auto_migrate.run_published(None, None, wait_seconds=0, sleep=_no_sleep)
    assert first["status"] == "migrated" and calls == ["backup+upgrade"]
    assert second["status"] == "up-to-date" and calls == ["backup+upgrade"]


def test_backup_failure_stops_the_start_and_nothing_is_migrated(published, monkeypatch, tmp_path):
    monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["new2"])
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 0)
    monkeypatch.setattr(migrate, "current_revisions", lambda settings: ["old1"])
    monkeypatch.setattr(auto_migrate, "_known_revisions", lambda settings: {"old1", "new2"})
    monkeypatch.setattr(migrate, "backup_path", lambda settings, rev, now=None: tmp_path / "missing.dump")

    def failing(settings, pg_bin, log=print, dry_run=False):
        raise migrate.MigrationError("Backup failed")

    monkeypatch.setattr(migrate, "run_migration", failing)
    monkeypatch.setattr(auto_migrate, "_audit", lambda *args, **kwargs: True)
    with pytest.raises(auto_migrate.MigrationStop) as caught:
        auto_migrate.run_published(None, None, wait_seconds=0, sleep=_no_sleep)
    assert "تعذّر أخذ نسخة احتياطية" in str(caught.value)


def test_failed_upgrade_after_a_verified_backup_stops_and_names_the_backup(published, monkeypatch, tmp_path):
    monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["new2"])
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 0)
    monkeypatch.setattr(migrate, "current_revisions", lambda settings: ["old1"])
    monkeypatch.setattr(auto_migrate, "_known_revisions", lambda settings: {"old1", "new2"})
    backup = tmp_path / "ok.dump"
    backup.write_bytes(b"x")
    monkeypatch.setattr(migrate, "backup_path", lambda settings, rev, now=None: backup)

    def failing(settings, pg_bin, log=print, dry_run=False):
        error = migrate.MigrationError("alembic upgrade failed")
        error.backup_path = backup          # the migration attaches the backup it verified
        raise error

    monkeypatch.setattr(migrate, "run_migration", failing)
    audited = []
    monkeypatch.setattr(auto_migrate, "_audit", lambda settings, event, details: audited.append(event) or True)
    with pytest.raises(auto_migrate.MigrationStop) as caught:
        auto_migrate.run_published(None, None, wait_seconds=0, sleep=_no_sleep)
    message = str(caught.value)
    assert message.startswith("تعذّر تحديث قاعدة البيانات، تم أخذ نسخة احتياطية في ")
    assert "راجع دليل الرجوع" in message
    assert audited == ["AUTO_MIGRATE_FAILED"]


def test_status_page_is_plain_and_carries_no_internal_text():
    page = auto_migrate.status_page("تعذّر تحديث قاعدة البيانات <script>x</script>").decode("utf-8")
    assert "<script>" not in page
    assert "المنصة غير متاحة الآن" in page


# ---------------------------------------------------------------- empty states and the published lock

def test_strategy_reads_the_managed_file_when_the_database_has_no_row(authoring, monkeypatch):
    from app import strategy as S
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        content = S.envelope_or_file(db, S.CONTENT_KEY)
        mapping = S.envelope_or_file(db, S.MAPPING_KEY)
    assert content is not None and "data" in content
    assert mapping is not None and "data" in mapping


def test_briefing_partial_state_keeps_total_r2_and_r4_without_strategy(monkeypatch):
    from app import briefing
    from app import strategy as S
    monkeypatch.setattr(S, "envelope_or_file", lambda db, key: None)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        data = briefing.build(db, [], datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc))
    assert data["seeded"] is True and data["partial"] is True
    assert [kpi["number"] for kpi in data["kpis"]][1:] == ["—", "—"]
    assert data["kpis"][1]["sentence"] == briefing.STRATEGY_PENDING_TEXT
    assert data["kpis"][2]["sentence"] == briefing.STRATEGY_PENDING_TEXT
    assert all(point["rule"] in ("R2", "R4") for point in data["points"])


def test_sidebar_badge_is_hidden_instead_of_showing_a_dash():
    text = Path("app/static/app.js").read_text(encoding="utf-8")
    start = text.index("function setNavBadge(")
    body = text[start:start + 400]
    assert 'textContent = shown ? formatIntegerLatin(Number(count)) : ""' in body
    assert "node.hidden = !shown" in body


def test_published_copy_locks_every_managed_editor_control():
    script = Path("app/static/managed-readonly.js").read_text(encoding="utf-8")
    for area in ("#strategyEditor", ".vo-why-staff", "#permMatrix", "#permSave", "#roleThemeCards", "#roleThemesSave"):
        assert area in script, area
    assert "managed-hidden" in script and "disabled = true" in script
    assert "#permAuditExport" in script     # the audit export button is kept on purpose
    html = Path("app/static/index.html").read_text(encoding="utf-8")
    assert "managed-readonly.js" in html
    css = Path("app/static/ui-theme.css").read_text(encoding="utf-8")
    assert ".managed-hidden" in css and "display: none !important" in css


def test_managed_editor_areas_exist_in_the_page_markup():
    html = Path("app/static/index.html").read_text(encoding="utf-8")
    for marker in ('id="strategyEditor"', 'class="vo-block vo-why-staff"', 'id="permMatrix"', 'id="permSave"',
                   'id="roleThemesSave"', 'id="permAuditExport"'):
        assert marker in html, marker


def test_backup_failure_is_reported_only_when_no_verified_backup_exists(published, monkeypatch, tmp_path):
    """A backup taken at a different path than first planned is still a backup: it must not be reported as a failure."""
    monkeypatch.setattr(migrate, "head_revisions", lambda settings: ["new2"])
    monkeypatch.setattr(auto_migrate, "_sync_jobs_active", lambda settings: 0)
    monkeypatch.setattr(migrate, "current_revisions", lambda settings: ["old1"])
    monkeypatch.setattr(auto_migrate, "_known_revisions", lambda settings: {"old1", "new2"})
    planned = tmp_path / "planned.dump"            # the path first computed; no file is written there
    taken = tmp_path / "taken-later.dump"
    taken.write_bytes(b"x")
    monkeypatch.setattr(migrate, "backup_path", lambda settings, rev, now=None: planned)

    def upgrade_failed_after_backup(settings, pg_bin, log=print, dry_run=False):
        error = migrate.MigrationError("alembic upgrade failed")
        error.backup_path = taken
        raise error

    monkeypatch.setattr(migrate, "run_migration", upgrade_failed_after_backup)
    monkeypatch.setattr(auto_migrate, "_audit", lambda settings, event, details: True)
    with pytest.raises(auto_migrate.MigrationStop) as stop:
        auto_migrate.run_published(_Settings(), None, wait_seconds=0, sleep=_no_sleep)
    assert "تم أخذ نسخة احتياطية" in str(stop.value)
    assert "تعذّر أخذ نسخة احتياطية" not in str(stop.value)
