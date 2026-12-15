"""The admin alert sound: /api/admin/alerts/stream, the severity setting, and the roles that may hear it.

The endpoint answers one question: which important alerts BECAME open since the caller's cursor. An occurrence of
an alert that is already open is not one of them.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import alerts, main, security
from app.models import AlertEvent, Base, Source, SystemSetting, User

# The endpoint compares the cursor with wall-clock time, so the fixture's alerts must lie in the real past.
NOW = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=6)


@pytest.fixture()
def client_and_factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    with factory.begin() as db:
        db.add(Source(source_key="alahsa-opportunities", source_name_ar="منصة الفرص الاستثمارية بالأحساء",
                      organization_name="أمانة الأحساء", base_url="https://x.test",
                      opportunities_url="https://x.test/list", enabled=True, missing_confirmation_threshold=3))
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client, factory
    finally:
        client.close()
        engine.dispose()


def _cookies(factory, role):
    if role == "anonymous":
        return {}
    with factory.begin() as db:
        user = db.query(User).filter(User.email == f"{role}@example.test").one_or_none()
        if user is None:
            user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="fixture",
                        is_active=True, created_at=NOW)
            db.add(user)
            db.flush()
        return {security.SESSION_COOKIE: security.new_session(db, user)}


def _stream(client, factory, role="admin", since=None):
    from urllib.parse import quote
    query = f"?since={quote(str(since))}" if since else ""
    return client.get(f"/api/admin/alerts/stream{query}", cookies=_cookies(factory, role))


def test_only_alerts_that_became_open_after_the_cursor_are_reported(client_and_factory):
    client, factory = client_and_factory
    with factory.begin() as db:
        source_id = db.scalar(select(Source.id))
        alerts.record_alert(db, "SOURCE_FAILED", "HIGH",
                            {"source_key": "alahsa-opportunities", "status": "FAILED", "job_id": 1}, source_id, now=NOW)

    first = _stream(client, factory).json()
    assert first["new_count"] == 1 and first["items"][0]["type"] == "SOURCE_FAILED"
    assert first["items"][0]["source_name"] == "منصة الفرص الاستثمارية بالأحساء"
    assert first["severities"] == ["CRITICAL", "HIGH"]
    cursor = first["now"]

    assert _stream(client, factory, since=cursor).json()["new_count"] == 0


def test_an_occurrence_of_an_open_alert_never_rings_again(client_and_factory):
    client, factory = client_and_factory
    with factory.begin() as db:
        source_id = db.scalar(select(Source.id))
        alerts.record_alert(db, "SOURCE_FAILED", "HIGH",
                            {"source_key": "alahsa-opportunities", "status": "FAILED", "job_id": 1}, source_id, now=NOW)
    cursor = _stream(client, factory).json()["now"]

    with factory.begin() as db:
        source_id = db.scalar(select(Source.id))
        result = alerts.record_alert(db, "SOURCE_FAILED", "HIGH",
                                     {"source_key": "alahsa-opportunities", "status": "FAILED", "job_id": 2},
                                     source_id, now=NOW + timedelta(hours=2))
    assert result["action"] == "occurrence"
    assert _stream(client, factory, since=cursor).json()["new_count"] == 0, "a repeat is not a new alert"

    # the same condition coming back after a recovery is news again
    with factory.begin() as db:
        source_id = db.scalar(select(Source.id))
        alerts.resolve_source_alerts_on_recovery(db, source_id, now=NOW + timedelta(hours=3))
        # The condition comes back AFTER the cursor the poll just took, as it would in a live run.
        alerts.record_alert(db, "SOURCE_FAILED", "HIGH",
                            {"source_key": "alahsa-opportunities", "status": "FAILED", "job_id": 3},
                            source_id, now=datetime.now(timezone.utc) + timedelta(seconds=1))
    body = _stream(client, factory, since=cursor).json()
    assert body["new_count"] == 1 and body["items"][0]["occurrences"] == 3


def test_only_the_configured_severities_are_reported(client_and_factory):
    client, factory = client_and_factory
    with factory.begin() as db:
        source_id = db.scalar(select(Source.id))
        for severity, status in (("HIGH", "FAILED"), ("WARNING", "SLOW"), ("INFO", "NOTE")):
            alerts.record_alert(db, "SOURCE_WARNING", severity,
                                {"source_key": "alahsa-opportunities", "status": status}, source_id, now=NOW)
    assert {item["severity"] for item in _stream(client, factory).json()["items"]} == {"HIGH"}

    response = client.post("/api/admin/alerts/sound-settings", json={"severities": ["high", "WARNING"]},
                           cookies=_cookies(factory, "admin"))
    assert response.status_code == 200 and response.json()["severities"] == ["HIGH", "WARNING"]
    assert {item["severity"] for item in _stream(client, factory).json()["items"]} == {"HIGH", "WARNING"}
    with factory() as db:
        assert db.scalar(select(SystemSetting.value).where(
            SystemSetting.key == main.ALERT_SOUND_SEVERITIES_KEY)) == "HIGH,WARNING"

    assert client.post("/api/admin/alerts/sound-settings", json={"severities": ["LOUD"]},
                       cookies=_cookies(factory, "admin")).status_code == 422


def test_visitors_and_viewers_never_poll_and_only_admins_change_the_setting(client_and_factory):
    client, factory = client_and_factory
    assert _stream(client, factory, role="anonymous").status_code == 401
    assert _stream(client, factory, role="viewer").status_code == 403
    assert _stream(client, factory, role="analyst").status_code == 200
    assert _stream(client, factory, role="admin").status_code == 200

    body = {"severities": ["CRITICAL"]}
    assert client.post("/api/admin/alerts/sound-settings", json=body, cookies=_cookies(factory, "analyst")).status_code == 403
    assert client.post("/api/admin/alerts/sound-settings", json=body, cookies=_cookies(factory, "viewer")).status_code == 403
    assert client.get("/api/admin/alerts/sound-settings", cookies=_cookies(factory, "analyst")).status_code == 200


def test_an_invalid_cursor_is_refused(client_and_factory):
    client, factory = client_and_factory
    assert _stream(client, factory, since="not-a-time").status_code == 422


def test_the_frontend_wires_the_toggle_the_poll_and_the_generated_tone():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (root / "index.html").read_text(encoding="utf-8")
    js = (root / "alert-sound.js").read_text(encoding="utf-8")
    assert 'id="alertSoundToggle"' in html and 'data-role="admin,analyst"' in html
    assert "alert-sound.js" in html and "alert-sound.css" in html
    assert "تفعيل صوت التنبيهات" in html and "إيقاف صوت التنبيهات" in js
    assert "/api/admin/alerts/stream" in js and "localStorage" in js
    assert "AudioContext" in js and "createOscillator" in js      # the tone is generated, not downloaded
    assert "toast(describe(item))" in js                          # the sound is never the only signal
    assert 'window.initAlertSound' in (root / "app.js").read_text(encoding="utf-8")
