"""Role landing pages («صفحة البداية») and the sidebar pages a role can see. Deterministic code only.

A page is listed for a role only when the role holds one of the page's permissions (`perms`). Pages without
`perms` are public: every signed-in user sees them, as visitors do. A page marked `built: False` is not offered
yet (its landing page is still being built); its seed entries fall back to `until_built` instead.
The stored choice lives in SystemSetting `ui.role_landing` as {role: {"page": key, "fallback": key|null}}.
"""
from __future__ import annotations

from .strategy import load_seed, read_envelope, write_envelope

LANDING_KEY = "ui.role_landing"
DEFAULT_PAGE = "overview"
INVESTOR_PERMS = ["investors_aggregate", "investors_personal", "investors_approve"]
ADMIN_VIEW_PERMS = ["view_overview", "users_manage", "settings_manage", "permissions_manage", "system_health",
                    "sources_manage", "sync_log_view", "alerts_business"]

PAGES = [
    {"key": "overview", "label": "نظرة عامة", "perms": None, "built": True},
    {"key": "opportunities", "label": "الفرص الاستثمارية", "perms": None, "built": True},
    {"key": "strategy", "label": "الاستراتيجية", "perms": ["strategy_view"], "built": True},
    {"key": "review", "label": "المراجعة", "perms": ["review_decide"], "built": True},
    {"key": "investors", "label": "المستثمرون", "perms": INVESTOR_PERMS, "built": True},
    {"key": "sources", "label": "المصادر", "perms": ["sources_view"], "built": True},
    {"key": "alerts", "label": "التنبيهات", "perms": ["alerts_business", "alerts_technical"], "built": True},
    {"key": "admin", "label": "إعدادات المنصة", "perms": ADMIN_VIEW_PERMS, "built": True},
    # Planned landing pages (phases B to D). Not offered until built.
    {"key": "exec", "label": "الإحاطة التنفيذية", "perms": None, "built": False},
    {"key": "ops", "label": "المتابعة التشغيلية", "perms": None, "built": False},
    {"key": "system", "label": "مراقبة النظام", "perms": None, "built": False},
]
PAGE_KEYS = {page["key"] for page in PAGES}


def visible_pages(perms: set[str] | None, is_admin: bool = False) -> list[dict]:
    """Built pages this permission set may open, in sidebar order."""
    out = []
    for page in PAGES:
        if not page["built"]:
            continue
        allowed = page["perms"] is None or is_admin or bool(perms and set(page["perms"]) & perms)
        if allowed:
            out.append({"key": page["key"], "label": page["label"]})
    return out


def landing_map(db) -> dict:
    return dict((read_envelope(db, LANDING_KEY) or {}).get("data", {}).get("roles") or {})


def pick_landing(stored: dict | None, perms: set[str] | None, is_admin: bool = False) -> str:
    """The page a user lands on: the stored choice, else its fallback, else the overview, else the first page they can see."""
    allowed = [page["key"] for page in visible_pages(perms, is_admin)]
    for key in ((stored or {}).get("page"), (stored or {}).get("fallback")):
        if key in allowed:
            return key
    if DEFAULT_PAGE in allowed:
        return DEFAULT_PAGE
    return allowed[0] if allowed else DEFAULT_PAGE


def resolve_landing(db, role: str | None, perms: set[str] | None, is_admin: bool = False) -> str:
    return pick_landing(landing_map(db).get(role or ""), perms, is_admin)


def seed_landing_plan(db) -> list[dict]:
    defaults = load_seed("role_features.json")["role_themes"]["landing"]
    current = landing_map(db)
    items = []
    for role, entry in defaults.items():
        target = f"role_landing:{role}"
        if entry["page"] not in PAGE_KEYS or (entry.get("until_built") and entry["until_built"] not in PAGE_KEYS):
            items.append({"target": target, "action": "error", "reason": f"unknown page {entry['page']}"})
        elif role in current:
            items.append({"target": target, "action": "skip", "reason": "stored choice kept"})
        else:
            value = {"page": entry["page"], "fallback": entry.get("until_built")}
            items.append({"target": target, "action": "add", "reason": f"landing {entry['page']}", "value": value})
    return items


def apply_seed_landing(db, *, actor_id: int | None = None, now=None) -> list[str]:
    adds = {item["target"].split(":", 1)[1]: item["value"] for item in seed_landing_plan(db) if item["action"] == "add"}
    if not adds:
        return []
    merged = {**adds, **landing_map(db)}  # stored choices win over the defaults
    write_envelope(db, LANDING_KEY, {"roles": merged}, actor_id=actor_id, event="SEED_ROLE_LANDING", now=now)
    return [LANDING_KEY]


def save_landings(db, choices: dict, role_perms: dict[str, set[str]], *, actor_id: int | None) -> list[dict]:
    """Admin save: each role's page must be one of the pages that role can see. Stored as {page, fallback: null}."""
    stored = landing_map(db)
    merged = dict(stored)
    for role, page in choices.items():
        if role not in role_perms:
            raise ValueError("دور غير معروف")
        allowed = {item["key"] for item in visible_pages(role_perms[role], is_admin=role == "admin")}
        if page not in allowed:
            raise ValueError("الصفحة غير متاحة لهذا الدور")
        merged[role] = {"page": page, "fallback": None}
    changes = []
    for role in sorted(role_perms):
        before = (stored.get(role) or {}).get("page", DEFAULT_PAGE)
        after = (merged.get(role) or {}).get("page", DEFAULT_PAGE)
        if before != after:
            changes.append({"role": role, "previous": before, "new": after})
    if changes:
        write_envelope(db, LANDING_KEY, {"roles": merged}, actor_id=actor_id, event="ROLE_LANDING_UPDATED",
                       extra={"changes": changes})
    return changes
