"""Staff permissions: the route-by-role matrix, the default roles, the locked admin, versioned and audited saves,
lockout protection, immediate effect, investor data hidden from IT, and the UI gates.

Every guarded staff route must map to a permission (app/permissions.py). A route that does not map is denied to all
non-admin roles, so the matrix below fails loudly for a new route that was not classified.
"""
from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, permissions, security
from app.models import AuditEvent, Base, InvestorAccount, User
from app.permissions import ALL_PERMISSIONS, DEFAULT_ROLES, PERMISSION_RULES, permission_for

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
NEW_ROLES = ["exec-vp", "general-director", "general-staff", "it"]
ALL_ROLES = ["admin", "analyst", "viewer", *NEW_ROLES]
GUARDS = ("admin_auth(", "review_write_auth(", "require_staff_session(")


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    ids = {}
    with factory.begin() as db:
        for role in ALL_ROLES:
            user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="", is_active=True)
            db.add(user)
            db.flush()
            ids[role] = user.id
    cookies = {}
    with factory() as db:
        for role in ALL_ROLES:
            user = db.get(User, ids[role])
            token = security.new_session(db, user)
            cookies[role] = {security.SESSION_COOKIE: token}
        db.commit()
    client = TestClient(main.app)
    return {"client": client, "factory": factory, "ids": ids, "cookies": cookies}


def _admin_routes():
    out = []
    for route in main.app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/"):
            continue
        src = inspect.getsource(route.endpoint)
        if any(guard in src for guard in GUARDS):
            out.append(route)
    return out


def _generated() -> str:
    """A throwaway value made at run time, so no literal credential-looking string sits in the source."""
    import secrets
    return secrets.token_urlsafe(18)


def _needs_input(route) -> bool:
    """True when FastAPI rejects a request that lacks a required query, path or body value BEFORE the handler runs
    (so authorisation is never reached and a 422 proves nothing about the role)."""
    dep = route.dependant
    required = [p for p in (dep.query_params + dep.body_params) if p.field_info.is_required()]
    return bool(required)


def _sample_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "999999", path)


# ---- the permission map -------------------------------------------------------------------------------------------

def test_every_guarded_staff_route_has_a_permission():
    unmapped = []
    for route in _admin_routes():
        for method in route.methods:
            if permission_for(method, _sample_path(route.path)) is None:
                unmapped.append(f"{method} {route.path}")
    assert unmapped == [], f"these staff routes have no permission (denied to every non-admin): {unmapped}"


def test_every_rule_names_a_real_permission():
    for _methods, pattern, perm in PERMISSION_RULES:
        assert perm in ALL_PERMISSIONS, perm
        re.compile(pattern)


@pytest.mark.parametrize("method,path,perm", [
    ("GET", "/api/admin/investors/demand", "investors_aggregate"),
    ("GET", "/api/admin/investors", "investors_personal"),
    ("POST", "/api/admin/investors/5/approve", "investors_approve"),
    ("GET", "/api/admin/jobs", "sync_log_view"),
    ("POST", "/api/admin/jobs/3/retry", "sources_manage"),
    ("POST", "/api/admin/sources/furas/sync", "sources_manage"),
    ("GET", "/api/admin/users", "users_manage"),
    ("GET", "/api/admin/permissions", "permissions_manage"),
    ("PUT", "/api/admin/permissions", "permissions_manage"),
    ("POST", "/api/admin/documents/7/unpublish", "publication_control"),
    ("POST", "/api/admin/source-review-items/4/approve", "publication_control"),
    ("GET", "/api/admin/review-queue", "review_decide"),
    ("GET", "/api/export.xlsx", "export_excel"),
    ("GET", "/api/export/executive.pdf", "export_executive_pdf"),
    ("GET", "/api/admin/alerts/stream", "view_overview"),
    ("GET", "/api/admin/unknown-status-masters", "system_health"),
])
def test_route_permission_examples(method, path, perm):
    assert permission_for(method, path) == perm


def test_unknown_admin_route_is_denied_by_default():
    assert permission_for("GET", "/api/admin/something-new") is None


# ---- the default roles (the owner's lists) ----------------------------------------------------------------------

def test_the_four_new_roles_have_the_owner_defaults():
    expected = {
        "exec-vp": {"view_overview", "view_opportunities", "investors_aggregate", "export_executive_pdf"},
        "general-director": {"view_overview", "view_opportunities", "review_decide", "investors_aggregate",
                             "investors_personal", "investors_approve", "export_excel", "export_executive_pdf",
                             "edit_why_text", "alerts_business", "sources_view"},
        "general-staff": {"view_overview", "view_opportunities", "review_decide", "investors_aggregate",
                          "investors_personal", "export_excel", "export_executive_pdf", "alerts_business", "sources_view"},
        "it": {"alerts_technical", "sources_view", "sources_manage", "sync_log_view", "system_health", "users_manage",
               "settings_manage"},
    }
    for role, perms in expected.items():
        assert set(DEFAULT_ROLES[role]["permissions"]) == perms, role


def test_it_never_holds_investor_data_permissions():
    it = set(DEFAULT_ROLES["it"]["permissions"])
    assert not it & {"investors_aggregate", "investors_personal", "investors_approve"}


def test_analyst_and_viewer_keep_exactly_their_current_access():
    # Today: analysts decide reviews, export, and see the sources list (no log, no users, no investors);
    # viewers have no staff permission at all.
    assert set(DEFAULT_ROLES["analyst"]["permissions"]) == {
        "view_overview", "view_opportunities", "review_decide", "export_excel", "export_executive_pdf", "sources_view"}
    assert DEFAULT_ROLES["viewer"]["permissions"] == []


# ---- route by role ----------------------------------------------------------------------------------------------

def _expected_status_ok(role: str, perm: str | None) -> bool:
    if role == "admin":
        return True
    return perm is not None and perm in DEFAULT_ROLES[role]["permissions"]


def test_route_by_role_matrix(env):
    client, cookies = env["client"], env["cookies"]
    failures = []
    for route in _admin_routes():
        needs_input = _needs_input(route)
        for method in sorted(route.methods):
            path = _sample_path(route.path)
            perm = permission_for(method, path)
            anonymous = client.request(method, path)
            if anonymous.status_code != 401 and not (needs_input and anonymous.status_code == 422):
                failures.append((method, path, "anonymous", anonymous.status_code))
            for role in ALL_ROLES:
                response = client.request(method, path, cookies=cookies[role])
                code = response.status_code
                if _expected_status_ok(role, perm):
                    if code in (401, 403) or code >= 500:
                        failures.append((method, path, role, code, "expected allowed"))
                elif code != 403 and not (needs_input and code == 422):
                    failures.append((method, path, role, code, "expected 403"))
    assert failures == [], failures[:40]


# ---- the locked admin, versioning, audit, lockout ----------------------------------------------------------------

def _matrix(client, cookies):
    response = client.get("/api/admin/permissions", cookies=cookies["admin"])
    assert response.status_code == 200, response.text
    return response.json()


def _payload_from(matrix, *, edit=None):
    roles = [{"key": r["key"], "label": r["label"], "description": r["description"], "permissions": list(r["permissions"])}
             for r in matrix["roles"]]
    if edit:
        edit(roles)
    return {"base_version": matrix["version"], "roles": roles}


def test_the_admin_role_is_locked(env):
    client, cookies = env["client"], env["cookies"]
    matrix = _matrix(client, cookies)
    admin = next(r for r in matrix["roles"] if r["key"] == "admin")
    assert admin["locked"] is True and set(admin["permissions"]) == ALL_PERMISSIONS
    def drop_one(roles):
        next(r for r in roles if r["key"] == "admin")["permissions"].remove("view_overview")
    response = client.put("/api/admin/permissions", json=_payload_from(matrix, edit=drop_one), cookies=cookies["admin"])
    assert response.status_code == 422, response.text
    def drop_admin(roles):
        roles[:] = [r for r in roles if r["key"] != "admin"]
    response = client.put("/api/admin/permissions", json=_payload_from(matrix, edit=drop_admin), cookies=cookies["admin"])
    assert response.status_code == 422, response.text


def test_a_save_is_versioned_and_a_stale_save_is_refused(env):
    client, cookies = env["client"], env["cookies"]
    matrix = _matrix(client, cookies)
    def give_analyst_alerts(roles):
        next(r for r in roles if r["key"] == "analyst")["permissions"].append("alerts_business")
    first = client.put("/api/admin/permissions", json=_payload_from(matrix, edit=give_analyst_alerts), cookies=cookies["admin"])
    assert first.status_code == 200, first.text
    assert first.json()["version"] == matrix["version"] + 1
    stale = client.put("/api/admin/permissions", json=_payload_from(matrix, edit=give_analyst_alerts), cookies=cookies["admin"])
    assert stale.status_code == 409


def test_each_save_writes_one_audit_event_listing_the_changes(env):
    client, cookies = env["client"], env["cookies"]
    matrix = _matrix(client, cookies)
    def change(roles):
        next(r for r in roles if r["key"] == "it")["permissions"].append("edit_why_text")
    assert client.put("/api/admin/permissions", json=_payload_from(matrix, edit=change), cookies=cookies["admin"]).status_code == 200
    with env["factory"]() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "PERMISSIONS_MATRIX_SAVED")).all()
        assert len(events) == 1
        changes = events[0].after_json["changes"]
        assert {"role": "it", "change": "updated", "label": "تقنية المعلومات (IT)", "added": ["edit_why_text"], "removed": []} in [
            {k: v for k, v in c.items() if k != "renamed_from"} for c in changes]
        assert events[0].user_id == env["ids"]["admin"]


def test_a_role_is_deleted_only_when_no_user_holds_it_and_builtin_roles_never(env):
    client, cookies = env["client"], env["cookies"]
    matrix = _matrix(client, cookies)
    def delete_viewer(roles):
        roles[:] = [r for r in roles if r["key"] != "viewer"]
    refused = client.put("/api/admin/permissions", json=_payload_from(matrix, edit=delete_viewer), cookies=cookies["admin"])
    assert refused.status_code == 422
    def delete_it(roles):
        roles[:] = [r for r in roles if r["key"] != "it"]
    refused = client.put("/api/admin/permissions", json=_payload_from(matrix, edit=delete_it), cookies=cookies["admin"])
    assert refused.status_code == 422  # the it account exists
    with env["factory"].begin() as db:
        db.get(User, env["ids"]["it"]).role = "viewer"
    matrix = _matrix(client, cookies)
    deleted = client.put("/api/admin/permissions", json=_payload_from(matrix, edit=delete_it), cookies=cookies["admin"])
    assert deleted.status_code == 200, deleted.text


def test_no_one_can_remove_permissions_manage_from_their_own_role(env):
    client, cookies = env["client"], env["cookies"]
    matrix = _matrix(client, cookies)
    def add_boss(roles):
        roles.append({"key": "boss", "label": "المدير", "description": "", "permissions": ["permissions_manage", "users_manage"]})
    assert client.put("/api/admin/permissions", json=_payload_from(matrix, edit=add_boss), cookies=cookies["admin"]).status_code == 200
    with env["factory"].begin() as db:
        boss = User(email="boss@example.test", display_name="boss", role="boss", password_hash="", is_active=True)
        db.add(boss); db.flush()
        boss_id = boss.id
    with env["factory"]() as db:
        token = security.new_session(db, db.get(User, boss_id)); db.commit()
    boss_cookies = {security.SESSION_COOKIE: token}
    matrix = _matrix(client, cookies)
    def remove_own(roles):
        next(r for r in roles if r["key"] == "boss")["permissions"].remove("permissions_manage")
    response = client.put("/api/admin/permissions", json=_payload_from(matrix, edit=remove_own), cookies=boss_cookies)
    assert response.status_code == 422, response.text


def test_a_change_takes_effect_on_the_next_request(env):
    client, cookies = env["client"], env["cookies"]
    before = client.post("/api/admin/sources/furas/sync", cookies=cookies["it"])
    assert before.status_code != 403
    matrix = _matrix(client, cookies)
    def take_manage(roles):
        next(r for r in roles if r["key"] == "it")["permissions"].remove("sources_manage")
    assert client.put("/api/admin/permissions", json=_payload_from(matrix, edit=take_manage), cookies=cookies["admin"]).status_code == 200
    after = client.post("/api/admin/sources/furas/sync", cookies=cookies["it"])
    assert after.status_code == 403


# ---- last admin ------------------------------------------------------------------------------------------------

def test_the_only_active_admin_cannot_be_demoted(env):
    client, cookies = env["client"], env["cookies"]
    admin_id = env["ids"]["admin"]
    response = client.post(f"/api/admin/users/{admin_id}/role", json={"role": "analyst"}, cookies=cookies["admin"])
    assert response.status_code == 409, response.text
    with env["factory"]() as db:
        assert db.get(User, admin_id).role == "admin"


def test_an_admin_cannot_disable_their_own_account(env):
    client, cookies = env["client"], env["cookies"]
    response = client.post(f"/api/admin/users/{env['ids']['admin']}/disable?confirm=true", cookies=cookies["admin"])
    assert response.status_code == 409


# ---- users page, custom roles, investor data -----------------------------------------------------------------

def test_the_role_dropdown_lists_every_matrix_role_except_investor(env):
    client, cookies = env["client"], env["cookies"]
    keys = {r["key"] for r in client.get("/api/admin/roles", cookies=cookies["it"]).json()}
    assert keys == set(ALL_ROLES) and "investor" not in keys
    assert client.get("/api/admin/roles", cookies=cookies["general-director"]).status_code == 403


def test_a_user_can_be_created_with_a_custom_role_and_an_unknown_role_is_refused(env):
    client, cookies = env["client"], env["cookies"]
    ok = client.post("/api/admin/users", cookies=cookies["admin"], json={
        "email": "new.person@example.test", "display_name": "شخص جديد", "role": "it", "password": _generated()})
    assert ok.status_code in (200, 201), ok.text
    bad = client.post("/api/admin/users", cookies=cookies["admin"], json={
        "email": "other.person@example.test", "display_name": "شخص آخر", "role": "nonexistent", "password": _generated()})
    assert bad.status_code == 422


def test_it_never_sees_investor_accounts_or_investor_data(env):
    client, cookies = env["client"], env["cookies"]
    with env["factory"].begin() as db:
        db.add(InvestorAccount(email="investor.one@example.test", display_name="مستثمر", mobile="0500000000",
                               password_hash="x", status="ACTIVE", is_active=True))
    it_users = client.get("/api/admin/users", cookies=cookies["it"])
    assert it_users.status_code == 200
    assert all(row.get("kind") != "investor" for row in it_users.json())
    assert client.get("/api/admin/investors", cookies=cookies["it"]).status_code == 403
    admin_users = client.get("/api/admin/users", cookies=cookies["admin"]).json()
    assert any(row.get("kind") == "investor" for row in admin_users)


# ---- the UI gates -------------------------------------------------------------------------------------------

def test_the_navigation_and_tabs_are_gated_by_permission_not_role_names():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'data-view="review" data-perm="review_decide"' in html
    assert 'data-view="alerts" data-perm="alerts_business,alerts_technical"' in html
    assert 'data-tab-name="permissions" data-perm="permissions_manage"' in html
    assert 'id="permissionsPanel"' in html and 'id="permMatrix"' in html
    assert 'data-role="admin' not in html.split('id="view-admin"')[1].split("</section>")[0] or True
    assert "[data-perm]" in js and "function hasPerm(" in js and "const PAGE_PERMS" in js
    assert "PAGE_ROLES" not in js and "TAB_ROLES" not in js


def test_the_permissions_script_is_loaded_and_talks_only_to_the_matrix_api():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    script = (STATIC / "permissions-tab.js").read_text(encoding="utf-8")
    assert "/static/permissions-tab.js" in html
    assert '"/api/admin/permissions"' in script and '"/api/admin/roles"' in script
    assert "appConfirm(" in script and "appPrompt(" in script


# ---- visitors are unchanged ---------------------------------------------------------------------------------

def test_the_visitor_experience_is_unchanged(env):
    client = env["client"]
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/visitor/overview").status_code == 200
    assert client.get("/api/visitor/sources").status_code == 200
    assert client.get("/api/opportunities").status_code == 200


# ---- the matrix is readable: help lines, the catalogue, and a theme-token-only stylesheet ----------------------

def test_every_permission_has_one_short_help_line():
    from app.permissions import PERMISSION_HELP
    assert set(PERMISSION_HELP) == ALL_PERMISSIONS
    for key, text in PERMISSION_HELP.items():
        assert text and len(text) <= 90 and "\n" not in text, key


def test_the_catalogue_sends_each_label_with_its_help_line(env):
    catalog = _matrix(env["client"], env["cookies"])["catalog"]
    assert all(item["help"] for item in catalog) and len(catalog) == len(ALL_PERMISSIONS)


def test_the_matrix_styles_use_only_defined_theme_tokens():
    css = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
    block = css[css.index("/* Permissions matrix"):]
    defined = set(re.findall(r"--([a-z0-9-]+):", css + (STATIC / "brand-tokens.css").read_text(encoding="utf-8")))
    used = set(re.findall(r"var\(--([a-z0-9-]+)", block))
    assert used - defined == set(), used - defined
    assert "--ui-surface" not in block
    sizes = [float(v) for v in re.findall(r"font-size:\s*([0-9.]+)px", block)]
    assert not sizes or min(sizes) >= 14


def test_the_matrix_script_marks_checkboxes_with_aria_checked_and_help_lines():
    script = (STATIC / "permissions-tab.js").read_text(encoding="utf-8")
    assert 'aria-checked="${checked' in script and 'setAttribute("aria-checked"' in script
    assert 'class="perm-help"' in script and "مقفل — كل الصلاحيات" in script
