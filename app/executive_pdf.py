"""Interactive investment-dashboard PDF (overview button). Server-side print template rendered by headless Chrome.

Every number comes from app/executive_summary.summarize (the same function as GET /api/executive).
Navigation is by links that work in any PDF viewer: internal links to named destinations (#anchors) and
external links to the official opportunity page and booklet. No PDF forms and no PDF JavaScript.

Hardening for the server: one render at a time (a thread lock plus a lock file shared by processes), a hard
timeout on the Chrome render, no network access for the render, a cache keyed by the last-update timestamp,
temporary files removed after each render, and a dated filename.

Known limitation (Ctrl+F): Chrome writes Arabic as shaped glyphs in visual order, so the PDF text layer holds
presentation forms (U+FB50-U+FEFF) reversed per word. A viewer search for an Arabic word such as "السياحة" finds
nothing, while Latin text, digits, reference numbers and URLs are searchable. Tested with 11 fonts (Tahoma, Arial,
Segoe UI, Calibri, Sakkal Majalla, Traditional Arabic, Simplified Arabic, Dubai, Times New Roman, Sitka Text and
the Ahda Text webfont used as a test only): every font gives the same result, so no font change was made.
"""
from __future__ import annotations

import hashlib
import concurrent.futures
import html as _html
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from datetime import date
from pathlib import Path

from .arabic_count import counted
from .executive_summary import PRIORITY, summarize
from .opportunity_kind import KIND_LABELS

STATIC = Path(__file__).resolve().parent / "static"
TEMPLATE_VERSION = "pdf-template-3"
RENDER_TIMEOUT_SECONDS = 60
LOCK_WAIT_SECONDS = 5
STALE_LOCK_SECONDS = 180
REQUEST_BUDGET_SECONDS = 90      # the whole export request: data, lock wait and render
GATHER_TIMEOUT_SECONDS = 30      # building the document from the database
CHROME_CANDIDATES = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
]
LINUX_CANDIDATES = ["google-chrome", "chromium", "chromium-browser", "chrome"]
SECTION_IDS = {"السياحة": "sector-tourism", "الخدمات اللوجستية": "sector-logistics",
               "الزراعة": "sector-agriculture", "الثقافة": "sector-culture"}
PALETTES = {"a"}   # the Depth-based teal is the only palette (owner decision)
DEFAULT_PALETTE = "a"


class ChromeUnavailable(RuntimeError):
    pass


class RenderTimeout(RuntimeError):
    pass


class DataTimeout(RuntimeError):
    """Building the document from the database took longer than GATHER_TIMEOUT_SECONDS."""


class RenderBusy(RuntimeError):
    pass


def _e(value) -> str:
    return _html.escape(str(value if value is not None else ""), quote=True)


def _num(value) -> str:
    return f"{int(value):,}"


def _pct(value) -> str:
    return f"{float(value):.1f}%"


def share_pct(count, total):
    return round(count / total * 100, 1) if total else 0.0


def chrome_path() -> str | None:
    env = os.environ.get("CHROME_PATH")
    if env and Path(env).exists():
        return env
    for candidate in CHROME_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    for name in LINUX_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


# ---------------------------------------------------------------- navigation and tables
NAV_ITEMS = [("اللوحة", "dashboard"), ("السياحة", "sector-tourism"), ("الخدمات اللوجستية", "sector-logistics"),
             ("الزراعة", "sector-agriculture"), ("الثقافة", "sector-culture"),
             ("تنتهي خلال 30 يوماً", "closing-30"), ("الكراسات", "booklets"), ("الفرص الترويجية", "open")]


def nav_strip(current: str | None) -> str:
    """One line of internal links; the current section is highlighted and not a link."""
    items = []
    for label, target in NAV_ITEMS:
        if target == current:
            items.append(f'<span class="nav-current" aria-current="true">{_e(label)}</span>')
        else:
            items.append(f'<a class="nav-link" href="#{target}">{_e(label)}</a>')
    return f'<nav class="nav-strip" aria-label="التنقل">{"".join(items)}</nav>'


def _table(rows, *, show_kind=True, prefix="", current=None, show_price=False) -> str:
    if not rows:
        return f'{nav_strip(current)}<p class="empty">لا توجد فرص ضمن هذا القسم.</p>'
    body = []
    for r in rows:
        title = _e(r["title"])
        if r.get("url"):
            title_html = f'<a class="ext" href="{_e(r["url"])}">{title}</a>'
        else:
            title_html = title
        deadline = _e(r["deadline"]) if r["deadline"] else "الموعد غير محدد"
        booklet = (f'<a class="ext" href="{_e(r["booklet"])}">عرض الكراسة</a>' if r.get("booklet")
                   else '<span class="muted">غير منشورة</span>')
        kind = f"<td>{_e(r['kind'])}</td>" if show_kind else ""
        price = f"<td>{_e(r.get('booklet_price') or '—')}</td>" if show_price else ""
        body.append(f'<tr id="{prefix}opp-{r["id"]}"><td class="t-title"><span>{title_html}</span></td>'
                    f'<td>{_e(r["owner"])}</td>{kind}<td>{deadline}</td><td>{_e(r.get("reference") or "—")}</td>'
                    f'<td>{booklet}</td>{price}</tr>')
    head_kind = "<th>نوع الفرصة</th>" if show_kind else ""
    widths = [38, 17, 8, 13, 14, 10] if show_kind else [44, 20, 14, 13, 9]
    if show_price:
        widths = [36, 16, 13, 11, 8, 16]
    cols = "".join(f'<col style="width:{w}%">' for w in widths)
    # The navigation strip is the first row of the table head, so it repeats on every page the table continues to.
    return ('<table class="opps"><colgroup>' + cols + '</colgroup><thead>'
            f'<tr class="nav-row"><th colspan="{len(widths)}">{nav_strip(current)}</th></tr>'
            '<tr><th>عنوان الفرصة</th><th>الجهة المالكة</th>'
            f'{head_kind}<th>آخر موعد للتقديم</th><th>الرقم المرجعي</th><th>الكراسة</th>{"<th>قيمة الكراسة</th>" if show_price else ""}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table>')


# ---------------------------------------------------------------- page 1
def _header(meta, logo) -> str:
    return (f'<header class="band head"><div class="logo">{logo}</div>'
            f'<div class="titles"><h1>لوحة الفرص الاستثمارية</h1>'
            f'<p>محافظة الأحساء · من المصادر الرسمية</p></div>'
            f'<div class="updated">آخر تحديث: {_e(meta["last_update"])}</div></header>')


def _hero(s) -> str:
    total = s["total"]
    tender, opened = s["kinds"]["tender"], s["kinds"]["open"]
    split = tender + opened or 1
    # Exact shares; the small segment is at least 4% of the track, taken from the large one (never added on top).
    open_pct = max(4.0, opened / split * 100) if opened else 0.0
    tender_pct = 100.0 - open_pct
    return (f'<section class="band hero"><div class="hero-num"><b>{_num(total)}</b>'
            f'<span>فرصة استثمارية متاحة</span></div>'
            f'<div class="split-wrap"><div class="split" role="img" aria-label="منافسات {_num(tender)} وفرص ترويجية {_num(opened)}">'
            f'<span class="seg-tender" style="width:{tender_pct:.2f}%"></span>'
            f'<a class="seg-open clickable" href="#open" style="width:{open_pct:.2f}%" aria-label="فرصة ترويجية {_num(opened)}">'
            f'<i class="arrow" aria-hidden="true">←</i></a></div>'
            f'<div class="split-legend"><span>منافسات: <b>{_num(tender)}</b></span>'
            f'<a class="legend-link" href="#open">فرصة ترويجية: <b>{_num(opened)}</b> · اضغط للتفاصيل</a></div></div></section>')


def _kpi(label, value, sub, *, href=None, tone="depth", small=False) -> str:
    cls = f"card kpi tone-{tone}" + (" small" if small else "")
    if href:
        return (f'<a class="{cls} clickable" href="{href}"><span class="kpi-label">{label}</span>'
                f'<span class="kpi-value">{value}</span><span class="kpi-sub">{sub}</span>'
                f'<span class="hint"><i class="arrow" aria-hidden="true">←</i> اضغط للتفاصيل</span></a>')
    return (f'<div class="{cls}"><span class="kpi-label">{label}</span>'
            f'<span class="kpi-value">{value}</span><span class="kpi-sub">{sub}</span></div>')


def _kpis(s) -> str:
    closing = s["nearest"][0]["deadline"] if s["nearest"] else "لا توجد مواعيد قادمة"
    top = s["top_owner"]
    return ('<section class="kpis">'
            + _kpi("تنتهي خلال 30 يوماً", _num(s["closing_30"]), f"أقربها {_e(closing)}", href="#closing-30", tone="red")
            + _kpi("لها كراسة منشورة", _num(s["booklets"]), f"{_pct(s['booklet_share'])} من الفرص المتاحة", href="#booklets", tone="oasis")
            + _kpi("في القطاعات ذات الأولوية", _num(s["priority_total"]), f"{_pct(s['priority_share'])} من الفرص المتاحة", tone="bisht")
            + _kpi("الجهة الأكثر طرحًا", _e(top["name"] or "لا توجد"), f"{counted(top['count'], 'فرصة', numeral=_num(top['count']))} · {_pct(top['share'])}", tone="depth", small=True)
            + '</section>')


def _priority(s) -> str:
    tiles = []
    for p in s["priority"]:
        sector = p["sector"]
        href = f"#{SECTION_IDS[sector]}"
        if p["count"] == 0:
            tiles.append(f'<div class="tile gap"><span class="tile-name">{_e(sector)}</span>'
                         f'<span class="tile-note">فجوة: لا توجد فرص متاحة</span></div>')
        else:
            tiles.append(f'<a class="tile clickable tone-{SECTION_IDS[sector].split("-")[1]}" href="{href}">'
                         f'<span class="tile-name">{_e(sector)}</span>'
                         f'<span class="tile-count">{_num(p["count"])} <small>· {_pct(p["share"])}</small></span>'
                         f'<span class="hint"><i class="arrow" aria-hidden="true">←</i> اضغط للتفاصيل</span></a>')
    return (f'<div class="card panel" id="priority"><h2>القطاعات ذات الأولوية</h2>'
            f'<div class="tiles">{"".join(tiles)}</div></div>')


def _assets(s) -> str:
    top = s["assets"]["top"]
    other = s["assets"]["other"]
    max_value = max([a["count"] for a in top] + [other["count"], 1])
    rows = []
    for a in top:
        rows.append(f'<div class="bar-row"><span class="bar-name">{_e(a["name"])}</span>'
                    f'<span class="bar"><i style="width:{a["count"] / max_value * 100:.1f}%"></i></span>'
                    f'<b>{_num(a["count"])}</b></div>')
    if other["count"]:
        rows.append(f'<div class="bar-row"><span class="bar-name">أنواع أخرى</span>'
                    f'<span class="bar"><i style="width:{other["count"] / max_value * 100:.1f}%"></i></span>'
                    f'<b>{_num(other["count"])}</b></div>')
    body = "".join(rows) or '<p class="empty">لا توجد أنواع أصول.</p>'
    note = f'<p class="asset-note">لا يشمل {_e(counted(s["no_asset"], "فرصة", numeral=_num(s["no_asset"])))} بدون نوع أصل محدد</p>'
    return f'<div class="card panel"><h2>حسب نوع الأصل</h2><div class="bars">{body}</div>{note}</div>'


def _closings(s) -> str:
    b = s["deadline_buckets"]
    max_value = max(b["d7"], b["d14"], b["d30"], 1)

    def bar(label, count):
        return (f'<div class="bar-row"><span class="bar-name">{label}</span>'
                f'<span class="bar"><i style="width:{count / max_value * 100:.1f}%"></i></span><b>{_num(count)}</b></div>')
    near = []
    for r in s["nearest"]:
        inner = (f'<span class="near-title">{_e(r["title"])}</span>'
                 f'<span class="near-days">{_e(counted(r["days"], "يوم", numeral=_num(r["days"])))}</span>')
        if r["days"] <= 30:
            near.append(f'<a class="near clickable" href="#closing-30-opp-{r["id"]}">{inner}'
                        f'<span class="arrow near-arrow" aria-hidden="true">←</span></a>')
        else:
            near.append(f'<div class="near">{inner}</div>')
    return (f'<div class="card panel" id="closing"><h2>مواعيد الإغلاق القريبة</h2>'
            f'<div class="bars">{bar("خلال 7 أيام", b["d7"])}{bar("8–14 يومًا", b["d14"])}{bar("15–30 يومًا", b["d30"])}</div>'
            f'<div class="nears">{"".join(near) or "<p class=empty>لا توجد مواعيد قادمة.</p>"}</div>'
            f'<a class="more" href="#closing-30">عرض كل الفرص التي تنتهي خلال 30 يومًا</a></div>')


def _footer(meta) -> str:
    return (f'<footer class="band foot"><span>هيئة تطوير الأحساء · بيانات بتاريخ {_e(meta["as_of"])}</span>'
            f'<span>آخر تحديث {_e(meta["last_update"])}</span></footer>')


def page_dashboard(s, meta, logo) -> str:
    return ('<section class="page page-1" id="dashboard">'
            f'{_header(meta, logo)}{_hero(s)}{_kpis(s)}'
            f'<section class="panels">{_priority(s)}{_assets(s)}{_closings(s)}</section>'
            f'{_footer(meta)}</section>')


# ---------------------------------------------------------------- detail pages
def _detail(section_id, title, kpis, rows, *, note="", show_kind=True, show_price=False) -> str:
    cells = "".join(f'<div class="kpi-mini"><span>{_e(k)}</span><b>{v}</b></div>' for k, v in kpis)
    return (f'<section class="page detail" id="{section_id}">'
            f'<header class="band detail-head"><h1>{_e(title)}</h1>'
            f'<a class="back" href="#dashboard">← العودة للوحة</a></header>'
            f'<div class="kpi-strip">{cells}</div>{note}'
            f'{_table(rows, show_kind=show_kind, prefix=section_id + "-", current=section_id, show_price=show_price)}</section>')


def detail_pages(rows, summary_all) -> list[str]:
    available = len(rows)
    pages = []
    for sector in PRIORITY:
        sector_rows = _sorted_by_deadline([r for r in rows if r["authority"] == sector])
        s = summarize(rows, sector=sector)
        nearest = s["nearest"][0]["deadline"] if s["nearest"] else "لا يوجد"
        kpis = [("عدد الفرص", _num(s["total"])), ("النسبة من المتاحة", _pct(share_pct(s["total"], available))),
                ("منافسات", _num(s["kinds"]["tender"])), ("فرص ترويجية", _num(s["kinds"]["open"])),
                ("أقرب إغلاق", _e(nearest))]
        note = ""
        if s["total"] == 0:
            note = f'<p class="gap-note">فجوة: لا توجد فرص متاحة في قطاع {_e(sector)} ضمن المرشّحات الحالية.</p>'
        pages.append(_detail(SECTION_IDS[sector], f"القطاع: {sector}", kpis, sector_rows, note=note, show_kind=True))
    closing = _sorted_by_deadline([r for r in rows if r["days"] is not None and 0 <= r["days"] <= 30])
    pages.append(_detail("closing-30", "تنتهي خلال 30 يوماً",
                         [("عدد الفرص", _num(len(closing))), ("النسبة من المتاحة", _pct(share_pct(len(closing), available)))],
                         closing))
    booklets = _sorted_by_deadline([r for r in rows if r["booklet"]])
    pages.append(_detail("booklets", "لها كراسة منشورة",
                         [("عدد الفرص", _num(len(booklets))), ("النسبة من المتاحة", _pct(share_pct(len(booklets), available)))],
                         booklets, show_price=True))
    opened = _sorted_by_deadline([r for r in rows if r["kind"] == KIND_LABELS["open"]])
    pages.append(_detail("open", "فرص ترويجية",
                         [("عدد الفرص", _num(len(opened))), ("النسبة من المتاحة", _pct(share_pct(len(opened), available)))],
                         opened, show_kind=False))
    return pages


def _sorted_by_deadline(rows):
    return sorted(rows, key=lambda r: (r["days"] is None, r["days"] if r["days"] is not None else 0, r["id"]))


# ---------------------------------------------------------------- document
def _css(palette: str) -> str:
    """Shared brand tokens first (the gold of the platform), then the print template."""
    tokens = (STATIC / "brand-tokens.css").read_text(encoding="utf-8")
    return tokens + "\n" + (STATIC / "pdf-print.css").read_text(encoding="utf-8")


def build_html(rows, *, as_of: str, last_update: str, logo: str, palette: str = DEFAULT_PALETTE) -> str:
    if palette not in PALETTES:
        raise ValueError("unknown palette")
    summary = summarize(rows)
    meta = {"as_of": as_of, "last_update": last_update}
    body = page_dashboard(summary, meta, logo) + "".join(detail_pages(rows, summary))
    return ('<!doctype html>'
            f'<html lang="ar" dir="rtl" class="pal-{palette}"><head><meta charset="utf-8">'
            '<title>لوحة الفرص الاستثمارية – محافظة الأحساء</title>'
            f'<style>{_css(palette)}</style></head><body>{body}</body></html>')


def logo_inline() -> str:
    """The AHDA logo for dark backgrounds, inline (no namespace declaration: no external reference)."""
    import re
    svg = (STATIC / "brand" / "ahda-logo-inverse.svg").read_text(encoding="utf-8")
    svg = re.sub(r'\s+xmlns="[^"]*"', "", svg, count=1)
    return svg.replace("<svg ", '<svg role="img" aria-label="هيئة تطوير الأحساء" ', 1)


def pdf_filename(as_of: str) -> str:
    return f"ahda-investment-dashboard-{as_of}.pdf"


def document_for_database(db, palette: str = DEFAULT_PALETTE):
    """Return (html, as_of, last_update, cache_key) built from the live data."""
    from zoneinfo import ZoneInfo
    from .dashboard_workbook import gather
    from .main import latest_successful_sync
    from .status_lifecycle import local_today
    riyadh = ZoneInfo("Asia/Riyadh")
    today = local_today()
    rows = gather(db, today=today)
    last_sync = latest_successful_sync(db)
    last_iso = last_sync.isoformat() if last_sync else "none"
    last_display = last_sync.astimezone(riyadh).strftime("%Y/%m/%d %H:%M") if last_sync else "غير متوفر"
    html = build_html(rows, as_of=today.isoformat(), last_update=last_display, logo=logo_inline(), palette=palette)
    key = cache_key(last_iso, today.isoformat(), len(rows), palette)
    return html, today.isoformat(), last_display, key


# ---------------------------------------------------------------- rendering, locks, cache
def template_fingerprint() -> str:
    """Changes whenever the print template or its renderer changes, so a stale PDF is never served."""
    parts = [(STATIC / "pdf-print.css").read_bytes(), Path(__file__).read_bytes()]
    return hashlib.sha256(b"".join(parts)).hexdigest()[:12]


def cache_key(last_update_iso: str, as_of: str, rows: int, palette: str) -> str:
    material = f"{TEMPLATE_VERSION}|{template_fingerprint()}|{last_update_iso}|{as_of}|{rows}|{palette}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def cache_dir() -> Path:
    path = Path(tempfile.gettempdir()) / "ahda-pdf-cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def chrome_flags(profile: Path, target: Path, source: Path) -> list[str]:
    """Flags for a render with no network access: the template is self-contained, every request is blocked."""
    flags = ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
             "--disable-extensions", "--disable-default-apps", "--disable-background-networking",
             "--disable-sync", "--disable-component-update", "--disable-features=Translate,OptimizationHints,MediaRouter",
             "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=<-loopback>",
             "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost",
             f"--user-data-dir={profile}", "--no-pdf-header-footer", f"--print-to-pdf={target}"]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        flags.append("--no-sandbox")   # root on a Linux server needs this for Chrome to start
    flags.append(source.resolve().as_uri())
    return flags


def _command(chrome: str, profile: Path, target: Path, source: Path) -> list[str]:
    return [chrome] + chrome_flags(profile, target, source)


def _kill_tree(process: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, timeout=20)
        else:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except Exception:
        pass
    try:
        process.kill()
    except Exception:
        pass


def render_pdf(html_text: str, *, timeout: int = RENDER_TIMEOUT_SECONDS) -> bytes:
    chrome = chrome_path()
    if not chrome:
        raise ChromeUnavailable("لا يوجد متصفح Chrome أو Chromium متاح على هذا الخادم")
    tmp = Path(tempfile.mkdtemp(prefix="ahda-pdf-"))
    try:
        source = tmp / "dashboard.html"
        target = tmp / "dashboard.pdf"
        source.write_text(html_text, encoding="utf-8")
        command = _command(chrome, tmp / "profile", target, source)
        kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if os.name != "nt":
            kwargs["start_new_session"] = True
        process = subprocess.Popen(command, **kwargs)
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(process)
            raise RenderTimeout("استغرق تجهيز الملف وقتًا أطول من المتوقع")
        if not target.exists() or target.stat().st_size == 0:
            raise ChromeUnavailable("تعذّر إنشاء ملف PDF من المتصفح")
        return target.read_bytes()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_THREAD_LOCK = threading.Lock()


class _FileLock:
    """A lock file shared by every process on the server. A lock older than STALE_LOCK_SECONDS is ignored."""

    def __init__(self, path: Path):
        self.path = path
        self.held = False

    def acquire(self, wait: float) -> bool:
        deadline = time.monotonic() + wait
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.held = True
                return True
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > STALE_LOCK_SECONDS:
                        self.path.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.2)

    def release(self) -> None:
        if self.held:
            self.path.unlink(missing_ok=True)
            self.held = False


def run_bounded(function, timeout: float):
    """Run function in a worker thread and wait at most timeout seconds. A slow worker is left to finish alone."""
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-data")
    future = executor.submit(function)
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        raise DataTimeout("تجهيز بيانات اللوحة استغرق وقتًا أطول من المتوقع")
    finally:
        executor.shutdown(wait=False)


def produce(document_html: str, *, key: str, as_of: str, renderer=None, deadline: float | None = None):
    """Return (pdf bytes, filename, cache hit). One render at a time; cached by key; the cache keeps one file."""
    if renderer is None:
        def renderer(html, _deadline=deadline):
            left = RENDER_TIMEOUT_SECONDS if _deadline is None else max(1.0, min(RENDER_TIMEOUT_SECONDS, _deadline - time.monotonic()))
            return render_pdf(html, timeout=left)
    directory = cache_dir()
    cached = directory / f"{key}.pdf"
    filename = pdf_filename(as_of)
    if cached.exists() and cached.stat().st_size:
        return cached.read_bytes(), filename, True
    if not _THREAD_LOCK.acquire(timeout=LOCK_WAIT_SECONDS):
        raise RenderBusy("جاري تجهيز ملف، حاول بعد لحظات")
    file_lock = _FileLock(directory / "render.lock")
    try:
        if not file_lock.acquire(wait=LOCK_WAIT_SECONDS):
            raise RenderBusy("جاري تجهيز ملف، حاول بعد لحظات")
        try:
            if cached.exists() and cached.stat().st_size:   # another request finished while we waited
                return cached.read_bytes(), filename, True
            pdf = renderer(document_html)
            for old in directory.glob("*.pdf"):
                old.unlink(missing_ok=True)
            tmp_name = directory / f"{key}.tmp"
            tmp_name.write_bytes(pdf)
            os.replace(tmp_name, cached)
            return pdf, filename, False
        finally:
            file_lock.release()
    finally:
        _THREAD_LOCK.release()
