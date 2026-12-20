"""The Excel file «سجل التغييرات»: who changed what in strategy, permissions and role themes, in plain Arabic.

Rows are built from the audit log. Internal bookkeeping events are left out, and technical codes never reach a cell:
no ids, keys, routes, JSON or addresses. The styling comes from the opportunities export (app/excel_export.py).
"""
from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Alignment

from . import excel_export as style
from .models import AuditEvent, User
from .permissions import PERMISSIONS, load_matrix
from .themes import THEMES

RIYADH = ZoneInfo("Asia/Riyadh")
SHEET_NAME = "سجل التغييرات"
COLUMNS = ["التاريخ والوقت (بتوقيت السعودية)", "المستخدم", "الدور", "القسم", "ما الذي تغيّر",
           "القيمة السابقة", "القيمة الجديدة", "المصدر"]
WIDTHS = [22, 22, 20, 18, 60, 34, 34, 20]
SECTION_PERMS = "الصلاحيات"
SECTION_STRATEGY = "الاستراتيجية"
SECTION_THEMES = "مظهر الأدوار"
SECTION_ACCOUNTS = "الحسابات"
ROLE_UNKNOWN_AT_TIME = "غير مسجل"
SOURCE_LABEL = {"editor": "من المنصة", "script": "من خارج المنصة", "seed": "تهيئة تلقائية"}
HOUSE = {"alahsa": "الأحساء", "ahda": "هيئة تطوير الأحساء"}
BLOCK = {"pillars": "الركيزة", "enablers": "الممكّن"}
FIELD_NAMES = {"vision": "رؤية", "mission": "رسالة", "name": "اسم"}
STRATEGY_EVENTS = {
    "STRATEGY_CONTENT_UPDATED", "STRATEGY_FIELD_RESTORED", "STRATEGY_MAPPING_UPDATED", "STRATEGY_APPROVAL_CHANGED",
    "SEED_STRATEGY_CONTENT", "SEED_STRATEGY_MAPPING", "SEED_STRATEGY_APPROVAL", "SEED_STRATEGY_DESCRIPTIONS",
    "SEED_STRATEGY_CHANGE", "STRATEGY_STRUCTURE_CHANGED", "STRATEGY_HOUSE_RESTORED", "STRATEGY_STRUCTURE_MAPPING",
    "STRATEGY_APPROVAL_MIGRATED", "STRATEGY_NUMBERING_CHANGED", "SEED_STRATEGY_NUMBERING", "STRATEGY_HOUSE_VERSION",
}
HOUSE_FULL = {"alahsa": "البيت الاستراتيجي للأحساء", "ahda": "البيت الاستراتيجي لهيئة تطوير الأحساء"}
EVENTS = STRATEGY_EVENTS | {"SEED_ROLE_FEATURES", "SEED_ROLE_GRANTS", "SEED_ROLE_THEMES", "PERMISSIONS_MATRIX_SAVED",
                            "ROLE_THEMES_UPDATED", "USER_DISPLAY_NAME_CHANGED", "ROLE_LANDING_UPDATED", "SEED_ROLE_LANDING"}
PERMISSION_LABELS = {key: label for key, label, _group in PERMISSIONS}
NOT_RECORDED = "غير مسجَّل"


def field_label(path: str) -> str:
    parts = str(path or "").split(".")
    house = HOUSE.get(parts[0], parts[0]) if parts else ""
    if len(parts) == 2 and parts[1] in FIELD_NAMES:
        return f"{FIELD_NAMES[parts[1]]} {house}"
    if len(parts) == 3 and parts[1] == "values" and parts[2].isdigit():
        return f"القيمة {int(parts[2]) + 1} ({house})"
    if len(parts) >= 4 and parts[1] in BLOCK and parts[2].isdigit():
        base = f"{BLOCK[parts[1]]} {int(parts[2]) + 1} ({house})"
        if parts[3] == "title":
            return f"اسم {base}"
        if parts[3] == "description":
            return f"وصف {base}"
        if parts[3] == "objectives" and len(parts) == 6 and parts[4].isdigit():
            return f"نص الهدف {int(parts[4]) + 1} من {base}"
    return house or "حقل من صفحة الاستراتيجية"


def _text(value) -> str:
    text = "" if value is None else str(value)
    return text if text.strip() else "(فارغ)"


def _when(value) -> str:
    if not value:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(RIYADH).strftime("%Y-%m-%d %H:%M")


def build_rows(db) -> list[dict]:
    """One row per change, newest first. Pure reading: nothing is written."""
    from sqlalchemy import select
    matrix = load_matrix(db)
    from .permissions import REMOVED_ROLES
    # Old rows keep the stored role key; a removed role is shown with its label and «(دور محذوف)».
    role_labels = {key: f"{info['label']} (دور محذوف)" for key, info in REMOVED_ROLES.items()}
    role_labels.update({key: value.get("label") or "" for key, value in matrix["roles"].items()})
    events = db.scalars(select(AuditEvent).where(AuditEvent.event_type.in_(EVENTS))
                        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())).all()
    rows = []
    for event in events:
        meta = event.request_metadata or {}
        user = db.get(User, event.user_id) if event.user_id else None
        if event.user_id is None:
            who, role_key = "النظام", None
        elif user is None:
            who, role_key = "مستخدم محذوف", None
        else:
            who, role_key = (user.display_name or NOT_RECORDED), user.role
        role = role_labels.get(role_key, "") if role_key else "—"
        # The role the actor had when the change was made (stored on the event). Old events have none: «غير مسجل».
        if event.user_id is not None:
            stored = meta.get("actor_role")
            role = (role_labels.get(stored) or "دور محذوف") if stored else ROLE_UNKNOWN_AT_TIME
        source = SOURCE_LABEL.get(meta.get("client"), "تهيئة تلقائية" if event.event_type.startswith("SEED_") else NOT_RECORDED)
        base = {"at": _when(event.created_at), "user": who, "role": role or "—", "source": source}
        for change in _changes_of(event, meta, role_labels):
            rows.append({**base, **change})
    return rows


def _changes_of(event, meta: dict, role_labels: dict) -> list[dict]:
    kind = event.event_type
    row = lambda section, what, previous="—", new="—": {"section": section, "what": what, "previous": previous, "new": new}
    if kind == "STRATEGY_CONTENT_UPDATED":
        if "changes" not in meta:
            return [row(SECTION_STRATEGY, "تم حفظ محتوى صفحة الاستراتيجية")]
        return [row(SECTION_STRATEGY, f"تم تعديل {field_label(c.get('field'))}", _text(c.get("previous")), _text(c.get("new")))
                for c in meta.get("changes") or []]
    if kind == "STRATEGY_FIELD_RESTORED":
        if not meta.get("field"):
            return [row(SECTION_STRATEGY, "تم استرجاع النص الافتراضي لحقل من صفحة الاستراتيجية")]
        return [row(SECTION_STRATEGY, f"تم استرجاع النص الافتراضي لـ{field_label(meta['field'])}",
                    _text(meta.get("previous")), _text(meta.get("new")))]
    if kind == "STRATEGY_MAPPING_UPDATED":
        return [row(SECTION_STRATEGY, "تم تعديل ربط القطاعات بأهداف الاستراتيجية")]
    if kind == "STRATEGY_APPROVAL_CHANGED":
        approved = meta.get("approved")
        house = HOUSE_FULL.get(meta.get("house"), "الاستراتيجية")
        if approved is None:
            return [row(SECTION_STRATEGY, f"تم تغيير حالة اعتماد {house}")]
        if meta.get("reason") == "structure":
            return [row(SECTION_STRATEGY, f"عاد {house} إلى حالة بانتظار اعتماد الهيئة بعد تغيير في بنيته")]
        return [row(SECTION_STRATEGY, f"تم اعتماد {house} من الهيئة" if approved else f"تم إلغاء اعتماد {house} من الهيئة")]
    if kind == "STRATEGY_APPROVAL_MIGRATED":
        return [row(SECTION_STRATEGY, "تم فصل حالة الاعتماد لكل بيت على حدة، وبقيت الحالة الحالية لكلا البيتين")]
    if kind == "STRATEGY_NUMBERING_CHANGED":
        state = "تشغيل" if meta.get("shown") else "إيقاف"
        return [row(SECTION_STRATEGY, f"تم {state} إظهار الترقيم في {HOUSE_FULL.get(meta.get('house'), 'البيت الاستراتيجي')}")]
    if kind == "SEED_STRATEGY_NUMBERING":
        return [row(SECTION_STRATEGY, "تم إنشاء إعداد إظهار الترقيم الافتراضي لكل بيت")]
    if kind == "STRATEGY_HOUSE_VERSION":
        if not meta.get("baseline"):
            return []  # every other version is already listed as its own change
        return [row(SECTION_STRATEGY, f"تم حفظ «نسخة البداية» لـ{HOUSE_FULL.get(event.entity_id, 'البيت الاستراتيجي')}")]
    if kind == "SEED_STRATEGY_CONTENT":
        return [row(SECTION_STRATEGY, "تم إنشاء محتوى الاستراتيجية الافتراضي")]
    if kind == "SEED_STRATEGY_MAPPING":
        return [row(SECTION_STRATEGY, "تم إنشاء ربط القطاعات الافتراضي")]
    if kind == "SEED_STRATEGY_APPROVAL":
        return [row(SECTION_STRATEGY, "تم إنشاء حالة الاعتماد الافتراضية")]
    if kind == "SEED_STRATEGY_DESCRIPTIONS":
        return [row(SECTION_STRATEGY, "تمت إضافة نصوص افتراضية للأوصاف الفارغة")]
    if kind == "SEED_STRATEGY_CHANGE":
        return [row(SECTION_STRATEGY, "تم تحديث نص افتراضي سابق")]
    # Each structural change is one plain sentence (stored with the change). Its mapping part adds no row of its own.
    if kind in ("STRATEGY_STRUCTURE_CHANGED", "STRATEGY_HOUSE_RESTORED"):
        return [row(SECTION_STRATEGY, _text(meta.get("sentence")) or "تم تعديل بنية البيت الاستراتيجي")]
    if kind == "STRATEGY_STRUCTURE_MAPPING":
        return []
    if kind == "SEED_ROLE_FEATURES":
        return [row(SECTION_PERMS, "تم تسجيل صلاحيات الاستراتيجية الافتراضية")]
    if kind == "SEED_ROLE_GRANTS":
        return [row(SECTION_PERMS, "تم منح صلاحيات الاستراتيجية للأدوار الافتراضية")]
    if kind == "SEED_ROLE_THEMES":
        return [row(SECTION_THEMES, "تم تعيين التجربة الافتراضية لكل دور")]
    if kind == "ROLE_THEMES_UPDATED":
        out = []
        for change in meta.get("changes") or []:
            role = role_labels.get(change.get("role")) or "دور محذوف"
            before = THEMES.get(change.get("previous"), {}).get("label", "")
            after = THEMES.get(change.get("new"), {}).get("label", "")
            out.append(row(SECTION_THEMES, f"تم تغيير تجربة دور «{role}»", before or "—", after or "—"))
        return out
    if kind == "ROLE_LANDING_UPDATED":
        from .landing import PAGES
        page_label = {page["key"]: page["label"] for page in PAGES}
        out = []
        for change in meta.get("changes") or []:
            role = role_labels.get(change.get("role")) or "دور محذوف"
            out.append(row(SECTION_THEMES, f"تم تغيير الصفحة الأولى بعد الدخول لدور «{role}»",
                           page_label.get(change.get("previous"), "—"), page_label.get(change.get("new"), "—")))
        return out
    if kind == "SEED_ROLE_LANDING":
        return [row(SECTION_THEMES, "تم تحديد الصفحة الأولى الافتراضية لكل دور")]
    if kind == "USER_DISPLAY_NAME_CHANGED":
        before, after = event.before_json or {}, event.after_json or {}
        return [row(SECTION_ACCOUNTS, "تم تغيير الاسم الظاهر لأحد الحسابات", _text(before.get("display_name")), _text(after.get("display_name")))]
    if kind == "PERMISSIONS_MATRIX_SAVED":
        return _permission_rows(event.after_json or {}, role_labels)
    return []


def _permission_rows(after: dict, role_labels: dict) -> list[dict]:
    out = []
    for entry in after.get("changes") or []:
        label = entry.get("label") or role_labels.get(entry.get("role")) or "دور"
        kind = entry.get("change")
        if kind == "created":
            out.append({"section": SECTION_PERMS, "what": f"تم إنشاء دور «{label}»", "previous": "—", "new": "—"})
        elif kind == "deleted":
            out.append({"section": SECTION_PERMS, "what": f"تم حذف دور «{label}»", "previous": "—", "new": "—"})
        if entry.get("renamed_from"):
            out.append({"section": SECTION_PERMS, "what": f"تم تغيير اسم الدور «{entry['renamed_from']}» إلى «{label}»", "previous": "—", "new": "—"})
        for key in entry.get("added") or []:
            out.append({"section": SECTION_PERMS, "what": f"تم منح صلاحية «{PERMISSION_LABELS.get(key, 'صلاحية')}» لدور «{label}»",
                        "previous": "غير ممنوحة", "new": "ممنوحة"})
        for key in entry.get("removed") or []:
            out.append({"section": SECTION_PERMS, "what": f"تم سحب صلاحية «{PERMISSION_LABELS.get(key, 'صلاحية')}» من دور «{label}»",
                        "previous": "ممنوحة", "new": "غير ممنوحة"})
    return out


def build_workbook(rows: list[dict], exported_on: str, safe=lambda value: value) -> Workbook:
    book = Workbook()
    sheet = book.active
    sheet.title = SHEET_NAME
    sheet.sheet_view.rightToLeft = True
    sheet["A1"] = "سجل التغييرات"
    sheet["A1"].font = style.TITLE_STYLE
    sheet["A2"] = f"تاريخ التصدير: {exported_on}"
    sheet["A2"].font = style.DESCRIPTION_STYLE
    header_row = 4
    for column, title in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=header_row, column=column, value=title)
        style._apply_style(cell, style.TABLE_HEADER_STYLE)
        sheet.column_dimensions[cell.column_letter].width = WIDTHS[column - 1]
    keys = ["at", "user", "role", "section", "what", "previous", "new", "source"]
    for index, item in enumerate(rows):
        row_style = style.DATA_ODD_STYLE if index % 2 == 0 else style.DATA_EVEN_STYLE
        for column, key in enumerate(keys, start=1):
            cell = sheet.cell(row=header_row + 1 + index, column=column, value=safe(str(item.get(key, ""))))
            cell.font, cell.fill = row_style[0], row_style[1]
            cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True, readingOrder=2)
            cell.border = row_style[3]
    last = max(header_row + len(rows), header_row)
    sheet.freeze_panes = f"A{header_row + 1}"
    sheet.auto_filter.ref = f"A{header_row}:H{last}"
    return book


def export_bytes(db, safe=lambda value: value) -> tuple[bytes, str]:
    today = datetime.now(RIYADH).strftime("%Y-%m-%d")
    rows = build_rows(db)
    book = build_workbook(rows, today, safe)
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue(), f"سجل-التغييرات-{today}.xlsx"
