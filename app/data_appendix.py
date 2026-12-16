"""Excel data appendix (ملحق البيانات): the data behind the executive dashboard.

Five sheets, Arabic labels only, no dashboard and no hidden sheets: الفرص، المصادر، قاموس البيانات،
قواعد التصنيف، التعريفات. Header rows use the Depth color with white text; body rows are white or very
light, with dark Depth text. Every code is mapped to an Arabic label; a rule identifier keeps its ID in
brackets so it can be traced to the rules sheet.
"""
from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from .authority_sector import MULTI_SECTOR, OWNER_DECISIONS, RULES, UNCLASSIFIED
from .dashboard_workbook import DICTIONARY_NOTES, DEFINITIONS, EXTRA_COLUMNS, _coverage, gather, standard_export_rows

DEPTH = "124E5C"
LIGHT = "F6F3EC"
WHITE = "FFFFFF"
FONT = "Arial"

SHEET_OPP = "الفرص"
SHEET_SRC = "المصادر"
SHEET_DICT = "قاموس البيانات"
SHEET_RULES = "قواعد التصنيف"
SHEET_DEFS = "التعريفات"

COVERAGE_LABELS = {
    "COMPLETE_FOR_DEFINED_SCOPE": "مكتمل ضمن النطاق المحدد",
    "COMPLETE_PUBLIC_SOURCE": "مكتمل من المصدر العام",
    "PUBLIC_COVERAGE_LIMITED": "تغطية عامة محدودة",
    "UNKNOWN_COVERAGE": "تغطية غير معروفة",
}
HEALTH_LABELS = {"HEALTHY": "سليم", "WARNING": "تحذير", "UNKNOWN": "غير معروف", "FAILED": "متعطل"}
SOURCE_TYPE_LABELS = {
    "official_public_investment_opportunity_platform": "منصة فرص استثمارية رسمية عامة",
    "national_opportunity_platform": "منصة فرص وطنية",
    "real_estate_investment_and_partnership_source": "مصدر الاستثمار العقاري والشراكات",
    "ppp_privatisation_pipeline_source": "مصدر خطوط الشراكة مع القطاع الخاص والخصخصة",
    "national_value_chain_investment_source": "مصدر سلاسل القيمة الوطنية",
    "structured_opportunity_platform": "منصة فرص منظمة",
}
RULE_LABELS = {
    "SOURCE": "القطاع المحدد في المصدر",
    "SOURCE-OTHER": "أخرى في المصدر إلى غير مصنف",
    "SOURCE-UNSPECIFIED": "بلا قطاع في المصدر",
}


def arabic_coverage(value: str) -> str:
    return COVERAGE_LABELS.get(value or "", "غير معروف" if value else "")


def arabic_health(value: str) -> str:
    return HEALTH_LABELS.get(value or "", "غير معروف" if value else "")


def arabic_source_type(value: str) -> str:
    return SOURCE_TYPE_LABELS.get(value or "", "نوع مصدر آخر" if value else "")


def rule_label(rule_id: str) -> str:
    if not rule_id:
        return ""
    if rule_id in RULE_LABELS:
        return f"{RULE_LABELS[rule_id]} [{rule_id}]"
    for rule in RULES:
        if rule.rule_id == rule_id:
            return f"{rule.note} [{rule_id}]"
    for master_id, decision in OWNER_DECISIONS.items():
        if decision["rule_id"] == rule_id:
            return f"قرار المالك: {decision['reason'].replace('قرار المالك: ', '')} [{rule_id}]"
    return rule_id


def _fill(color):
    return PatternFill("solid", fgColor=color)


def _sheet(ws, title, headers, rows, table_name, widths):
    ws.sheet_view.rightToLeft = True
    ws.sheet_view.showGridLines = False
    last_col = get_column_letter(len(headers))
    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = title
    ws["A1"].font = Font(name=FONT, size=16, bold=True, color=WHITE)
    ws["A1"].fill = _fill(DEPTH)
    ws["A1"].alignment = Alignment(horizontal="right", vertical="center", readingOrder=2)
    ws.row_dimensions[1].height = 30
    for col, value in enumerate(headers, start=1):
        cell = ws.cell(row=3, column=col, value=value)
        cell.font = Font(name=FONT, size=14, bold=True, color=WHITE)
        cell.fill = _fill(DEPTH)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True, readingOrder=2)
    for r, row in enumerate(rows, start=4):
        band = _fill(LIGHT) if r % 2 == 0 else _fill(WHITE)
        for c, value in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=value)
            cell.font = Font(name=FONT, size=14, color=DEPTH)
            cell.fill = band
            cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True, readingOrder=2)
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[3].height = 36
    ws.freeze_panes = "A4"
    last_row = max(3 + len(rows), 4)
    table = Table(displayName=table_name, ref=f"A3:{last_col}{last_row}")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=False)
    ws.add_table(table)


def _opportunity_rows(header, std_rows, masters, letters):
    rows = []
    for index, std in enumerate(std_rows):
        meta = masters[index]
        rows.append(list(std) + [meta["kind"], meta["authority"], rule_label(meta["rule"]), meta["source_sector"],
                                 meta["owner"], meta["assets"], meta["platform_id"], meta["booklet"], meta.get("booklet_price", ""), meta.get("rent_per_m2", ""),
                                 meta["days"] if meta["days"] is not None else ""])
    return rows


def _sources_rows(db):
    from sqlalchemy import func, select
    from .models import Source, SourceOpportunity
    from .source_scope import visibility
    rows = []
    for source in db.scalars(select(Source).order_by(Source.source_name_ar)).all():
        ever = db.scalar(select(func.count(func.distinct(SourceOpportunity.master_opportunity_id))).where(
            SourceOpportunity.source_id == source.id, SourceOpportunity.master_opportunity_id.is_not(None))) or 0
        if not visibility(source.source_key, ever)["visible"]:
            continue
        rows.append([source.source_name_ar or "", source.organization_name or "", arabic_source_type(source.source_type),
                     source.base_url or "", "نعم" if source.enabled else "لا", arabic_coverage(source.coverage_status),
                     arabic_health(source.technical_health)])
    return rows


def build(db, *, today=None) -> bytes:
    from datetime import date as _date
    from .status_lifecycle import local_today
    today = today or local_today()
    header, std_rows = standard_export_rows()
    masters = gather(db, today=today)
    if len(std_rows) != len(masters):
        raise RuntimeError("standard export rows differ from the available Masters")
    sources = _sources_rows(db)
    return assemble(header=header, std_rows=std_rows, masters=masters, sources=sources)


def assemble(*, header, std_rows, masters, sources) -> bytes:
    letters = {key: get_column_letter(len(header) + i + 1) for i, (key, _label) in enumerate(EXTRA_COLUMNS)}
    wb = Workbook()
    opp = wb.active
    opp.title = SHEET_OPP
    src = wb.create_sheet(SHEET_SRC)
    dic = wb.create_sheet(SHEET_DICT)
    rules = wb.create_sheet(SHEET_RULES)
    defs = wb.create_sheet(SHEET_DEFS)

    cols = list(header) + [label for _key, label in EXTRA_COLUMNS]
    _sheet(opp, f"ملحق البيانات: الفرص المتاحة (الأعمدة القياسية الـ{len(header)} ثم أعمدة المنصة)", cols,
           _opportunity_rows(header, std_rows, masters, letters), "tblOpportunities", [26] * len(cols))

    _sheet(src, "المصادر الرسمية التي تخدم محافظة الأحساء", ["المصدر", "الجهة المشغّلة", "نوع المصدر", "الرابط الأساسي",
           "مفعّل", "حالة التغطية", "الصحة التقنية"], sources, "tblSources", [30, 30, 34, 34, 12, 26, 18])

    dict_rows = []
    for index, name in enumerate(header):
        values = [row[index] if index < len(row) else "" for row in std_rows]
        dict_rows.append([get_column_letter(index + 1), name, f"عمود من تصدير الفرص القياسي ({len(header)} عمودًا)", "نص",
                          "تصدير الفرص القياسي", _coverage(values), "لم يتغير عقد التصدير"])
    for key, label in EXTRA_COLUMNS:
        definition, kind, sources_txt, note = DICTIONARY_NOTES[key]
        dict_rows.append([letters[key], label, definition, kind, sources_txt,
                          _coverage([m.get(key, "") for m in masters]), note])
    dict_rows.append(["", "عناصر مطلوبة غير متوفرة من المصادر الرسمية", "", "", "", "", ""])
    for name in ["الارتباط الاستراتيجي", "الاستثمار المتوقع المطلوب", "المدة الزمنية للتنفيذ", "العائد على الاستثمار",
                 "الشروط والأحكام", "نموذج الشراكة المقترح"]:
        dict_rows.append(["", name, "غير متوفر من المصادر الرسمية", "", "", 0, "لا تُعرض قيمة مُختلقة"])
    dict_rows.append(["", "عناصر متوفرة جزئيًا", "", "", "", "", ""])
    dict_rows.append(["", "تاريخ الإغلاق (آخر موعد للتقديم)",
                      "متوفر لبعض الفرص فقط؛ لا يُعامل ENDDATE أو LASTRFPSELLDATE كموعد تقديم",
                      "تاريخ", "المصادر الرسمية", _coverage([m["deadline"] for m in masters]), "يظهر كما هو متوفر"])
    _sheet(dic, "قاموس البيانات: أعمدة ورقة «الفرص»",
           ["العمود", "الاسم العربي", "التعريف", "النوع", "المصدر", "نسبة التغطية %", "ملاحظات"], dict_rows,
           "tblDictionary", [10, 34, 60, 12, 36, 16, 40])

    rule_rows = []
    for rule in RULES:
        field = "نوع الموقع" if rule.field == "asset_type" else "كلمة في العنوان (مطابقة كاملة للكلمة)"
        rule_rows.append([rule_label(rule.rule_id), field, "، ".join(rule.patterns), rule.target, rule.note])
    for master_id, decision in OWNER_DECISIONS.items():
        rule_rows.append([rule_label(decision["rule_id"]), f"قرار المالك (معرّف الفرصة {master_id})", str(master_id),
                          decision["sector"], decision["reason"]])
    rule_rows.append([rule_label("SOURCE"), "القطاع المحدد في المصدر", "—", "كما ورد", "لا يُستبدل قطاع محدد في المصدر"])
    rule_rows.append([rule_label("SOURCE-OTHER"), "أخرى في المصدر دون قاعدة", "—", UNCLASSIFIED, "أخرى تصبح غير مصنف"])
    rule_rows.append([rule_label("SOURCE-UNSPECIFIED"), "بلا قطاع في المصدر", "—", "غير محدد", "لا يوجد قطاع"])
    _sheet(rules, "قواعد التصنيف حسب تصنيف الهيئة وقرارات المالك",
           ["رقم القاعدة", "الحقل", "الكلمات أو القيم", "القطاع", "ملاحظة"], rule_rows, "tblRules",
           [22, 34, 56, 22, 60])

    _sheet(defs, "التعريفات", ["المؤشر", "التعريف"], [list(item) for item in DEFINITIONS], "tblDefinitions", [30, 100])

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
