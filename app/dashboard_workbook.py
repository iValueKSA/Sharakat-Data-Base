"""Dashboard workbook (Deliverable 2): a formula-driven Excel workbook generated from the platform.

- The "الفرص" sheet carries the 32 standard export columns, produced by the same CSV pipeline
  (the export contract is unchanged), plus platform columns: kind, authority sector and rule id,
  source sector, canonical owner, asset types, platform id, booklet link, days to deadline.
- The dashboard reads that table through named ranges with COUNTIFS (Excel 2016+). Filters are
  data-validation dropdowns whose first entry is "الكل"; "الكل" becomes the wildcard "*" in criteria
  cells on the hidden "قوائم" sheet.
- Native charts reference formula ranges on "قوائم", so they follow the filters.
- Values are a snapshot at generation time (the "آخر تحديث ناجح" stamp is shown on the dashboard).
"""
from __future__ import annotations

import re

import asyncio
import csv
import io
from collections import Counter
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, DoughnutChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.table import Table, TableStyleInfo
from sqlalchemy import select

from .availability import available_condition
from .archive_rule import archive_condition
from .authority_sector import MULTI_SECTOR, OWNER_DECISIONS, PRIORITY_SECTORS, RULES, UNCLASSIFIED
from .asset_display import display_asset_label
from .models import (AssetFacilityType, Opportunity, OpportunityAssetFacilityType, OpportunityAuthoritySector,
                     OpportunityDocument, Source, SourceOpportunity)
from .opportunity_kind import KIND_LABELS, has_valid_deadline, kind_for
from .owner_entities import canonical_owner_name
from .standardization import canonical_value
from .status_lifecycle import local_today

LOGO = Path(__file__).resolve().parent / "static" / "brand" / "ahda-logo-primary-excel.png"
SHEET_DASH = "لوحة البيانات"
SHEET_OPP = "الفرص"
SHEET_SRC = "المصادر"
SHEET_DICT = "قاموس البيانات"
SHEET_RULES = "قواعد التصنيف"
SHEET_DEFS = "التعريفات"
SHEET_LISTS = "قوائم"
VISIBLE_ORDER = [SHEET_DASH, SHEET_OPP, SHEET_SRC, SHEET_DICT, SHEET_RULES, SHEET_DEFS]
ALL_OPTION = "الكل"
PALETTE = {"bg": "0B1420", "card": "13202F", "teal": "2EC4B6", "amber": "F2B544", "coral": "FF8A5B",
           "blue": "8FB8FF", "text": "EAF2F7", "muted": "9FB3C4"}
FONT = "Arial"
KIND_OPTIONS = [ALL_OPTION, KIND_LABELS["tender"], KIND_LABELS["open"], KIND_LABELS["uncertain"]]
DEADLINE_BUCKETS = [("خلال 7 أيام", 0, 7), ("8–14 يومًا", 8, 14), ("15–30 يومًا", 15, 30), ("أكثر من 30 يومًا", 31, None)]
ASSET_SLOTS = 8
PRIORITY_CARD_SECTORS = list(PRIORITY_SECTORS)   # السياحة، الزراعة، الخدمات اللوجستية، الثقافة

# Platform columns appended after the 32 standard columns, in this order.
EXTRA_COLUMNS = [
    ("kind", "نوع الفرصة (تصنيف المنصة)"),
    ("authority", "القطاع حسب تصنيف الهيئة"),
    ("rule", "رقم القاعدة"),
    ("source_sector", "القطاع في المصدر"),
    ("owner", "الجهة المالكة (موحّدة)"),
    ("assets", "أنواع الأصول"),
    ("platform_id", "معرّف المنصة"),
    ("booklet", "رابط الكراسة المنشورة"),
    ("booklet_price", "قيمة الكراسة"),
    ("rent_per_m2", "سعر المتر (تأجير مؤقت)"),
    ("days", "الأيام حتى الإغلاق"),
]

DICTIONARY_NOTES = {
    "kind": ("منافسة أو فرصة ترويجية أو قيد التحقق، حسب مصدر الفرصة وموعدها وحالتها", "نص",
             "Furas، alahsa-opportunities، kfu، invest-saudi، ahda", "قاعدة app/opportunity_kind.py"),
    "authority": ("القطاع الذي تصنّف به الهيئة الفرصة، منفصل عن القطاع في المصدر", "نص",
                  "قواعد التصنيف وقرارات المالك", "مُخزَّن في opportunity_authority_sector"),
    "rule": ("القاعدة التي حدّدت القطاع حسب تصنيف الهيئة (R01…R13، SOURCE، OWNER-n)", "نص",
             "المصنِّف", "انظر ورقة قواعد التصنيف"),
    "source_sector": ("القطاع كما ورد في المصدر دون تعديل", "نص", "المصادر الرسمية", "يبقى كما ورد"),
    "owner": ("اسم الجهة بعد توحيد الأسماء المتطابقة بوضوح", "نص", "المصادر الرسمية",
              "أسماء المصدر محفوظة في المنصة (انظر التعريفات)"),
    "assets": ("أنواع الموقع أو الأصل المؤجَّر، مفصولة بـ«؛»", "نص", "المصادر الرسمية", "قد لا يوجد نوع لبعض الفرص"),
    "platform_id": ("المعرّف الداخلي الثابت للفرصة الموحّدة في المنصة", "نص", "المنصة", "مُولَّد داخليًا"),
    "booklet": ("رابط الكراسة المعتمدة (شروط وأحكام) عند توفرها", "رابط", "منصة فرص والجهات", "متوفر لعدد محدود"),
    "booklet_price": ("قيمة الكراسة من حقل السعر في منصة فرص: مجانية (صفر) أو بمقابل، والمبلغ بالريال فقط عند اعتماد العملة", "نص", "منصة فرص (حقل السعر)", "فارغ عند غياب حقل سعر موثوق"),
    "rent_per_m2": ("إيجار المتر المربع من حقل السعر في منصة فرص للتأجير المؤقت؛ الوحدة غير مذكورة في المصدر، والمبلغ يُعرض مع «(حسب منصة فرص)»", "نص", "منصة فرص (حقل السعر)", "فارغ لغير التأجير المؤقت"),
    "days": ("عدد الأيام من تاريخ إنشاء الملف إلى آخر موعد للتقديم", "عدد", "المصادر الرسمية (آخر موعد للتقديم)",
             "لا تُحسب إن لم يُعرف الموعد"),
}

DEFINITIONS = [
    ("الفرص المتاحة", "عدد الفرص الموحّدة المتاحة حاليًا (غير المؤرشفة)، وفق قاعدة الأرشفة نفسها في المنصة."),
    ("منافسات", "الفرص المتاحة التي يحدّدها مصدرها كمنافسة (لها موعد تقديم معتمد)."),
    ("فرص ترويجية", "فرص متاحة بلا موعد تقديم معتمد (مفتوحة لإبداء الاهتمام)، وتُعرض بوصفها فرصًا ترويجية."),
    ("تنتهي خلال 30 يومًا", "الفرص التي يقع آخر موعد للتقديم فيها خلال 30 يومًا من تاريخ إنشاء الملف."),
    ("فرص لها كراسة منشورة", "الفرص التي لها كراسة شروط وأحكام معتمدة وغير مستبدلة."),
    ("القطاعات ذات الأولوية", "السياحة، الزراعة، الخدمات اللوجستية، الثقافة، كما تصنّفها الهيئة."),
    ("النسبة من المتاحة", "عدد الفرص في القطاع مقسومًا على عدد الفرص المتاحة ضمن المرشّحات."),
    ("الجهة المالكة (موحّدة)", "اسم الجهة بعد دمج الأسماء المتطابقة بوضوح؛ الأسماء الأصلية محفوظة في المصدر."),
    ("قطاعات أخرى", "مجموع القطاعات الأصغر التي لم تُعرض منفردة."),
    ("بدون تصنيف قطاعي", "فرص لا يوجد لها قطاع تصنيف؛ يجب أن يكون صفرًا في الحالات المعتادة."),
    ("آخر تحديث ناجح", "أحدث مزامنة ناجحة عبر المصادر المفعّلة؛ القيمة نفسها المعروضة في المنصة."),
]


# ---------------------------------------------------------------- styling helpers
def _fill(color):
    return PatternFill("solid", fgColor=color)


def _font(size, bold=False, color=None):
    return Font(name=FONT, size=size, bold=bold, color=color or PALETTE["text"])


def _align(cell, h="right", wrap=True):
    cell.alignment = Alignment(horizontal=h, vertical="center", wrap_text=wrap, readingOrder=2)


def _put(ws, coord, value, *, size=14, bold=False, color=None, fill=None, h="center", wrap=True, fmt=None, merge=None):
    if merge:
        ws.merge_cells(merge)
    cell = ws[coord]
    cell.value = value
    cell.font = _font(size, bold, color)
    cell.alignment = Alignment(horizontal=h, vertical="center", wrap_text=wrap, readingOrder=2)
    if fill:
        cell.fill = _fill(fill)
    if fmt:
        cell.number_format = fmt
    return cell


def _paint(ws, rng, color):
    for row in ws[rng]:
        for cell in row:
            cell.fill = _fill(color)


def _link(cell, sheet, label):
    cell.value = label
    cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{sheet}'!A1", display=label)
    cell.font = Font(name=FONT, size=14, bold=True, color=PALETTE["teal"], underline="single")
    cell.alignment = Alignment(horizontal="center", vertical="center", readingOrder=2)


def _support_sheet(ws, title, headers, rows, table_name, *, widths, header_row=3):
    """Title, back-link, and a styled, frozen Excel Table starting at header_row (RTL)."""
    ws.sheet_view.rightToLeft = True
    ws.sheet_view.showGridLines = False
    _link(ws["A1"], SHEET_DASH, "العودة للوحة")
    ws["B1"] = title
    ws["B1"].font = _font(18, bold=True)
    ws["B1"].alignment = Alignment(horizontal="right", vertical="center", readingOrder=2)
    for col, value in enumerate(headers, start=1):
        ws.cell(row=header_row, column=col, value=value)
    for r, row in enumerate(rows, start=header_row + 1):
        for c, value in enumerate(row, start=1):
            ws.cell(row=r, column=c, value=value)
    last_row = header_row + len(rows)
    last_col = get_column_letter(len(headers))
    for col in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col)].width = widths[col - 1] if col - 1 < len(widths) else 24
    for r in range(header_row, last_row + 1):
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = _font(14, bold=r == header_row)
            _align(cell)
    ws.freeze_panes = f"A{header_row + 1}"
    table = Table(displayName=table_name, ref=f"A{header_row}:{last_col}{max(last_row, header_row + 1)}")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    ws.add_table(table)
    return last_row


# ---------------------------------------------------------------- data
def standard_export_rows():
    """The standard export columns (as many as GET /api/export.csv), from the same pipeline."""
    from .main import export_csv  # imported here to avoid an import cycle with the API module
    response = export_csv()

    async def collect():
        parts = []
        async for chunk in response.body_iterator:
            parts.append(chunk if isinstance(chunk, str) else chunk.decode("utf-8"))
        return "".join(parts)

    text = asyncio.run(collect()).lstrip("﻿")
    rows = list(csv.reader(io.StringIO(text)))
    return rows[0], rows[1:]


_PLAIN_ID = re.compile(r"\d[0-9A-Za-z.\-_]*")


def gather(db, *, today: date):
    """Available Masters in export order (by Master id), with the platform columns."""
    masters = db.scalars(select(Opportunity).where(
        Opportunity.merged_into_id.is_(None), available_condition(today)).order_by(Opportunity.id)).all()
    ids = [m.id for m in masters]
    assets: dict[int, list[str]] = {}
    for oid, label in db.execute(select(OpportunityAssetFacilityType.opportunity_id, AssetFacilityType.label_ar).join(
            AssetFacilityType, AssetFacilityType.canonical_id == OpportunityAssetFacilityType.canonical_id)).all():
        assets.setdefault(oid, []).append(display_asset_label(label))   # display spelling only; stored value unchanged
    authority = {row.opportunity_id: row for row in db.scalars(select(OpportunityAuthoritySector)).all()}
    # The same published-booklet rule as the platform (investor level, not superseded, exact source record).
    from .main import _published_booklet_rows
    from .booklet_price import excel_price_text, excel_rent_text, price_by_master
    from .source_links import scrub_internal_text
    prices = price_by_master(db, ids) if ids else {}
    booklets: dict[int, str] = {}
    if ids:
        for oid, _level, url in db.execute(_published_booklet_rows().add_columns(OpportunityDocument.url).where(
                OpportunityDocument.opportunity_id.in_(ids)).order_by(OpportunityDocument.id)).all():
            booklets.setdefault(oid, scrub_internal_text(url or ""))
    keys_by_master: dict[int, list[str]] = {}
    official: dict[int, tuple[str, str]] = {}   # master id -> (official page url, official reference)
    if ids:
        from .source_links import UNAVAILABLE_CONFIRMED, preferred_official_record, scrub_internal_text
        from .link_status import dead_record_ids
        dead_ids = dead_record_ids(db)
        records_by_master: dict[int, list] = {}
        for record, source in db.execute(select(SourceOpportunity, Source).join(
                Source, Source.id == SourceOpportunity.source_id).where(SourceOpportunity.master_opportunity_id.in_(ids))
                .order_by(SourceOpportunity.id)).all():
            keys_by_master.setdefault(record.master_opportunity_id, []).append(source.source_key)
            records_by_master.setdefault(record.master_opportunity_id, []).append(record)
        for master_id, records in records_by_master.items():
            # The shared official-link rule (source_links.preferred_official_record), the same as the public page and
            # the exports. An unavailable link is not printed as a clickable URL; the official reference still is.
            chosen, link = preferred_official_record(records, dead_ids)
            url = "" if link.get("link_health") == UNAVAILABLE_CONFIRMED else (link.get("url") or "")
            sid = (chosen.source_opportunity_id if chosen else "") or ""
            reference = (chosen.source_reference_number if chosen else None) or (sid if _PLAIN_ID.fullmatch(sid) else "")
            official[master_id] = (url, reference, chosen.source.source_key if chosen and chosen.source else "")
    out = []
    for m in masters:
        kind = kind_for(m.submission_deadline, m.status, keys_by_master.get(m.id, []))
        days = None
        if has_valid_deadline(m.submission_deadline):
            try:
                days = (date.fromisoformat(str(m.submission_deadline)[:10]) - today).days
            except ValueError:
                days = None
        auth = authority.get(m.id)
        out.append({
            "id": m.id, "title": m.title_ar or "", "deadline": m.submission_deadline or "",
            "kind": KIND_LABELS[kind],
            "authority": auth.sector if auth else canonical_value("sector", m.sector),
            "rule": auth.rule_id if auth else "",
            "source_sector": canonical_value("sector", m.sector),
            "owner": canonical_owner_name(m.opportunity_owner),
            "assets": "؛ ".join(sorted(set(assets.get(m.id, [])))),
            "platform_id": m.canonical_id,
            "booklet": booklets.get(m.id, ""),
            "booklet_price": excel_price_text(prices.get(m.id)),
            "rent_per_m2": excel_rent_text(prices.get(m.id)),
            "url": official.get(m.id, ("", "", ""))[0],
            "reference": official.get(m.id, ("", "", ""))[1],
            "days": days,
        })
    return out


def _check_alignment(standard_rows, masters):
    if len(standard_rows) != len(masters):
        raise RuntimeError(f"standard export rows ({len(standard_rows)}) differ from available Masters ({len(masters)})")
    for std, m in zip(standard_rows, masters):
        if (std[0] or "").lstrip("'") != m["title"].lstrip("'"):
            raise RuntimeError("standard export row order does not match the available Masters")


def _sorted_counts(values):
    return [name for name, _count in Counter(v for v in values if v).most_common()]


def _asset_labels(masters):
    labels = _sorted_counts([a for m in masters for a in (m["assets"].split("؛ ") if m["assets"] else [])])
    return labels[:ASSET_SLOTS]


# ---------------------------------------------------------------- workbook
def _coverage(values):
    """Share of rows with a value, in percent (one decimal place)."""
    total = len(values)
    filled = sum(1 for v in values if v not in (None, ""))
    return round(filled / total * 100, 1) if total else 0.0


# ---------------------------------------------------------------- expected values (tests and the report)
def expected_kpis(masters, *, sector=ALL_OPTION, owner=ALL_OPTION, kind=ALL_OPTION):
    def keep(m):
        return ((sector == ALL_OPTION or m["authority"] == sector) and (owner == ALL_OPTION or m["owner"] == owner)
                and (kind == ALL_OPTION or m["kind"] == kind))
    rows = [m for m in masters if keep(m)]
    return {
        "available": len(rows),
        "tender": sum(1 for m in rows if m["kind"] == KIND_LABELS["tender"]),
        "open": sum(1 for m in rows if m["kind"] == KIND_LABELS["open"]),
        "closing_30": sum(1 for m in rows if m["days"] is not None and 0 <= m["days"] <= 30),
        "booklet": sum(1 for m in rows if m["booklet"]),
    }
