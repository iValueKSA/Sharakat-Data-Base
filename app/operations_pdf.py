"""The weekly operations PDF (ops_view): one page, in the «رصد» look. It reads the same numbers as the page
(app/operations.py build), so the PDF and the screen agree for the same week. Totals only: no staff names, no
per-person counts. Deterministic code only."""
from __future__ import annotations

import html as _html

from .operations import ISSUE_KEYS, ISSUE_LABELS, STALE_DAYS

MAX_SOURCE_ROWS = 8


def _e(value) -> str:
    return _html.escape(str(value if value is not None else ""))


def build_html(data: dict) -> str:
    week = data["weekly"]
    quality_total = data["details"]["quality_total"]
    quality_items = "".join(f"<li><span>{_e(ISSUE_LABELS[key])}</span><b>{quality_total[key]}</b></li>" for key in ISSUE_KEYS)
    by_source = week.get("by_source", [])
    rows = "".join(f"<tr><td>{_e(name)}</td><td>{count}</td></tr>" for name, count in by_source[:MAX_SOURCE_ROWS])
    if len(by_source) > MAX_SOURCE_ROWS:
        rest = sum(count for _name, count in by_source[MAX_SOURCE_ROWS:])
        rows += f"<tr><td>مصادر أخرى</td><td>{rest}</td></tr>"
    if not rows:
        rows = "<tr><td colspan=\"2\">لا توجد فرص جديدة هذا الأسبوع</td></tr>"
    return f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>رصد · المتابعة التشغيلية · تقرير الأسبوع</title>
<style>
@page {{ size: A4; margin: 16mm; }}
body {{ font-family: "Segoe UI", Tahoma, Arial, sans-serif; color: #17363b; font-size: 14px; line-height: 1.7; margin: 0; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }}
.sub {{ color: #5b6b6a; margin: 0 0 16px; }}
.kpis {{ display: flex; gap: 12px; margin-bottom: 18px; }}
.kpi {{ flex: 1; border: 1px solid #d9e2e0; border-radius: 8px; padding: 12px; }}
.kpi b {{ display: block; font-size: 28px; }}
h2 {{ font-size: 16px; margin: 18px 0 8px; }}
table {{ width: 100%; border-collapse: collapse; }}
td {{ border-bottom: 1px solid #e7ece9; padding: 6px 4px; }}
td:last-child {{ text-align: left; font-weight: 700; }}
ul {{ list-style: none; padding: 0; margin: 0; }}
li {{ display: flex; justify-content: space-between; border-bottom: 1px solid #e7ece9; padding: 6px 4px; }}
.note {{ color: #5b6b6a; font-size: 13px; margin-top: 16px; }}
</style></head>
<body>
<p class="sub">رصد · المتابعة التشغيلية</p>
<h1>تقرير الأسبوع</h1>
<p class="sub">{_e(week['label'])} (بتوقيت السعودية، من الأحد إلى السبت)</p>
<div class="kpis">
  <div class="kpi"><span>جديدة هذا الأسبوع</span><b>{week['new_total']}</b></div>
  <div class="kpi"><span>قرارات تم اتخاذها</span><b>{week['decisions']}</b></div>
  <div class="kpi"><span>عناصر أقدم من {STALE_DAYS} يوماً</span><b>{week['older']}</b></div>
</div>
<h2>الجديدة حسب المصدر</h2>
<table>{rows}</table>
<h2>جودة البيانات (فرص متاحة)</h2>
<ul>{quality_items}</ul>
<p class="note">الأرقام تطابق صفحة المتابعة التشغيلية لنفس الأسبوع. لا يتضمن التقرير أسماء الموظفين أو توزيعاً حسب الشخص.</p>
</body></html>"""
