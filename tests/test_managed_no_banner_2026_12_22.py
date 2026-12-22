"""Published copy, owner decision (2026-12-22): the sentence «يتم التعديل من نسخة التطوير» appears on NO page, for any
role, in any mode. The protection stays: managed editors are hidden or disabled in published mode, the server refuses
managed writes with 403, the permissions table and role themes stay readable without save buttons, and the mode is
shown once only, in the version card of «مراقبة النظام». In DEV mode the editors stay visible."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import managed_settings as ms

ROOT = Path(__file__).resolve().parents[1]
SENTENCE = "يتم التعديل من نسخة التطوير"
STATIC = ROOT / "app" / "static"


def _text_files(base: Path):
    for path in base.rglob("*"):
        if path.is_file() and "vendor" not in path.parts and path.suffix in {".js", ".html", ".css", ".py", ".json", ".md"}:
            yield path


def test_the_sentence_is_in_no_page_script_style_or_server_text():
    for root in (STATIC, ROOT / "app"):
        for path in _text_files(root):
            if path.suffix == ".py" and path.name == "__init__.py":
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert SENTENCE not in text, f"the sentence must not appear in {path.relative_to(ROOT)}"


def test_the_only_copies_of_the_sentence_are_the_checks_that_forbid_it():
    holders = [str(path.relative_to(ROOT)) for path in ROOT.rglob("*.py")
               if "tests" not in path.parts and path.name != "browser_check.py"
               and SENTENCE in path.read_text(encoding="utf-8", errors="ignore")]
    assert holders == [], holders
    check = (ROOT / "sharakat_runtime" / "browser_check.py").read_text(encoding="utf-8")
    assert "FORBIDDEN_SENTENCE" in check and "sentence_on_page" in check


def test_the_banner_rule_and_its_placeholder_are_gone_from_styles_and_script():
    css = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
    assert ".managed-note" not in css
    script = (STATIC / "managed-readonly.js").read_text(encoding="utf-8")
    assert "createElement" not in script and "managed-note" not in script
    assert "managed-published" in script, "the published class stays for the checks (no text)"


def test_the_lock_script_still_hides_the_editors_and_their_save_controls():
    script = (STATIC / "managed-readonly.js").read_text(encoding="utf-8")
    assert '"#strategyEditor", ".vo-why-staff"' in script, "an editor block with nothing left is hidden as a whole"
    for area in ("#permMatrix", "#permAddRole", "#permSave", "#roleThemeCards", "#roleThemesSave"):
        assert area in script
    assert "#permAuditExport" in script
    assert "disabled = true" in script and "managed-hidden" in script


def test_the_runtime_mode_endpoint_no_longer_carries_the_sentence(monkeypatch):
    from app.main import app
    client = TestClient(app)
    for published in (True, False):
        monkeypatch.setattr(ms, "is_published", lambda published=published: published)
        body = client.get("/api/runtime-mode").json()
        assert set(body) == {"published", "mode"}, body
        assert body["published"] is published
        assert SENTENCE not in str(body)


@pytest.mark.parametrize("method,path", [("PUT", "/api/admin/permissions"), ("PUT", "/api/admin/role-themes"),
                                        ("PUT", "/api/strategy/content")])
def test_published_copy_still_refuses_managed_writes_with_403(monkeypatch, method, path):
    from app.main import app
    monkeypatch.setattr(ms, "is_published", lambda: True)
    response = TestClient(app).request(method, path, json={})
    assert response.status_code == 403
    assert response.json()["detail"] == ms.READ_ONLY_MESSAGE
    assert SENTENCE not in response.json()["detail"]


def test_development_copy_is_not_refused_by_the_published_rule(monkeypatch):
    from app.main import app
    monkeypatch.setattr(ms, "is_published", lambda: False)
    response = TestClient(app).request("PUT", "/api/admin/permissions", json={})
    assert response.json().get("detail") != ms.READ_ONLY_MESSAGE


def test_the_mode_is_shown_once_in_the_version_card():
    js = (STATIC / "system-monitor-page.js").read_text(encoding="utf-8")
    assert '["الوضع", managed.mode' in js and js.count("managed.mode") == 1
    system_monitor = (ROOT / "app" / "system_monitor.py").read_text(encoding="utf-8")
    assert '"managed": _managed(db)' in system_monitor


def test_verify_release_checks_the_published_copy_the_owner_asked_for():
    verify = (ROOT / "sharakat_runtime" / "verify_release.py").read_text(encoding="utf-8")
    assert "def _managed_writes_refused" in verify
    assert '("PUT", "/api/admin/permissions", {})' in verify
    assert "READ_ONLY_MESSAGE" in verify
    check = (ROOT / "sharakat_runtime" / "browser_check.py").read_text(encoding="utf-8")
    assert "EMPTY_BOX_JS" in check and "if published:" in check


def test_no_empty_box_or_top_gap_script_is_defined():
    check = (ROOT / "sharakat_runtime" / "browser_check.py").read_text(encoding="utf-8")
    block = check[check.index("EMPTY_BOX_JS"):check.index("def sentence_on_page")]
    assert "فراغ في أعلى الصفحة" in block and "مربع فارغ" in block


def test_the_lock_script_writes_no_text_anywhere():
    script = (STATIC / "managed-readonly.js").read_text(encoding="utf-8")
    assert not re.search(r"textContent\s*=|innerText\s*=|innerHTML\s*=", script)


def test_the_release_check_reads_the_detail_of_a_refused_write():
    import http.server
    import threading
    from sharakat_runtime import verify_release

    class Refuse(http.server.BaseHTTPRequestHandler):
        def do_PUT(self):
            body = b'{"detail":"x"}'
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, payload = verify_release._request_once(f"http://127.0.0.1:{server.server_port}", "PUT", "/api/x", body={})
    finally:
        server.shutdown()
        server.server_close()
    assert status == 403
    assert json.loads(payload)["detail"] == "x"
