"""In-app dialogs replace the browser's confirm, prompt and alert (app/static/app-dialog.js); the narrow top bar
truncates the account name and hides the long update notice; the investor workspace keeps the 14 px type floor.
These are wiring checks on the shipped static files. The behaviour (Esc, Enter, focus) was checked in the browser."""
from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
DIALOG_JS = (STATIC / "app-dialog.js").read_text(encoding="utf-8")
APP_JS = (STATIC / "app.js").read_text(encoding="utf-8")
INVESTOR_JS = (STATIC / "investor.js").read_text(encoding="utf-8")
ADMIN_JS = (STATIC / "investor-admin.js").read_text(encoding="utf-8")
INDEX = (STATIC / "index.html").read_text(encoding="utf-8")
THEME = (STATIC / "ui-theme.css").read_text(encoding="utf-8")
INVESTOR_CSS = (STATIC / "investor.css").read_text(encoding="utf-8")

NATIVE_CALL = re.compile(r"(?<![\w$.])(?:window\.)?(confirm|prompt|alert)\(")


# ---------------------------------------------------------------- the dialog module
def test_the_dialog_module_defines_confirm_prompt_and_alert_on_window():
    for name in ("appConfirm", "appPrompt", "appAlert"):
        assert f"global.{name} = " in DIALOG_JS, name


def test_the_dialog_uses_a_native_modal_so_the_page_behind_is_inert():
    assert "showModal()" in DIALOG_JS
    assert "dialog.addEventListener(\"cancel\", onCancel)" in DIALOG_JS      # Esc cancels
    assert "event.preventDefault(); finish(cancelValue)" in DIALOG_JS


def test_the_dialog_keeps_focus_inside_and_returns_it_to_the_opener():
    assert 'if (event.key !== "Tab") return;' in DIALOG_JS                  # Tab is handled inside the dialog
    assert "returnFocus.focus()" in DIALOG_JS
    assert "const returnFocus = document.activeElement;" in DIALOG_JS


def test_the_safe_default_focus_is_cancel_for_confirmations():
    assert "(isPrompt ? input : isAlert ? ok : cancel).focus();" in DIALOG_JS


def test_enter_in_the_prompt_confirms_and_prompt_cancel_returns_null():
    assert 'if (event.key === "Enter")' in DIALOG_JS
    assert "const cancelValue = isPrompt ? null : isAlert ? undefined : false;" in DIALOG_JS


def test_dialogs_wait_in_a_queue_so_only_one_is_open_at_a_time():
    assert "queue.push" in DIALOG_JS and "if (busy || !queue.length) return;" in DIALOG_JS


def test_the_dialog_is_loaded_before_the_scripts_that_use_it():
    dialog_at = INDEX.index("app-dialog.js")
    for name in ("app.js", "investor.js", "investor-admin.js"):
        assert dialog_at < INDEX.index(f"/static/{name}"), name


# ---------------------------------------------------------------- every native call is replaced
def test_no_script_calls_the_native_confirm_prompt_or_alert():
    offenders = []
    for path in STATIC.glob("*.js"):
        if path.name == "app-dialog.js":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if NATIVE_CALL.search(line):
                offenders.append(f"{path.name}:{number}")
    assert not offenders, offenders


def test_the_approve_reject_and_bulk_reject_flows_use_the_in_app_confirm():
    decide = ADMIN_JS[ADMIN_JS.index("async function decidePending"):ADMIN_JS.index("async function rejectSelected")]
    assert "await appConfirm(question)" in decide
    bulk = ADMIN_JS[ADMIN_JS.index("async function rejectSelected"):ADMIN_JS.index("async function rejectSelected") + 900]
    assert "await appConfirm(`رفض ${ids.length} طلب؟" in bulk


def test_every_in_app_confirm_sits_in_an_async_handler():
    # `await` outside an async function is a syntax error that breaks the whole script at page load. A heuristic check:
    # the enclosing handler header lies within the 2000 characters before each await and carries the `async` keyword.
    # The shipped scripts were also parsed in the browser (no SyntaxError on load).
    for name, text in (("app.js", APP_JS), ("investor.js", INVESTOR_JS), ("investor-admin.js", ADMIN_JS)):
        for match in re.finditer(r"await (appConfirm|appPrompt)\(", text):
            head = text[max(0, match.start() - 2000):match.start()]
            assert "async" in head, (name, text[match.start():match.start() + 60])
    assert "async async" not in APP_JS + INVESTOR_JS + ADMIN_JS


# ---------------------------------------------------------------- narrow top bar (375 px and 414 px)
def test_the_full_account_name_is_a_tooltip_and_the_label_truncates_on_narrow_screens():
    assert '$("userLabel").title = fullName' in APP_JS
    media = THEME[THEME.index("@media (max-width: 680px) {\n  .topbar"):]
    assert "#userLabel { display: inline-block; min-width: 0; max-width: 96px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;" in media


def test_the_update_notice_becomes_the_dot_on_narrow_screens_with_the_full_text_as_tooltip():
    assert "setTopbarUpdateTooltip(text)" in APP_JS
    media = THEME[THEME.index("@media (max-width: 680px) {\n  .topbar"):]
    assert "#topbarUpdateLabel { position: absolute; width: 1px; height: 1px; overflow: hidden;" in media
    assert "#staleSourceNote { display: none !important; }" in media


def test_the_page_crumb_stays_on_one_line_on_narrow_screens():
    media = THEME[THEME.index("@media (max-width: 680px) {\n  .topbar"):]
    assert "#pageCrumb" in media and "text-overflow: ellipsis; white-space: nowrap;" in media


# ---------------------------------------------------------------- the 14 px type floor in the investor workspace
def _px(value: str, unit: str) -> float:
    return float(value) * (16 if unit == "rem" else 1)


def test_no_font_size_in_the_investor_stylesheet_is_below_the_14px_caption_floor():
    below = []
    for match in re.finditer(r"font-size:\s*(\d*\.?\d+)(rem|px)", INVESTOR_CSS):
        if _px(match.group(1), match.group(2)) < 14:
            below.append(match.group(0))
    assert not below, below


def test_the_investor_shell_buttons_use_the_caption_size_floor():
    assert re.search(r"\.investor-shell \.button[^{]*\{\s*font-size:\s*var\(--fs-caption\)", INVESTOR_CSS)
