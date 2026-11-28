"""B2 archive rule: expired > 30 days is hidden from public views; nothing is deleted or changed in the DB."""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.archive_rule import archive_condition, resolve_archive_view
from app.models import Base, ChangeHistory, Opportunity, User
from app.status_lifecycle import local_today

NOW = datetime.now(timezone.utc)
TODAY = local_today()


def _day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


# key: (status, deadline, first seen days ago, last status change days ago or None, expected bucket)
CASES = {
    "future":          ("متاحة", _day(10), 5, None, "current"),
    "no_deadline":     ("متاحة", None, 400, None, "current"),
    "today":           ("متاحة", _day(0), 5, None, "current"),
    "passed_1":        ("متاحة", _day(-1), 40, None, "recent"),
    "passed_29":       ("متاحة", _day(-29), 60, None, "recent"),
    "passed_30":       ("متاحة", _day(-30), 60, None, "recent"),
    "passed_31":       ("متاحة", _day(-31), 60, None, "archive"),
    "datetime_31":     ("متاحة", _day(-31) + "T10:00:00+03:00", 60, None, "archive"),
    "closed_29":       ("ملغاة", None, 90, 29, "recent"),
    "closed_30":       ("تمت الترسية", None, 90, 30, "recent"),
    "closed_31":       ("منتهية", None, 90, 31, "archive"),
    "closed_never_changed_old": ("ملغاة", None, 45, None, "archive"),
    "closed_never_changed_new": ("ملغاة", None, 3, None, "recent"),
    "closed_future_deadline":   ("تمت الترسية", _day(20), 100, 5, "recent"),
    "available_old_status_change": ("متاحة", _day(15), 100, 90, "current"),
}


@pytest.fixture
def archive_db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    ids = {}
    with factory.begin() as db:
        for key, (status, deadline, seen_days, changed_days, _bucket) in CASES.items():
            seen = NOW - timedelta(days=seen_days)
            row = Opportunity(canonical_id=f"ARCH-{key}", title_ar=f"فرصة اختبار {key}", normalized_title=key,
                              primary_publication_platform="fixture", status=status, submission_deadline=deadline,
                              location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                              data_quality_score=1, manual_review_required=False, first_seen_at=seen, last_seen_at=NOW,
                              last_updated_at=NOW, created_at=seen, updated_at=NOW)
            db.add(row); db.flush(); ids[key] = row.id
            if changed_days is not None:
                db.add(ChangeHistory(opportunity_id=row.id, changed_field="status", previous_value="متاحة",
                                     new_value=status, detected_at=NOW - timedelta(days=changed_days)))
            # An unrelated older change must not count as a status change.
            db.add(ChangeHistory(opportunity_id=row.id, changed_field="title_ar", previous_value="x", new_value="y",
                                 detected_at=NOW - timedelta(days=400)))
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(security, "SessionLocal", factory)
    return factory, ids


def _bucket(factory, view):
    with factory() as db:
        rows = db.scalars(select(Opportunity.canonical_id).where(archive_condition(view, TODAY))).all()
    return {value.removeprefix("ARCH-") for value in rows}


def _expected(bucket):
    return {key for key, case in CASES.items() if case[4] == bucket}


@pytest.mark.parametrize("view", ["current", "recent", "archive"])
def test_buckets_and_29_30_31_day_boundaries(archive_db, view):
    factory, _ids = archive_db
    assert _bucket(factory, view) == _expected(view)


def test_buckets_partition_every_master(archive_db):
    factory, _ids = archive_db
    buckets = [_bucket(factory, view) for view in ("current", "recent", "archive")]
    assert set().union(*buckets) == set(CASES)
    assert sum(len(bucket) for bucket in buckets) == len(CASES)


@pytest.mark.parametrize("role,requested,expected", [
    (None, "archive", "current"), ("viewer", "archive", "current"), ("viewer", "recent", "current"),
    ("analyst", "", "current"), ("analyst", "recent", "recent"), ("admin", "archive", "archive"),
])
def test_only_admin_and_analyst_can_leave_the_current_view(role, requested, expected):
    assert resolve_archive_view(role, requested) == expected


def test_unknown_view_is_rejected_for_privileged_roles():
    with pytest.raises(ValueError):
        resolve_archive_view("admin", "everything")


# ------------------------------------------------------------------ API: public vs admin, counts, export
from contextlib import contextmanager


@contextmanager
def _client():
    client = TestClient(main.app)       # no lifespan: the fixture database is already prepared
    try:
        yield client
    finally:
        client.close()


def _cookies(factory, role):
    with factory.begin() as db:
        user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="fixture",
                    is_active=True, created_at=NOW)
        db.add(user); db.flush()
        return {security.SESSION_COOKIE: security.new_session(db, user)}


def _titles(client, params=None, cookies=None):
    response = client.get("/api/opportunities", params={"limit": 200, **(params or {})}, cookies=cookies)
    assert response.status_code == 200, response.text
    body = response.json()
    return {item["title"].removeprefix("فرصة اختبار ") for item in body["items"]}, body


def test_public_and_viewer_only_see_current_opportunities(archive_db):
    factory, _ids = archive_db
    viewer = _cookies(factory, "viewer")
    with _client() as client:
        for cookies in (None, viewer):
            for archive in ("", "recent", "archive"):
                titles, body = _titles(client, {"archive": archive}, cookies)
                assert titles == _expected("current")
                assert body["archive_view"] == "current" and body["count_basis"] == "الفرص المتاحة"
        # Search cannot reach an archived Master either.
        titles, _ = _titles(client, {"q": "passed_31"})
        assert titles == set()
        dashboard = client.get("/api/dashboard").json()
        assert dashboard["total"] == len(_expected("current")) and dashboard["count_basis"] == "الفرص المتاحة"
        data = client.get("/api/data-dashboard").json()
        assert data["global_total"] == data["kpis"]["total"] == len(_expected("current"))
        geo = client.get("/api/data-dashboard/geography")
        assert geo.status_code == 200


@pytest.mark.parametrize("role", ["admin", "analyst"])
def test_admin_and_analyst_toggle_recent_and_archive(archive_db, role):
    factory, _ids = archive_db
    cookies = _cookies(factory, role)
    with _client() as client:
        assert _titles(client, {}, cookies)[0] == _expected("current")
        recent, body = _titles(client, {"archive": "recent"}, cookies)
        assert recent == _expected("recent") and body["count_basis"] == "منتهية حديثاً (حتى 30 يوماً)"
        archived, body = _titles(client, {"archive": "archive"}, cookies)
        assert archived == _expected("archive") and body["count_basis"] == "الأرشيف (أكثر من 30 يوماً)"
        assert client.get("/api/opportunities", params={"archive": "everything"}, cookies=cookies).status_code == 422
        data = client.get("/api/data-dashboard", params={"archive": "archive"}, cookies=cookies).json()
        assert data["kpis"]["total"] == len(_expected("archive")) and data["archive_view"] == "archive"


def _xlsx_titles(response):
    assert response.status_code == 200, response.text
    sheet = load_workbook(io.BytesIO(response.content), read_only=True).worksheets[0]
    return {str(cell).removeprefix("فرصة اختبار ") for row in sheet.iter_rows(values_only=True) for cell in row
            if isinstance(cell, str) and cell.startswith("فرصة اختبار ")}


def test_exports_follow_the_current_view(archive_db):
    factory, _ids = archive_db
    analyst = _cookies(factory, "analyst")
    with _client() as client:
        assert _xlsx_titles(client.get("/api/export.xlsx")) == _expected("current")
        assert _xlsx_titles(client.get("/api/export.xlsx", params={"archive": "archive"})) == _expected("current")
        assert _xlsx_titles(client.get("/api/export.xlsx", params={"archive": "archive"}, cookies=analyst)) == _expected("archive")
        assert _xlsx_titles(client.get("/api/export.xlsx", params={"archive": "recent"}, cookies=analyst)) == _expected("recent")
        csv_text = client.get("/api/export.csv").text          # API-only CSV keeps working, same rule
        assert "passed_31" not in csv_text and "future" in csv_text


def test_the_rule_never_changes_or_deletes_rows(archive_db):
    factory, _ids = archive_db
    def snapshot():
        with factory() as db:
            return (db.scalar(select(func.count(Opportunity.id))), db.scalar(select(func.count(ChangeHistory.id))),
                    sorted(db.execute(select(Opportunity.id, Opportunity.status, Opportunity.submission_deadline,
                                             Opportunity.updated_at)).all()))
    before = snapshot()
    admin = _cookies(factory, "admin")
    with _client() as client:
        for archive in ("", "recent", "archive"):
            client.get("/api/opportunities", params={"archive": archive}, cookies=admin)
            client.get("/api/data-dashboard", params={"archive": archive}, cookies=admin)
            client.get("/api/export.xlsx", params={"archive": archive}, cookies=admin)
        client.get("/api/dashboard"); client.get("/api/sources")
    assert snapshot() == before


def test_fallback_uses_the_deadline_before_first_seen(archive_db):
    """Closed, no status history: the deadline decides (step 1), not the first-seen date."""
    factory, ids = archive_db
    with factory.begin() as db:
        row = Opportunity(canonical_id="ARCH-fb-deadline", title_ar="فرصة اختبار fb_deadline", normalized_title="fb",
                          primary_publication_platform="fixture", status="ملغاة", submission_deadline=_day(-40),
                          location_confidence_score=1, location_detection_method="fixture", location_evidence="fixture",
                          data_quality_score=1, manual_review_required=False,
                          first_seen_at=NOW - timedelta(days=2), last_seen_at=NOW, last_updated_at=NOW,
                          created_at=NOW, updated_at=NOW)
        db.add(row)
    assert "fb-deadline" in _bucket(factory, "archive")        # deadline 40 days ago, though first seen 2 days ago
    assert "fb-deadline" not in _bucket(factory, "recent")
