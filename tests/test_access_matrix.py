"""Access matrix: for every GET route, the status an anonymous visitor, a viewer, an analyst, an admin and an investor
get. Roles are fixed identities patched in (no real sign-in). Writes the matrix to the file named by RASD_MATRIX_OUT
(if set) and fails when an anonymous request gets 200 on a staff, investor or export route. Mutating routes are not
called here: the existing access tests cover them."""
import os
import re
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

ROLES = ("anonymous", "viewer", "analyst", "admin", "investor")
PUBLIC_PREFIXES = ("/api/visitor", "/api/public", "/health", "/api/health", "/static", "/docs", "/openapi", "/redoc", "/")
PUBLIC_BY_DESIGN = {"/api/dashboard", "/api/data-dashboard/geography"}  # content checked below
SENSITIVE = re.compile(r"export|area-review|/admin|staff|settings|\.ics|executive|download|investor|backup|audit|review|dashboard|data-quality|sync", re.I)


def _get_routes():
    from app.main import app
    seen = []
    for route in app.routes:
        if isinstance(route, APIRoute) and "GET" in route.methods and route.path not in seen:
            seen.append(route.path)
    return seen


@pytest.fixture
def roles(monkeypatch):
    from app import main as app_main
    from app.investors import auth as investor_auth

    def fake_user(token):
        return {"viewer": {"id": 901, "email": "viewer@test.local", "display_name": "viewer", "role": "viewer"},
                "analyst": {"id": 902, "email": "analyst@test.local", "display_name": "analyst", "role": "analyst"},
                "admin": {"id": 903, "email": "admin@test.local", "display_name": "admin", "role": "admin"}}.get(token)

    monkeypatch.setattr(app_main, "user_for_session", fake_user)
    account = SimpleNamespace(id=904, email="investor@test.local", status="ACTIVE", display_name="investor", approved_at=None)
    monkeypatch.setattr(investor_auth, "account_for_request",
                        lambda db, request: account if request.cookies.get("investor_test") else None)


def _status(client, path, role):
    cookies = {}
    if role in ("viewer", "analyst", "admin"):
        cookies["alahsa_session"] = role
    if role == "investor":
        cookies["investor_test"] = "1"
    target = re.sub(r"\{[^}]+\}", "1", path)
    try:
        return client.get(target, cookies=cookies).status_code
    except Exception as error:  # a route that fails with a fixture-incomplete error is reported, not hidden
        return f"EXC {type(error).__name__}"


def test_access_matrix_and_anonymous_never_gets_staff_or_export_data(roles):
    from app.main import app
    client = TestClient(app, raise_server_exceptions=False)
    rows = []
    leaks = []
    for path in _get_routes():
        statuses = {role: _status(client, path, role) for role in ROLES}
        rows.append((path, statuses))
        if statuses["anonymous"] == 200 and SENSITIVE.search(path) and path not in PUBLIC_BY_DESIGN:
            leaks.append(path)
    out = os.environ.get("RASD_MATRIX_OUT")
    if out:
        with open(out, "w", encoding="utf-8") as handle:
            handle.write("| route | " + " | ".join(ROLES) + " |\n|---|" + "---|" * len(ROLES) + "\n")
            for path, statuses in rows:
                handle.write(f"| {path} | " + " | ".join(str(statuses[r]) for r in ROLES) + " |\n")
    assert rows, "no GET routes found"
    # Two public routes return 200 by design; their CONTENT is checked instead of their status.
    assert leaks == [], f"anonymous visitor got 200 on: {leaks}"
    visitor = client.get("/api/dashboard")
    from app.main import VISITOR_DASHBOARD_KEYS
    assert set(visitor.json()) <= set(VISITOR_DASHBOARD_KEYS), "visitor dashboard exposes non-public keys"
    geography = client.get("/api/data-dashboard/geography")
    assert geography.status_code == 200 and geography.json().get("review_points") is None, \
        "visitor map exposes internal review points"
