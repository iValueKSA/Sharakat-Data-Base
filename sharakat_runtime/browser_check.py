"""Headless-browser checks for verify-release (read only; standard library only, nothing is installed or downloaded).

Chrome is started headless with a temporary profile folder and a remote-debugging port on 127.0.0.1. The release check
signs the browser in only through a self-check cookie (sharakat_runtime/verify_release.py creates it in-process). Each role
opens every page it may see; the checks record JavaScript errors, server errors (5xx), the sidebar, font sizes below 14px,
horizontal overflow and bars that do not fill from the right, at 1280 and 375 pixels.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import time
import urllib.request
from pathlib import Path

CHROME_DEFAULT = "C:/Program Files/Google/Chrome/Application/chrome.exe"
SIZES = {"desktop": (1280, 800), "mobile": (375, 812)}
# Owner decision (2026-12-22): this sentence appears on no page, in any mode, for any role.
FORBIDDEN_SENTENCE = "يتم التعديل من نسخة التطوير"
# A published page: no empty box and no empty space at the top of the main area (checked at both sizes).
EMPTY_BOX_JS = """(() => {
  const issues = [];
  const visible = el => { const s = getComputedStyle(el); return s.display !== 'none' && s.visibility !== 'hidden' && el.getClientRects().length > 0; };
  const main = document.querySelector('main.main-area') || document.querySelector('main');
  if (main) {
    const first = Array.from(main.children).find(el => visible(el) && el.offsetHeight > 0);
    if (first && first.innerText.trim() === '' && !first.querySelector('svg, img, canvas, input, select, textarea, button')) issues.push('فراغ في أعلى الصفحة');
  }
  const boxes = document.querySelectorAll('section, article, details, .panel, .vo-block, .card, .st-editor');
  let empty = 0; const names = [];
  boxes.forEach(box => {
    if (!visible(box) || box.offsetHeight === 0) return;
    if (box.innerText.trim() !== '') return;
    if (box.querySelector('svg, img, canvas, input, select, textarea, button, table')) return;
    empty++;
    if (names.length < 3) names.push(box.tagName.toLowerCase() + (box.id ? '#' + box.id : '') + (box.className && typeof box.className === 'string' ? '.' + box.className.trim().split(/\\s+/).join('.') : ''));
  });
  if (empty) issues.push('مربع فارغ: ' + empty + ' (' + names.join(' ؛ ') + ')');
  return issues;
})()"""

SETTLE_SECONDS = 1.6          # time for the page's own requests after the load event
IGNORED_RESOURCE_STATUS = ("status of 401", "status of 403", "status of 404")   # forbidden or missing: expected by design


def find_chrome() -> str | None:
    candidates = [os.environ.get("CHROME_PATH"), CHROME_DEFAULT, shutil.which("chrome"), shutil.which("google-chrome")]
    for path in candidates:
        if path and Path(path).is_file():
            return str(path)
    return None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Socket:
    """A minimal WebSocket client (RFC 6455): text frames, masked sends, fragments and pings."""

    def __init__(self, url: str):
        rest = url.split("://", 1)[1]
        host_port, path = rest.split("/", 1)
        host, port = host_port.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        request = (f"GET /{path} HTTP/1.1\r\nHost: {host_port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(request.encode("ascii"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1)
            if not chunk:
                raise ConnectionError("browser closed the connection during the handshake")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("the browser refused the debugging connection")

    def send_text(self, text: str) -> None:
        data = text.encode("utf-8")
        header = bytearray([0x81])
        length = len(data)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = secrets.token_bytes(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + mask + masked)

    def _recv_exact(self, count: int) -> bytes:
        buffer = b""
        while len(buffer) < count:
            chunk = self.sock.recv(count - len(buffer))
            if not chunk:
                raise ConnectionError("browser closed the connection")
            buffer += chunk
        return buffer

    def recv_text(self) -> str:
        message = b""
        while True:
            first, second = self._recv_exact(2)
            fin, opcode = first & 0x80, first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._recv_exact(8))[0]
            payload = self._recv_exact(length) if length else b""
            if opcode == 0x9:   # ping: answer with a masked pong
                mask = secrets.token_bytes(4)
                self.sock.sendall(bytes([0x8A, 0x80 | len(payload)]) + mask +
                                  bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
                continue
            if opcode == 0x8:
                raise ConnectionError("browser closed the connection")
            message += payload
            if fin:
                return message.decode("utf-8", errors="replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Browser:
    """One headless Chrome page. A reader thread takes every message: answers go to their call, events to a list."""

    def __init__(self, chrome: str, profile: Path):
        import threading
        self.port = _free_port()
        self.process = subprocess.Popen(
            [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
             f"--remote-debugging-port={self.port}", "--remote-debugging-address=127.0.0.1",
             f"--user-data-dir={profile}", "--window-size=1280,800", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.ws = _Socket(self._page_target())
        self.next_id = 0
        self.lock = threading.Condition()
        self.answers: dict[int, dict] = {}
        self.events: list[dict] = []
        self.closed = False
        self.reader = threading.Thread(target=self._read_loop, daemon=True)
        self.reader.start()
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.call("Log.enable")
        self.call("Network.enable")

    def _read_loop(self) -> None:
        try:
            while True:
                message = json.loads(self.ws.recv_text())
                with self.lock:
                    if "id" in message:
                        self.answers[message["id"]] = message
                    elif "method" in message:
                        self.events.append(message)
                    self.lock.notify_all()
        except (OSError, ValueError, ConnectionError):
            with self.lock:
                self.closed = True
                self.lock.notify_all()

    def _page_target(self) -> str:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=5) as response:
                    targets = json.loads(response.read().decode("utf-8"))
                for target in targets:
                    if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                        return target["webSocketDebuggerUrl"]
            except (OSError, ValueError):
                pass
            time.sleep(0.5)
        raise RuntimeError("the headless browser did not open a page")

    def call(self, method: str, params: dict | None = None, timeout: float = 60) -> dict:
        with self.lock:
            self.next_id += 1
            request_id = self.next_id
        self.ws.send_text(json.dumps({"id": request_id, "method": method, "params": params or {}}))
        deadline = time.monotonic() + timeout
        with self.lock:
            while request_id not in self.answers:
                if self.closed or time.monotonic() > deadline:
                    raise TimeoutError(method)
                self.lock.wait(0.2)
            message = self.answers.pop(request_id)
        if "error" in message:
            raise RuntimeError(f"{method}: {message['error'].get('message', 'error')}")
        return message.get("result", {})

    def drain(self) -> list[dict]:
        with self.lock:
            events, self.events = self.events, []
        return events

    def evaluate(self, expression: str):
        result = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
        return result.get("result", {}).get("value")

    def close(self) -> None:
        try:
            self.ws.close()
            self.process.kill()
        except OSError:
            pass


def _console_problems(events: list[dict]) -> list[str]:
    problems = []
    for event in events:
        method, params = event.get("method"), event.get("params", {})
        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails", {})
            problems.append("خطأ في الجافاسكربت: " + str(details.get("text") or "")[:120])
        elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
            problems.append("رسالة خطأ في وحدة التحكم")
        elif method == "Log.entryAdded" and params.get("entry", {}).get("level") == "error":
            text = str(params["entry"].get("text", ""))
            if not any(marker in text for marker in IGNORED_RESOURCE_STATUS):
                problems.append("خطأ في الصفحة: " + text[:120])
    return problems


def _server_errors(events: list[dict]) -> list[str]:
    out = []
    for event in events:
        if event.get("method") == "Network.responseReceived":
            status = event.get("params", {}).get("response", {}).get("status", 0)
            if status >= 500:
                out.append(f"خطأ في الخادم ({status})")
    return out


SIDEBAR_JS = ("Array.from(document.querySelectorAll('nav button')).filter(b => b.offsetParent !== null)"
              ".map(b => (b.innerText || '').split('\\n')[0].trim()).filter(Boolean)")
VISUAL_JS = """(() => {
  const issues = [];
  const doc = document.documentElement;
  if (doc.scrollWidth > window.innerWidth + 1) issues.push('تمرير أفقي غير مقصود');
  let small = 0;
  document.querySelectorAll('body *').forEach(el => {
    const own = Array.from(el.childNodes).filter(n => n.nodeType === 3 && n.textContent.trim()).length;
    if (!own) return;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return;
    if (parseFloat(style.fontSize) < 14) small++;
  });
  if (small) issues.push('نص أصغر من 14 بكسل: ' + small);
  let bars = 0, leftBars = 0;
  document.querySelectorAll('.rtl-bar').forEach(bar => {
    const fill = bar.querySelector('.rtl-bar-fill');
    if (!fill) return;
    bars++;
    const b = bar.getBoundingClientRect(), f = fill.getBoundingClientRect();
    if (f.width > 0 && Math.abs(f.right - b.right) > 2) leftBars++;
  });
  if (leftBars) issues.push('شريط لا يمتلئ من اليمين: ' + leftBars);
  return {issues, bars, text: (document.body.innerText || '').length};
})()"""


def open_page(browser: Browser, url: str, size: tuple[int, int] | None = None) -> None:
    if size:
        browser.call("Emulation.setDeviceMetricsOverride", {"width": size[0], "height": size[1],
                                                            "deviceScaleFactor": 1, "mobile": size[0] < 500})
    browser.drain()
    browser.call("Page.navigate", {"url": url})
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        ready = browser.evaluate("document.readyState")
        if ready == "complete":
            break
        time.sleep(0.3)
    time.sleep(SETTLE_SECONDS)


def sentence_on_page(browser: Browser) -> bool:
    return bool(browser.evaluate("document.body.innerText.includes(" + json.dumps(FORBIDDEN_SENTENCE) + ")"))


def check_role(browser: Browser, base: str, cookie_name: str, token: str | None, pages: list[dict],
               expected_sidebar: set[str], *, sizes=("desktop", "mobile"), published: bool = False) -> dict:
    """Opens every page the role may see, at both sizes. Returns problems and the rendered sidebar."""
    result = {"pages_opened": 0, "problems": [], "sidebar": set(), "sidebar_ok": None, "visual": []}
    browser.call("Network.clearBrowserCookies")
    if token:
        browser.call("Network.setCookie", {"name": cookie_name, "value": token, "url": base, "path": "/",
                                           "httpOnly": True, "sameSite": "Lax"})
    open_page(browser, base + "/", SIZES["desktop"])
    rendered = set(browser.evaluate(SIDEBAR_JS) or [])
    labels_all = {page["label"] for page in pages}
    result["sidebar"] = rendered & labels_all
    result["sidebar_ok"] = result["sidebar"] == expected_sidebar
    events = browser.drain()
    result["problems"].extend(_console_problems(events) + _server_errors(events))
    for page in pages:
        for name in sizes:
            open_page(browser, f"{base}/?view={page['key']}", SIZES[name])
            events = browser.drain()
            text_problems = _console_problems(events) + _server_errors(events)
            visual = browser.evaluate(VISUAL_JS) or {}
            if text_problems:
                result["problems"].extend(f"{page['label']} ({name}): {item}" for item in text_problems)
            for issue in visual.get("issues", []):
                result["visual"].append(f"{page['label']} ({name}): {issue}")
            if sentence_on_page(browser):
                result["problems"].append(f"{page['label']} ({name}): الجملة «{FORBIDDEN_SENTENCE}» ظاهرة")
            if published:
                for issue in browser.evaluate(EMPTY_BOX_JS) or []:
                    result["visual"].append(f"{page['label']} ({name}): {issue}")
            if name == "desktop":
                result["pages_opened"] += 1
    return result


# ---------------------------------------------------------------- managed editors: locked (published) or open (authoring)

EDITOR_CHECKS = [
    ("الاستراتيجية", "/?view=strategy&tab=alahsa", "#strategyEditor"),
    ("لماذا الأحساء؟", "/?view=overview", ".vo-why-staff"),
    ("الصلاحيات", "/?view=admin&tab=permissions", "#permissionsPanel"),
    ("مظهر الأدوار", "/?view=admin&tab=role-themes", "#roleThemesPanel"),
]
_EDITOR_JS = """(() => {
  const SEL = __SEL__;
  const scope = document.querySelector(SEL);
  if (!scope) return { found: false, content: 0 };
  if (scope.tagName === 'DETAILS') scope.open = true;   // the strategy editor is a closed <details>: open it to look
  const shown = el => { let p = el; while (p) { const s = getComputedStyle(p);
      if (s.display === 'none' || s.visibility === 'hidden') return false; p = p.parentElement; }
    return el.getClientRects().length > 0; };
  const SAVE = /حفظ|استرجاع|استعادة|إضافة|حذف|إزالة|↑|↓/;
  const buttons = Array.from(scope.querySelectorAll('button')).filter(b => shown(b));
  const fields = Array.from(scope.querySelectorAll('input, select, textarea')).filter(f => f.type !== 'hidden' && shown(f));
  const saveButtons = buttons.filter(b => SAVE.test((b.innerText || '') + ' ' + (b.getAttribute('aria-label') || '')));
  return { found: true, content: scope.querySelectorAll('*').length,
           saveButtons: saveButtons.length, buttons: buttons.length,
           fields: fields.length, enabledFields: fields.filter(f => !f.disabled).length,
           sentence: document.body.innerText.includes(__SENTENCE__),
           published: document.body.classList.contains('managed-published') };
})()"""


def editor_result(browser, base: str, cookie_name: str, token: str, path: str, selector: str) -> dict:
    browser.call("Network.clearBrowserCookies")
    browser.call("Network.setCookie", {"name": cookie_name, "value": token, "url": base, "path": "/",
                                       "httpOnly": True, "sameSite": "Lax"})
    open_page(browser, base + path, SIZES["desktop"])
    expression = _EDITOR_JS.replace("__SEL__", json.dumps(selector)).replace("__SENTENCE__", json.dumps(FORBIDDEN_SENTENCE))
    result = {}
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:          # the editor fills in after the page's own requests
        result = browser.evaluate(expression) or {}
        if result.get("found") and result.get("content", 0) > 30:
            break
        time.sleep(0.5)
    return result


def editor_problems(result: dict, published: bool) -> list[str]:
    if not result or not result.get("found"):
        return ["المحرر لم يظهر على الصفحة"]
    problems = []
    if published:
        if not result.get("published"):
            problems.append("الصفحة لا تعرف أنها النسخة المنشورة")
        if result.get("saveButtons"):
            problems.append(f"أزرار حفظ أو استرجاع أو إضافة أو حذف ظاهرة: {result['saveButtons']}")
        if result.get("enabledFields"):
            problems.append(f"حقول قابلة للتعديل: {result['enabledFields']}")
    if result.get("sentence"):
        problems.append(f"الجملة «{FORBIDDEN_SENTENCE}» ظاهرة")
    if not published:
        if result.get("published"):
            problems.append("الصفحة تظهر كنسخة منشورة داخل نسخة التطوير")
        if not result.get("saveButtons"):
            problems.append("أزرار التعديل غير ظاهرة في نسخة التطوير")
        if not result.get("enabledFields"):
            problems.append("لا توجد حقول قابلة للتعديل في نسخة التطوير")
    return problems


def check_editor_locks(browser, base: str, cookie_name: str, admin_token: str, published: bool) -> tuple[list[str], list[str]]:
    """Returns (problems, lines that passed). Same check in both modes; the expectation differs."""
    problems, passed = [], []
    for label, path, selector in EDITOR_CHECKS:
        result = editor_result(browser, base, cookie_name, admin_token, path, selector)
        found = editor_problems(result, published)
        problems.extend(f"{label}: {item}" for item in found)
        if not found:
            passed.append(label)
    return problems, passed
