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

from .archive_rule import archive_condition
from .authority_sector import MULTI_SECTOR, OWNER_DECISIONS, PRIORITY_SECTORS, RULES, UNCLASSIFIED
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
    ("days", "الأيام حتى الإغلاق"),
]

DICTIONARY_NOTES = {
    "kind": ("منافسة أو فرصة مفتوحة أو قيد التحقق، حسب مصدر الفرصة وموعدها وحالتها", "نص",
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
    "days": ("عدد الأيام من تاريخ إنشاء الملف إلى آخر موعد للتقديم", "عدد", "المصادر الرسمية (آخر موعد للتقديم)",
             "لا تُحسب إن لم يُعرف الموعد"),
}

DEFINITIONS = [
    ("الفرص المتاحة", "عدد الفرص الموحّدة المتاحة حاليًا (غير المؤرشفة)، وفق قاعدة الأرشفة نفسها في المنصة."),
    ("منافسات", "الفرص المتاحة التي يحدّدها مصدرها كمنافسة (لها موعد تقديم معتمد)."),
    ("فرص استثمارية مفتوحة", "الفرص المتاحة المفتوحة لإبداء الاهتمام دون موعد تقديم معتمد."),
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
    """The 32 standard columns, from the same pipeline as GET /api/export.csv (contract unchanged)."""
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


def gather(db, *, today: date):
    """Available Masters in export order (by Master id), with the platform columns."""
    masters = db.scalars(select(Opportunity).where(
        Opportunity.merged_into_id.is_(None), archive_condition("current", today)).order_by(Opportunity.id)).all()
    ids = [m.id for m in masters]
    assets: dict[int, list[str]] = {}
    for oid, label in db.execute(select(OpportunityAssetFacilityType.opportunity_id, AssetFacilityType.label_ar).join(
            AssetFacilityType, AssetFacilityType.canonical_id == OpportunityAssetFacilityType.canonical_id)).all():
        assets.setdefault(oid, []).append(label)
    authority = {row.opportunity_id: row for row in db.scalars(select(OpportunityAuthoritySector)).all()}
    # The same published-booklet rule as the platform (investor level, not superseded, exact source record).
    from .main import _published_booklet_rows
    booklets: dict[int, str] = {}
    if ids:
        for oid, _level, url in db.execute(_published_booklet_rows().add_columns(OpportunityDocument.url).where(
                OpportunityDocument.opportunity_id.in_(ids)).order_by(OpportunityDocument.id)).all():
            booklets.setdefault(oid, url)
    keys_by_master: dict[int, list[str]] = {}
    if ids:
        for master_id, key in db.execute(select(SourceOpportunity.master_opportunity_id, Source.source_key).join(
                Source, Source.id == SourceOpportunity.source_id).where(SourceOpportunity.master_opportunity_id.in_(ids))).all():
            keys_by_master.setdefault(master_id, []).append(key)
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
def build(db, *, now_label: str, last_update_label: str, today: date | None = None) -> bytes:
    """Gather from the database, then assemble the workbook."""
    today = today or local_today()
    header, std_rows = standard_export_rows()
    masters = gather(db, today=today)
    _check_alignment(std_rows, masters)
    sources = [[s.source_name_ar or "", s.organization_name or "", s.source_type or "", s.base_url or "",
                "نعم" if s.enabled else "لا", s.coverage_status or "", s.technical_health or ""]
               for s in db.scalars(select(Source).order_by(Source.source_name_ar)).all()]
    return assemble(header=header, std_rows=std_rows, masters=masters, sources=sources,
                    now_label=now_label, last_update_label=last_update_label)


def assemble(*, header, std_rows, masters, sources, now_label: str, last_update_label: str) -> bytes:
    """Write the workbook from plain rows (no database access)."""
    import io as _io
    letters = {key: get_column_letter(len(header) + i + 1) for i, (key, _label) in enumerate(EXTRA_COLUMNS)}
    wb = Workbook()
    dash = wb.active
    dash.title = SHEET_DASH
    opp = wb.create_sheet(SHEET_OPP)
    src = wb.create_sheet(SHEET_SRC)
    dic = wb.create_sheet(SHEET_DICT)
    rules = wb.create_sheet(SHEET_RULES)
    defs = wb.create_sheet(SHEET_DEFS)
    lists = wb.create_sheet(SHEET_LISTS)
    lists.sheet_state = "hidden"

    _write_opportunities(opp, header, std_rows, masters)
    _write_names(wb, letters, n=len(masters))
    _write_sources(src, sources)
    _write_dictionary(dic, header, std_rows, masters, letters)
    _write_rules(rules)
    _write_definitions(defs)
    counts = _write_lists(lists, masters)
    _write_dashboard(dash, masters, counts, now_label=now_label, last_update_label=last_update_label)
    wb.calculation.fullCalcOnLoad = True
    buffer = _io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _write_names(wb, letters, *, n):
    first, last = 4, 3 + n

    def ref(column):
        return f"'{SHEET_OPP}'!${column}${first}:${column}${last}"
    for name, key in {"rngKind": "kind", "rngSector": "authority", "rngOwner": "owner", "rngAsset": "assets",
                      "rngBooklet": "booklet", "rngDays": "days"}.items():
        wb.defined_names[name] = DefinedName(name, attr_text=ref(letters[key]))
    wb.defined_names["critSector"] = DefinedName("critSector", attr_text=f"'{SHEET_LISTS}'!$E$2")
    wb.defined_names["critOwner"] = DefinedName("critOwner", attr_text=f"'{SHEET_LISTS}'!$E$3")
    wb.defined_names["critKind"] = DefinedName("critKind", attr_text=f"'{SHEET_LISTS}'!$E$4")


def _write_opportunities(ws, header, std_rows, masters):
    cols = list(header) + [label for _key, label in EXTRA_COLUMNS]
    rows = []
    for index, std in enumerate(std_rows):
        meta = masters[index]
        extra = [meta["kind"], meta["authority"], meta["rule"], meta["source_sector"], meta["owner"], meta["assets"],
                 meta["platform_id"], meta["booklet"], meta["days"]]
        rows.append(list(std) + extra)
    _support_sheet(ws, "الفرص المتاحة: صف لكل فرصة (الأعمدة القياسية الـ32 ثم أعمدة المنصة)", cols, rows,
                   "tblOpportunities", widths=[26] * len(cols))


def _write_sources(ws, rows):
    headers = ["المصدر", "الجهة المشغّلة", "نوع المصدر", "الرابط الأساسي", "مفعّل", "حالة التغطية", "الصحة التقنية"]
    _support_sheet(ws, "المصادر الرسمية (الحقول العامة كما تُصنَّف في صفحة المصادر)", headers, rows,
                   "tblSources", widths=[30] * len(headers))


def _coverage(values):
    total = len(values)
    filled = sum(1 for v in values if v not in (None, ""))
    return round(filled / total * 100, 1) if total else 0.0


def _write_dictionary(ws, header, std_rows, masters, letters):
    headers = ["العمود", "الاسم العربي", "التعريف", "النوع", "المصدر", "نسبة التغطية %", "ملاحظات"]
    rows = []
    for index, name in enumerate(header):
        values = [row[index] if index < len(row) else "" for row in std_rows]
        rows.append([get_column_letter(index + 1), name, "عمود من تصدير الفرص القياسي (32 عمودًا)", "نص",
                     "تصدير الفرص القياسي", _coverage(values), "لم يتغير عقد التصدير"])
    for key, label in EXTRA_COLUMNS:
        definition, kind, sources, note = DICTIONARY_NOTES[key]
        rows.append([letters[key], label, definition, kind, sources, _coverage([m[key] for m in masters]), note])
    rows.append(["", "عناصر مطلوبة غير متوفرة من المصادر الرسمية", "", "", "", "", ""])
    for name in ["الارتباط الاستراتيجي", "الاستثمار المتوقع المطلوب", "المدة الزمنية للتنفيذ", "العائد على الاستثمار",
                 "الشروط والأحكام", "نموذج الشراكة المقترح"]:
        rows.append(["", name, "غير متوفر من المصادر الرسمية", "", "", 0, "لا تُعرض قيمة مُختلقة"])
    rows.append(["", "عناصر متوفرة جزئيًا", "", "", "", "", ""])
    rows.append(["", "تاريخ الإغلاق (آخر موعد للتقديم)",
                 "متوفر لبعض الفرص فقط؛ لا يُعامل ENDDATE أو LASTRFPSELLDATE كموعد تقديم",
                 "تاريخ", "المصادر الرسمية", _coverage([m["deadline"] for m in masters]), "يظهر كما هو متوفر"])
    _support_sheet(ws, "قاموس البيانات: أعمدة ورقة «الفرص»", headers, rows, "tblDictionary",
                   widths=[10, 34, 60, 12, 36, 16, 40])


def _write_rules(ws):
    headers = ["رقم القاعدة", "الحقل", "الكلمات أو القيم", "القطاع", "ملاحظة"]
    rows = []
    for rule in RULES:
        field = "نوع الموقع" if rule.field == "asset_type" else "كلمة في العنوان (مطابقة كاملة للكلمة)"
        rows.append([rule.rule_id, field, "، ".join(rule.patterns), rule.target, rule.note])
    for master_id, decision in OWNER_DECISIONS.items():
        rows.append([decision["rule_id"], f"قرار المالك (معرّف الفرصة {master_id})", str(master_id),
                     decision["sector"], decision["reason"]])
    rows.append(["SOURCE", "القطاع المحدد في المصدر", "—", "كما ورد", "لا يُستبدل قطاع محدد في المصدر"])
    rows.append(["SOURCE-OTHER", "أخرى في المصدر دون قاعدة", "—", UNCLASSIFIED, "أخرى تصبح غير مصنف"])
    rows.append(["SOURCE-UNSPECIFIED", "بلا قطاع في المصدر", "—", "غير محدد", "لا يوجد قطاع"])
    _support_sheet(ws, "قواعد التصنيف حسب تصنيف الهيئة وقرارات المالك", headers, rows, "tblRules",
                   widths=[22, 34, 56, 22, 60])


def _write_definitions(ws):
    _support_sheet(ws, "التعريفات", ["المؤشر", "التعريف"], [list(item) for item in DEFINITIONS],
                   "tblDefinitions", widths=[30, 100])


def _write_lists(ws, masters):
    """Hidden helper sheet: dropdown sources, criteria cells and chart data (formulas)."""
    sectors = [ALL_OPTION] + sorted({m["authority"] for m in masters if m["authority"]})
    owners = [ALL_OPTION] + _sorted_counts([m["owner"] for m in masters])
    assets = _asset_labels(masters)
    headers = {"A1": "القطاع", "B1": "الجهة المالكة", "C1": "نوع الفرصة", "D1": "معيار", "E1": "القيمة",
               "G1": "فترة الإغلاق", "H1": "عدد", "K1": "نوع الفرصة", "L1": "عدد", "M1": "نوع الأصل", "N1": "عدد"}
    for coord, value in headers.items():
        ws[coord] = value
    for i, value in enumerate(sectors, start=2):
        ws.cell(i, 1, value)
    for i, value in enumerate(owners, start=2):
        ws.cell(i, 2, value)
    for i, value in enumerate(KIND_OPTIONS, start=2):
        ws.cell(i, 3, value)
    ws["D2"], ws["D3"], ws["D4"] = "القطاع", "الجهة المالكة", "نوع الفرصة"
    dash = f"'{SHEET_DASH}'"
    ws["E2"] = f'=IF({dash}!$C$5="{ALL_OPTION}","*",{dash}!$C$5)'
    ws["E3"] = f'=IF({dash}!$G$5="{ALL_OPTION}","*",{dash}!$G$5)'
    ws["E4"] = f'=IF({dash}!$K$5="{ALL_OPTION}","*",{dash}!$K$5)'
    for i, (label, _lo, _hi) in enumerate(DEADLINE_BUCKETS, start=2):
        ws.cell(i, 7, label)
    ws["G6"] = "الموعد غير محدد"
    for i, label in enumerate(KIND_OPTIONS[1:], start=2):
        ws.cell(i, 11, label)
    for i, label in enumerate(assets, start=2):
        ws.cell(i, 13, label)
    crit = "rngSector,critSector,rngOwner,critOwner,rngKind,critKind"
    for i, label in enumerate(KIND_OPTIONS[1:], start=2):
        ws.cell(i, 12, f'=COUNTIFS(rngSector,critSector,rngOwner,critOwner,rngKind,K{i})')
    for i, (_label, lo, hi) in enumerate(DEADLINE_BUCKETS, start=2):
        if hi is None:
            formula = f'=COUNTIFS({crit},rngDays,">={lo}")'
        else:
            formula = f'=COUNTIFS({crit},rngDays,">={lo}",rngDays,"<={hi}")'
        ws.cell(i, 8, formula)
    ws["H6"] = f'=COUNTIFS({crit},rngDays,"")'
    for i, _label in enumerate(assets, start=2):
        ws.cell(i, 14, f'=COUNTIFS({crit},rngAsset,"*"&M{i}&"*")')
    ws.sheet_properties.tabColor = PALETTE["bg"]
    return {"sectors": len(sectors), "owners": len(owners), "kinds": len(KIND_OPTIONS), "assets": len(assets)}


def _write_dashboard(ws, masters, counts, *, now_label, last_update_label):
    """Single-screen dashboard (1920x1080 at 100%): header, filters, KPIs, charts, lists, navigation."""
    lists = ws.parent[SHEET_LISTS]
    ws.sheet_view.rightToLeft = True
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 100
    ws.column_dimensions["A"].width = 2
    for col in range(2, 17):
        ws.column_dimensions[get_column_letter(col)].width = 13
    _paint(ws, "A1:Q45", PALETTE["bg"])
    for row in range(1, 46):
        ws.row_dimensions[row].height = 22
    ws.row_dimensions[2].height = 30
    ws.row_dimensions[8].height = 44
    if LOGO.exists():
        img = Image(str(LOGO))
        if img.height:
            ratio = 60 / img.height
            img.height, img.width = 60, int(img.width * ratio)
        ws.add_image(img, "P2")

    _put(ws, "B2", "لوحة الفرص الاستثمارية – محافظة الأحساء", size=24, bold=True, h="right", merge="B2:M3", wrap=False)
    _put(ws, "B4", f"آخر تحديث ناجح: {last_update_label}    ·    تاريخ إنشاء اللوحة: {now_label}", size=14,
         color=PALETTE["muted"], h="right", merge="B4:P4", wrap=False)

    filters = [("B5", "القطاع", "C5:E5", "A", counts["sectors"]),
               ("F5", "الجهة المالكة", "G5:I5", "B", counts["owners"]),
               ("J5", "نوع الفرصة", "K5:M5", "C", counts["kinds"])]
    for label_cell, label, merge, column, size in filters:
        value_cell = merge.split(":")[0]
        _put(ws, label_cell, label, size=14, bold=True, color=PALETTE["muted"], h="right")
        _put(ws, value_cell, ALL_OPTION, size=14, bold=True, fill=PALETTE["card"], merge=merge)
        dv = DataValidation(type="list", formula1=f"'{SHEET_LISTS}'!${column}$2:${column}${size}",
                            allow_blank=False, showErrorMessage=True,
                            errorTitle="اختيار غير صالح", error="اختر قيمة من القائمة.")
        ws.add_data_validation(dv)
        dv.add(value_cell)

    base = "rngSector,critSector,rngOwner,critOwner,rngKind,critKind"
    kpis = [
        ("B", "الفرص المتاحة", f"=COUNTIFS({base})", "من الفرص المتاحة ضمن المرشّحات", PALETTE["teal"]),
        ("E", "منافسات", f'=COUNTIFS({base},rngKind,"{KIND_LABELS["tender"]}")', "لها موعد تقديم معتمد", PALETTE["amber"]),
        ("H", "فرص استثمارية مفتوحة", f'=COUNTIFS({base},rngKind,"{KIND_LABELS["open"]}")', "مفتوحة لإبداء الاهتمام", PALETTE["coral"]),
        ("K", "تنتهي خلال 30 يومًا", f'=COUNTIFS({base},rngDays,">=0",rngDays,"<=30")', "آخر موعد للتقديم خلال 30 يومًا", PALETTE["blue"]),
        ("N", "فرص لها كراسة منشورة", f'=COUNTIFS({base},rngBooklet,"<>")', "كراسة شروط وأحكام معتمدة", PALETTE["teal"]),
    ]
    for start, label, formula, caption, accent in kpis:
        end = chr(ord(start) + 2)
        _put(ws, f"{start}7", label, size=14, bold=True, color=PALETTE["muted"], fill=PALETTE["card"], merge=f"{start}7:{end}7")
        _put(ws, f"{start}8", formula, size=32, bold=True, color=accent, fill=PALETTE["card"], merge=f"{start}8:{end}8", fmt="#,##0")
        _put(ws, f"{start}9", caption, size=14, color=PALETTE["muted"], fill=PALETTE["card"], merge=f"{start}9:{end}9")

    _put(ws, "B11", "توزيع الفرص حسب النوع", size=16, bold=True, h="right", merge="B11:F11")
    _put(ws, "G11", "القطاعات ذات الأولوية", size=16, bold=True, h="right", merge="G11:K11")
    _put(ws, "L11", "المواعيد النهائية", size=16, bold=True, h="right", merge="L11:P11")

    for i, sector in enumerate(PRIORITY_CARD_SECTORS):
        top = 12 + i * 2
        _put(ws, f"G{top}", sector, size=16, bold=True, h="right", fill=PALETTE["card"], merge=f"G{top}:H{top}")
        _put(ws, f"I{top}", f'=COUNTIFS(rngSector,"{sector}",rngOwner,critOwner,rngKind,critKind)', size=20, bold=True,
             color=PALETTE["teal"], fill=PALETTE["card"], fmt="#,##0")
        _put(ws, f"J{top}", f"=IFERROR(I{top}/$B$8,0)", size=16, bold=True, color=PALETTE["amber"],
             fill=PALETTE["card"], merge=f"J{top}:K{top}", fmt="0.0%")
        _put(ws, f"G{top + 1}", f'=IF(I{top}=0,"لا توجد فرص متاحة حالياً","من الفرص المتاحة ضمن المرشّحات")', size=14,
             color=PALETTE["muted"], fill=PALETTE["card"], merge=f"G{top + 1}:K{top + 1}")
    _put(ws, "G20",
         f'="القطاعات الأخرى: "&TEXT(COUNTIFS({base})-SUM(I12,I14,I16,I18)-COUNTIFS(rngSector,"{MULTI_SECTOR}",rngOwner,critOwner,rngKind,critKind),"#,##0")&" فرصة"'
         f'&"  ·  {MULTI_SECTOR}: "&TEXT(COUNTIFS(rngSector,"{MULTI_SECTOR}",rngOwner,critOwner,rngKind,critKind),"#,##0")',
         size=14, color=PALETTE["text"], fill=PALETTE["card"], merge="G20:K20")

    donut = DoughnutChart()
    donut.holeSize = 55
    donut.legend.position = "b"
    donut.add_data(Reference(lists, min_col=12, min_row=2, max_row=4), titles_from_data=False)
    donut.set_categories(Reference(lists, min_col=11, min_row=2, max_row=4))
    donut.dataLabels = DataLabelList()
    donut.dataLabels.showVal = True
    donut.height, donut.width = 8.5, 13
    ws.add_chart(donut, "B12")

    columns = BarChart()
    columns.type = "col"
    columns.legend = None
    columns.add_data(Reference(lists, min_col=8, min_row=2, max_row=6), titles_from_data=False)
    columns.set_categories(Reference(lists, min_col=7, min_row=2, max_row=6))
    columns.dataLabels = DataLabelList()
    columns.dataLabels.showVal = True
    columns.height, columns.width = 8.5, 12
    ws.add_chart(columns, "L12")

    assets = BarChart()
    assets.type = "bar"
    assets.legend = None
    last_asset_row = 1 + max(1, counts["assets"])
    assets.add_data(Reference(lists, min_col=14, min_row=2, max_row=last_asset_row), titles_from_data=False)
    assets.set_categories(Reference(lists, min_col=13, min_row=2, max_row=last_asset_row))
    assets.dataLabels = DataLabelList()
    assets.dataLabels.showVal = True
    assets.height, assets.width = 8.5, 17
    ws.add_chart(assets, "B28")

    _put(ws, "H27", "أكبر الجهات المالكة", size=16, bold=True, h="right", merge="H27:K27")
    _put(ws, "L27", "أقرب مواعيد الإغلاق", size=16, bold=True, h="right", merge="L27:P27")
    owners = [name for name, _c in Counter(m["owner"] for m in masters).most_common(6)]
    for i, name in enumerate(owners):
        row = 28 + i
        _put(ws, f"H{row}", name, size=14, h="right", fill=PALETTE["card"], merge=f"H{row}:J{row}")
        _put(ws, f"K{row}", f'=COUNTIFS(rngOwner,H{row},rngSector,critSector,rngKind,critKind)', size=16, bold=True,
             color=PALETTE["teal"], fill=PALETTE["card"], fmt="#,##0")
    dated = sorted([m for m in masters if m["days"] is not None and m["days"] >= 0], key=lambda m: m["days"])[:5]
    for i, m in enumerate(dated):
        row = 28 + i
        _put(ws, f"L{row}", m["title"][:70], size=14, h="right", fill=PALETTE["card"], merge=f"L{row}:N{row}")
        _put(ws, f"O{row}", m["deadline"], size=14, fill=PALETTE["card"])
        _put(ws, f"P{row}", m["days"], size=16, bold=True, color=PALETTE["amber"], fill=PALETTE["card"], fmt="0")
    if not dated:
        _put(ws, "L28", "لا توجد مواعيد تقديم قادمة ضمن الفرص المتاحة", size=14, color=PALETTE["muted"],
             fill=PALETTE["card"], merge="L28:P28")

    for coord, sheet, merge in [("B42", SHEET_OPP, "B42:C42"), ("D42", SHEET_SRC, "D42:E42"),
                                ("F42", SHEET_DICT, "F42:H42"), ("I42", SHEET_RULES, "I42:K42"),
                                ("L42", SHEET_DEFS, "L42:M42")]:
        ws.merge_cells(merge)
        _link(ws[coord], sheet, sheet)
    _put(ws, "N42", "المصدر: قاعدة الفرص الموحّدة في المنصة", size=14, color=PALETTE["muted"], h="right",
         merge="N42:P42")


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
