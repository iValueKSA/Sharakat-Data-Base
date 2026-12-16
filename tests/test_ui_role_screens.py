"""What each staff role sees in the UI, from the real page markup and the real permission matrix.

The page gates nav items, tabs and panels with data-perm (any listed permission shows the element) and data-staff
(any signed-in staff user). These tests apply the same rule to index.html for every role and check the screens the
owner named: general director (investor approval), IT (sources, sync log, health, never investor screens).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from app.permissions import ALL_PERMISSIONS, default_matrix

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
SOUP = BeautifulSoup(HTML, "html.parser")
MATRIX = default_matrix()["roles"]
NEW_ROLES = ["exec-vp", "general-director", "general-staff", "it"]


def perms_of(role: str) -> set[str]:
    return set(ALL_PERMISSIONS) if role == "admin" else set(MATRIX[role]["permissions"])


def shown(element, role: str) -> bool:
    if element.has_attr("data-staff"):
        return role not in (None, "investor")
    if element.has_attr("data-perm"):
        return bool(set(element["data-perm"].split(",")) & perms_of(role))
    return True


def nav_views(role):
    return {b["data-view"] for b in SOUP.select("button.nav-item") if shown(b, role)}


def tabs(role, group):
    return {b["data-tab-name"] for b in SOUP.select(f'button[data-tab-link="{group}"]') if shown(b, role)}


def test_investor_approval_screen_is_visible_and_usable_for_the_general_director():
    assert "investors" in nav_views("general-director")
    assert {"database", "pending", "demand"} <= tabs("general-director", "investors")
    assert "questions" not in tabs("general-director", "investors") and "settings" not in tabs("general-director", "investors")


def test_it_sees_sources_sync_log_and_health_but_no_investor_screen():
    views = nav_views("it")
    assert {"sources", "admin"} <= views and "investors" not in views and "review" not in views
    assert "log" in tabs("it", "sources")
    assert tabs("it", "investors") == set()   # IT has settings_manage, but the investor tabs need investors_config
    assert "analysis" not in tabs("it", "opportunities")
    # the health and sync-log panels inside the admin page
    health = [e for e in SOUP.select("[data-perm]") if "system_health" in e["data-perm"]]
    assert health and all(shown(e, "it") for e in health[:1])


def test_the_executive_vp_sees_only_aggregate_investor_demand():
    assert "investors" in nav_views("exec-vp")
    assert tabs("exec-vp", "investors") == {"demand"}
    assert "review" not in nav_views("exec-vp")


def test_general_staff_gets_investor_data_but_not_approval_actions():
    assert {"database", "demand"} <= tabs("general-staff", "investors")
    assert "pending" not in tabs("general-staff", "investors")


@pytest.mark.parametrize("role", ["analyst", "viewer", "it", "exec-vp", "general-staff", "general-director"])
def test_nav_matches_the_role_permissions(role):
    views = nav_views(role)
    assert ("review" in views) == bool(perms_of(role) & {"review_decide"})
    assert ("alerts" in views) == bool(perms_of(role) & {"alerts_business", "alerts_technical"})
    assert ("admin" in views) == bool(perms_of(role) & {"view_overview", "users_manage", "settings_manage", "permissions_manage", "system_health", "sources_manage", "sync_log_view", "alerts_business"})


def test_a_viewer_sees_no_staff_screen_but_keeps_the_account_actions():
    assert not ({"review", "investors", "alerts", "admin"} & nav_views("viewer"))
    account = SOUP.select("[data-staff]")   # sign-out and change-password: every signed-in staff user has them
    assert account and all(shown(e, "viewer") for e in account)
    assert not any(shown(e, "investor") for e in account)


def test_the_locked_admin_sees_everything_the_matrix_defines():
    assert {"investors", "review", "alerts", "admin", "sources"} <= nav_views("admin")
    assert tabs("admin", "investors") == {"database", "pending", "demand", "questions", "settings"}


def test_the_investor_tabs_have_the_permission_the_script_checks():
    pairs = {"database": "investors_personal", "pending": "investors_approve", "demand": "investors_aggregate",
             "questions": "investors_config", "settings": "investors_config"}
    for tab, perm in pairs.items():
        button = SOUP.select_one(f'button[data-tab-link="investors"][data-tab-name="{tab}"]')
        assert button is not None and button["data-perm"] == perm, tab


def test_the_investor_screen_script_checks_permissions_not_role_names():
    script = (STATIC / "investor-admin.js").read_text(encoding="utf-8")
    assert "const can = permission" in script
    assert 'can("investors_approve")' in script and 'can("investors_personal")' in script and 'can("investors_config")' in script
    assert "isAdmin" not in script and "dataset.userRole" not in script


ROLE_NAME_PATTERN = re.compile(r"""["'](admin|analyst|viewer|exec-vp|general-director|general-staff|it)["']""")
# The only places a role name may appear in the browser code: the locked admin's implicit permissions, the
# investor-versus-staff split, and the display fallback for the two built-in labels.
ALLOWED_LINES = (
    'state.user?.role === "admin" ||',
    'const isStaff = Boolean(role) && role !== "investor";',
    '({ admin: "مسؤول", investor: "مستثمر" }',
    'if (signedIn && signedIn.kind === "investor")',
)
# "admin" is also a page and tab name (the إعدادات المنصة page). These contexts name a view, not a role.
VIEW_CONTEXTS = ('data-view=', 'data-tab-link=', 'data-tab-bar', 'state.view', 'name === "admin"', 'id="view-', 'hiddenSourcesPanel')


def test_no_static_script_checks_a_role_name_except_the_locked_admin_and_investor():
    offenders = []
    for path in list(STATIC.rglob("*.js")) + [STATIC / "index.html"]:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if ROLE_NAME_PATTERN.search(line) and not any(allowed in line for allowed in ALLOWED_LINES + VIEW_CONTEXTS):
                if "role=\"" in line or "roleLabels" in line or "data-role-index" in line:
                    continue  # HTML attributes that are not role checks
                offenders.append(f"{path.name}:{number}: {line.strip()[:120]}")
    assert offenders == [], offenders[:20]
