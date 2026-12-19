"""Role themes (phase 3): five chrome palettes, one per role, chosen in the permissions tab and stored in SystemSetting.

Chrome only: the page background, cards, raised surfaces and text. Data, status and opportunity-type colours never change
with a theme. Deterministic code only: no runtime AI. The seed (app/seed/role_features.json) fills a role's default theme
only when no choice is stored for that role; an admin's choice is never overwritten.
"""
from __future__ import annotations

from .strategy import load_seed, read_envelope, write_envelope

THEME_KEY = "ui.role_themes"
DEFAULT_THEME = "rasd"

# Surfaces and text per theme. The accent and all data colours are not part of a theme.
THEMES = {
    "rasd": {"label": "رصد", "bg": "#0F1224", "card": "#171A30", "raised": "#1E2238",
             "text": "#F8FAFC", "muted": "#C5CDDB", "dim": "#AEB7C8"},
    "luxury": {"label": "فخامة", "bg": "#0C0A10", "card": "#16121C", "raised": "#211B29",
               "text": "#FBF7EF", "muted": "#D8CDBB", "dim": "#B9AD98"},
    "command": {"label": "قيادة", "bg": "#0B1626", "card": "#122238", "raised": "#1A2F4A",
                "text": "#F5F8FC", "muted": "#C9D6E8", "dim": "#A9BCD4"},
    "analysis": {"label": "تحليل", "bg": "#101317", "card": "#171B21", "raised": "#1F252D",
                 "text": "#F1F5F9", "muted": "#C4CCD6", "dim": "#A3ADBA"},
    "tech": {"label": "تقني", "bg": "#07110D", "card": "#0D1A15", "raised": "#15261F",
             "text": "#ECFDF5", "muted": "#B7D5C7", "dim": "#9CC3B2"},
}


def _lum(hex_color: str) -> float:
    channels = [int(hex_color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    channels = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(a: str, b: str) -> float:
    light, dark = sorted([_lum(a), _lum(b)], reverse=True)
    return round((light + 0.05) / (dark + 0.05), 2)


def contrast_report() -> list[dict]:
    """Lowest text-on-surface ratio per theme (text, muted and dim against background, card and raised)."""
    rows = []
    for key, palette in THEMES.items():
        pairs = [(role, palette[role], surface, palette[surface_key])
                 for role in ("text", "muted", "dim")
                 for surface, surface_key in (("bg", "bg"), ("card", "card"), ("raised", "raised"))]
        role, text, surface_name, surface = min(pairs, key=lambda p: contrast(p[1], p[3]))
        ratio = contrast(text, surface)
        rows.append({"theme": key, "label": palette["label"], "lowest_pair": f"{role} on {surface_name}",
                     "lowest_ratio": ratio, "passes": ratio >= 4.5})
    return rows


def role_theme_map(db) -> dict:
    envelope = read_envelope(db, THEME_KEY) or {}
    return dict((envelope.get("data") or {}).get("roles") or {})


def theme_for_role(db, role: str | None) -> str:
    chosen = role_theme_map(db).get(role or "")
    return chosen if chosen in THEMES else DEFAULT_THEME


def seed_theme_plan(db) -> list[dict]:
    defaults = load_seed("role_features.json")["role_themes"]["defaults"]
    current = role_theme_map(db)
    items = []
    for role, theme in defaults.items():
        target = f"role_theme:{role}"
        if theme not in THEMES:
            items.append({"target": target, "action": "error", "reason": f"unknown theme {theme}"})
        elif role in current:
            items.append({"target": target, "action": "skip", "reason": f"stored choice kept: {current[role]}"})
        else:
            items.append({"target": target, "action": "add", "reason": f"default theme {theme}", "value": theme})
    return items


def apply_seed_themes(db, *, actor_id: int | None = None, now=None) -> list[str]:
    adds = {item["target"].split(":", 1)[1]: item["value"] for item in seed_theme_plan(db) if item["action"] == "add"}
    if not adds:
        return []
    merged = {**adds, **role_theme_map(db)}  # stored choices win over the defaults
    write_envelope(db, THEME_KEY, {"roles": merged}, actor_id=actor_id, event="SEED_ROLE_THEMES", now=now)
    return [THEME_KEY]


def save_role_themes(db, choices: dict, valid_roles: set[str], *, actor_id: int | None) -> dict:
    """Admin save from the permissions tab: every role must exist and every theme must be one of THEMES."""
    if not isinstance(choices, dict) or set(choices) - valid_roles:
        raise ValueError("دور غير معروف")
    if any(theme not in THEMES for theme in choices.values()):
        raise ValueError("مظهر غير معروف")
    stored = role_theme_map(db)
    merged = {**stored, **{k: v for k, v in choices.items()}}
    merged = {role: theme for role, theme in merged.items() if role in valid_roles}
    changes = [{"role": role, "previous": stored.get(role, DEFAULT_THEME), "new": merged.get(role, DEFAULT_THEME)}
               for role in sorted(valid_roles) if stored.get(role, DEFAULT_THEME) != merged.get(role, DEFAULT_THEME)]
    envelope = write_envelope(db, THEME_KEY, {"roles": merged}, actor_id=actor_id, event="ROLE_THEMES_UPDATED", extra={"changes": changes})
    return envelope
