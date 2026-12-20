"""Retiring a role (2026-12-20): the role listed in permissions.REMOVED_ROLES is removed; its users move to its replacement.

Plan and apply are condition-based and idempotent: a second run finds nothing left to change. Old audit rows are never
rewritten (they keep the stored role key). Everything here runs from the seed command (origin "seed"). No runtime AI.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .models import User


def _removed() -> dict:
    from .permissions import REMOVED_ROLES
    return REMOVED_ROLES


def retirement_plan(db) -> list[dict]:
    """What the seed would change for the removed roles. Nothing is written."""
    from . import landing, themes
    from .permissions import load_matrix
    items: list[dict] = []
    for role, info in _removed().items():
        target_role = info["replaced_by"]
        for user in db.scalars(select(User).where(User.role == role).order_by(User.id)).all():
            items.append({"target": f"user:{user.id}", "action": "change",
                          "reason": f"role {role} → {target_role} (role removed)",
                          "value": target_role})
        if role in (load_matrix_stored_roles(db)):
            items.append({"target": f"role:{role}", "action": "remove", "reason": "removed from the stored matrix"})
        if role in themes.role_theme_map(db):
            items.append({"target": f"role_theme:{role}", "action": "remove", "reason": "experience entry removed"})
        if role in landing.landing_map(db):
            items.append({"target": f"role_landing:{role}", "action": "remove", "reason": "start-page entry removed"})
    return items


def load_matrix_stored_roles(db) -> dict:
    """The roles stored in the matrix row itself (not the defaults)."""
    from .permissions import MATRIX_KEY
    import json
    from .models import SystemSetting
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == MATRIX_KEY))
    if row is None:
        return {}
    try:
        return dict((json.loads(row.value) or {}).get("roles") or {})
    except ValueError:
        return {}


def apply_retirement(db, *, actor_id: int | None = None, now: datetime | None = None) -> list[str]:
    """Applies the plan above. Caller commits. Returns the stores that were written."""
    from . import landing, themes
    from .security import audit
    from .strategy import write_envelope
    from .permissions import MATRIX_KEY
    from .models import SystemSetting
    import json
    now = now or datetime.now(timezone.utc)
    written: list[str] = []
    for role, info in _removed().items():
        target_role = info["replaced_by"]
        for user in db.scalars(select(User).where(User.role == role).order_by(User.id)).all():
            before = user.role
            user.role = target_role
            audit(db, "USER_ROLE_CHANGED", actor_id, "user", str(user.id),
                  before={"role": before}, after={"role": target_role},
                  metadata={"reason": "role removed", "removed_role": role})
            written.append(f"user:{user.id}")
        stored = load_matrix_stored_roles(db)
        if role in stored:
            row = db.scalar(select(SystemSetting).where(SystemSetting.key == MATRIX_KEY))
            payload = json.loads(row.value)
            payload["roles"].pop(role, None)
            payload["version"] = int(payload.get("version") or 0) + 1
            row.value = json.dumps(payload, ensure_ascii=False)
            audit(db, "SEED_ROLE_RETIRED", actor_id, "permissions_matrix", MATRIX_KEY, after={"removed_role": role})
            written.append(MATRIX_KEY)
        theme_map = themes.role_theme_map(db)
        if role in theme_map:
            theme_map.pop(role)
            write_envelope(db, themes.THEME_KEY, {"roles": theme_map}, actor_id=actor_id,
                           event="SEED_ROLE_RETIRED", now=now, extra={"removed_role": role})
            written.append(themes.THEME_KEY)
        landing_map = landing.landing_map(db)
        if role in landing_map:
            landing_map.pop(role)
            write_envelope(db, landing.LANDING_KEY, {"roles": landing_map}, actor_id=actor_id,
                           event="SEED_ROLE_RETIRED", now=now, extra={"removed_role": role})
            written.append(landing.LANDING_KEY)
    return written
