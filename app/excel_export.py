"""AHDA-branded Excel presentation for the existing opportunity export."""

from __future__ import annotations

from datetime import date, datetime
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
from typing import Callable, Iterable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .source_links import best_first, export_link_text, link_target, public_source_links, resolve_preferred_source_link
from .authority_sector import authority_label_for

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.drawing.image import Image
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet


AHDA_TZ = ZoneInfo("Asia/Amman")
BRAND = {
    "depth": "124E5C",
    "bisht": "C39853",
    "sea": "378AA4",
    "lomy": "58A645",
    "oisis": "006E61",
    "jass": "D1CBBD",
    "red_rice": "AC1F25",
    "red_bread": "80192E",
    "tbina": "989899",
    "paper": "FFFFFF",
    "canvas": "F7F8F7",
    "green_tint": "E8F2E5",
    "red_tint": "F8E9E9",
    "gold_tint": "F5EFE4",
    "sea_tint": "E8F2F5",
    "neutral_tint": "F0EFEC",
}

HEADERS = [
    "اسم الفرصة", "الجهة المالكة", "القطاع", "النشاط", "النشاط الفرعي", "القطاع الفرعي", "نوع الفرصة",
    "المدينة", "الحي / الموقع", "المواقع التفصيلية", "مرحلة المشروع",
    "نموذج الاستثمار", "المساحة (م²)", "القيمة الاستثمارية", "العملة", "مدة العقد",
    "تاريخ النشر", "آخر موعد للتقديم", "الحالة", "الرقم المرجعي الرسمي", "معرّفات المصدر التقنية",
    "المصدر الرئيسي", "عدد المصادر", "المصادر", "رابط الفرصة", "سعر الكراسة (ريال)", "نوع الأصل أو الموقع",
    "الدولة", "المنطقة", "المحافظة", "المدينة / الموقع", "الحي", "حالة الموقع الجغرافي",
]

MAIN_WIDTHS = [42, 27, 20, 24, 22, 22, 22, 16, 24, 36, 20, 22, 17, 20, 12, 16, 16, 19, 17, 23, 34, 26, 14, 30, 34, 24, 24, 18, 22, 20, 24, 24, 25]
TEXT_COLUMNS = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 14, 18, 19, 20, 21, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32}
DATE_COLUMNS = {16, 17}
NUMBER_FORMATS = {
    12: '#,##0.## "م²"',
    13: '#,##0.##',
    15: '#,##0.## "سنة"',
    22: "0",
    25: "#,##0.##",
}
LOGO_PATH = Path(__file__).parent / "static" / "brand" / "ahda-logo-primary-excel.png"


def export_timestamp() -> datetime:
    return datetime.now(AHDA_TZ)


def _excel_date(value):
    """Convert ISO date/date-time strings to native Excel date values."""
    if not isinstance(value, str) or not value.strip():
        return value
    raw = value.strip()
    try:
        if "T" in raw or " " in raw:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=None)
        return date.fromisoformat(raw)
    except ValueError:
        return value


def _is_web_url(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value.strip())
        return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)
    except ValueError:
        return False


def _add_logo(sheet: Worksheet, anchor: str) -> None:
    if not LOGO_PATH.exists():
        return
    logo = Image(str(LOGO_PATH))
    aspect_ratio = logo.height / logo.width
    logo.width = 150
    logo.height = round(150 * aspect_ratio)
    sheet.add_image(logo, anchor)


def _apply_style(cell, style) -> None:
    if isinstance(style, Font):
        cell.font = style
        return
    cell.font, cell.fill, cell.alignment = style[:3]
    if len(style) > 3:
        cell.border = style[3]


def _style_title_block(sheet: Worksheet, exported_at: datetime, count: int) -> None:
    _add_logo(sheet, "A1")
    sheet["E1"] = "تقرير الفرص الاستثمارية في الأحساء"
    _apply_style(sheet["E1"], TITLE_STYLE)
    sheet["E2"] = "هيئة تطوير الأحساء"
    _apply_style(sheet["E2"], SUBTITLE_STYLE)
    sheet["E3"] = "قاعدة الفرص الاستثمارية الموحدة — بيانات منشورة من المصادر الرسمية"
    _apply_style(sheet["E3"], DESCRIPTION_STYLE)
    sheet["E4"] = "تاريخ التصدير"
    _apply_style(sheet["E4"], META_LABEL_STYLE)
    sheet["F4"] = exported_at.replace(tzinfo=None)
    _apply_style(sheet["F4"], META_VALUE_STYLE)
    sheet["F4"].number_format = "dd/mm/yyyy hh:mm"
    sheet["H4"] = "عدد الفرص"
    _apply_style(sheet["H4"], META_LABEL_STYLE)
    sheet["I4"] = count
    _apply_style(sheet["I4"], META_VALUE_STYLE)
    sheet["I4"].number_format = "#,##0"
    sheet["K4"] = "النطاق"
    _apply_style(sheet["K4"], META_LABEL_STYLE)
    sheet["L4"] = "جميع الفرص الرئيسية غير المدمجة"
    _apply_style(sheet["L4"], META_VALUE_STYLE)
    sheet["L4"].alignment = Alignment(horizontal="right", vertical="center", wrap_text=True, readingOrder=2)
    for row, height in {1: 32, 2: 23, 3: 22, 4: 28, 5: 8}.items():
        sheet.row_dimensions[row].height = height
    for col in range(1, len(HEADERS) + 1):
        sheet.cell(5, col).border = GOLD_RULE


def _style_metadata_sheet(sheet: Worksheet, exported_at: datetime, count: int) -> None:
    sheet.sheet_view.rightToLeft = True
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.tabColor = BRAND["bisht"]
    sheet.column_dimensions["A"].width = 32
    sheet.column_dimensions["B"].width = 78
    sheet.column_dimensions["C"].width = 24
    _add_logo(sheet, "A1")
    sheet["D1"] = "معلومات التقرير"
    sheet["D1"]._style = TITLE_STYLE
    sheet["D2"] = "هيئة تطوير الأحساء"
    sheet["D2"]._style = SUBTITLE_STYLE
    for row, height in {1: 34, 2: 24, 3: 12, 4: 8}.items():
        sheet.row_dimensions[row].height = height

    sections = [
        (5, "معلومات عامة"),
        (10, "عوامل التصفية المطبقة"),
        (14, "ملاحظات التقرير"),
    ]
    for row, title in sections:
        _apply_style(sheet.cell(row, 1, title), (SECTION_STYLE, PatternFill("solid", fgColor=BRAND["depth"]), Alignment(horizontal="right", vertical="center", readingOrder=2), Border(bottom=GOLD_MEDIUM)))
        sheet.row_dimensions[row].height = 24

    pairs = [
        (6, "اسم التقرير", "تقرير الفرص الاستثمارية في الأحساء"),
        (7, "تاريخ التصدير", exported_at.replace(tzinfo=None)),
        (8, "عدد الفرص", count),
        (9, "المستخدم", "غير معروض حفاظًا على الخصوصية"),
        (11, "النطاق", "جميع الفرص الرئيسية غير المدمجة"),
        (12, "عوامل تصفية البحث", "لا يمرر مسار التصدير الحالي مرشحات واجهة البحث"),
        (13, "الحالة / القطاع / المصدر / الموقع", "الكل"),
        (15, "تعريف العدد", "إجمالي الفرص هو عدد الفرص الرئيسية غير المدمجة في هذا الملف."),
        (16, "المصدر", "تم تجميع الفرص من مصادر رسمية؛ يُرجى فتح الرابط الرسمي للتحقق من أحدث تفاصيل كل فرصة."),
        (17, "تنبيه الخط", "يعتمد عرض Ahda Text على توفر الخط في الجهاز الذي يفتح المصنف؛ قد يستخدم Excel خطًا بديلًا عند غيابه."),
    ]
    for row, label, value in pairs:
        _apply_style(sheet.cell(row, 1, label), META_LABEL_STYLE)
        cell = sheet.cell(row, 2, value)
        _apply_style(cell, META_VALUE_STYLE)
        if row == 7:
            cell.number_format = "dd/mm/yyyy hh:mm"
        elif row == 8:
            cell.number_format = "#,##0"
        cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True, readingOrder=2)
        sheet.row_dimensions[row].height = 30 if row in {12, 15, 16, 17} else 24
    sheet.freeze_panes = "A5"
    sheet.print_area = "A1:B17"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_margins.left = 0.3
    sheet.page_margins.right = 0.3
    sheet.page_margins.top = 0.45
    sheet.page_margins.bottom = 0.45
    sheet.oddFooter.left.text = "هيئة تطوير الأحساء"
    sheet.oddFooter.right.text = "&P من &N"


def build_opportunities_workbook(
    opportunities: Iterable,
    source_fact_summary: Callable,
    spreadsheet_safe: Callable,
    exported_at: datetime | None = None,
    canonicalize: Callable | None = None,
    geography_for: Callable | None = None,
    not_found_ids=frozenset(),
) -> Workbook:
    """Build a styled workbook with distinct Sector and Activity columns."""
    exported_at = exported_at or export_timestamp()
    records = list(opportunities)
    canonicalize = canonicalize or (lambda dimension, value: value)
    if geography_for is None:
        from .geography import resolve_master_geography
        geography_for = lambda opportunity: resolve_master_geography(getattr(opportunity, "city", None), getattr(opportunity, "district", None))
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "الفرص الاستثمارية"
    sheet.sheet_view.rightToLeft = True
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.tabColor = BRAND["depth"]
    sheet.freeze_panes = "A7"
    sheet.sheet_view.zoomScale = 85
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_margins.left = 0.25
    sheet.page_margins.right = 0.25
    sheet.page_margins.top = 0.45
    sheet.page_margins.bottom = 0.45
    sheet.page_margins.header = 0.2
    sheet.page_margins.footer = 0.2
    sheet.oddFooter.left.text = "هيئة تطوير الأحساء"
    sheet.oddFooter.right.text = "صفحة &P من &N"
    sheet.print_title_rows = "6:6"

    for column, width in enumerate(MAIN_WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    _style_title_block(sheet, exported_at, len(records))

    for column, header in enumerate(HEADERS, start=1):
        cell = sheet.cell(6, column, header)
        _apply_style(cell, TABLE_HEADER_STYLE)
    sheet.row_dimensions[6].height = 30

    for row_index, opportunity in enumerate(records, start=7):
        values = _opportunity_export_values(
            opportunity, source_fact_summary, spreadsheet_safe, canonicalize, geography_for, not_found_ids=not_found_ids)
        for column, raw_value in enumerate(values, start=1):
            value = spreadsheet_safe(raw_value)
            cell = sheet.cell(row_index, column, value)
            _apply_style(cell, DATA_EVEN_STYLE if row_index % 2 == 0 else DATA_ODD_STYLE)
            cell.alignment = TEXT_ALIGNMENT if column - 1 in TEXT_COLUMNS else NUMERIC_ALIGNMENT
            if column - 1 in DATE_COLUMNS:
                cell.number_format = "dd/mm/yyyy hh:mm" if isinstance(value, datetime) else "dd/mm/yyyy"
            elif column - 1 in NUMBER_FORMATS and value is not None:
                cell.number_format = NUMBER_FORMATS[column - 1]
            elif column == 20:
                cell.number_format = "@"
            if column == 1:
                cell.font = DATA_TITLE_FONT
            if column in {1, 2, 4, 8, 9, 23, 24, 25}:
                cell.alignment = WRAPPED_TEXT_ALIGNMENT
            target = link_target(raw_value) if column == 25 else None
            if target:
                cell.hyperlink = target
                cell.font = HYPERLINK_FONT
        sheet.row_dimensions[row_index].height = 34

    last_row = max(6, 6 + len(records))
    sheet.auto_filter.ref = f"A6:AG{last_row}"
    sheet.print_area = f"A1:X{last_row}"
    if not records:
        sheet["A7"] = "لا توجد فرص مطابقة لعوامل التصفية المحددة."
        _apply_style(sheet["A7"], EMPTY_STYLE)
        sheet.row_dimensions[7].height = 26
        sheet.print_area = "A1:X7"
    if records:
        for formula, fill, font_color in STATUS_RULES:
            sheet.conditional_formatting.add(
                f"S7:S{last_row}",
                FormulaRule(formula=[formula], fill=PatternFill("solid", fgColor=fill), font=Font(name="Ahda Text", color=font_color, bold=True)),
            )
        for formula, fill, font_color in DEADLINE_RULES:
            sheet.conditional_formatting.add(
                f"O7:O{last_row}",
                FormulaRule(formula=[formula], fill=PatternFill("solid", fgColor=fill), font=Font(name="Ahda Text", color=font_color, bold=True)),
            )

    metadata = workbook.create_sheet("معلومات التقرير")
    _style_metadata_sheet(metadata, exported_at, len(records))
    workbook.active = 0
    workbook.properties.title = "تقرير الفرص الاستثمارية في الأحساء"
    workbook.properties.subject = "تصدير بيانات الفرص الاستثمارية"
    workbook.properties.creator = "هيئة تطوير الأحساء"
    return workbook


from .furas_duration import display_duration  # D1: months for Furas investments, "غير واضح المدة" for rentals


# Shared export rules. Each one is the same expression the opportunities list (app/main.py opp_json) uses, so an export
# cell equals the list value. The XLSX and the CSV both call these; tests/test_export_matches_list.py pins them.
def export_city(opportunity, geography) -> str:
    """List rule: the geography display location, else the locality/governorate when confirmed, else "غير محدد"."""
    geography = geography or {}
    if geography.get("display_location"):
        return geography["display_location"]
    if geography.get("confirmed"):
        return geography.get("locality") or geography.get("governorate") or "غير محدد"
    return "غير محدد"


def export_sector(opportunity) -> str:
    """List rule: the authority sector label (not the raw source sector).

    Objects that are not attached to a session (test doubles) have no stored authority sector, so they take the same
    fallback authority_label_for uses when nothing is stored."""
    prefetched = getattr(opportunity, "_export_authority_sector", None)
    if prefetched is not None:  # the export batch loaded the stored value with its other per-row facts
        return prefetched
    from sqlalchemy import inspect as sa_inspect
    state = sa_inspect(opportunity, raiseerr=False)
    if state is None or state.session is None:
        from .standardization import canonical_value
        return canonical_value("sector", opportunity.sector)
    return authority_label_for(opportunity)


def export_sub_activity(opportunity, canonicalize) -> str | None:
    value = getattr(opportunity, "sub_activity", None)
    return canonicalize("sub_activity", value) if value else None


def export_subsector(opportunity, canonicalize) -> str | None:
    return canonicalize("subsector", opportunity.subsector) if opportunity.subsector else None


def export_booklet_price(payload):
    """List rule: the verified booklet amount in SAR when the source states one (a number); otherwise the list's label:
    "مجانية" (free), "بمقابل" (paid, no amount stated), "لا تتطلب كراسة", or "غير محدد" (missing)."""
    if payload is None:
        from .booklet_price import public_price_for
        payload = public_price_for(None)
    return payload["amount"] if payload.get("amount") is not None else payload["label"]


def export_sources(opportunity, not_found_ids=frozenset()) -> str:
    """List rule: source names in the public link order (most recent record first within each source)."""
    return " | ".join(record.source.source_name_ar for record, _link in best_first(public_source_links(opportunity.source_records, not_found_ids))
                      if record.source is not None)


def _opportunity_export_values(opportunity, source_fact_summary, spreadsheet_safe, canonicalize, geography_for, include_source_ids=True, not_found_ids=frozenset()):
    details = source_fact_summary(opportunity)
    geography = geography_for(opportunity) or {}
    confirmed_location = bool(geography.get("confirmed"))
    values = [
        opportunity.title_ar,
        canonicalize("owner", opportunity.opportunity_owner),
        export_sector(opportunity),
        canonicalize("activity", getattr(opportunity, "activity", None)),
        export_sub_activity(opportunity, canonicalize),
        export_subsector(opportunity, canonicalize),
        canonicalize("opportunity_type", opportunity.opportunity_type),
        export_city(opportunity, geography),
        opportunity.location_description if confirmed_location else None,
        details["locations"],
        details["stages"],
        canonicalize("investment_model", getattr(opportunity, "investment_model", None)),
        opportunity.land_area_sqm,
        opportunity.investment_value,
        opportunity.currency if opportunity.investment_value is not None else None,
        display_duration(opportunity)["duration_text"],
        _excel_date(opportunity.publication_date),
        _excel_date(opportunity.submission_deadline),
        canonicalize("status", opportunity.status),
        str(opportunity.reference_number) if opportunity.reference_number is not None else None,
        # Technical source ids stay in the internal (admin/analyst) export only; the column keeps its position.
        (" | ".join(
            record.source_opportunity_id
            if ":" in record.source_opportunity_id
            else f"{record.source.source_key}:{record.source_opportunity_id}"
            for record in opportunity.source_records
        ) if include_source_ids else None),
        canonicalize("publication_platform", opportunity.primary_publication_platform),
        len(opportunity.source_records),
        export_sources(opportunity, not_found_ids),
        export_link_text(resolve_preferred_source_link(opportunity.source_records, not_found_ids)) or "",
        export_booklet_price(getattr(opportunity, "_export_booklet_price", None)),
        " | ".join(sorted({item.asset_type.label_ar for item in getattr(opportunity, "asset_facility_type_assignments", []) if item.asset_type and item.asset_type.active}, key=lambda value: (value,))) or "غير محدد",
        geography.get("country"), geography.get("region"), geography.get("governorate"),
        geography.get("display_location") or geography.get("locality") or geography.get("governorate") or "غير محدد",
        geography.get("district"), geography.get("status_ar") or geography.get("status"),
    ]
    return values


def _write_only_cell(sheet, value=None, style=None, alignment=None, number_format=None, hyperlink=None):
    cell = WriteOnlyCell(sheet, value=value)
    if style is not None:
        _apply_style(cell, style)
    if alignment is not None:
        cell.alignment = alignment
    if number_format is not None:
        cell.number_format = number_format
    if hyperlink:
        cell.hyperlink = hyperlink
    return cell


@contextmanager
def _write_only_scratch_in_export_directory(path, scratch_directory=None):
    """Keep openpyxl's worksheet XML scratch files beside the private XLSX."""
    from openpyxl.worksheet import _writer

    destination = path if isinstance(path, (str, os.PathLike)) else getattr(path, "name", None)
    if scratch_directory is None:
        if not isinstance(destination, (str, os.PathLike)):
            raise TypeError("write-only XLSX output needs a path or an explicit scratch directory")
        scratch_directory = Path(destination).resolve().parent
    else:
        scratch_directory = Path(scratch_directory).resolve()
    original_factory = _writer.create_temporary_file

    def create_private_temporary_file(suffix=""):
        descriptor, filename = tempfile.mkstemp(prefix="openpyxl-", suffix=suffix, dir=scratch_directory)
        os.close(descriptor)
        _writer.ALL_TEMP_FILES.append(filename)
        return filename

    _writer.create_temporary_file = create_private_temporary_file
    try:
        yield
    finally:
        _writer.create_temporary_file = original_factory


def build_opportunities_workbook_write_only(
    path,
    opportunities: Iterable,
    opportunity_count: int,
    source_fact_summary: Callable,
    spreadsheet_safe: Callable,
    exported_at: datetime | None = None,
    canonicalize: Callable | None = None,
    geography_for: Callable | None = None,
    applied_filters_text: str = "",
    scratch_directory=None,
    include_source_ids: bool = True,
    not_found_ids=frozenset(),
) -> None:
    """Write an incremental workbook and keep its scratch files in its private directory."""
    with _write_only_scratch_in_export_directory(path, scratch_directory):
        return _build_opportunities_workbook_write_only(
            path, opportunities, opportunity_count, source_fact_summary, spreadsheet_safe,
            exported_at, canonicalize, geography_for, applied_filters_text, include_source_ids,
            not_found_ids=not_found_ids)


def _build_opportunities_workbook_write_only(
    path,
    opportunities: Iterable,
    opportunity_count: int,
    source_fact_summary: Callable,
    spreadsheet_safe: Callable,
    exported_at: datetime | None = None,
    canonicalize: Callable | None = None,
    geography_for: Callable | None = None,
    applied_filters_text: str = "",
    include_source_ids: bool = True,
    not_found_ids=frozenset(),
) -> None:
    """Write the established workbook incrementally to a path with bounded cell memory."""
    exported_at = exported_at or export_timestamp()
    canonicalize = canonicalize or (lambda dimension, value: value)
    if geography_for is None:
        from .geography import resolve_master_geography
        geography_for = lambda opportunity: resolve_master_geography(
            getattr(opportunity, "city", None), getattr(opportunity, "district", None))

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("الفرص الاستثمارية")
    last_row = max(6, 6 + opportunity_count)
    # WriteOnlyWorksheet does not retain a cell grid; set its dimension before
    # the first append so it is serialized for read-only workbook consumers.
    sheet.calculate_dimension = lambda: f"A1:AG{max(7,last_row)}"
    sheet.sheet_view.rightToLeft = True
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.tabColor = BRAND["depth"]
    sheet.freeze_panes = "A7"
    sheet.sheet_view.zoomScale = 85
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = Worksheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_margins.left = 0.25
    sheet.page_margins.right = 0.25
    sheet.page_margins.top = 0.45
    sheet.page_margins.bottom = 0.45
    sheet.page_margins.header = 0.2
    sheet.page_margins.footer = 0.2
    sheet.oddFooter.left.text = "هيئة تطوير الأحساء"
    sheet.oddFooter.right.text = "صفحة &P من &N"
    sheet.print_title_rows = "6:6"
    for column, width in enumerate(MAIN_WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    if LOGO_PATH.exists():
        logo = Image(str(LOGO_PATH))
        aspect_ratio = logo.height / logo.width
        logo.width = 150
        logo.height = round(150 * aspect_ratio)
        sheet.add_image(logo, "A1")

    title_rows = []
    for row_number in range(1, 6):
        cells = [None] * len(HEADERS)
        if row_number == 1:
            cells[4] = _write_only_cell(sheet, "تقرير الفرص الاستثمارية في الأحساء", TITLE_STYLE)
        elif row_number == 2:
            cells[4] = _write_only_cell(sheet, "هيئة تطوير الأحساء", SUBTITLE_STYLE)
        elif row_number == 3:
            cells[4] = _write_only_cell(sheet, "قاعدة الفرص الاستثمارية الموحدة — بيانات منشورة من المصادر الرسمية", DESCRIPTION_STYLE)
        elif row_number == 4:
            cells[4] = _write_only_cell(sheet, "تاريخ التصدير", META_LABEL_STYLE)
            cells[5] = _write_only_cell(sheet, exported_at.replace(tzinfo=None), META_VALUE_STYLE,
                                        number_format="dd/mm/yyyy hh:mm")
            cells[7] = _write_only_cell(sheet, "عدد الفرص", META_LABEL_STYLE)
            cells[8] = _write_only_cell(sheet, opportunity_count, META_VALUE_STYLE, number_format="#,##0")
            cells[10] = _write_only_cell(sheet, "النطاق", META_LABEL_STYLE)
            cells[11] = _write_only_cell(sheet, "جميع الفرص الرئيسية غير المدمجة", META_VALUE_STYLE,
                                         Alignment(horizontal="right", vertical="center", wrap_text=True, readingOrder=2))
        elif row_number == 5:
            cells = [_write_only_cell(sheet, None) for _ in range(len(HEADERS))]
            for cell in cells:
                cell.border = GOLD_RULE
        title_rows.append(cells)
    for row_number, height in {1: 32, 2: 23, 3: 22, 4: 28, 5: 8}.items():
        sheet.row_dimensions[row_number].height = height
    for cells in title_rows:
        sheet.append(cells)

    sheet.row_dimensions[6].height = 30
    sheet.append([_write_only_cell(sheet, header, TABLE_HEADER_STYLE) for header in HEADERS])
    if opportunity_count == 0:
        empty = _write_only_cell(sheet, "لا توجد فرص مطابقة لعوامل التصفية المحددة.", EMPTY_STYLE)
        sheet.row_dimensions[7].height = 26
        sheet.append([empty] + [None] * (len(HEADERS) - 1))

    for row_index, opportunity in enumerate(opportunities, start=7):
        raw_values = _opportunity_export_values(
            opportunity, source_fact_summary, spreadsheet_safe, canonicalize, geography_for, include_source_ids,
            not_found_ids=not_found_ids)
        cells = []
        for column, raw_value in enumerate(raw_values, start=1):
            value = spreadsheet_safe(raw_value)
            style = DATA_EVEN_STYLE if row_index % 2 == 0 else DATA_ODD_STYLE
            alignment = TEXT_ALIGNMENT if column - 1 in TEXT_COLUMNS else NUMERIC_ALIGNMENT
            number_format = None
            if column - 1 in DATE_COLUMNS:
                number_format = "dd/mm/yyyy hh:mm" if isinstance(value, datetime) else "dd/mm/yyyy"
            elif column - 1 in NUMBER_FORMATS and value is not None:
                number_format = NUMBER_FORMATS[column - 1]
            elif column == 20:
                number_format = "@"
            if column in {1, 2, 4, 8, 9, 23, 24, 25}:
                alignment = WRAPPED_TEXT_ALIGNMENT
            hyperlink = None
            if column == 1:
                style = (DATA_TITLE_FONT, *style[1:])
            if column == 25 and link_target(raw_value):
                hyperlink = link_target(raw_value)
                style = (HYPERLINK_FONT, *style[1:])
            cells.append(_write_only_cell(sheet, value, style, alignment, number_format, hyperlink))
        sheet.row_dimensions[row_index].height = 34
        sheet.append(cells)

    sheet.auto_filter.ref = f"A6:AG{last_row}"
    sheet.print_area = f"A1:X{last_row if opportunity_count else 7}"
    if opportunity_count:
        for formula, fill, font_color in STATUS_RULES:
            sheet.conditional_formatting.add(
                f"S7:S{last_row}", FormulaRule(formula=[formula], fill=PatternFill("solid", fgColor=fill),
                                                font=Font(name="Ahda Text", color=font_color, bold=True)))
        for formula, fill, font_color in DEADLINE_RULES:
            sheet.conditional_formatting.add(
                f"O7:O{last_row}", FormulaRule(formula=[formula], fill=PatternFill("solid", fgColor=fill),
                                                font=Font(name="Ahda Text", color=font_color, bold=True)))

    metadata = workbook.create_sheet("معلومات التقرير")
    metadata.sheet_view.rightToLeft = True
    metadata.sheet_view.showGridLines = False
    metadata.sheet_properties.tabColor = BRAND["bisht"]
    metadata.freeze_panes = "A5"
    metadata.calculate_dimension = lambda: "A1:D17"
    metadata.column_dimensions["A"].width = 32
    metadata.column_dimensions["B"].width = 78
    metadata.column_dimensions["C"].width = 24
    if LOGO_PATH.exists():
        logo = Image(str(LOGO_PATH))
        aspect_ratio = logo.height / logo.width
        logo.width = 150
        logo.height = round(150 * aspect_ratio)
        metadata.add_image(logo, "A1")
    metadata_rows = {}
    metadata_rows[1] = [None, None, None, _write_only_cell(metadata, "معلومات التقرير")]
    metadata_rows[2] = [None, None, None, _write_only_cell(metadata, "هيئة تطوير الأحساء")]
    for row, title in ((5, "معلومات عامة"), (10, "عوامل التصفية المطبقة"), (14, "ملاحظات التقرير")):
        metadata_rows[row] = [_write_only_cell(metadata, title, (
            SECTION_STYLE, PatternFill("solid", fgColor=BRAND["depth"]),
            Alignment(horizontal="right", vertical="center", readingOrder=2), Border(bottom=GOLD_MEDIUM)))] + [None]
    metadata_pairs = [
        (6, "اسم التقرير", "تقرير الفرص الاستثمارية في الأحساء"),
        (7, "تاريخ التصدير", exported_at.replace(tzinfo=None)),
        (8, "عدد الفرص", opportunity_count),
        (9, "المستخدم", "غير معروض حفاظًا على الخصوصية"),
        (11, "النطاق", "جميع الفرص الرئيسية غير المدمجة" if not applied_filters_text else "الفرص المطابقة للمرشحات المحددة"),
        (12, "عوامل تصفية البحث", applied_filters_text or "لا توجد مرشحات"),
        (13, "الحالة / القطاع / المصدر / الموقع", "الكل"),
        (15, "تعريف العدد", "إجمالي الفرص هو عدد الفرص الرئيسية غير المدمجة في هذا الملف."),
        (16, "المصدر", "تم تجميع الفرص من مصادر رسمية؛ يُرجى فتح الرابط الرسمي للتحقق من أحدث تفاصيل كل فرصة."),
        (17, "تنبيه الخط", "يعتمد عرض Ahda Text على توفر الخط في الجهاز الذي يفتح المصنف؛ قد يستخدم Excel خطًا بديلًا عند غيابه."),
    ]
    for row, label, value in metadata_pairs:
        cell = _write_only_cell(metadata, label, META_LABEL_STYLE)
        val_cell = _write_only_cell(metadata, value, META_VALUE_STYLE,
                                    Alignment(horizontal="right", vertical="center", wrap_text=True, readingOrder=2))
        if row == 7:
            val_cell.number_format = "dd/mm/yyyy hh:mm"
        elif row == 8:
            val_cell.number_format = "#,##0"
        metadata_rows[row] = [cell, val_cell]
    for row, height in {1: 34, 2: 24, 3: 12, 4: 8, 5: 24, 10: 24, 14: 24}.items():
        metadata.row_dimensions[row].height = height
    for row in {6, 7, 8, 9, 11, 12, 13, 15, 16, 17}:
        metadata.row_dimensions[row].height = 30 if row in {12, 15, 16, 17} else 24
    for row in range(1, 18):
        metadata.append(metadata_rows.get(row, [None, None]))
    metadata.print_area = "A1:B17"
    metadata.page_setup.orientation = "landscape"
    metadata.page_setup.paperSize = Worksheet.PAPERSIZE_A4
    metadata.page_setup.fitToWidth = 1
    metadata.page_setup.fitToHeight = 1
    metadata.sheet_properties.pageSetUpPr.fitToPage = True
    metadata.page_margins.left = 0.3
    metadata.page_margins.right = 0.3
    metadata.page_margins.top = 0.45
    metadata.page_margins.bottom = 0.45
    metadata.oddFooter.left.text = "هيئة تطوير الأحساء"
    metadata.oddFooter.right.text = "&P من &N"

    workbook.active = 0
    workbook.properties.title = "تقرير الفرص الاستثمارية في الأحساء"
    workbook.properties.subject = "تصدير بيانات الفرص الاستثمارية"
    workbook.properties.creator = "هيئة تطوير الأحساء"
    workbook.save(path)


THIN_JASS = Side(style="thin", color=BRAND["jass"])
GOLD_MEDIUM = Side(style="medium", color=BRAND["bisht"])
GOLD_RULE = Border(bottom=Side(style="thin", color=BRAND["bisht"]))
TITLE_STYLE = Font(name="Ahda Text", size=20, bold=True, color=BRAND["depth"])
SUBTITLE_STYLE = Font(name="Ahda Text", size=12, color=BRAND["depth"])
DESCRIPTION_STYLE = Font(name="Ahda Text", size=10, color="66757A")
META_LABEL_STYLE = Font(name="Ahda Text", size=10, bold=True, color=BRAND["depth"])
META_VALUE_STYLE = Font(name="Ahda Text", size=10, color=BRAND["depth"])
SECTION_STYLE = Font(name="Ahda Text", size=12, bold=True, color="FFFFFF")
TABLE_HEADER_STYLE = (
    Font(name="Ahda Text", size=10, bold=True, color="FFFFFF"),
    PatternFill("solid", fgColor=BRAND["depth"]),
    Alignment(horizontal="center", vertical="center", wrap_text=True, readingOrder=2),
    Border(bottom=GOLD_MEDIUM),
)
DATA_ODD_STYLE = (
    Font(name="Ahda Text", size=9, color=BRAND["depth"]),
    PatternFill("solid", fgColor=BRAND["paper"]),
    Alignment(vertical="center", readingOrder=2),
    Border(bottom=THIN_JASS),
)
DATA_EVEN_STYLE = (
    Font(name="Ahda Text", size=9, color=BRAND["depth"]),
    PatternFill("solid", fgColor=BRAND["canvas"]),
    Alignment(vertical="center", readingOrder=2),
    Border(bottom=THIN_JASS),
)
DATA_TITLE_FONT = Font(name="Ahda Text", size=9, bold=True, color=BRAND["depth"])
HYPERLINK_FONT = Font(name="Ahda Text", size=9, color=BRAND["sea"], underline="single")
TEXT_ALIGNMENT = Alignment(horizontal="right", vertical="center", readingOrder=2)
NUMERIC_ALIGNMENT = Alignment(horizontal="center", vertical="center")
WRAPPED_TEXT_ALIGNMENT = Alignment(horizontal="right", vertical="center", wrap_text=True, readingOrder=2)
EMPTY_STYLE = (
    Font(name="Ahda Text", size=11, color=BRAND["depth"], italic=True),
    PatternFill("solid", fgColor=BRAND["neutral_tint"]),
    Alignment(horizontal="right", vertical="center", readingOrder=2),
)
STATUS_RULES = [
    ('$S7="متاحة"', BRAND["green_tint"], BRAND["oisis"]),
    ('$S7="منتهية"', BRAND["red_tint"], BRAND["red_bread"]),
    ('$S7="Expired"', BRAND["red_tint"], BRAND["red_bread"]),
    ('$S7="أزيلت من المصدر"', BRAND["neutral_tint"], BRAND["tbina"]),
    ('$S7="REMOVED_FROM_SOURCE"', BRAND["neutral_tint"], BRAND["tbina"]),
    ('$S7="غير محددة"', BRAND["neutral_tint"], BRAND["tbina"]),
]
DEADLINE_RULES = [
    ('AND(ISNUMBER($R7),$R7>=TODAY(),$R7<=TODAY()+7,NOT(OR($S7="منتهية",$S7="أزيلت من المصدر",$S7="REMOVED_FROM_SOURCE")))', BRAND["red_tint"], BRAND["red_bread"]),
    ('AND(ISNUMBER($R7),$R7>TODAY()+7,$R7<=TODAY()+14,NOT(OR($S7="منتهية",$S7="أزيلت من المصدر",$S7="REMOVED_FROM_SOURCE")))', BRAND["gold_tint"], BRAND["depth"]),
    ('AND(ISNUMBER($R7),$R7>TODAY()+14,$R7<=TODAY()+30,NOT(OR($S7="منتهية",$S7="أزيلت من المصدر",$S7="REMOVED_FROM_SOURCE")))', BRAND["sea_tint"], BRAND["depth"]),
]
