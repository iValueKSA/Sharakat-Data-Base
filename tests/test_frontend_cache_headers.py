"""Frontend cache headers must match the removed nginx front end.

Baseline (6b4bb75) deploy/nginx.conf served the UI with
    location / { expires -1; try_files $uri $uri/ /index.html; }
which nginx turns into "Expires: <now - 1s>" and "Cache-Control: no-cache" on
200/201/204/206/301/302/303/304/307/308 responses, so browsers revalidate the
UI after every frontend-only update. API responses (proxied under /api/) never
got these headers.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client():
    return TestClient(main.app)


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/static/styles.css", "/static/data-dashboard.js"])
def test_frontend_html_js_css_are_revalidated_like_nginx_expires_minus_one(client, path):
    before = datetime.now(timezone.utc).replace(microsecond=0)
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    expires = parsedate_to_datetime(response.headers["expires"])
    assert response.headers["expires"].endswith(" GMT")
    # nginx: Expires = request time - 1 s, i.e. already in the past.
    assert before - timedelta(seconds=3) <= expires <= datetime.now(timezone.utc) - timedelta(seconds=1) + timedelta(seconds=1)
    assert expires < datetime.now(timezone.utc)


def test_conditional_304_keeps_the_no_cache_headers(client):
    etag = client.get("/static/app.js").headers["etag"]
    response = client.get("/static/app.js", headers={"If-None-Match": etag})
    assert response.status_code == 304
    assert response.headers["cache-control"] == "no-cache" and "expires" in response.headers


def test_api_and_error_responses_do_not_get_frontend_cache_headers(client):
    api = client.get("/api/health")
    assert api.status_code == 200 and "expires" not in api.headers
    assert api.headers.get("cache-control") != "no-cache"
    missing = client.get("/static/does-not-exist.js")
    assert missing.status_code == 404 and "expires" not in missing.headers


def test_baseline_nginx_directive_is_the_one_being_reproduced():
    import subprocess
    baseline = subprocess.run(["git", "-C", str(ROOT), "show", "6b4bb75:deploy/nginx.conf"],
                              capture_output=True, text=True)
    if baseline.returncode != 0:
        pytest.skip("baseline commit 6b4bb75 not available in this checkout")
    assert "location / { expires -1;" in baseline.stdout
    assert main.NGINX_EXPIRES_STATUSES == {200, 201, 204, 206, 301, 302, 303, 304, 307, 308}
