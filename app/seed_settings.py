"""Seed defaults for a few SystemSetting values (fill-missing only).

The seed never overwrites a stored value: a key that already has a value is reported as skip with the reason.
Values come from app/seed/role_features.json (section "source_auto_publish"; "visitor_texts" are managed settings).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import select

from .models import SystemSetting
from .security import audit
from .audit_origin import current_origin


def _encode(key: str, value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _entries(features: dict) -> list[tuple[str, object]]:
    out = []
    # visitor_texts are managed (app/managed): the seed does not write them any more.
    for source_key, value in (features.get("source_auto_publish") or {}).items():
        out.append((f"source_auto_publish:{source_key}", value))
    return out


def plan_items(db, features: dict) -> list[dict]:
    items = []
    for key, value in _entries(features):
        stored = db.scalar(select(SystemSetting.value).where(SystemSetting.key == key))
        if stored is None:
            items.append({"target": f"setting:{key}", "action": "add", "reason": "missing: seeded default"})
        else:
            items.append({"target": f"setting:{key}", "action": "skip", "reason": "already has a stored value: kept"})
    return items


def apply(db, features: dict, *, actor_id: int | None = None, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    written = []
    for key, value in _entries(features):
        if db.scalar(select(SystemSetting.id).where(SystemSetting.key == key)) is not None:
            continue
        text = _encode(key, value)
        db.add(SystemSetting(key=key, value=text))
        audit(db, "SEED_SETTING", actor_id, "system_setting", key, after={"set": True},
              metadata={**current_origin()})
        written.append(key)
    return written
