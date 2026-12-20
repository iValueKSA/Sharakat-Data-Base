"""Role themes (phase 3): five chrome palettes, one per role, chosen in the permissions tab and stored in SystemSetting.

Chrome only: the page background, cards, raised surfaces and text. Data, status and opportunity-type colours never change
with a theme. Deterministic code only: no runtime AI. The seed (app/seed/role_features.json) fills a role's default theme
only when no choice is stored for that role; an admin's choice is never overwritten.
"""
from __future__ import annotations

from .strategy import load_seed, read_envelope, write_envelope

THEME_KEY = "ui.role_themes"
DEFAULT_THEME = "rasd"

# The four role experiences (phase 4) plus the default «رصد». Each one is a page palette and a few layout settings;
# the layout rules live in css/ui-theme.css under html[data-theme="…"]. Data, status and type colours never change.
# Text: #F8FAFC for headings and key numbers, #C5CDDB for long text (eye comfort). «dim» is the smallest text colour.
EXPERIENCES = {
    "rasd": {"label": "رصد", "bg": "#0F1224", "sidebar": "#0F1224", "card": "#171A30", "raised": "#1E2238",
             "text": "#F8FAFC", "muted": "#C5CDDB", "dim": "#AEB7C8", "accent": "#B8C4D6"},
    "luxury": {"label": "فخامة", "bg": "#0C0E1D", "sidebar": "#090B17", "card": "#121528", "raised": "#1A1D33",
               "text": "#F8FAFC", "muted": "#C5CDDB", "dim": "#AEB7C8", "accent": "#D4B07A"},
    "command": {"label": "قيادة", "bg": "#0F1224", "sidebar": "#0F1224", "card": "#171A30", "raised": "#1E2238",
                "text": "#F8FAFC", "muted": "#C5CDDB", "dim": "#AEB7C8", "accent": "#B8C4D6"},
    "analysis": {"label": "تحليل", "bg": "#101317", "sidebar": "#101317", "card": "#171B21", "raised": "#1F252D",
                 "text": "#F8FAFC", "muted": "#C5CDDB", "dim": "#AEB7C8", "accent": "#9DB4F7"},
    "tech": {"label": "تقني", "bg": "#0B0E1A", "sidebar": "#0B0E1A", "card": "#121628", "raised": "#181D33",
             "text": "#F8FAFC", "muted": "#C5CDDB", "dim": "#AEB7C8", "accent": "#8FD0D4"},
}
THEMES = EXPERIENCES  # the stored key is still called a theme; the choice is now the experience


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
                 for role in ("text", "muted", "dim", "accent")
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
    from . import landing
    defaults = load_seed("role_features.json")["role_themes"]["defaults"]
    current = role_theme_map(db)
    items = []
    for role, theme in defaults.items():
        target = f"role_theme:{role}"
        if theme not in THEMES:
            items.append({"target": target, "action": "error", "reason": f"unknown experience {theme}"})
        elif role in current:
            items.append({"target": target, "action": "skip", "reason": f"stored choice kept: {current[role]}"})
        else:
            items.append({"target": target, "action": "add", "reason": f"experience {THEMES[theme]['label']}", "value": theme})
    return items + landing.seed_landing_plan(db)


def apply_seed_themes(db, *, actor_id: int | None = None, now=None) -> list[str]:
    from . import landing
    plan = seed_theme_plan(db)
    written = []
    adds = {item["target"].split(":", 1)[1]: item["value"] for item in plan if item["action"] == "add" and item["target"].startswith("role_theme:")}
    if adds:
        merged = {**adds, **role_theme_map(db)}  # stored choices win over the defaults
        write_envelope(db, THEME_KEY, {"roles": merged}, actor_id=actor_id, event="SEED_ROLE_THEMES", now=now)
        written.append(THEME_KEY)
    written.extend(landing.apply_seed_landing(db, actor_id=actor_id, now=now))
    return written


def save_role_themes(db, choices: dict, valid_roles: set[str], *, actor_id: int | None) -> dict:
    """Admin save from the permissions tab: every role must exist and every theme must be one of THEMES."""
    if not isinstance(choices, dict) or set(choices) - valid_roles:
        raise ValueError("دور غير معروف")
    if any(theme not in THEMES for theme in choices.values()):
        raise ValueError("مظهر غير معروف")
    stored = role_theme_map(db)
    # Only the roles this save sends change. Every other stored role (the locked admin, a role that is not in the
    # saved role list, or a role the page did not show) keeps its stored value exactly as it is.
    merged = {**stored, **{k: v for k, v in choices.items()}}
    changes = [{"role": role, "previous": stored.get(role, DEFAULT_THEME), "new": choices[role]}
               for role in sorted(choices) if stored.get(role, DEFAULT_THEME) != choices[role]]
    envelope = write_envelope(db, THEME_KEY, {"roles": merged}, actor_id=actor_id, event="ROLE_THEMES_UPDATED", extra={"changes": changes})
    return envelope
