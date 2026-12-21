"""Staff accounts (disable, re-enable, permanent delete), the visitor town bars, and the «لماذا الأحساء؟» hero.
Owner request, 2026-12-17."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.models import AuditEvent, Base, User, UserSession

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "app/static/app.js").read_text(encoding="utf-8")


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    people = {}
    with factory() as db:
        for key, role, email in (("admin", "admin", "admin@example.test"), ("admin2", "admin", "admin2@example.test"),
                                 ("it", "it", "it@example.test"), ("staff", "analyst", "staff@example.test"),
                                 ("target", "analyst", "target@example.test")):
            db.add(User(email=email, display_name=key, role=role, password_hash="", is_active=True))
        db.commit()
        for key, *_ in (("admin",), ("admin2",), ("it",), ("staff",), ("target",)):
            user = db.scalar(select(User).where(User.display_name == key))
            people[key] = {"id": user.id, "cookie": security.new_session(db, user)}
        db.commit()
    return TestClient(main.app), people, factory


def as_(people, key):
    return {security.SESSION_COOKIE: people[key]["cookie"]}


def test_disable_blocks_the_account_and_ends_its_sessions(env):
    client, people, factory = env
    target = people["target"]["id"]
    response = client.post(f"/api/admin/users/{target}/disable?confirm=true", cookies=as_(people, "admin"))
    assert response.status_code == 200, response.text
    with factory() as db:
        assert db.get(User, target).is_active is False
        assert db.scalars(select(UserSession).where(UserSession.user_id == target)).all() == []
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == "USER_DISABLED", AuditEvent.entity_id == str(target)))


def test_enable_restores_a_disabled_account_and_is_audited(env):
    client, people, factory = env
    target = people["target"]["id"]
    client.post(f"/api/admin/users/{target}/disable?confirm=true", cookies=as_(people, "admin"))
    response = client.post(f"/api/admin/users/{target}/enable?confirm=true", cookies=as_(people, "admin"))
    assert response.status_code == 200
    with factory() as db:
        assert db.get(User, target).is_active is True
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == "USER_ENABLED"))


def test_delete_needs_the_typed_email_and_keeps_history_under_the_stable_label(env):
    client, people, factory = env
    target = people["target"]["id"]
    assert client.post(f"/api/admin/users/{target}/delete", json={}, cookies=as_(people, "admin")).status_code == 422
    assert client.post(f"/api/admin/users/{target}/delete", json={"confirm_email": "wrong@example.test"},
                       cookies=as_(people, "admin")).status_code == 422
    response = client.post(f"/api/admin/users/{target}/delete", json={"confirm_email": "TARGET@example.test"},
                           cookies=as_(people, "admin"))
    assert response.status_code == 200, response.text
    with factory() as db:
        row = db.get(User, target)
        assert row.display_name == f"مستخدم محذوف (#{target})"
        assert row.is_active is False and row.password_hash == ""
        assert "target@example.test" not in row.email
        assert db.scalars(select(UserSession).where(UserSession.user_id == target)).all() == []
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_type == "USER_DELETED", AuditEvent.entity_id == str(target)))
    listed = client.get("/api/admin/users", cookies=as_(people, "admin")).json()
    assert all(item["id"] != target for item in listed)


def test_nobody_can_disable_or_delete_their_own_account(env):
    client, people, _ = env
    me = people["admin"]["id"]
    assert client.post(f"/api/admin/users/{me}/disable?confirm=true", cookies=as_(people, "admin")).status_code == 409
    assert client.post(f"/api/admin/users/{me}/delete", json={"confirm_email": "admin@example.test"},
                       cookies=as_(people, "admin")).status_code == 409


def test_one_of_two_active_admins_can_be_disabled_and_the_other_stays_active(env):
    # The last-active-admin rule (409) counts active admins; with two active admins a disable is allowed and the
    # remaining admin keeps working. The rule itself is checked in disable_user / delete_user in app/main.py.
    client, people, factory = env
    other = people["admin2"]["id"]
    assert client.post(f"/api/admin/users/{other}/disable?confirm=true", cookies=as_(people, "admin")).status_code == 200
    with factory() as db:
        assert db.get(User, people["admin"]["id"]).is_active is True
        assert db.get(User, other).is_active is False


def test_a_users_manage_holder_who_is_not_admin_cannot_touch_an_admin(env):
    client, people, _ = env
    admin = people["admin2"]["id"]
    assert client.post(f"/api/admin/users/{admin}/disable?confirm=true", cookies=as_(people, "it")).status_code == 403
    assert client.post(f"/api/admin/users/{admin}/delete", json={"confirm_email": "admin2@example.test"},
                       cookies=as_(people, "it")).status_code == 403


def test_a_user_without_users_manage_cannot_disable_or_delete(env):
    client, people, _ = env
    target = people["target"]["id"]
    assert client.post(f"/api/admin/users/{target}/disable?confirm=true", cookies=as_(people, "staff")).status_code in (401, 403)
    assert client.post(f"/api/admin/users/{target}/delete", json={"confirm_email": "target@example.test"},
                       cookies=as_(people, "staff")).status_code in (401, 403)


# ---- visitor overview: town bars replace the donut -------------------------------------------------------------------

def test_the_sector_donut_is_gone_and_the_town_bars_take_its_place():
    assert 'id="voSectorShare"' not in INDEX and "حصة القطاعات" not in INDEX
    assert 'id="voTownBars"' in INDEX and "الفرص حسب المدينة" in INDEX
    assert "function renderVoTowns(stats, total)" in APP_JS
    assert "map_ids=" in APP_JS and "غير محدد" in APP_JS and "مواقع أخرى" in APP_JS


def test_town_bars_use_the_maps_own_town_result_not_a_second_assignment():
    assert "heroMap.localities()" in APP_JS
    assert "renderVoTowns(heroMap.localities()" in APP_JS


# ---- «لماذا الأحساء؟» hero ----------------------------------------------------------------------------------------

def test_hero_is_hidden_while_the_body_is_empty_and_sits_above_the_map():
    assert '<section class="why-hero" id="whyHero"' in INDEX
    assert INDEX.index('id="whyHero"') < INDEX.index('<section class="map-hero"')
    assert "$(\"whyHero\").hidden = !body;" in APP_JS


def test_hero_has_the_explore_button_and_editor_is_permission_gated():
    assert "استكشف الفرص" in INDEX
    assert 'data-perm="edit_why_text"' in INDEX and 'id="voWhyTitleInput"' in INDEX and 'id="voWhyPreview"' in INDEX


@pytest.mark.parametrize("payload, status", [
    ({"text": "نص", "title": "x" * 81}, 422),
    ({"text": "نص", "title": "<b>عنوان</b>"}, 422),
    ({"text": "نص", "title": "bad\x01"}, 422),
    ({"text": "x" * 1201}, 422),
    ({"text": "نص <script>"}, 422),
    ({"text": "نص", "title": "الأحساء... واحة الفرص"}, 200),
    ({"text": ""}, 200),
])
def test_why_title_and_body_validation(env, payload, status):
    client, people, _ = env
    response = client.put("/api/admin/visitor-why", json=payload, cookies=as_(people, "admin"))
    assert response.status_code == status, response.text


def test_only_edit_why_text_can_save_the_hero(env):
    client, people, _ = env
    assert client.put("/api/admin/visitor-why", json={"text": "نص"}, cookies=as_(people, "staff")).status_code == 403
    assert client.put("/api/admin/visitor-why", json={"text": "نص"}, cookies=as_(people, "it")).status_code == 403
    assert client.put("/api/admin/visitor-why", json={"text": "نص"}, cookies=as_(people, "admin")).status_code == 200


def test_visitors_get_the_title_and_body_and_never_the_editor(env):
    client, _people, _ = env
    body = client.get("/api/visitor/overview").json()
    assert body.get("why_title") and "why_text" in body
    assert "voWhyInput" not in str(body)


# ---- «لماذا الأحساء؟» redesign (owner, 2026-12-17): two columns, title accent, paragraphs, four tile labels.

def test_tile_labels_are_plain_optional_and_limited_to_forty_characters(env):
    client, people, _ = env
    admin = as_(people, "admin")
    for tiles, status in ((["<b>x</b>", "", "", ""], 422), (["x" * 41, "", "", ""], 422), (["a"] * 5, 422), (["a", "b", "c", "d", "e"], 422),
                          (["من أكبر الواحات في العالم", "", "قطاعات", ""], 200)):
        response = client.put("/api/admin/visitor-why", json={"text": "نص", "tiles": tiles}, cookies=admin)
        assert response.status_code == status, (tiles, response.text)
    assert client.get("/api/visitor/overview").json()["why_tiles"] == ["من أكبر الواحات في العالم", "قطاعات"]


def test_tiles_show_the_managed_four_until_the_staff_save_their_own(env):
    from app import managed_settings
    client, _people, _ = env
    assert client.get("/api/visitor/overview").json()["why_tiles"] == managed_settings.read_files()[0]["visitor.why_alahsa_tiles"]
    assert len(managed_settings.read_files()[0]["visitor.why_alahsa_tiles"]) == 4


def test_clearing_all_tiles_hides_them_for_visitors(env):
    client, people, _ = env
    client.put("/api/admin/visitor-why", json={"text": "نص", "tiles": ["", "", "", ""]}, cookies=as_(people, "admin"))
    assert client.get("/api/visitor/overview").json()["why_tiles"] == []


def test_the_title_is_not_repeated_in_the_body_and_paragraphs_are_kept():
    app_js = (ROOT / "app/static/app.js").read_text(encoding="utf-8")
    assert "if (lines.length && lines[0] === String(title || \"\").trim()) lines.shift();" in app_js
    assert "split(/\\n\\s*\\n|\\n/)" in app_js
    assert 'document.createElement("p")' in app_js and "textContent = text" in app_js


def test_title_accent_and_text_only_rendering():
    app_js = (ROOT / "app/static/app.js").read_text(encoding="utf-8")
    assert 'const accent = "واحة الفرص";' in app_js and 'className = "why-hero-accent"' in app_js
    assert "innerHTML" not in app_js[app_js.index("function renderWhyTitle"):app_js.index("function whyParagraphs")]


def test_hero_has_two_columns_content_first_and_stacks_on_mobile():
    html = INDEX
    assert html.index('class="why-hero-content"') < html.index('class="why-hero-visual"')
    css = (ROOT / "app/static/ui-theme.css").read_text(encoding="utf-8")
    assert "@media (min-width: 900px) { .why-hero { grid-template-columns" in css
    assert "@media (max-width: 600px)" in css and "prefers-reduced-motion" in css


def test_hero_kpis_read_the_overview_numbers_and_show_the_new_labels():
    app_js = (ROOT / "app/static/app.js").read_text(encoding="utf-8")
    assert "voInt(data.available || 0)" in app_js and "official_total || 0" in app_js
    assert "فرصة متاحة الآن" in INDEX and "مصدرًا رسميًا نرصده" in INDEX


def test_hero_has_the_two_buttons_and_the_svg_oasis_without_scribbles():
    assert "استكشف الفرص" in INDEX and "شاهد الخريطة" in INDEX
    assert "why-hero-ghost" in INDEX and 'href="#map-hero-title"' in INDEX
    visual = INDEX[INDEX.index('class="why-hero-visual"'):INDEX.index('id="whyHeroTiles"')]
    assert visual.count("<use ") >= 20 and "<svg" in visual and "http" not in visual


def test_staff_editor_has_four_tile_inputs_that_only_edit_why_text_can_see():
    for n in range(1, 5):
        assert f'id="voWhyTile{n}"' in INDEX
    assert INDEX.count('data-perm="edit_why_text"') >= 7
