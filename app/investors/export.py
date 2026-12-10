"""Excel export of investor records (admin only). Every export is audited by the caller."""
from __future__ import annotations

import io

from openpyxl import Workbook

from ..models import AuditEvent  # noqa: F401  (imported so the audit table is known to this module's callers)

LIST_HEADERS = ["رقم", "الاسم", "البريد الإلكتروني", "الجوال", "الجهة", "الحالة", "تاريخ التسجيل", "آخر دخول",
                "نوع المستثمر", "الميزانية", "نوع الفرصة", "القطاعات", "الموقع", "موعد البدء"]


def workbook_bytes(headers: list[str], rows: list[list], title: str) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = title[:31]
    sheet.append(headers)
    for row in rows:
        sheet.append([("" if value is None else value) for value in row])
    for cell in sheet[1]:
        cell.font = cell.font.copy(bold=True)
    sheet.sheet_view.rightToLeft = True
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
