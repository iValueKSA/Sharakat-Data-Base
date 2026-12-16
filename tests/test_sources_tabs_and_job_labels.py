"""Sources page: each tab shows only its own content, and every sync-log row has a real label."""
from __future__ import annotations

import re
from pathlib import Path

from bs4 import BeautifulSoup

from app.source_scope import job_source_label

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
LOG_HEADER = "سجل تحديث المصادر"


def _soup():
    return BeautifulSoup(INDEX, "html.parser")


def test_the_sources_tab_panel_contains_no_log_table_or_header():
    panel = _soup().find(id="panel-sources")
    assert panel is not None
    assert LOG_HEADER not in panel.get_text()
    assert panel.find(id="jobRows") is None
    assert panel.find(id="emptyJobs") is None


def test_the_log_tab_panel_holds_the_log_header_and_rows():
    log = _soup().find(attrs={"data-tab-group": "sources", "data-tab-name": "log"})
    assert log is not None
    assert log.get("hidden") is not None                 # closed until its tab is opened
    assert LOG_HEADER in log.get_text()
    assert log.find(id="jobRows") is not None            # rows still render here


def test_the_log_tab_is_admin_only_and_the_sources_tab_is_not_role_restricted():
    soup = _soup()
    log_button = soup.find("button", attrs={"data-tab-name": "log"})
    assert log_button is not None and "sync_log_view" in (log_button.get("data-perm") or "")
    assert soup.find(id="panel-sources").get("data-perm") is None


def test_a_role_pass_can_hide_but_not_reveal_a_tab_panel():
    body = APP_JS[APP_JS.index("function applyRoleVisibility"):]
    body = body[: body.index("\n}\n") + 3]
    assert "tabPanelOpen(element)" in body, "role pass must respect the open tab"
    assert "element.hidden = element.dataset.tabGroup" in body
    assert "function tabPanelOpen(panel)" in APP_JS
    assert "panel.dataset.tabGroup === state.view && panel.dataset.tabName === state.tab" in APP_JS


def test_job_rows_take_their_label_from_the_job_not_the_scoped_source_list():
    rows = re.search(r"async function loadJobs\(\)[\s\S]*?\n}\n", APP_JS).group(0)
    assert "job.source_label" in rows
    assert 'names[job.source_id] || "مصدر"' not in rows
    assert '|| "مصدر")' not in rows


def test_an_enabled_source_with_a_name_shows_its_name():
    assert job_source_label(6, "modon", "هيئة المدن الصناعية", True)["source_label"] == "هيئة المدن الصناعية"


def test_a_disabled_source_without_a_name_shows_its_key_never_just_a_generic_word():
    out = job_source_label(12, "rcjy-investment-opportunities", None, False)
    assert out["source_label"] == "مصدر موقوف: rcjy-investment-opportunities"
    assert out["source_key"] == "rcjy-investment-opportunities"


def test_an_enabled_source_without_a_name_shows_its_key():
    assert job_source_label(3, "ahda", "", True)["source_label"] == "ahda"


def test_a_job_with_no_source_row_is_labelled_with_its_id():
    assert job_source_label(99, None, None, False) == {"source_key": None, "source_label": "مصدر غير مسجل (رقم 99)"}


def test_no_label_is_ever_the_bare_word_masdar():
    for args in [(1, "furas", "فرص", True), (2, "x", None, False), (3, "x", None, True), (4, None, None, False)]:
        assert job_source_label(*args)["source_label"] != "مصدر"
