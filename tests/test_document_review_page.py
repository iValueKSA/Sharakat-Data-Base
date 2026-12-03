"""مراجعة الوثائق: document candidates review page (API authorization, reason rule, frontend wiring)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import main, security
from app.document_collection.engine import collect_allowlisted
from app.models import OpportunityDocument, User
from test_kfu_document_adapter import BOOKLET_URL, FakeVerifier, PANEL_A, PANEL_B, kfu_db, page, phrase_found  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"
PATH = "/api/admin/document-collection/candidates"


@pytest.fixture
def review_api(kfu_db, monkeypatch):
    factory, ids = kfu_db
    collect_allowlisted([ids["a"], ids["b"]], session_factory=factory, verifier=FakeVerifier(page(PANEL_A, PANEL_B)))
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    # The decision endpoints call the engine functions; point them at this test database.
    from functools import partial
    from app.document_collection.engine import approve_candidate, reject_candidate
    monkeypatch.setattr(main, "approve_staged_document_candidate", partial(approve_candidate, session_factory=factory))
    monkeypatch.setattr(main, "reject_staged_document_candidate", partial(reject_candidate, session_factory=factory))
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    client = TestClient(main.app)
    try:
        yield client, factory
    finally:
        client.close()


def _cookie(factory, role):
    with factory.begin() as db:
        user = User(email=f"{role}@example.test", display_name=role, role=role, password_hash="fixture",
                    is_active=True, created_at=datetime.now(timezone.utc))
        db.add(user); db.flush()
        return {security.SESSION_COOKIE: security.new_session(db, user)}


def _booklet_id(client, cookies):
    items = client.get(PATH, cookies=cookies).json()["items"]
    return next(item["id"] for item in items if item["url"] == BOOKLET_URL)


def test_anonymous_requests_are_refused(review_api):
    client, _factory = review_api
    assert client.get(PATH).status_code == 401
    assert client.post(PATH + "/1/approve", json={"reason": "Reviewed the official evidence."}).status_code == 401
    assert client.post(PATH + "/1/reject", json={"reason": "Reviewed the official evidence."}).status_code == 401


def test_viewer_cannot_read_the_review_page_data_or_decide(review_api):
    # Server-side: viewers have no /api/admin access at all (the review page is for analysts and admins).
    client, factory = review_api
    viewer = _cookie(factory, "viewer")
    assert client.get(PATH, cookies=viewer).status_code == 403
    analyst = _cookie(factory, "analyst")
    response = client.get(PATH, cookies=analyst)
    assert response.status_code == 200
    booklet = next(item for item in response.json()["items"] if item["url"] == BOOKLET_URL)
    assert booklet["investor_access_level"] == "DIRECT_DOWNLOAD" and booklet["master_title"] and booklet["created_at"]
    assert booklet["participation_requirement"] == "PURCHASE_REQUIRED_FOR_PARTICIPATION"
    for action in ("approve", "reject"):
        denied = client.post(f"{PATH}/{booklet['id']}/{action}", json={"reason": "Viewer attempt at a decision."}, cookies=viewer)
        assert denied.status_code == 403
    with factory() as db:
        assert db.scalar(select(func.count(OpportunityDocument.id))) == 0


def test_access_level_filter(review_api):
    client, factory = review_api
    analyst = _cookie(factory, "analyst")
    direct = client.get(PATH + "?access_level=DIRECT_DOWNLOAD", cookies=analyst).json()
    assert direct["total"] >= 1 and all(item["investor_access_level"] == "DIRECT_DOWNLOAD" for item in direct["items"])
    page_only = client.get(PATH + "?access_level=OFFICIAL_PAGE_ONLY", cookies=analyst).json()
    assert all(item["investor_access_level"] == "OFFICIAL_PAGE_ONLY" for item in page_only["items"])
    assert client.get(PATH + "?access_level=EVERYTHING", cookies=analyst).status_code == 422


@pytest.mark.parametrize("reason", ["", "short", "       "])
def test_a_written_reason_of_eight_characters_is_required(review_api, reason):
    client, factory = review_api
    analyst = _cookie(factory, "analyst")
    response = client.post(f"{PATH}/{_booklet_id(client, analyst)}/approve", json={"reason": reason}, cookies=analyst)
    assert response.status_code in (409, 422)
    with factory() as db:
        assert db.scalar(select(func.count(OpportunityDocument.id))) == 0


def test_analyst_approval_publishes_and_returns_the_result(review_api):
    client, factory = review_api
    analyst = _cookie(factory, "analyst")
    response = client.post(f"{PATH}/{_booklet_id(client, analyst)}/approve",
                           json={"reason": "Booklet verified on the official notice page."}, cookies=analyst)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["document_publication"] == "PUBLISHED" and body["document_id"] and body["investor_access_level"] == "DIRECT_DOWNLOAD"


def test_admin_can_reject(review_api):
    client, factory = review_api
    admin = _cookie(factory, "admin")
    response = client.post(f"{PATH}/{_booklet_id(client, admin)}/reject",
                           json={"reason": "Rejected after checking the notice."}, cookies=admin)
    assert response.status_code == 200, response.text
    with factory() as db:
        assert db.scalar(select(func.count(OpportunityDocument.id))) == 0


# ---------------------------------------------------------------- frontend wiring
def test_page_navigation_section_and_assets_are_wired():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    nav = re.search(r'<button class="nav-item" data-view="review"[^>]*>.*?</button>', html, re.S).group(0)
    assert 'data-role="admin,analyst"' in nav and "المراجعة" in nav and "#ui-icon-" in nav
    assert re.search(r'data-tab-link="review" data-tab-name="documents"[^>]*>الوثائق</button>', html)
    for element_id in ("view-documents", "docReviewSource", "docReviewStatus", "docReviewLevel", "docReviewRows",
                       "docReviewState", "docReviewDetail", "docReviewActions", "docReviewTotal"):
        assert f'id="{element_id}"' in html, element_id
    assert '/static/document-review.js' in html and '/static/document-review.css' in html
    assert 'review: ["admin", "analyst"]' in js
    assert 'if (active === "documents") window.loadDocumentReview?.();' in js


def test_page_script_links_only_and_uses_in_page_confirmation():
    script = (STATIC / "document-review.js").read_text(encoding="utf-8")
    for endpoint in ("/candidates?", "/candidates/${id}/history", "/candidates/${item.id}/${kind}"):
        assert endpoint in script, endpoint
    assert 'target: "_blank", rel: "noopener noreferrer"' in script
    for forbidden in ("<iframe", "<embed", "<object", "window.confirm", "confirm(", "alert(", "innerHTML"):
        assert forbidden not in script, forbidden
    assert "text.length < 8" in script and 'id: "docReviewConfirm"' in script
    assert '["admin", "analyst"].includes' in script                  # viewers get a read-only page
    for message in ("جارٍ تحميل الوثائق", "لا توجد وثائق تطابق", "تعذر تحميل الوثائق", "قيمة خام غير مُتحققة"):
        assert message in script, message


def test_page_styles_are_scoped_to_the_new_view():
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "document-review.css").read_text(encoding="utf-8"), flags=re.S)
    css = re.sub(r"@media[^{]*\{", "", css)
    selectors = [rule.split("{")[0].strip() for rule in re.findall(r"[^{}]+\{", css) if not rule.strip().startswith("@")]
    assert selectors and all(part.strip().startswith("#view-documents") for sel in selectors for part in sel.split(","))
