"""`python -m sharakat_runtime verify-release` — the release self-check. READ ONLY.

It never writes data, never changes settings and never sends messages. Its only writes: the result file and the
revocation files of its own self-check sessions, both in the logs folder. It prints a plain-Arabic report and exits
1 when any check fails.

Checks: (أ) commit and database revision; (ب) managed settings equal app/managed/; (ج) the three verifiers;
(د) per role and visitor, through the running server: pages open, forbidden pages refused (403), exact sidebar, no
server errors, no JavaScript errors, headless-browser checks at 1280 and 375 pixels; (هـ) number cross-checks;
(و) services, reported as information on DEV.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .config import app_environment, load
from .home import PROJECT_ROOT, layout as resolve_layout

VERIFIERS = [
    ("scripts/verify_opportunity_export.py", "تصدير الفرص (0 خلايا مختلفة)"),
    ("scripts/verify_map.py", "الخريطة (0 فشل)"),
    ("scripts/verify_dashboard_links.py", "روابط لوحات المتابعة (0 فشل)"),
]
# (path, permission needed or None for public, label)
PAGE_CHECKS = [
    ("/api/visitor/overview", None, "نظرة عامة للزائر"),
    ("/api/strategy", "strategy_view", "الاستراتيجية"),
    ("/api/admin/permissions", "permissions_manage", "صلاحيات الأدوار"),
    ("/api/executive-briefing", "exec_view", "الإحاطة التنفيذية"),
    ("/api/operations-briefing", "ops_view", "المتابعة التشغيلية"),
    ("/api/system-monitor", "system_monitor_view", "مراقبة النظام"),
]
TIMEOUT = 60
SESSION_LIFE = 300


def _request(base: str, method: str, path: str, *, cookie: tuple[str, str] | None = None, body: dict | None = None):
    """One retry when the server does not answer in time (the first request after a start can be slow)."""
    status, payload = _request_once(base, method, path, cookie=cookie, body=body)
    if status == 0:
        status, payload = _request_once(base, method, path, cookie=cookie, body=body)
    return status, payload


def _request_once(base: str, method: str, path: str, *, cookie: tuple[str, str] | None = None, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Sharakat-Client", "script")
    if cookie:
        req.add_header("Cookie", f"{cookie[0]}={cookie[1]}")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        try:
            return error.code, error.read()
        except OSError:
            return error.code, b""
    except (urllib.error.URLError, OSError):
        return 0, b""


def run(*, auto: bool = False, out=print, browser: bool = True, rehearsal: bool = False) -> dict:
    started = time.time()
    report = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "started_epoch": started,
              "started_at": True, "ok": True, "checks": [], "failures": [], "skipped": [], "sessions": [],
              "numbers": [], "visual": [], "pages": []}

    def fail(message: str) -> None:
        report["failures"].append(message)
        report["ok"] = False

    layout = resolve_layout()
    settings = load(layout)
    env = app_environment(settings)
    os.environ.update({"DATABASE_URL": env["DATABASE_URL"], "SECRET_KEY": env.get("SECRET_KEY", "")})
    os.environ["ENVIRONMENT"] = env.get("ENVIRONMENT", "local_user")

    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from app import build_info, landing, managed_settings, permissions, selfcheck
    from app.security import SESSION_COOKIE

    base = settings.ui_url.rstrip("/")
    engine = create_engine(env["DATABASE_URL"])
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

    # (أ) commit and database revision
    commit = build_info.commit_from_git(PROJECT_ROOT)
    if commit:
        report["checks"].append({"key": "commit", "ok": True, "text": f"الإصدار مسجل: {commit[:7]}"})
    else:
        fail("(أ) الإصدار غير مسجل: لا يوجد سجل git ولا ملف الإصدار")
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        heads = ScriptDirectory.from_config(Config(str(PROJECT_ROOT / "alembic.ini"))).get_heads()
        with engine.connect() as conn:
            current = [row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version"))]
        if len(heads) != 1:
            fail(f"(أ) في الكود أكثر من تحديث واحد للمخطط ({len(heads)})")
        elif current != heads:
            fail("(أ) قاعدة البيانات ليست على آخر تحديث للمخطط")
        else:
            report["checks"].append({"key": "schema", "ok": True, "text": "قاعدة البيانات على آخر تحديث للمخطط"})
    except Exception as error:  # noqa: BLE001 - a failed read is a failed check, reported plainly
        fail(f"(أ) تعذّر قراءة تحديث قاعدة البيانات: {type(error).__name__}")

    # (ب) managed settings
    with SessionLocal() as db:
        state = managed_settings.status(db)
        matrix = permissions.load_matrix(db)
    if state["matches_files"]:
        report["checks"].append({"key": "managed", "ok": True, "text": f"الإعدادات المشتركة مطابقة لملفات app/managed (بصمة {state['fingerprint']})"})
    else:
        for item in managed_settings.describe_differences(state["differences"])[:10]:
            fail("(ب) " + item.lstrip("- "))
        for problem in state["problems"]:
            fail("(ب) " + problem)

    # (ج) verifiers (read-only scripts)
    for script, label in VERIFIERS:
        path = PROJECT_ROOT / script
        if not path.is_file():
            fail(f"(ج) الفاحص غير موجود: {label}")
            continue
        completed = subprocess.run([sys.executable, str(path)], cwd=str(PROJECT_ROOT), capture_output=True,
                                   encoding="utf-8", errors="replace", timeout=900,
                                   env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if completed.returncode == 0:
            report["checks"].append({"key": script, "ok": True, "text": f"{label}: ناجح"})
        else:
            fail(f"(ج) {label}: فشل")

    # the running server's mode
    status, mode_payload = _request(base, "GET", "/api/runtime-mode")
    if status != 200:
        fail("(و) تعذّر معرفة وضع المنصة من الخادم الجاري")
        mode_payload = b"{}"
    server_mode = json.loads(mode_payload or b"{}")
    dev = not server_mode.get("published", True)

    # sessions: made in this process only, revoked at the end
    issued: list[str] = []

    def session_for(role_key: str) -> str:
        token = selfcheck.make_token(role_key, seconds=SESSION_LIFE)
        issued.append(token)
        report["sessions"].append({"role": role_key, "revoked": False})
        return token

    try:
        admin_token = session_for(permissions.ADMIN_ROLE)
        status, monitor_payload = _request(base, "GET", "/api/system-monitor", cookie=(SESSION_COOKIE, admin_token))
        if status != 200:
            fail("(و) تعذّر قراءة مراقبة النظام من الخادم الجاري")
            monitor_payload = b"{}"
        data = json.loads(monitor_payload or b"{}")

        # (د) per role and visitor, HTTP expectations from the matrix
        staff_roles = [permissions.ADMIN_ROLE] + [key for key in permissions.role_keys(matrix) if key != permissions.ADMIN_ROLE]
        # a token lives 5 minutes: each role gets its own, made right before its checks
        for role_key in staff_roles + [""]:
            token = session_for(role_key) if role_key else None
            perms, is_admin, label = _role_facts(role_key, matrix, permissions)
            cookie = (SESSION_COOKIE, token) if token else None
            for path_, permission, page_label in PAGE_CHECKS:
                allowed = permission is None or is_admin or permission in perms
                status, _body = _request(base, "GET", path_, cookie=cookie)
                if status == 0:
                    fail(f"(د) {label}: الخادم لا يستجيب ({page_label})")
                elif status >= 500:
                    fail(f"(د) {label}: خطأ في الخادم في «{page_label}»")
                elif allowed and status != 200:
                    fail(f"(د) {label}: «{page_label}» يجب أن تفتح، والرمز {status}")
                elif not allowed and status not in (401, 403):
                    fail(f"(د) {label}: «{page_label}» يجب أن تُمنع، والرمز {status}")

        # published copy: a managed write is still refused with 403 (the editors are hidden, the server still refuses).
        # No session cookie: a release-check session may only read (selfcheck middleware), and assert_writable runs first.
        if server_mode.get("published"):
            _managed_writes_refused(report, fail, base, None)

        # headless-browser checks per role and visitor at 1280 and 375 pixels
        if browser:
            _browser_pass(report, fail, base, SESSION_COOKIE, session_for, staff_roles, matrix, landing, permissions,
                          published=bool(server_mode.get("published")))
        else:
            report["skipped"].append("(د) المتصفح: أوقف هذا الفحص الخيار --no-browser")

        # (هـ) numbers
        _number_checks(report, fail, base, session_for(permissions.ADMIN_ROLE), SESSION_COOKIE)

        # (و) services
        cards = data.get("cards") or {}
        tasks_running = (cards.get("tasks") or {}).get("running")
        backup_when = (cards.get("backup") or {}).get("when")
        if dev or rehearsal:
            where = "على نسخة التطوير" if dev else "في التجربة المحلية"
            report["skipped"].extend([f"(و) العامل: غير مفعّل {where} (معلومة لا فشل)",
                                      f"(و) المجدول: غير مفعّل {where} (معلومة لا فشل)",
                                      f"(و) النسخة الاحتياطية: معلومة فقط {where}"])
        else:
            if tasks_running is not True:
                fail("(و) المجدول لا يعمل")
            if backup_when in (None, "لا توجد نسخة مسجلة"):
                fail("(و) لا توجد نسخة احتياطية مسجلة")
            report["checks"].append({"key": "services", "ok": True, "text": "الخدمات: تم الفحص"})
    finally:
        # single-use: every session of this run is revoked, whatever happened above
        for token in issued:
            selfcheck.revoke(token)
        for item in report["sessions"]:
            item["revoked"] = True

    report["mode"] = server_mode.get("mode", "غير معروف")
    report["managed_fingerprint"] = state["fingerprint"]
    report["server_fingerprint"] = (data.get("managed") or {}).get("fingerprint", "غير معروف") if "data" in dir() else "غير معروف"
    report["auto"] = auto
    report["ran_seconds"] = round(time.time() - started, 1)
    write_result(report)
    _print(report, out)
    return report


def _role_facts(role_key: str, matrix: dict, permissions) -> tuple[set, bool, str]:
    if not role_key:
        return set(), False, "زائر"
    perms = set(permissions.role_permissions(role_key, matrix))
    return perms, role_key == permissions.ADMIN_ROLE, matrix["roles"].get(role_key, {}).get("label", role_key)


# The managed writes the published copy must refuse with 403 and the plain message (managed_settings.READ_ONLY_MESSAGE).
MANAGED_WRITES = [("PUT", "/api/admin/permissions", {}), ("PUT", "/api/admin/role-themes", {}),
                  ("PUT", "/api/strategy/content", {})]


def _managed_writes_refused(report, fail, base, cookie) -> None:
    from app import managed_settings
    refused, problems = [], []
    for method, path, body in MANAGED_WRITES:
        status, payload = _request(base, method, path, cookie=cookie, body=body)
        detail = (json.loads(payload or b"{}").get("detail") if status == 403 else None)
        if status == 403 and detail == managed_settings.READ_ONLY_MESSAGE:
            refused.append(path)
        else:
            problems.append(f"{path} أعاد {status}")
    for item in problems:
        fail(f"(ي) الكتابة في النسخة المنشورة يجب أن تُرفض بـ403: {item}")
    if not problems:
        report["checks"].append({"key": "managed-writes", "ok": True,
                                 "text": "النسخة المنشورة ترفض كتابة الإعدادات المشتركة بـ403: " + "، ".join(refused)})


def _browser_pass(report, fail, base, cookie_name, session_for, staff_roles, matrix, landing, permissions, *, published) -> None:
    from . import browser_check
    chrome = browser_check.find_chrome()
    if not chrome:
        report["skipped"].append("(د) المتصفح بدون واجهة: لم يُعثر على Chrome على هذا الحاسوب (CHROME_PATH)")
        return
    profile = Path(tempfile.mkdtemp(prefix="rasd_verify_browser_"))
    browser = None
    try:
        browser = browser_check.Browser(chrome, profile)
        for role_key in staff_roles + [""]:
            token = session_for(role_key) if role_key else None
            perms, is_admin, label = _role_facts(role_key, matrix, permissions)
            expected = {page["label"] for page in landing.visible_pages(perms, is_admin)}
            pages = [dict(page) for page in landing.PAGES if page["built"]]
            result = browser_check.check_role(browser, base, cookie_name, token, pages, expected, published=published)
            for problem in result["problems"]:
                fail(f"(د) {label}: {problem}")
            if result["sidebar_ok"] is False:
                fail(f"(د) {label}: القائمة الجانبية لا تطابق صلاحياته (تظهر {', '.join(sorted(result['sidebar'])) or 'لا شيء'}؛ المتوقع {', '.join(sorted(expected)) or 'لا شيء'})")
            for item in result["visual"]:
                report["visual"].append(f"{label}: {item}")
                fail(f"(ز) {label}: {item}")
            report["pages"].append({"role": label, "browser_pages": result["pages_opened"],
                                    "sidebar": sorted(result["sidebar"]), "sidebar_ok": result["sidebar_ok"]})
        # managed editors: locked in the published copy, open in authoring (same check, opposite expectation)
        lock_problems, lock_passed = browser_check.check_editor_locks(browser, base, cookie_name, session_for("admin"), published)
        for item in lock_problems:
            fail(f"(ط) {item}")
        mode_text = "مقفلة في النسخة المنشورة" if published else "ظاهرة في نسخة التطوير"
        report["editor_locks"] = {"published": published, "passed": lock_passed, "problems": lock_problems}
        if lock_passed and not lock_problems:
            report["checks"].append({"key": "editor-locks", "ok": True,
                                     "text": f"المحررات {mode_text}: " + "، ".join(lock_passed)})
        report["checks"].append({"key": "browser", "ok": True,
                                 "text": "المتصفح: فُتحت صفحات كل دور والزائر بعرض 1280 و375 بكسل"})
    except Exception as error:  # noqa: BLE001 - reported as a failed check with the reason
        fail(f"(د) تعذّر تشغيل فحص المتصفح: {type(error).__name__}")
    finally:
        if browser:
            browser.close()
        shutil.rmtree(profile, ignore_errors=True)


def _number_checks(report, fail, base, token, cookie_name) -> None:
    status, payload = _request(base, "GET", "/api/strategy", cookie=(cookie_name, token))
    if status == 200:
        counts = (json.loads(payload).get("counts") or {})
        total = counts.get("available_total")
        ahda = (counts.get("ahda") or {}).get("sum")
        alahsa = (counts.get("alahsa") or {}).get("sum")
        if None in (total, ahda, alahsa):
            fail("(هـ) الاستراتيجية: لا يمكن قراءة المجاميع")
        elif ahda == total and alahsa == total:
            report["numbers"].append(f"الاستراتيجية: مجموع كل بيت = المتاح ({total})")
        else:
            fail(f"(هـ) الاستراتيجية: مجموع البيتين ({ahda} و{alahsa}) لا يساوي المتاح ({total})")
    else:
        fail(f"(هـ) تعذّر قراءة الاستراتيجية للمقارنة (الرمز {status})")
    status, overview = _request(base, "GET", "/api/visitor/overview")
    status2, listing = _request(base, "GET", "/api/opportunities?limit=1", cookie=(cookie_name, token))
    if status == 200 and status2 == 200:
        available = json.loads(overview).get("available")
        total = json.loads(listing).get("total")
        if available == total:
            report["numbers"].append(f"الفرص المتاحة: البطاقة = القائمة ({available})")
        else:
            fail(f"(هـ) الفرص المتاحة: البطاقة {available} والقائمة {total}")
    else:
        fail("(هـ) تعذّر قراءة بطاقة الفرص أو قائمتها للمقارنة")


def write_result(report: dict) -> None:
    from app.release_check import write_state
    report.setdefault("status", "done")
    report["finished_epoch"] = time.time()
    write_state(report)


def _print(report: dict, out) -> None:
    out(f"فحص النشر: {'ناجح' if report['ok'] else 'فشل في ' + str(len(report['failures'])) + ' بند'}")
    out(f"وقت الفحص: {report['at']}   الوضع: {report.get('mode')}   بصمة الإعدادات: {report.get('managed_fingerprint')}")
    for item in report["checks"]:
        out(f"  ✓ {item['text']}")
    for item in report["numbers"]:
        out(f"  ✓ {item}")
    for item in report["failures"]:
        out(f"  ✗ {item}")
    for item in report["skipped"]:
        out(f"  • {item}")


def main_auto() -> int:
    return 0 if run(auto=True)["ok"] else 1
