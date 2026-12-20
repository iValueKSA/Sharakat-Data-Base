"""Staff permissions: the catalog, the default roles, the route-to-permission map, and the stored role matrix.

The server is the source of truth. Every staff route resolves to one permission here (PERMISSION_RULES) and the
caller's role must hold it in the matrix. The matrix lives in the SystemSetting row `permissions.matrix` as JSON,
versioned; each save writes one audit event listing the changes. Built-in `admin` (مشرف) is locked: it always holds
every permission. `investor` accounts are a separate system and are never part of this matrix.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from sqlalchemy import select

from .audit_origin import current_origin

MATRIX_KEY = "permissions.matrix"
ADMIN_ROLE = "admin"
RESERVED_ROLE_KEYS = frozenset({"admin", "investor", "admin_token", "system"})
ROLE_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
MAX_ROLE_LABEL = 80
MAX_ROLE_DESCRIPTION = 240

# key, Arabic label, group. Add a permission here, then map its routes in PERMISSION_RULES.
PERMISSIONS = [
    ("view_overview", "النظرة العامة", "الرئيسية"),
    ("view_opportunities", "الفرص الاستثمارية", "الفرص"),
    ("review_decide", "صفحة المراجعة — اتخاذ القرارات", "المراجعة"),
    ("publication_control", "إلغاء النشر والاعتماد", "المراجعة"),
    ("investors_aggregate", "المستثمرون — أرقام عامة", "المستثمرون"),
    ("investors_personal", "المستثمرون — البيانات الشخصية", "المستثمرون"),
    ("investors_approve", "الموافقة على حسابات المستثمرين", "المستثمرون"),
    ("investors_config", "إعدادات المستثمرين والاستبيان وإشعار الخصوصية", "المستثمرون"),
    ("export_excel", "تصدير Excel / CSV", "التصدير"),
    ("export_executive_pdf", "التقرير التنفيذي PDF", "التصدير"),
    ("edit_why_text", "نص «لماذا الأحساء؟»", "المحتوى"),
    ("alerts_business", "التنبيهات التشغيلية", "التنبيهات"),
    ("alerts_technical", "التنبيهات التقنية", "التنبيهات"),
    ("sources_view", "المصادر — عرض", "المصادر"),
    ("sync_log_view", "سجل تحديث المصادر", "المصادر"),
    ("sources_manage", "إدارة المصادر", "المصادر"),
    ("data_geo_detail", "التفاصيل الجغرافية التفصيلية", "التحليل"),
    ("system_health", "صحة النظام والنسخ الاحتياطية", "النظام"),
    ("users_manage", "المستخدمون والأدوار — حسابات الموظفين", "الإدارة"),
    ("settings_manage", "إعدادات المنصة", "الإدارة"),
    ("permissions_manage", "الصلاحيات", "الإدارة"),
    ("strategy_view", "الاستراتيجية — عرض البيتين الاستراتيجيين", "الاستراتيجية"),
    ("strategy_manage", "الاستراتيجية — تحرير المحتوى والربط والاعتماد", "الاستراتيجية"),
    ("exec_view", "الإحاطة التنفيذية", "الإحاطة"),
    ("ops_view", "المتابعة التشغيلية", "المتابعة"),
    ("system_monitor_view", "مراقبة النظام", "النظام"),
]
PERMISSION_KEYS = tuple(key for key, _label, _group in PERMISSIONS)
ALL_PERMISSIONS = frozenset(PERMISSION_KEYS)

# Roles seeded automatically. `analyst` and `viewer` keep exactly today's access (see tests/test_permissions_matrix.py).
# One short line per permission for the matrix: what the permission allows (shown under its label).
PERMISSION_HELP = {
    "view_overview": "عرض النظرة العامة والحالة العامة للمنصة",
    "view_opportunities": "عرض الفرص الاستثمارية والتحليل والبيانات",
    "review_decide": "اتخاذ قرار على الفرص والوثائق المعروضة للمراجعة",
    "investors_aggregate": "عرض طلب المستثمرين بصورة مجمعة دون بيانات شخصية",
    "investors_personal": "عرض بيانات حسابات المستثمرين الشخصية",
    "investors_approve": "الموافقة على حسابات المستثمرين أو رفضها وإدارة حالاتها",
    "investors_config": "تعديل الاستبيان وإعدادات المستثمرين وإشعار الخصوصية",
    "export_excel": "تصدير البيانات إلى ملفات Excel",
    "export_executive_pdf": "تصدير التقرير التنفيذي بصيغة PDF",
    "edit_why_text": "تعديل نص التعريف بالفرص (لماذا الأحساء)",
    "alerts_business": "عرض تنبيهات الأعمال ومعالجتها",
    "alerts_technical": "عرض التنبيهات الفنية لتشغيل المنصة",
    "sources_view": "عرض قائمة المصادر وتغطيتها",
    "sources_manage": "إضافة المصادر وإيقافها وتشغيل مزامنتها",
    "system_health": "عرض حالة النظام وجودة البيانات والعمليات",
    "users_manage": "إضافة حسابات الموظفين وتعديل أدوارها دون بيانات المستثمرين",
    "settings_manage": "تعديل إعدادات المنصة وإعدادات صوت التنبيهات",
    "permissions_manage": "تعديل جدول الصلاحيات وإضافة الأدوار",
    "publication_control": "إلغاء نشر الفرص واعتماد المصادر الجديدة للنشر",
    "sync_log_view": "عرض سجل تحديث المصادر والأخطاء",
    "data_geo_detail": "عرض التفاصيل الجغرافية في لوحة البيانات",
    "strategy_view": "عرض صفحة الاستراتيجية: البيتان الاستراتيجيان وعدد الفرص في كل ركيزة",
    "strategy_manage": "تحرير نصوص البيتين الاستراتيجيين وربط القطاعات بالركائز واعتماد المحتوى",
    "exec_view": "عرض صفحة الإحاطة التنفيذية: الأرقام الرئيسية ونقاط القرار",
    "ops_view": "عرض المتابعة التشغيلية وتقرير الأسبوع، بالأرقام الإجمالية فقط",
    "system_monitor_view": "عرض حالة النظام والنسخ والمصادر وسجل الأمان، بلا أسرار",
}

# Roles removed from the platform. Their users are moved to the replacement role by the seed command (audited, origin
# "seed"); old audit rows keep the stored role and show it as «<label> (دور محذوف)». Never add a role back here.
REMOVED_ROLES = {
    "general-staff": {"label": "موظف الإدارة العامة", "replaced_by": "analyst"},
}

DEFAULT_ROLES = {
    "analyst": {"label": "محلل", "description": "القرارات والعرض والتصدير، كما كان قبل نظام الصلاحيات.", "builtin": True,
                "permissions": ["view_overview", "view_opportunities", "review_decide", "export_excel",
                                "export_executive_pdf", "sources_view"]},
    "viewer": {"label": "مشاهد", "description": "عرض عام بلا صلاحيات إدارية، كما كان.", "builtin": True,
               "permissions": []},
    "exec-vp": {"label": "تنفيذي", "description": "", "builtin": False,
                "permissions": ["view_overview", "view_opportunities", "investors_aggregate", "export_executive_pdf",
                                "exec_view", "sources_view"]},
    "general-director": {"label": "إدارة عامة", "description": "", "builtin": False,
                         "permissions": ["view_overview", "view_opportunities", "review_decide", "investors_aggregate",
                                         "investors_personal", "investors_approve", "export_excel",
                                         "export_executive_pdf", "sources_view", "ops_view"]},
    "it": {"label": "تقنية المعلومات (IT)", "description": "حسابات الموظفين فقط، لا بيانات المستثمرين.", "builtin": False,
           "permissions": ["view_overview", "alerts_technical", "sources_view", "sources_manage", "sync_log_view", "system_health",
                           "users_manage", "settings_manage", "system_monitor_view"]},
}

# (methods or None for any, path regex, permission). First match wins. A path that matches no rule is denied to
# every role except admin, so a new staff route fails closed until it is mapped here.
PERMISSION_RULES = [
    (None, r"^/api/admin/investors/demand$", "investors_aggregate"),
    (None, r"^/api/admin/investors(/[^/]+/(approve|reject)|/reject-bulk|/pending)$", "investors_approve"),
    (None, r"^/api/admin/investors/[^/]+/(status|role)$", "investors_approve"),
    (None, r"^/api/admin/investors/[^/]+/(deletion-preview|deletion-request|deletion-cancel)$", "investors_approve"),
    (None, r"^/api/admin/investors(/|$)", "investors_personal"),
    (None, r"^/api/admin/(questionnaire|privacy-notice|investor-settings)", "investors_config"),
    (None, r"^/api/admin/users(/|$)", "users_manage"),
    (None, r"^/api/admin/roles$", "users_manage"),
    (None, r"^/api/admin/permissions(/|$)", "permissions_manage"),
    (None, r"^/api/admin/role-themes$", "permissions_manage"),
    (None, r"^/api/admin/visitor-why$", "edit_why_text"),
    (("GET",), r"^/api/admin/alerts/stream$", "view_overview"),
    (("GET",), r"^/api/admin/alerts/sound-settings$", "view_overview"),
    (("POST",), r"^/api/admin/alerts/sound-settings$", "settings_manage"),
    (None, r"^/api/admin/alerts(/|$)", "alerts_business"),
    (None, r"^/api/admin/(source-review-items|source-auto-publish)(/|$)", "publication_control"),  # publishing new masters: analysts never could
    (None, r"^/api/admin/(review-queue|review-workbench|document-collection|validation-report|location-reviews|conflicts|duplicates|qualification-reviews)(/|$)", "review_decide"),
    (None, r"^/api/admin/documents/[^/]+/unpublish$", "publication_control"),
    (("POST", "PATCH"), r"^/api/admin/(sources/[^/]+(/(pause|resume|sync))?|jobs/[^/]+/(cancel|retry))$", "sources_manage"),
    (None, r"^/api/admin/(jobs|errors|source-health|raw-records|source-content)$", "sync_log_view"),
    (("GET",), r"^/api/system-monitor$", "system_monitor_view"),
    (None, r"^/api/admin/(system-status|data-quality|deadline-conflicts|operations/[^/]+|schedules|unknown-status-masters)(/|$)", "system_health"),
    (None, r"^/api/staff/sources$", "sources_view"),
    (None, r"^/api/source-coverage$", "sources_view"),
    (None, r"^/api/staff/area-review$", "view_opportunities"),
    (None, r"^/api/data-dashboard$", "view_opportunities"),
    (None, r"^/api/data-dashboard/geography$", "data_geo_detail"),
    (("GET",), r"^/api/strategy$", "strategy_view"),
    (("GET",), r"^/api/executive-briefing$", "exec_view"),
    (("GET",), r"^/api/operations-briefing$", "ops_view"),
    (("GET",), r"^/api/operations-weekly\.pdf$", "ops_view"),
    (("GET",), r"^/api/nav-badges$", "view_overview"),
    (("PUT",), r"^/api/strategy/(content|mapping|approval|numbering)$", "strategy_manage"),
    (("POST",), r"^/api/strategy/content/restore$", "strategy_manage"),
    (None, r"^/api/admin/strategy-audit\.xlsx$", "permissions_manage"),
    (None, r"^/api/export\.(csv|xlsx)$", "export_excel"),
    (None, r"^/api/export/(dashboard|data-appendix)\.xlsx$", "export_excel"),
    (None, r"^/api/export/(executive\.pdf|executive-print\.html)$", "export_executive_pdf"),
]
_COMPILED_RULES = [(methods, re.compile(pattern), perm) for methods, pattern, perm in PERMISSION_RULES]


def permission_for(method: str | None, path: str | None) -> str | None:
    """The permission a staff request needs, or None when no rule covers it (denied to non-admins)."""
    method = (method or "GET").upper()
    for methods, pattern, perm in _COMPILED_RULES:
        if methods is not None and method not in methods:
            continue
        if pattern.match(path or ""):
            return perm
    return None


def default_matrix() -> dict:
    roles = {ADMIN_ROLE: {"label": "مشرف", "description": "مقفل: يملك كل الصلاحيات دائماً.", "builtin": True,
                          "permissions": sorted(ALL_PERMISSIONS)}}
    roles.update({key: dict(value, permissions=list(value["permissions"])) for key, value in DEFAULT_ROLES.items()})
    return {"version": 0, "roles": roles}


def load_matrix(db) -> dict:
    """The stored matrix exactly as saved, or the defaults (version 0) until the first save.

    The locked admin role is always present with every permission. Built-in flags come from the defaults.
    """
    from .models import SystemSetting
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == MATRIX_KEY))
    if row is None:
        return default_matrix()
    try:
        stored = json.loads(row.value)
    except ValueError:
        return default_matrix()
    roles = {}
    for key, value in (stored.get("roles") or {}).items():
        if key == ADMIN_ROLE:
            continue
        roles[key] = {"label": str(value.get("label") or key)[:MAX_ROLE_LABEL],
                      "description": str(value.get("description") or "")[:MAX_ROLE_DESCRIPTION],
                      "builtin": bool(DEFAULT_ROLES.get(key, {}).get("builtin", False)),
                      "permissions": [p for p in value.get("permissions", []) if p in ALL_PERMISSIONS]}
    roles[ADMIN_ROLE] = {"label": "مشرف", "description": "مقفل: يملك كل الصلاحيات دائماً.", "builtin": True,
                         "permissions": sorted(ALL_PERMISSIONS)}
    return {"version": int(stored.get("version") or 0), "roles": roles}


def role_permissions(role: str | None, matrix: dict) -> frozenset:
    if role == ADMIN_ROLE:
        return ALL_PERMISSIONS  # locked: always every permission, whatever is stored
    entry = (matrix.get("roles") or {}).get(role or "")
    if not entry:
        return frozenset()
    return frozenset(p for p in entry.get("permissions", []) if p in ALL_PERMISSIONS)


def role_keys(matrix: dict) -> list[str]:
    return [key for key in matrix["roles"] if key != "investor"]


def validate_roles(roles: list[dict], current: dict, user_counts: dict[str, int]) -> list[dict]:
    """Checks a proposed role list before it is stored. Returns the normalised roles.

    Raises ValueError with an Arabic message on the first problem.
    """
    seen = set()
    normalised = []
    for item in roles:
        key = str(item.get("key") or "")
        label = str(item.get("label") or "").strip()
        description = str(item.get("description") or "").strip()
        perms = list(dict.fromkeys(item.get("permissions") or []))
        if not label or len(label) > MAX_ROLE_LABEL:
            raise ValueError("اسم الدور مطلوب (حتى 80 حرفاً)")
        if len(description) > MAX_ROLE_DESCRIPTION:
            raise ValueError("وصف الدور طويل جداً")
        if key in seen:
            raise ValueError("يوجد دوران بالمعرّف نفسه")
        seen.add(key)
        if key == ADMIN_ROLE:
            if set(perms) != ALL_PERMISSIONS:
                raise ValueError("دور المشرف مقفل: لا يمكن تعديل صلاحياته")
        elif key in RESERVED_ROLE_KEYS:
            raise ValueError("معرّف الدور محجوز")
        elif not ROLE_KEY_PATTERN.match(key):
            raise ValueError("معرّف الدور غير صالح")
        unknown = [p for p in perms if p not in ALL_PERMISSIONS]
        if unknown:
            raise ValueError("صلاحية غير معروفة في القائمة")
        normalised.append({"key": key, "label": label[:MAX_ROLE_LABEL], "description": description[:MAX_ROLE_DESCRIPTION],
                           "permissions": perms})
    keys_now = set(current["roles"])
    keys_new = {item["key"] for item in normalised}
    if ADMIN_ROLE not in keys_new:
        raise ValueError("دور المشرف مطلوب ولا يمكن حذفه")
    for removed in sorted(keys_now - keys_new):
        if removed == ADMIN_ROLE:
            raise ValueError("دور المشرف مقفل ولا يمكن حذفه")
        if user_counts.get(removed, 0) > 0:
            raise ValueError("لا يمكن حذف دور مستخدم به حسابات، انقل حساباته أولاً")
    builtin_keys = {key for key, value in current["roles"].items() if value.get("builtin")}
    if not builtin_keys <= keys_new:
        raise ValueError("لا يمكن حذف الأدوار المدمجة")
    return normalised


def diff_matrix(old: dict, new_roles: list[dict]) -> list[dict]:
    """One entry per changed role: added or removed permissions, renamed, created or deleted."""
    changes = []
    old_roles = old["roles"]
    new_by_key = {item["key"]: item for item in new_roles}
    for key, item in new_by_key.items():
        if key not in old_roles:
            changes.append({"role": key, "change": "created", "label": item["label"],
                            "added": sorted(item["permissions"]), "removed": []})
            continue
        before = set(old_roles[key]["permissions"]) if key != ADMIN_ROLE else set(ALL_PERMISSIONS)
        after = set(item["permissions"])
        entry = {"role": key, "change": "updated", "label": item["label"],
                 "added": sorted(after - before), "removed": sorted(before - after)}
        if old_roles[key]["label"] != item["label"]:
            entry["renamed_from"] = old_roles[key]["label"]
        if entry["added"] or entry["removed"] or "renamed_from" in entry:
            changes.append(entry)
    for key in old_roles:
        if key not in new_by_key:
            changes.append({"role": key, "change": "deleted", "label": old_roles[key]["label"],
                            "added": [], "removed": sorted(old_roles[key]["permissions"])})
    return changes


def save_matrix(db, actor: dict | None, base_version: int, roles: list[dict], user_counts: dict[str, int]) -> dict:
    """Validates, stores (versioned) and audits one matrix save. Raises ValueError (422) or LookupError (409)."""
    from .models import SystemSetting
    from .security import audit
    current = load_matrix(db)
    if int(base_version) != int(current["version"]):
        raise LookupError("تغيّرت الصلاحيات منذ فتح الصفحة، أعد التحميل ثم حاول مجدداً")
    normalised = validate_roles(roles, current, user_counts)
    changes = diff_matrix(current, normalised)
    if not changes:
        return current
    actor_role = (actor or {}).get("role")
    actor_keep = [item for item in normalised if item["key"] == actor_role]
    if actor_role and actor_role != ADMIN_ROLE and actor_keep and "permissions_manage" not in actor_keep[0]["permissions"]:
        raise ValueError("لا يمكن أن تسحب صلاحية الصلاحيات من دورك الحالي")
    new_version = int(current["version"]) + 1
    stored = {"version": new_version, "updated_at": datetime.now(timezone.utc).isoformat(),
              "roles": {item["key"]: {"label": item["label"], "description": item["description"],
                                      "permissions": item["permissions"]} for item in normalised}}
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == MATRIX_KEY))
    if row is None:
        db.add(SystemSetting(key=MATRIX_KEY, value=json.dumps(stored, ensure_ascii=False)))
    else:
        row.value = json.dumps(stored, ensure_ascii=False)
    audit(db, "PERMISSIONS_MATRIX_SAVED", (actor or {}).get("id"), "permissions", str(new_version),
          before={"version": current["version"]}, after={"version": new_version, "changes": changes}, metadata=current_origin())
    return load_matrix(db)
