"""Interactive investment-dashboard PDF (overview button). Server-side print template + headless Chrome.

Every number comes from app/executive_summary.summarize (the same function as GET /api/executive).
Interactivity is by links that work in any PDF viewer: internal links to pages (#anchors) and external
links to the official opportunity page and booklet. No PDF forms and no PDF JavaScript.

Page 1 is the dashboard on a fixed grid whose row heights sum to the usable page height. Detail pages
follow: one per priority sector, plus the 30-day closings, the published booklets and the open
opportunities. Tables repeat their header row and never split a row.
"""
from __future__ import annotations

import html as _html
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .executive_summary import PRIORITY, summarize, share_words

STATIC = Path(__file__).resolve().parent / "static"
CHROME_CANDIDATES = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
]
LINUX_CANDIDATES = ["google-chrome", "chromium", "chromium-browser", "chrome"]
SECTION_IDS = {"السياحة": "sector-tourism", "الخدمات اللوجستية": "sector-logistics",
               "الزراعة": "sector-agriculture", "الثقافة": "sector-culture"}
ACCENT = {"السياحة": "#378AA4", "الخدمات اللوجستية": "#006E61", "الزراعة": "#58A645", "الثقافة": "#C39853"}


class ChromeUnavailable(RuntimeError):
    pass


def _e(value) -> str:
    return _html.escape(str(value if value is not None else ""), quote=True)


def _num(value) -> str:
    return f"{int(value):,}"


def _pct(value) -> str:
    return f"{float(value):.1f}%"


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


# ---------------------------------------------------------------- rows for the tables
def _sorted_by_deadline(rows):
    return sorted(rows, key=lambda r: (r["days"] is None, r["days"] if r["days"] is not None else 0, r["id"]))


def _table(rows, *, show_kind=True, prefix="") -> str:
    if not rows:
        return '<p class="empty">لا توجد فرص ضمن هذا القسم.</p>'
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
        body.append(f'<tr id="{prefix}opp-{r["id"]}"><td class="t-title"><span>{title_html}</span></td>'
                    f'<td>{_e(r["owner"])}</td>{kind}<td>{deadline}</td><td>{_e(r.get("reference") or "")}</td>'
                    f'<td>{booklet}</td></tr>')
    head_kind = "<th>نوع الفرصة</th>" if show_kind else ""
    widths = [38, 17, 8, 13, 14, 10] if show_kind else [44, 20, 14, 13, 9]
    cols = "".join(f'<col style="width:{w}%">' for w in widths)
    return ('<table class="opps"><colgroup>' + cols + '</colgroup><thead><tr><th>عنوان الفرصة</th><th>الجهة المالكة</th>'
            f'{head_kind}<th>آخر موعد للتقديم</th><th>الرقم المرجعي</th><th>الكراسة</th></tr></thead>'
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
    tender_pct = tender / split * 100
    open_pct = opened / split * 100
    return (f'<section class="band hero"><div class="hero-num"><b>{_num(total)}</b>'
            f'<span>فرصة استثمارية متاحة</span></div>'
            f'<div class="split-wrap"><div class="split" role="img" aria-label="منافسة {_num(tender)} وفرصة مفتوحة {_num(opened)}">'
            f'<span class="seg-tender" style="width:{tender_pct:.2f}%"></span>'
            f'<a class="seg-open" href="#open" style="width:{open_pct:.2f}%" aria-label="فرصة مفتوحة {_num(opened)}"></a></div>'
            f'<div class="split-legend"><span>منافسة: <b>{_num(tender)}</b></span>'
            f'<a href="#open">فرصة مفتوحة: <b>{_num(opened)}</b> (عرض التفاصيل)</a></div></div></section>')


def _kpis(s, meta) -> str:
    closing = s["nearest"][0]["deadline"] if s["nearest"] else "لا توجد مواعيد قادمة"
    top = s["top_owner"]
    cards = [
        ("#closing-30", "red", "تنتهي خلال 30 يوماً", _num(s["closing_30"]), f"أقربها {closing}"),
        ("#booklets", "oasis", "لها كراسة منشورة", _num(s["booklets"]), f"{_pct(s['booklet_share'])} من الفرص المتاحة"),
        ("#priority", "bisht", "في القطاعات ذات الأولوية", _num(s["priority_total"]), f"{_pct(s['priority_share'])} من الفرص المتاحة"),
        ("#owners", "depth small", "الجهة الأكثر طرحًا", _e(top["name"] or "لا توجد"), f"{_num(top['count'])} فرصة · {_pct(top['share'])}"),
    ]
    out = []
    for href, tone, label, value, sub in cards:
        out.append(f'<a class="card kpi tone-{tone}" href="{href}"><span class="kpi-label">{label}</span>'
                   f'<span class="kpi-value">{value}</span><span class="kpi-sub">{sub}</span></a>')
    return f'<section class="kpis">{"".join(out)}</section>'


def _priority(s) -> str:
    tiles = []
    for p in s["priority"]:
        sector = p["sector"]
        href = f"#{SECTION_IDS[sector]}"
        if p["count"] == 0:
            tiles.append(f'<a class="tile gap" href="{href}"><span class="tile-name">{_e(sector)}</span>'
                         f'<span class="tile-note">فجوة: لا توجد فرص متاحة</span></a>')
        else:
            tiles.append(f'<a class="tile" href="{href}" style="border-top-color:{ACCENT[sector]}">'
                         f'<span class="tile-name">{_e(sector)}</span><span class="tile-count">{_num(p["count"])}</span>'
                         f'<span class="tile-note">{_pct(p["share"])} من الفرص المتاحة</span></a>')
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
    return f'<div class="card panel"><h2>حسب نوع الأصل</h2><div class="bars">{body}</div></div>'


def _closings(s) -> str:
    b = s["deadline_buckets"]
    max_value = max(b["d7"], b["d14"], b["d30"], 1)

    def bar(label, count):
        return (f'<div class="bar-row"><span class="bar-name">{label}</span>'
                f'<span class="bar"><i style="width:{count / max_value * 100:.1f}%"></i></span><b>{_num(count)}</b></div>')
    near = []
    for r in s["nearest"]:
        # A link only where the target row exists (the 30-day table lists the opportunities within 30 days).
        inner = (f'<span class="near-title">{_e(r["title"])}</span>'
                 f'<span class="near-days">{_num(r["days"])} يوم</span>'
                 f'<span class="near-meta">{_e(r["owner"])} · {_e(r["deadline"])}</span>')
        if r["days"] <= 30:
            near.append(f'<a class="near" href="#closing-30-opp-{r["id"]}">{inner}</a>')
        else:
            near.append(f'<div class="near">{inner}</div>')
    return (f'<div class="card panel" id="closing"><h2>مواعيد الإغلاق القريبة</h2>'
            f'<div class="bars">{bar("خلال 7 أيام", b["d7"])}{bar("8–14 يومًا", b["d14"])}{bar("15–30 يومًا", b["d30"])}</div>'
            f'<div class="nears">{"".join(near) or "<p class=empty>لا توجد مواعيد قادمة.</p>"}</div>'
            f'<a class="more" href="#closing-30">عرض كل الفرص التي تنتهي خلال 30 يومًا</a></div>')


def _insights(s) -> str:
    items = []
    for i in s["insights"]:
        cls = " gap" if i.get("gap") else ""
        items.append(f'<div class="insight{cls}"><span class="tag">{_e(i["rule"])}</span><p>{_e(i["text"])}</p></div>')
    return f'<section class="card insights" id="insights"><h2>ملاحظات</h2><div class="insight-grid">{"".join(items)}</div></section>'


def _footer(meta) -> str:
    return (f'<footer class="band foot"><span>هيئة تطوير الأحساء</span>'
            f'<span>بيانات بتاريخ {_e(meta["as_of"])} · آخر تحديث {_e(meta["last_update"])}</span></footer>')


def page_dashboard(s, meta, logo) -> str:
    return ('<section class="page page-1" id="dashboard">'
            f'{_header(meta, logo)}{_hero(s)}{_kpis(s, meta)}'
            f'<section class="panels" id="owners">{_priority(s)}{_assets(s)}{_closings(s)}</section>'
            f'{_insights(s)}{_footer(meta)}</section>')


# ---------------------------------------------------------------- detail pages
def _detail(section_id, title, kpis, rows, *, note="", show_kind=True) -> str:
    prefix = f"{section_id}-"
    cells = "".join(f'<div class="kpi-mini"><span>{_e(k)}</span><b>{v}</b></div>' for k, v in kpis)
    return (f'<section class="page detail" id="{section_id}">'
            f'<header class="band detail-head"><a class="back" href="#dashboard">العودة للوحة</a>'
            f'<h1>{_e(title)}</h1></header>'
            f'<div class="kpi-strip">{cells}</div>{note}'
            f'{_table(rows, show_kind=show_kind, prefix=prefix)}</section>')


def detail_pages(rows, summary_all) -> list[str]:
    available = len(rows)
    pages = []
    for sector in PRIORITY:
        sector_rows = _sorted_by_deadline([r for r in rows if r["authority"] == sector])
        s = summarize(rows, sector=sector)
        nearest = s["nearest"][0]["deadline"] if s["nearest"] else "لا يوجد"
        kpis = [("عدد الفرص", _num(s["total"])), ("النسبة من المتاحة", _pct(share_pct(s["total"], available))),
                ("منافسات", _num(s["kinds"]["tender"])), ("فرص مفتوحة", _num(s["kinds"]["open"])),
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
                         booklets))
    opened = _sorted_by_deadline([r for r in rows if r["kind"] == "فرصة مفتوحة"])
    pages.append(_detail("open", "فرص استثمارية مفتوحة",
                         [("عدد الفرص", _num(len(opened))), ("النسبة من المتاحة", _pct(share_pct(len(opened), available)))],
                         opened, show_kind=False))
    return pages


def share_pct(count, total):
    return round(count / total * 100, 1) if total else 0.0


# ---------------------------------------------------------------- document
def _css() -> str:
    return (STATIC / "pdf-print.css").read_text(encoding="utf-8")


def build_html(rows, *, as_of: str, last_update: str, logo: str) -> str:
    summary = summarize(rows)
    meta = {"as_of": as_of, "last_update": last_update}
    body = page_dashboard(summary, meta, logo) + "".join(detail_pages(rows, summary))
    return ('<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
            '<title>لوحة الفرص الاستثمارية – محافظة الأحساء</title>'
            f'<style>{_css()}</style></head><body>{body}</body></html>')


def render_pdf(html_text: str, *, timeout: int = 180) -> bytes:
    chrome = chrome_path()
    if not chrome:
        raise ChromeUnavailable("لا يوجد متصفح Chrome أو Chromium متاح على هذا الخادم")
    with tempfile.TemporaryDirectory(prefix="ahda-pdf-") as tmp:
        tmp_path = Path(tmp)
        source = tmp_path / "dashboard.html"
        target = tmp_path / "dashboard.pdf"
        source.write_text(html_text, encoding="utf-8")
        command = [chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-sandbox",
                   f"--user-data-dir={tmp_path / 'profile'}", "--no-pdf-header-footer",
                   f"--print-to-pdf={target}", source.resolve().as_uri()]
        subprocess.run(command, capture_output=True, timeout=timeout, check=False)
        if not target.exists() or target.stat().st_size == 0:
            raise ChromeUnavailable("تعذّر إنشاء ملف PDF من المتصفح")
        return target.read_bytes()


def logo_inline() -> str:
    """The AHDA logo for dark backgrounds, inline (no namespace declaration: no external reference)."""
    import re
    svg = (STATIC / "brand" / "ahda-logo-inverse.svg").read_text(encoding="utf-8")
    svg = re.sub(r'\s+xmlns="[^"]*"', "", svg, count=1)
    return svg.replace("<svg ", '<svg role="img" aria-label="هيئة تطوير الأحساء" ', 1)


def document_for_database(db) -> str:
    """The dashboard document from the live data (all masters are available-only by the archive rule)."""
    from zoneinfo import ZoneInfo
    from .dashboard_workbook import gather
    from .main import latest_successful_sync
    from .status_lifecycle import local_today
    riyadh = ZoneInfo("Asia/Riyadh")
    today = local_today()
    rows = gather(db, today=today)
    last_sync = latest_successful_sync(db)
    last_display = last_sync.astimezone(riyadh).strftime("%Y/%m/%d %H:%M") if last_sync else "غير متوفر"
    return build_html(rows, as_of=today.isoformat(), last_update=last_display, logo=logo_inline())
