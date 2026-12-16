"""Alert sound settings in "إعدادات المنصة" (2026-12-10, owner Part B).

Per browser: on/off, volume (0-100, default 80) and tone (جرس / تنبيه حاد / نغمة هادئة), with a fallback to the
defaults when storage is unavailable. Platform-wide: which severities ring (admin-only write). CRITICAL alerts ring
three times; any other alert once. The tone is generated in the browser; no audio file exists in the repo.
"""
from pathlib import Path

import pytest

from tests.test_alert_sound_stream import _cookies, client_and_factory  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1] / "app" / "static"


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_settings_section_and_its_controls_exist_in_the_admin_page():
    html = _read("index.html")
    assert 'id="alertSoundSettings"' in html and "صوت التنبيهات" in html
    for control in ('id="alertSoundEnabled"', 'id="alertSoundVolume"', 'min="0" max="100"', 'value="80"',
                    'id="alertSoundTest"', 'id="alertSoundSeverities"', 'id="alertSoundSaveSeverities"'):
        assert control in html, control
    for tone in ('value="bell"', 'value="sharp"', 'value="calm"'):
        assert tone in html
    for label in ("جرس", "تنبيه حاد", "نغمة هادئة", "تجربة الصوت"):
        assert label in html


def test_analysts_reach_the_admin_page_for_the_sound_section_only():
    html = _read("index.html")
    app = _read("app.js")
    assert 'data-view="admin" data-perm="view_overview,' in html
    assert 'admin: ADMIN_VIEW_PERMS' in app                                  # PAGE_PERMS (permission gate)
    assert '(state.view === "admin" && !anyPerm(ADMIN_VIEW_PERMS))' in app
    assert "loadAdmin();" in app and "anyPerm([\"users_manage\"" in app                                    # admin endpoints never called for analysts
    # the admin-only panels are now permission gates (data-perm), which analysts do not hold
    gated = sum(html.count(f'data-perm="{perm}"') for perm in ("system_health", "sources_manage", "users_manage"))
    assert gated >= 3


def test_defaults_clamping_and_tone_fallback_are_in_the_script():
    js = _read("alert-sound.js")
    assert "const DEFAULT_VOLUME = 80;" in js
    assert 'const TONES = ["bell", "sharp", "calm"];' in js
    assert "Math.min(100, Math.max(0, Math.round(number)))" in js                # clamp to 0..100
    assert "if (!Number.isFinite(number)) return DEFAULT_VOLUME;" in js
    assert 'return TONES.includes(value) ? value : "bell";' in js
    assert "window.AlertSoundPrefs = { clampVolume, normalizeTone, repeatsFor" in js


def test_storage_is_guarded_and_falls_back_to_defaults():
    js = _read("alert-sound.js")
    # Every storage access is inside try/catch: private mode or a blocked store keeps the defaults.
    assert "try { window.localStorage.setItem(key, String(value)); } catch" in js
    assert "try { return window.localStorage.getItem(key); } catch" in js
    assert 'recall(VOLUME_KEY) === null ? DEFAULT_VOLUME : recall(VOLUME_KEY)' in js


def test_critical_alerts_ring_three_times_and_others_once():
    js = _read("alert-sound.js")
    assert "const REPEATS = { CRITICAL: 3, DEFAULT: 1 };" in js
    assert 'items.some(item => item.severity === "CRITICAL") ? REPEATS.CRITICAL : REPEATS.DEFAULT' in js
    assert "ring(repeatsFor(items));" in js


def test_the_tones_are_generated_and_limited_not_downloaded():
    js = _read("alert-sound.js")
    assert "createDynamicsCompressor" in js and "limiter.ratio.value = 20" in js  # limiter: no clipping
    assert "peak: 0.9" in js                                                       # near the maximum, before the limiter
    assert "createOscillator" in js and "AudioContext" in js
    assert not any(p.suffix in {".mp3", ".wav", ".ogg"} for p in ROOT.rglob("*") if "alert" in p.name)


def test_only_admins_can_change_the_severities_in_the_page():
    js = _read("alert-sound.js")
    assert "box.disabled = !canSave" in js and "settings_manage" in js
    assert 'if (save) save.hidden = !canSave;' in js


def test_the_header_icon_and_the_section_share_one_on_off_setting():
    js = _read("alert-sound.js")
    assert "function setOn(value)" in js
    assert 'remember(STORAGE_KEY, ui.on ? "1" : "0");' in js
    assert 'if (box) box.checked = ui.on;' in js                                 # the section's switch follows the icon
    assert "setOn(!ui.on);" in js                                                # the icon toggles the same setting


def test_the_settings_endpoint_round_trips_the_platform_severities(client_and_factory):
    client, factory = client_and_factory
    assert client.post("/api/admin/alerts/sound-settings", json={"severities": ["CRITICAL", "INFO"]},
                       cookies=_cookies(factory, "admin")).status_code == 200
    data = client.get("/api/admin/alerts/sound-settings", cookies=_cookies(factory, "analyst")).json()
    assert data["severities"] == ["CRITICAL", "INFO"]
    assert data["default"] == ["CRITICAL", "HIGH"]
    assert client.post("/api/admin/alerts/sound-settings", json={"severities": ["NOPE"]},
                       cookies=_cookies(factory, "admin")).status_code == 422


# ---- Save path, end to end (2026-12-10): real login cookie, real request shape, real status codes. ----
import secrets
FIXTURE_PASSWORD = secrets.token_urlsafe(16)          # random per run, hashed into the throwaway test database


def _login(client, factory, role):
    from app import security
    from app.models import User
    with factory.begin() as db:
        user = db.query(User).filter(User.email == f"{role}@example.test").one_or_none()
        if user is None:
            from datetime import datetime, timezone
            user = User(email=f"{role}@example.test", display_name=role, role=role,
                        password_hash=security.hash_password(FIXTURE_PASSWORD), is_active=True,
                        created_at=datetime.now(timezone.utc))
            db.add(user)
        else:
            user.password_hash = security.hash_password(FIXTURE_PASSWORD)
    response = client.post("/api/auth/login", json={"email": f"{role}@example.test", "password": FIXTURE_PASSWORD})
    assert response.status_code == 200, response.text
    return {security.SESSION_COOKIE: response.cookies.get(security.SESSION_COOKIE)}


def test_admin_save_goes_through_login_cookie_and_the_browser_request_shape(client_and_factory):
    client, factory = client_and_factory
    cookies = _login(client, factory, "admin")
    # Exactly what alert-sound.js sends: JSON content type and a JSON string body.
    response = client.post("/api/admin/alerts/sound-settings", content='{"severities":["CRITICAL"]}',
                           headers={"Content-Type": "application/json"}, cookies=cookies)
    assert response.status_code == 200, response.text
    assert response.json()["severities"] == ["CRITICAL"]
    again = client.get("/api/admin/alerts/sound-settings", cookies=cookies).json()
    assert again["severities"] == ["CRITICAL"]


def test_a_save_without_the_json_content_type_is_refused_with_422(client_and_factory):
    """This was the cause of the 'تعذّر حفظ المستويات' message: the body was not parsed as JSON."""
    client, factory = client_and_factory
    cookies = _login(client, factory, "admin")
    response = client.post("/api/admin/alerts/sound-settings", content='{"severities":["CRITICAL"]}', cookies=cookies)
    assert response.status_code == 422


def test_an_analyst_login_reads_the_settings_but_cannot_save_them(client_and_factory):
    client, factory = client_and_factory
    cookies = _login(client, factory, "analyst")
    assert client.get("/api/admin/alerts/sound-settings", cookies=cookies).status_code == 200
    response = client.post("/api/admin/alerts/sound-settings", content='{"severities":["HIGH"]}',
                           headers={"Content-Type": "application/json"}, cookies=cookies)
    assert response.status_code == 403


def test_an_unknown_severity_is_refused_with_its_reason(client_and_factory):
    client, factory = client_and_factory
    cookies = _login(client, factory, "admin")
    response = client.post("/api/admin/alerts/sound-settings", content='{"severities":["NOPE"]}',
                           headers={"Content-Type": "application/json"}, cookies=cookies)
    assert response.status_code == 422 and "NOPE" in response.json()["detail"]


def test_the_failure_message_says_why_and_the_page_load_shows_none():
    js = _read("alert-sound.js")
    app = _read("app.js")
    assert 'if (code === 401 || code === 403) return "لا تملك صلاحية' in js       # permission
    assert 'if (code === 422) return "المستويات المرسلة غير صالحة' in js          # invalid data
    assert 'if (code >= 500) return "تعذّر الحفظ بسبب خطأ في الخادم' in js        # server fault
    assert 'if (!code) return "تعذّر الاتصال بالخادم' in js                      # no connection
    assert 'failure.status = response.status; throw failure;' in app             # api() keeps the status
    # The status line is cleared on every render, so no stale or load-time message can appear.
    assert 'if (status) status.textContent = "";' in js
    html = _read("index.html")
    assert '<p id="alertSoundStatus" role="status" class="muted"></p>' in html   # empty until a save


def test_the_section_uses_the_platform_buttons_and_the_short_intro():
    html = _read("index.html")
    css = _read("alert-sound.css")
    # .btn is not a platform class and rendered as the browser's grey default; the platform's are .button / .button-gold / .button-quiet.
    assert 'class="button button-gold" id="alertSoundSaveSeverities"' in html
    assert 'class="button button-quiet" id="alertSoundTest"' in html
    assert 'class="btn"' not in html.split('id="alertSoundSettings"')[1].split('id="hiddenSourcesPanel"')[0]
    assert ".button-gold" in _read("ui-theme.css") and ".button-quiet" in _read("ui-theme.css")
    assert "اختر مستوى الصوت ونغمة التنبيه. هذه الإعدادات خاصة بهذا المتصفح" in html
    assert "يُولَّد الصوت في المتصفح ولا يُحمَّل أي ملف" not in html          # the old technical sentence is gone
    assert "accent-color: var(--brand-gold" in css and "#alertSoundSettings input[type=\"checkbox\"]" in css.replace("'", '"')
    assert 'headers: { "Content-Type": "application/json" }' in _read("alert-sound.js")
