"""Phase A of the role experiences: each role's experience and start page, sidebar gating, the role tab, and the
eye-comfort and contrast checks. Deterministic code only; every value is checked against the stored data or the CSS."""
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import landing, main, permissions, security, themes
from app.models import AuditEvent, Base, User

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
STATIC = ROOT / "app/static"
EDITOR = {"X-Sharakat-Client": "editor"}
ROLES = {"admin": "admin", "exec": "exec-vp", "gm": "general-director", "staff": "analyst",
         "analyst": "analyst", "viewer": "viewer", "it": "it"}


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    people = {}
    with factory() as db:
        for key, role in ROLES.items():
            user = User(email=f"{key}@example.test", display_name=key, role=role, password_hash="", is_active=True)
            db.add(user)
            db.flush()
            people[key] = {"id": user.id, "cookie": security.new_session(db, user)}
        db.commit()
    return TestClient(main.app), people, factory


def as_(people, key):
    return {security.SESSION_COOKIE: people[key]["cookie"]}


def _me(client, people, key):
    response = client.get("/api/auth/me", cookies=as_(people, key))
    assert response.status_code == 200, response.text
    return response.json()


def _block(css, name):
    match = re.search(r'html\[data-theme="' + name + r'"\] \{([^}]*)\}', css)
    assert match, name
    return match.group(1)


# ---- experience per role, with the fallback

def test_each_role_gets_its_experience_and_an_unset_role_falls_back_to_rasd(env):
    client, people, factory = env
    with factory() as db:
        themes.save_role_themes(db, {"exec-vp": "luxury", "general-director": "command", "analyst": "analysis",
                                     "it": "tech"}, set(ROLES.values()) - {"admin"}, actor_id=None)
        db.commit()
    assert _me(client, people, "exec")["experience"] == "luxury"
    assert _me(client, people, "gm")["experience"] == "command"
    assert _me(client, people, "analyst")["experience"] == "analysis"
    assert _me(client, people, "it")["experience"] == "tech"
    assert _me(client, people, "viewer")["experience"] == "rasd", "no choice stored: the default experience"
    assert _me(client, people, "admin")["experience"] == "rasd"


def test_saving_one_role_keeps_every_other_stored_role_unchanged(env):
    """Regression (2026-12-20): a save from «مظهر الأدوار» dropped admin (never on the page) and a role missing from the
    saved role list. A save must change only the roles it sends."""
    client, people, factory = env
    from app.strategy import write_envelope
    with factory() as db:
        write_envelope(db, themes.THEME_KEY, {"roles": {"admin": "rasd", "analyst": "analysis",
                                                        "exec-vp": "luxury", "it": "tech"}},
                       actor_id=None, event="TEST_SEED_ROLE_THEMES")
        db.commit()
    with factory() as db:
        envelope = themes.save_role_themes(db, {"it": "command"}, set(ROLES.values()) - {"admin"}, actor_id=None)
        db.commit()
    with factory() as db:
        stored = themes.role_theme_map(db)
    assert stored == {"admin": "rasd", "analyst": "analysis", "exec-vp": "luxury", "it": "command"}
    assert envelope["data"]["roles"] == stored
    assert _me(client, people, "admin")["experience"] == "rasd"


def test_an_unknown_stored_experience_falls_back_to_rasd(env):
    client, people, factory = env
    with factory() as db:
        from app.strategy import write_envelope
        write_envelope(db, themes.THEME_KEY, {"roles": {"exec-vp": "neon"}}, actor_id=None, event="TEST")
        db.commit()
    assert _me(client, people, "exec")["experience"] == "rasd"


def test_the_body_and_html_carry_the_experience_and_the_script_applies_it():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'document.body.dataset.experience = experience;' in app_js
    assert 'document.documentElement.dataset.theme = experience;' in app_js
    assert "function applyExperience(body)" in app_js and app_js.count("applyExperience(body)") == 3  # the function and its two callers


# ---- data colours never change between experiences

def test_data_status_and_type_colours_are_never_redefined_by_an_experience():
    for name in ("luxury", "command", "analysis", "tech"):
        body = _block(CSS, name)
        props = set(re.findall(r"(--[a-z0-9-]+):", body))
        forbidden = [p for p in props if p.startswith(("--type-", "--status-", "--rd-", "--color-", "--h-", "--ahda-", "--ov-"))]
        assert forbidden == [], (name, forbidden)
    assert "--type-investment" in CSS and "--type-investment" not in " ".join(_block(CSS, n) for n in ("luxury", "command", "analysis", "tech"))


# ---- sidebar: only the pages the user's permissions allow; the start page list is the same set

def test_sidebar_pages_follow_each_roles_permissions(env):
    client, people, factory = env
    viewer = {p["key"] for p in _me(client, people, "viewer")["pages"]}
    assert viewer == {"overview", "opportunities"}, "a role with no permissions sees only the public pages"
    analyst = {p["key"] for p in _me(client, people, "analyst")["pages"]}
    # analysts reach the admin page for the sound section only (view_overview opens it)
    assert "review" in analyst and "strategy" not in analyst and "admin" in analyst
    it_pages = {p["key"] for p in _me(client, people, "it")["pages"]}
    assert "sources" in it_pages and "admin" in it_pages and "review" not in it_pages
    admin = {p["key"] for p in _me(client, people, "admin")["pages"]}
    assert {"overview", "strategy", "review", "investors", "sources", "alerts", "admin"} <= admin


def test_planned_pages_are_not_offered_until_they_are_built(env):
    client, people, _factory = env
    for key in ("exec", "gm"):
        keys = {p["key"] for p in _me(client, people, key)["pages"]}
        assert "system" not in keys, "system monitoring needs system_monitor_view"
    assert "system" in {p["key"] for p in _me(client, people, "admin")["pages"]}
    assert "ops" not in {p["key"] for p in _me(client, people, "exec")["pages"]}, "ops needs ops_view"
    assert "ops" in {p["key"] for p in _me(client, people, "gm")["pages"]}, "the general director has ops_view"
    # the executive briefing is offered to exec_view holders (and admin), never to the general director by default
    assert "exec" in {p["key"] for p in _me(client, people, "admin")["pages"]}
    assert "exec" in {p["key"] for p in _me(client, people, "exec")["pages"]}
    assert "exec" not in {p["key"] for p in _me(client, people, "gm")["pages"]}


def test_the_sidebar_hides_items_the_server_does_not_list_and_sources_is_gated():
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "element.hidden = !state.pages.includes(element.dataset.view)" in app_js
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert '<button class="nav-item" data-view="sources" data-perm="sources_view">' in html


# ---- start page: per role, fallback, and the choice is limited to visible pages

def test_landing_is_the_stored_page_else_its_fallback_else_the_overview():
    perms_with = {"strategy_view", "view_overview"}
    assert landing.pick_landing({"page": "strategy", "fallback": None}, perms_with) == "strategy"
    assert landing.pick_landing({"page": "exec", "fallback": "strategy"}, perms_with) == "strategy", "exec is not built: fallback"
    assert landing.pick_landing({"page": "exec", "fallback": "strategy"}, {"view_overview"}) == "overview", "no permission for the fallback"
    assert landing.pick_landing(None, set()) == "overview"
    assert landing.pick_landing({"page": "review", "fallback": None}, {"view_overview"}) == "overview", "a page the user lost falls back"


def test_me_returns_the_start_page_for_the_role_and_falls_back_when_not_allowed(env):
    client, people, factory = env
    with factory() as db:
        landing.save_landings(db, {"analyst": "opportunities"}, {"analyst": {"view_overview", "view_opportunities"}}, actor_id=None)
        db.commit()
    assert _me(client, people, "analyst")["landing"] == "opportunities"
    assert _me(client, people, "viewer")["landing"] == "overview"


def test_the_role_tab_saves_only_pages_the_role_can_see_and_audits_the_change(env):
    client, people, factory = env
    matrix = client.get("/api/admin/role-themes", cookies=as_(people, "admin")).json()
    viewer = next(r for r in matrix["roles"] if r["key"] == "viewer")
    assert [p["key"] for p in viewer["pages"]] == ["overview", "opportunities"]
    refused = client.put("/api/admin/role-themes", json={"roles": {}, "landing": {"viewer": "strategy"}}, cookies=as_(people, "admin"))
    assert refused.status_code == 422
    ok = client.put("/api/admin/role-themes", json={"roles": {"viewer": "rasd"}, "landing": {"viewer": "opportunities"}}, cookies=as_(people, "admin"))
    assert ok.status_code == 200, ok.text
    assert _me(client, people, "viewer")["landing"] == "opportunities"
    with factory() as db:
        events = db.query(AuditEvent).filter(AuditEvent.event_type == "ROLE_LANDING_UPDATED").all()
        assert events and events[-1].request_metadata["changes"] == [{"role": "viewer", "previous": "overview", "new": "opportunities"}]
        assert events[-1].request_metadata.get("actor_role") == "admin"


def test_the_role_tab_is_admin_only_and_the_experience_list_has_five_entries(env):
    client, people, _factory = env
    assert client.get("/api/admin/role-themes", cookies=as_(people, "gm")).status_code == 403
    data = client.get("/api/admin/role-themes", cookies=as_(people, "admin")).json()
    assert [t["label"] for t in data["themes"]] == ["رصد", "فخامة", "قيادة", "تحليل", "تقني"]


def test_the_role_tab_offers_experience_and_start_page_dropdowns_with_one_save():
    js = (STATIC / "role-themes.js").read_text(encoding="utf-8")
    assert 'data-field="experience"' in js and 'data-field="landing"' in js and "الصفحة الأولى بعد الدخول" in js
    assert js.count('"/api/admin/role-themes", { method: "PUT"') == 1
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    panel = html[html.index('id="roleThemesPanel"'):html.index('id="roleThemesPanel"') + 3000]
    assert panel.count('id="roleThemesSave"') == 1


# ---- seed defaults: dry-run plan only

def test_seed_plan_lists_the_experience_and_start_page_defaults(env):
    _client, _people, factory = env
    with factory() as db:
        plan = themes.seed_theme_plan(db)
    targets = {item["target"]: item for item in plan}
    assert targets["role_theme:exec-vp"]["value"] == "luxury"
    assert targets["role_landing:exec-vp"]["action"] == "add"
    assert targets["role_landing:exec-vp"]["value"] == {"page": "exec", "fallback": None}, "the exec-vp start page is the executive briefing"
    assert targets["role_landing:general-director"]["value"] == {"page": "ops", "fallback": None}
    assert targets["role_landing:analyst"]["value"] == {"page": "opportunities", "fallback": None}
    assert targets["role_landing:it"]["value"] == {"page": "system", "fallback": None}, "fresh installs start IT on the monitor (owner, 2026-12-20)"
    assert all(item["action"] != "error" for item in plan), [i for i in plan if i["action"] == "error"]


# ---- eye comfort and contrast

def test_no_status_colour_is_a_large_fill():
    """Status colours are dots, thin borders, small badges, or a tint of 12% or less as a background."""
    status = r"(#34D399|#F59E0B|#FDA4AF|52,\s*211,\s*153|245,\s*158,\s*11|253,\s*164,\s*175)"
    offenders = []
    for path in [STATIC / "ui-theme.css", STATIC / "styles.css", STATIC / "investor.css"]:
        css = path.read_text(encoding="utf-8")
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if re.search(r"badge|dot|tag|chip|pill|icon", selector) or selector.strip().startswith(":root"):
                continue
            if "::before" in selector and "width: 3px" in body:  # a thin accent strip on a card edge (≤5px)
                continue
            for value in re.findall(r"(?<![\w-])background(?:-color)?:\s*([^;}]+)", body):
                if not re.search(status, value, re.I):
                    continue
                alphas = [float(a) for a in re.findall(r",\s*([.\d]+)\s*\)", value)] or [1.0]
                if max(alphas) > 0.12:
                    offenders.append((path.name, selector.strip()[:60], value.strip()[:40]))
    assert offenders == [], offenders


def test_no_coloured_glow_anywhere():
    """A coloured blur with no offset is a glow. Dark drop shadows with an offset are not glows."""
    for path in [STATIC / "ui-theme.css", STATIC / "investor.css", STATIC / "styles.css"]:
        css = path.read_text(encoding="utf-8")
        glows = re.findall(r"box-shadow:[^;}]*?0 0 (\d+)px(?!\s*rgba\(0,\s*0,\s*0)[^;}]*(?:rgba|color-mix|#)", css)
        assert all(int(blur) < 10 for blur in glows), (path.name, glows)


def test_bright_cyan_is_never_used_for_text():
    for path in [STATIC / "ui-theme.css", STATIC / "styles.css", STATIC / "investor.css"]:
        css = path.read_text(encoding="utf-8")
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            text_rule = re.search(r"(^|;|\s)color:\s*([^;]+)", body)
            # Cyan is allowed on icons and dots only (they are not text).
            if text_rule and not re.search(r"icon|dot|svg|ui-icon", selector):
                assert "22d3ee" not in text_rule.group(2).lower() and "--ui-cyan" not in text_rule.group(2), (path.name, selector)


def test_pure_white_is_not_used_for_text():
    for path in [STATIC / "ui-theme.css", STATIC / "styles.css"]:
        css = path.read_text(encoding="utf-8")
        assert not re.search(r"(^|[;{\s])color:\s*#(fff|ffffff)\b", css, re.M), path.name


COLOURED_FILL = re.compile(r"button-(gold|amber|warning|success|danger|emerald|red|green)\b")


def test_at_most_one_coloured_filled_button_per_page():
    """Rule: at most one COLOURED filled button per screen (gold, amber or a status colour).
    Neutral dark filled buttons are allowed and are not counted."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("overview", "opportunities", "strategy", "investors", "sources", "review", "alerts", "admin"):
        start = html.index(f'id="view-{name}"')
        ends = [i for i in (html.find('<section class="page-view"', start + 10), html.find("</main>", start)) if i > 0]
        section = html[start:min(ends)]
        visible = [m for m in re.finditer(r"<(button|a)\b[^>]*>", section)
                   if COLOURED_FILL.search(m.group(0)) and " hidden" not in m.group(0)]
        assert len(visible) <= 1, (name, [m.group(0)[:80] for m in visible])


def test_no_text_is_smaller_than_14px():
    for path in [STATIC / "ui-theme.css", STATIC / "investor.css"]:
        css = path.read_text(encoding="utf-8")
        assert not re.search(r"font-size:\s*1[0-3](\.\d+)?px", css), path.name


def test_every_experience_meets_4_5_to_1_contrast_for_text_and_accent():
    for row in themes.contrast_report():
        assert row["passes"], row
    for key, palette in themes.THEMES.items():
        for name in ("text", "muted", "dim", "accent"):
            for surface in ("bg", "card", "raised"):
                assert themes.contrast(palette[name], palette[surface]) >= 4.5, (key, name, surface)


def test_experiences_have_the_owner_palettes():
    assert themes.THEMES["luxury"]["bg"] == "#0C0E1D" and themes.THEMES["luxury"]["sidebar"] == "#090B17"
    assert themes.THEMES["luxury"]["card"] == "#121528"
    assert themes.THEMES["tech"]["bg"] == "#0B0E1A" and themes.THEMES["tech"]["accent"] == "#8FD0D4"
    assert themes.THEMES["analysis"]["accent"] == "#9DB4F7"
    assert 'html[data-theme="luxury"] .panel' in CSS and "--radius-card: 4px" in _block(CSS, "luxury")
    assert "--sidebar-width: 210px" in _block(CSS, "analysis")
    assert "repeat(3, minmax(0, 1fr))" in CSS and "tbody tr { height: 40px; }" in CSS
