"""TEST-ONLY: the full development defaults (strategy content, mapping, approval, numbering, role themes and start
pages, role grants, visitor texts). The application's seed command no longer writes these (they are managed settings
in app/managed); tests that need a populated strategy use this helper on a temporary database."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.strategy import *  # noqa: F401,F403 - the strategy helpers the old seed used
from app.strategy import _row, SEED_ORIGIN, origin_set  # noqa: F401
from app.audit_origin import current_origin
from app.security import audit
from app.models import SystemSetting
from app import seed_settings

def _visitor_defaults_for_tests(db, actor_id=None) -> None:
    """The visitor texts are managed now; the full test defaults still need them. Fill-missing, like the old seed."""
    features = load_seed("role_features.json")
    for key, value in (features.get("visitor_texts") or {}).items():
        if db.scalar(select(SystemSetting.id).where(SystemSetting.key == key)) is None:
            db.add(SystemSetting(key=key, value=seed_settings._encode(key, value)))


def apply_all_defaults(db, *, actor_id: int | None = None, now: datetime | None = None) -> dict:
    from app import permissions
    now = now or datetime.now(timezone.utc)
    plan = seed_plan(db, permissions.load_matrix, managed_as_skip=False)
    strategy = load_seed("strategy.json")
    written = []
    if read_envelope(db, CONTENT_KEY) is None:
        write_envelope(db, CONTENT_KEY, strategy["content"], actor_id=actor_id, event="SEED_STRATEGY_CONTENT", now=now); written.append(CONTENT_KEY)
    if read_envelope(db, CONTENT_KEY) is not None and apply_seed_descriptions(db, actor_id=actor_id, now=now):
        written.append(CONTENT_KEY)
    written.extend(apply_seed_changes(db, actor_id=actor_id, now=now))
    from app import role_retirement, themes
    written.extend(role_retirement.apply_retirement(db, actor_id=actor_id, now=now))
    from app import seed_settings
    _visitor_defaults_for_tests(db, actor_id=actor_id)
    written.extend(seed_settings.apply(db, load_seed("role_features.json"), actor_id=actor_id, now=now))
    written.extend(themes.apply_seed_themes(db, actor_id=actor_id, now=now))
    if read_envelope(db, MAPPING_KEY) is None:
        write_envelope(db, MAPPING_KEY, strategy["mapping"], actor_id=actor_id, event="SEED_STRATEGY_MAPPING", now=now); written.append(MAPPING_KEY)
    written.extend(apply_seed_approval(db, actor_id=actor_id, now=now))
    written.extend(apply_seed_numbering(db, actor_id=actor_id, now=now))
    written.extend(apply_seed_baseline(db, actor_id=actor_id, now=now))
    if plan["grants"]:
        matrix = permissions.load_matrix(db)
        for grant in plan["grants"]:
            matrix["roles"][grant["role"]]["permissions"] = sorted(set(matrix["roles"][grant["role"]]["permissions"]) | {grant["permission"]})
        roles_out = {k: {"label": v["label"], "description": v["description"], "permissions": v["permissions"]}
                     for k, v in matrix["roles"].items() if k != permissions.ADMIN_ROLE}
        row = _row(db, permissions.MATRIX_KEY)
        new_version = int(matrix.get("version") or 0) + 1
        text = json.dumps({"version": new_version, "roles": roles_out}, ensure_ascii=False)
        if row is None:
            db.add(SystemSetting(key=permissions.MATRIX_KEY, value=text))
        else:
            row.value = text
        audit(db, "SEED_ROLE_GRANTS", actor_id, "permissions_matrix", permissions.MATRIX_KEY,
              after={"version": new_version}, metadata={"grants": plan["grants"], **current_origin()})
        written.append(permissions.MATRIX_KEY)
    if plan["features_pending"]:
        mark = read_envelope(db, SEED_MARK_KEY) or {}
        applied = dict((mark.get("data") or {}).get("applied") or {})
        for perm in plan["features_pending"]:
            applied[perm] = now.date().isoformat()
        write_envelope(db, SEED_MARK_KEY, {"applied": applied}, actor_id=actor_id, event="SEED_ROLE_FEATURES", now=now)
        written.append(SEED_MARK_KEY)
    return {"written": written, "grants": plan["grants"]}

# ---------- content, mapping, approval: validation of admin edits



def seed_for_tests(session_factory, actor_id=None) -> dict:
    """Test helper: the full development defaults, then the seed command for what is left (non-managed).
    Returns the combined {"written": [...], "grants": [...]} like the old seed did."""
    from scripts import seed_role_features
    with session_factory() as db:
        with origin_set(SEED_ORIGIN):
            managed = apply_all_defaults(db, actor_id=actor_id)
        db.commit()
    report = seed_role_features.run(apply=True, session_factory=session_factory, actor_id=actor_id) or {}
    return {"written": list(managed.get("written", [])) + list(report.get("written", [])),
            "grants": list(managed.get("grants", [])) + list(report.get("grants", [])),
            "plan": managed.get("plan", {}).get("items", []), "report": report}
