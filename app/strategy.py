"""Strategy houses («البيت الاستراتيجي لهيئة تطوير الأحساء» و«البيت الاستراتيجي للأحساء»).

Deterministic code only: no runtime AI or text generation. Seed content lives in app/seed/*.json and is written by
scripts/seed_role_features.py (dry-run by default). Every stored setting is an envelope:
  {"version": n, "updated_at": iso, "updated_by": user id or null, "data": ...}
Each save bumps the version and writes one audit event with hashes of the before and after values (never the text).
The seed fills only what is missing; an existing envelope (including an admin edit) is never overwritten.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func, select

from .audit_origin import SEED_ORIGIN, current_origin, origin_set
from .authority_sector import AUTHORITY_SECTOR
from .models import AuditEvent, Opportunity, SyncJob, SystemSetting, User
from .security import audit
from .standardization import canonical_id, canonical_value

SEED_DIR = Path(__file__).resolve().parent / "seed"
CONTENT_KEY = "strategy.content"
MAPPING_KEY = "strategy.mapping"
APPROVAL_KEY = "strategy.approval"  # {"houses": {"alahsa": bool, "ahda": bool}}; earlier versions stored {"approved": bool}
NUMBERING_KEY = "strategy.numbering"  # {"houses": {"alahsa": bool, "ahda": bool}}: show the numbers (01, 1.1) per house
NUMBERING_DEFAULT = {"alahsa": False, "ahda": True}
APPROVAL_DEFAULT = {"alahsa": False, "ahda": False}
APPROVAL_EVENT = "STRATEGY_APPROVAL_CHANGED"
APPROVAL_MIGRATED_EVENT = "STRATEGY_APPROVAL_MIGRATED"
NUMBERING_EVENT = "STRATEGY_NUMBERING_CHANGED"
BASELINE_SUMMARY = "نسخة البداية"
EDITS_KEY = "strategy.content_edits"  # paths of content fields an admin has saved: the seed never fills these
SEED_MARK_KEY = "seed.role_features"
UNSPECIFIED = "sector:unspecified"
ACTIVE_SYNC_STATES = ("RUNNING", "RETRYING")
PLAIN_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f<>]")
SECTOR_ID = re.compile(r"^sector:[a-z][a-z_]{1,60}$")
LIMITS = {"name": 120, "vision": 300, "mission": 600, "value": 60, "title": 200, "text": 400, "description": 300, "label": 80}


def load_seed(name: str) -> dict:
    return json.loads((SEED_DIR / name).read_text(encoding="utf-8"))


def _row(db, key: str):
    return db.scalar(select(SystemSetting).where(SystemSetting.key == key))


def read_envelope(db, key: str) -> dict | None:
    row = _row(db, key)
    if row is None:
        return None
    try:
        return json.loads(row.value)
    except ValueError:
        return None


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def write_envelope(db, key: str, data, *, actor_id: int | None, event: str, now: datetime | None = None, extra: dict | None = None) -> dict:
    """Stores `data` under `key`, bumping the version, and writes one audit event. Caller commits."""
    now = now or datetime.now(timezone.utc)
    current = read_envelope(db, key)
    before_version = int((current or {}).get("version") or 0)
    envelope = {"version": before_version + 1, "updated_at": now.isoformat(), "updated_by": actor_id, "data": data}
    row = _row(db, key)
    text = json.dumps(envelope, ensure_ascii=False)
    if row is None:
        db.add(SystemSetting(key=key, value=text))
    else:
        row.value = text
    audit(db, event, actor_id, "strategy_setting", key,
          before={"version": before_version, "hash": _digest((current or {}).get("data"))},
          after={"version": envelope["version"], "hash": _digest(data)}, metadata={**current_origin(), **(extra or {})})
    return envelope


# ---------- seed plan and apply (scripts/seed_role_features.py)

def sync_running(db) -> int:
    return int(db.scalar(select(func.count(SyncJob.id)).where(SyncJob.job_state.in_(ACTIVE_SYNC_STATES))) or 0)


def seed_plan(db, matrix_load) -> dict:
    """What --apply would do. Nothing is written. `matrix_load(db)` returns the stored role matrix (permissions.load_matrix)."""
    from . import permissions
    strategy = load_seed("strategy.json")
    features = load_seed("role_features.json")
    items = []
    for key in (CONTENT_KEY, MAPPING_KEY):
        exists = read_envelope(db, key) is not None
        items.append({"target": key, "action": "skip" if exists else "add", "reason": "exists: kept as is, not rewritten" if exists else "missing: seeded"})
    items.extend(seed_approval_plan(db))
    items.extend(seed_numbering_plan(db))
    items.extend(seed_description_plan(db))
    items.extend(seed_change_plan(db))
    from . import role_retirement, seed_settings
    items.extend(role_retirement.retirement_plan(db))
    items.extend(seed_settings.plan_items(db, features))
    from . import themes
    items.extend({**item, "target": item["target"]} for item in themes.seed_theme_plan(db))
    items.extend(seed_baseline_plan(db))
    mark = read_envelope(db, SEED_MARK_KEY) or {}
    applied = dict((mark.get("data") or {}).get("applied") or {})
    matrix = matrix_load(db)
    grants = []
    for feature in features["permissions"]:
        perm = feature["key"]
        if perm not in permissions.ALL_PERMISSIONS:
            items.append({"target": f"permission:{perm}", "action": "error", "reason": "unknown permission in the catalog"})
            continue
        if perm in applied:
            items.append({"target": f"permission:{perm}", "action": "skip", "reason": f"already seeded {applied[perm]}"})
            continue
        for role in feature["default_roles"]:
            entry = matrix["roles"].get(role)
            if entry is None:
                items.append({"target": f"role:{role}", "action": "skip", "reason": "role does not exist"})
            elif perm in entry["permissions"]:
                items.append({"target": f"role:{role}", "action": "skip", "reason": f"already holds {perm}"})
            else:
                grants.append({"role": role, "permission": perm})
                items.append({"target": f"role:{role}", "action": "add", "reason": f"grant {perm}"})
        items.append({"target": f"permission:{perm}", "action": "mark", "reason": "recorded as seeded (not granted again)"})
    return {"items": items, "grants": grants, "features_pending": [p["key"] for p in features["permissions"] if p["key"] not in applied]}


def seed_apply(db, *, actor_id: int | None = None, now: datetime | None = None) -> dict:
    """Applies the plan. Idempotent: a second run finds everything present and changes nothing. Caller commits.
    Every audit event it writes is tagged client "seed"."""
    with origin_set(SEED_ORIGIN):
        return _seed_apply(db, actor_id=actor_id, now=now)


def _seed_apply(db, *, actor_id: int | None = None, now: datetime | None = None) -> dict:
    from . import permissions
    now = now or datetime.now(timezone.utc)
    plan = seed_plan(db, permissions.load_matrix)
    strategy = load_seed("strategy.json")
    written = []
    if read_envelope(db, CONTENT_KEY) is None:
        write_envelope(db, CONTENT_KEY, strategy["content"], actor_id=actor_id, event="SEED_STRATEGY_CONTENT", now=now); written.append(CONTENT_KEY)
    if read_envelope(db, CONTENT_KEY) is not None and apply_seed_descriptions(db, actor_id=actor_id, now=now):
        written.append(CONTENT_KEY)
    written.extend(apply_seed_changes(db, actor_id=actor_id, now=now))
    from . import role_retirement, themes
    written.extend(role_retirement.apply_retirement(db, actor_id=actor_id, now=now))
    from . import seed_settings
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

def _plain(value, limit: int, label: str) -> str:
    if not isinstance(value, str):
        raise HTTPException(422, f"{label}: يجب أن يكون نصًا")
    text = value.strip()
    if len(text) > limit:
        raise HTTPException(422, f"{label}: أطول من {limit} حرف")
    if PLAIN_BAD.search(text):
        raise HTTPException(422, f"{label}: نص عادي بدون وسوم أو رموز < و >")
    return text


def _template() -> dict:
    return load_seed("strategy.json")["content"]


def normalize_content(data: dict) -> dict:
    """Fills keys that an older stored content does not have (optional mission, values, objective slots, descriptions)
    from the seed structure, with empty text. Never changes an existing value, and never adds or removes an id."""
    out = json.loads(json.dumps(data))
    template = _template()
    for house, spec in template.items():
        target = out.setdefault(house, {})
        for key in ("mission", "values"):
            if key in spec and key not in target:
                target[key] = [""] * len(spec[key]) if key == "values" else ""
        for block in ("pillars", "enablers"):
            current_items = {str(i.get("id")): i for i in target.get(block, [])}
            for item in spec[block]:
                entry = current_items.get(str(item["id"]))
                if entry is None:
                    continue
                if "description" in item and "description" not in entry:
                    entry["description"] = ""
                if "objectives" in item and "objectives" not in entry:
                    entry["objectives"] = [{"id": o["id"], "text": ""} for o in item["objectives"]]
    return out


def flatten_paths(node, prefix: str = "") -> dict:
    """Leaf values by dotted path, with list indices as numbers: the same paths the editor form uses."""
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            out.update(flatten_paths(value, f"{prefix}.{key}" if prefix else str(key)))
        return out
    if isinstance(node, list):
        out = {}
        for index, value in enumerate(node):
            out.update(flatten_paths(value, f"{prefix}.{index}" if prefix else str(index)))
        return out
    return {prefix: node}


def changed_paths(old: dict, new: dict) -> list[str]:
    before, after = flatten_paths(old), flatten_paths(new)
    return sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))


def read_edited_paths(db) -> set[str]:
    envelope = read_envelope(db, EDITS_KEY) or {}
    return set((envelope.get("data") or {}).get("paths") or [])


RESTORABLE = re.compile(r"^(alahsa|ahda)\.(vision|mission|values\.\d+|(pillars|enablers)\.\d+\.(title|description)|(pillars|enablers)\.\d+\.objectives\.\d+\.text)$")


def _clip(value, limit: int = 1000) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[:limit]


def _value_at(node, path: str):
    """The value at a dotted path, or None when the path does not exist (a removed key is not an error)."""
    try:
        return _walk(node, path)
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _walk(node, path: str, *, set_to=None):
    keys = path.split(".")
    for key in keys[:-1]:
        node = node[int(key)] if key.isdigit() else node[key]
    last = keys[-1]
    last = int(last) if last.isdigit() else last
    if set_to is None:
        return node[last]
    node[last] = set_to
    return None


def restore_field(db, path, *, actor_id: int | None, now: datetime | None = None) -> dict:
    """Restores one text field to its seed value and removes it from the admin-edit record, so a later seed can reach it.
    Raises ValueError for a field that cannot be restored, LookupError when nothing is seeded yet."""
    if not isinstance(path, str) or not RESTORABLE.match(path):
        raise ValueError("هذا الحقل لا يُسترجع")
    stored = read_envelope(db, CONTENT_KEY)
    if stored is None:
        raise LookupError("غير متاح بعد: لم تُزرع بيانات البيتين الاستراتيجيين.")
    seed_value = _walk(load_seed("strategy.json")["content"], path)
    if not isinstance(seed_value, str):
        raise ValueError("هذا الحقل لا يُسترجع")
    data = normalize_content(stored["data"])
    before = _walk(data, path)
    _walk(data, path, set_to=seed_value)
    envelope = write_envelope(db, CONTENT_KEY, data, actor_id=actor_id, event="STRATEGY_FIELD_RESTORED", now=now,
                              extra={"field": path, "previous": _clip(before), "new": _clip(seed_value)})
    edited = read_edited_paths(db)
    if path in edited:
        write_envelope(db, EDITS_KEY, {"paths": sorted(edited - {path})}, actor_id=actor_id,
                       event="STRATEGY_FIELD_RESTORE_RECORD_UPDATED", now=now)
    return {"envelope": envelope, "path": path, "value": seed_value, "replaced": before}


def save_content(db, payload, current_data: dict, *, actor_id: int | None, now: datetime | None = None) -> dict:
    """Validates and stores an admin's content save, and records which fields it changed so the seed never refills them."""
    before = normalize_content(current_data)
    data = validate_content(payload, before)
    changed = changed_paths(before, data)
    changes = [{"field": path, "previous": _clip(_value_at(before, path)), "new": _clip(_value_at(data, path))} for path in changed[:50]]
    envelope = write_envelope(db, CONTENT_KEY, data, actor_id=actor_id, event="STRATEGY_CONTENT_UPDATED", now=now, extra={"changes": changes})
    if changed:
        paths = sorted(read_edited_paths(db) | set(changed))
        write_envelope(db, EDITS_KEY, {"paths": paths}, actor_id=actor_id, event="STRATEGY_CONTENT_EDITS_RECORDED", now=now)
        rows = (read_envelope(db, MAPPING_KEY) or {}).get("data", {}).get("rows") or []
        per_house = {house: sum(1 for path in changed if path.startswith(house + ".")) for house in HOUSES}
        record_versions(db, before, data, rows, rows, actor_id=actor_id,
                        summaries={house: f"تعديل نصوص: {count} حقل" for house, count in per_house.items() if count})
    return {"envelope": envelope, "changed": changed}


# ---------- house versions: every save of a house is a version (a full snapshot of the house and its mapping)

HOUSES = ("alahsa", "ahda")
MAPPING_FIELD = {"ahda": "ahda_objective", "alahsa": "alahsa_item"}
VERSION_EVENT = "STRATEGY_HOUSE_VERSION"


def house_mapping_snapshot(rows: list, house: str) -> dict:
    """The sectors linked in one house, as {sector_id: item id}. Unlinked sectors are left out."""
    field = MAPPING_FIELD[house]
    return {row["sector_id"]: row.get(field) for row in rows if row.get(field)}


def record_versions(db, before_content: dict, after_content: dict, before_rows: list, after_rows: list, *,
                    actor_id: int | None, summaries: dict | None = None) -> list[int]:
    """Writes one version event for every house whose text, structure or mapping changed. Returns the event ids."""
    written = []
    for house in HOUSES:
        content_changed = json.dumps(before_content.get(house), sort_keys=True, ensure_ascii=False) != json.dumps(after_content.get(house), sort_keys=True, ensure_ascii=False)
        mapping_changed = house_mapping_snapshot(before_rows, house) != house_mapping_snapshot(after_rows, house)
        if not (content_changed or mapping_changed):
            continue
        snapshot = {"house": house, "content": json.loads(json.dumps(after_content[house], ensure_ascii=False)),
                    "mapping": house_mapping_snapshot(after_rows, house)}
        audit(db, VERSION_EVENT, actor_id, "strategy_house", house, after=snapshot,
              metadata={**current_origin(), "summary": ((summaries or {}).get(house) or "تعديل")[:300]})
        written.append(house)
    return written


def list_versions(db, house: str, limit: int = 30) -> list[dict]:
    events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == VERSION_EVENT, AuditEvent.entity_id == house)
                        .order_by(AuditEvent.id.desc()).limit(limit)).all()
    ids = {event.user_id for event in events if event.user_id}
    names = dict(db.execute(select(User.id, User.display_name).where(User.id.in_(ids))).all()) if ids else {}
    return [{"id": event.id, "at": event.created_at.isoformat(),
             "by": "النظام" if event.user_id is None else (names.get(event.user_id) or "مستخدم"),
             "summary": (event.request_metadata or {}).get("summary") or "تعديل"} for event in events]


# ---------- approval and numbering: one flag per house

def approval_flags(db) -> dict:
    """{house: approved}. The single flag of earlier versions stands for both houses until the seed migrates it."""
    data = (read_envelope(db, APPROVAL_KEY) or {}).get("data") or {}
    if isinstance(data.get("houses"), dict):
        return {house: bool(data["houses"].get(house)) for house in HOUSES}
    if "approved" in data:
        return {house: bool(data["approved"]) for house in HOUSES}
    return dict(APPROVAL_DEFAULT)


def set_approval(db, house: str, approved: bool, *, actor_id: int | None, event: str = APPROVAL_EVENT,
                 now: datetime | None = None, extra: dict | None = None) -> dict:
    """Sets the approval of ONE house; the other house keeps its own flag. Caller commits."""
    flags = approval_flags(db)
    flags[house] = bool(approved)
    return write_envelope(db, APPROVAL_KEY, {"houses": flags}, actor_id=actor_id, event=event, now=now,
                          extra={"house": house, "approved": bool(approved), **(extra or {})})


def _numbering_stored(db) -> dict:
    data = (read_envelope(db, NUMBERING_KEY) or {}).get("data") or {}
    return dict(data.get("houses") or {}) if isinstance(data.get("houses"), dict) else {}


def numbering_flags(db) -> dict:
    """{house: shown}: whether the numbers (01, 1.1) are shown for that house. Defaults: الأحساء off, الهيئة on."""
    stored = _numbering_stored(db)
    return {house: bool(stored[house]) if house in stored else NUMBERING_DEFAULT[house] for house in HOUSES}


def set_numbering(db, house: str, shown: bool, *, actor_id: int | None, now: datetime | None = None) -> dict:
    """Shows or hides the numbers of ONE house. A display setting, not content: it creates no house version. Caller commits."""
    flags = numbering_flags(db)
    flags[house] = bool(shown)
    return write_envelope(db, NUMBERING_KEY, {"houses": flags}, actor_id=actor_id, event=NUMBERING_EVENT, now=now,
                          extra={"house": house, "shown": bool(shown)})


def seed_approval_plan(db) -> list[dict]:
    envelope = read_envelope(db, APPROVAL_KEY)
    if envelope is None:
        return [{"target": APPROVAL_KEY, "action": "add", "reason": "missing: both houses start «بانتظار اعتماد الهيئة»"}]
    data = envelope.get("data") or {}
    if isinstance(data.get("houses"), dict):
        return [{"target": APPROVAL_KEY, "action": "skip", "reason": "one flag per house already stored: kept"}]
    value = bool(data.get("approved"))
    shown = "معتمد" if value else "بانتظار اعتماد الهيئة"
    return [{"target": APPROVAL_KEY, "action": "migrate",
             "reason": f"one flag becomes one flag per house; the current value («{shown}») is kept for both houses"}]


def apply_seed_approval(db, *, actor_id: int | None = None, now: datetime | None = None) -> list[str]:
    """Creates the per-house flags on an empty install, or migrates the single flag (value kept). Idempotent."""
    stored = read_envelope(db, APPROVAL_KEY)
    if stored is None:
        write_envelope(db, APPROVAL_KEY, {"houses": dict(APPROVAL_DEFAULT)}, actor_id=actor_id, event="SEED_STRATEGY_APPROVAL", now=now)
        return [APPROVAL_KEY]
    data = stored.get("data") or {}
    if isinstance(data.get("houses"), dict):
        return []
    value = bool(data.get("approved"))
    write_envelope(db, APPROVAL_KEY, {"houses": {house: value for house in HOUSES}}, actor_id=actor_id,
                   event=APPROVAL_MIGRATED_EVENT, now=now, extra={"approved": value, "houses": list(HOUSES)})
    return [APPROVAL_KEY]


def seed_numbering_plan(db) -> list[dict]:
    stored = _numbering_stored(db)
    return [{"target": f"{NUMBERING_KEY}:{house}", "action": "skip" if house in stored else "add",
             "reason": "exists: kept" if house in stored else f"default: {'تشغيل' if NUMBERING_DEFAULT[house] else 'إيقاف'} الترقيم"}
            for house in HOUSES]


def apply_seed_numbering(db, *, actor_id: int | None = None, now: datetime | None = None) -> list[str]:
    stored = _numbering_stored(db)
    if all(house in stored for house in HOUSES):
        return []
    flags = {house: bool(stored[house]) if house in stored else NUMBERING_DEFAULT[house] for house in HOUSES}
    write_envelope(db, NUMBERING_KEY, {"houses": flags}, actor_id=actor_id, event="SEED_STRATEGY_NUMBERING", now=now)
    return [NUMBERING_KEY]


# ---------- baseline: one «نسخة البداية» per house that has no version yet (restore point; made by the seed only)

def has_version(db, house: str) -> bool:
    return int(db.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.event_type == VERSION_EVENT,
                                                                 AuditEvent.entity_id == house)) or 0) > 0


def seed_baseline_plan(db) -> list[dict]:
    return [{"target": f"strategy.version:{house}", "action": "skip" if has_version(db, house) else "add",
             "reason": "a version exists: no baseline" if has_version(db, house)
             else "نسخة البداية: the current text, structure and sector links, as a restore point"}
            for house in HOUSES]


def apply_seed_baseline(db, *, actor_id: int | None = None, now: datetime | None = None) -> list[str]:
    """Records one baseline per house with no version. Never a second one. Runs after the content and mapping are seeded."""
    content = read_envelope(db, CONTENT_KEY)
    mapping = read_envelope(db, MAPPING_KEY)
    if content is None or mapping is None:
        return []
    data = normalize_content(content["data"])
    rows = mapping["data"]["rows"]
    written = []
    for house in HOUSES:
        if has_version(db, house):
            continue
        snapshot = {"house": house, "content": json.loads(json.dumps(data[house], ensure_ascii=False)),
                    "mapping": house_mapping_snapshot(rows, house)}
        audit(db, VERSION_EVENT, actor_id, "strategy_house", house, after=snapshot,
              metadata={**current_origin(), "summary": BASELINE_SUMMARY, "baseline": True})
        written.append(f"strategy.version:{house}")
    return written


def seed_description_plan(db) -> list[dict]:
    """The seed texts for empty description and objective fields. Fills only empty fields that no admin has edited."""
    stored = read_envelope(db, CONTENT_KEY)
    if stored is None:
        return []
    current = flatten_paths(normalize_content(stored["data"]))
    edited = read_edited_paths(db)
    items = []
    changes = load_seed(CHANGES_FILE)["changes"]
    for path, seed_text in flatten_paths(_template()).items():
        if not (path.startswith("alahsa.") and path.endswith(".description")):
            continue  # the seed fills Al-Ahsa descriptions only; objective texts are never refilled
        if not isinstance(seed_text, str) or not seed_text.strip():
            continue
        if path in edited:
            items.append({"target": f"strategy.content:{path}", "action": "skip", "reason": "admin-edited: kept"})
        elif current.get(path, "") == "":
            items.append({"target": f"strategy.content:{path}", "action": "fill", "reason": "empty: seed text", "value": seed_text})
        elif any(c.get("target") == "content" and c.get("old") == current.get(path, "") for c in changes):
            continue  # the text is an old seed text: reported once, by seed_change_plan
        else:
            items.append({"target": f"strategy.content:{path}", "action": "skip", "reason": "already has text: kept"})
    return items


CHANGES_FILE = "strategy_changes.json"


def _content_index(data: dict, house: str, block: str, item: str) -> int | None:
    for index, entry in enumerate(data[house][block]):
        if entry.get("id") == item:
            return index
    return None


def seed_change_plan(db) -> list[dict]:
    """Changes to seed text that already exists on DEV. Rule: a field changes ONLY when its current value equals the
    previous seed text exactly AND no admin has edited it. Anything else is kept and reported."""
    items = []
    edited = read_edited_paths(db)
    for change in load_seed(CHANGES_FILE)["changes"]:
        if change["target"] == "content":
            stored = read_envelope(db, CONTENT_KEY)
            if stored is None:
                continue
            data = normalize_content(stored["data"])
            index = _content_index(data, change["house"], change["block"], change["item"])
            if index is None:
                continue
            path = f'{change["house"]}.{change["block"]}.{index}.{change["field"]}'
            current = data[change["house"]][change["block"]][index][change["field"]]
        else:
            stored = read_envelope(db, MAPPING_KEY)
            if stored is None:
                continue
            path = f'{change["sector_id"]}:{change["field"]}'
            row = next((r for r in stored["data"]["rows"] if r["sector_id"] == change["sector_id"]), None)
            if row is None:
                continue
            current = row[change["field"]]
        target = f'strategy.{change["target"]}:{path}'
        if path in edited:
            action, reason = "skip", "admin-edited: kept"
        elif current == change["new"]:
            action, reason = "skip", "already the new seed text"
        elif current == change["old"]:
            action, reason = "change", f'matches the previous seed text ({change["id"]})'
        else:
            action, reason = "skip", "current text differs from the previous seed text: kept"
        items.append({"target": target, "action": action, "reason": reason, "change_id": change["id"],
                      "value": change["new"] if action == "change" else None})
    return items


def apply_seed_changes(db, *, actor_id: int | None = None, now: datetime | None = None) -> list[str]:
    """Applies the changes that match. Idempotent: an applied value no longer matches the previous seed text."""
    pending = [item for item in seed_change_plan(db) if item["action"] == "change"]
    if not pending:
        return []
    changes = {c["id"]: c for c in load_seed(CHANGES_FILE)["changes"]}
    written = []
    for item in pending:
        change = changes[item["change_id"]]
        if change["target"] == "content":
            stored = read_envelope(db, CONTENT_KEY)
            data = normalize_content(stored["data"])
            index = _content_index(data, change["house"], change["block"], change["item"])
            data[change["house"]][change["block"]][index][change["field"]] = change["new"]
            write_envelope(db, CONTENT_KEY, data, actor_id=actor_id, event="SEED_STRATEGY_CHANGE", now=now)
            written.append(CONTENT_KEY)
        else:
            stored = read_envelope(db, MAPPING_KEY)
            for row in stored["data"]["rows"]:
                if row["sector_id"] == change["sector_id"]:
                    row[change["field"]] = change["new"]
            write_envelope(db, MAPPING_KEY, stored["data"], actor_id=actor_id, event="SEED_STRATEGY_CHANGE", now=now)
            written.append(MAPPING_KEY)
    return written


def apply_seed_descriptions(db, *, actor_id: int | None = None, now: datetime | None = None) -> list[str]:
    """Writes the seed text into the empty fields only. Idempotent: a second run has nothing empty to fill."""
    fills = [item for item in seed_description_plan(db) if item["action"] == "fill"]
    if not fills:
        return []
    stored = read_envelope(db, CONTENT_KEY)
    data = normalize_content(stored["data"])
    for item in fills:
        keys = item["target"].split(":", 1)[1].split(".")
        node = data
        for key in keys[:-1]:
            node = node[int(key)] if key.isdigit() else node[key]
        node[keys[-1]] = item["value"]
    write_envelope(db, CONTENT_KEY, data, actor_id=actor_id, event="SEED_STRATEGY_DESCRIPTIONS", now=now)
    return [item["target"] for item in fills]


def validate_content(payload, current: dict) -> dict:
    """Texts may change; the structure and every id must match the current content exactly (no add or remove)."""
    if not isinstance(payload, dict):
        raise HTTPException(422, "المحتوى غير صالح")
    out = {}
    for house, spec in current.items():
        new = payload.get(house)
        if not isinstance(new, dict):
            raise HTTPException(422, f"البيت {house} مفقود")
        result = {"name": _plain(new.get("name"), LIMITS["name"], "الاسم"),
                  "vision": _plain(new.get("vision"), LIMITS["vision"], "الرؤية")}
        if "mission" in spec:
            result["mission"] = _plain(new.get("mission") or "", LIMITS["mission"], "الرسالة")
        if "values" in spec:
            values = new.get("values")
            if not isinstance(values, list) or len(values) != len(spec["values"]):
                raise HTTPException(422, "عدد القيم لا يتغير")
            result["values"] = [_plain(v or "", LIMITS["value"], "قيمة") for v in values]
        for block in ("pillars", "enablers"):
            items_new = {str(i.get("id")): i for i in (new.get(block) or []) if isinstance(i, dict)}
            if set(items_new) != {str(i["id"]) for i in spec[block]} or len(new.get(block) or []) != len(spec[block]):
                raise HTTPException(422, "لا يمكن إضافة ركائز أو حذفها من هنا")
            rebuilt = []
            for item in spec[block]:
                src = items_new[str(item["id"])]
                entry = {"id": item["id"], "title": _plain(src.get("title"), LIMITS["title"], "عنوان الركيزة")}
                if "icon" in item:  # the icon is set by the structure editor, never by the text form: keep the stored one
                    entry["icon"] = item["icon"]
                if "objectives" in item:
                    obj_new = {str(o.get("id")): o for o in (src.get("objectives") or []) if isinstance(o, dict)}
                    if set(obj_new) != {o["id"] for o in item["objectives"]} or len(src.get("objectives") or []) != len(item["objectives"]):
                        raise HTTPException(422, "لا يمكن إضافة أهداف أو حذفها من هنا")
                    entry["objectives"] = [{"id": o["id"], "text": _plain(obj_new[o["id"]].get("text") or "", LIMITS["text"], "نص الهدف")}
                                           for o in item["objectives"]]
                if "description" in item:
                    entry["description"] = _plain(src.get("description") or "", LIMITS["description"], "الوصف")
                rebuilt.append(entry)
            result[block] = rebuilt
        out[house] = result
    return out


def _canonical_label(sector_id: str) -> str:
    return sector_names([sector_id])[sector_id]


def validate_mapping(payload, content: dict) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise HTTPException(422, "الربط غير صالح")
    objectives = {o["id"] for p in content["ahda"]["pillars"] + content["ahda"]["enablers"] for o in p["objectives"]}
    items = {i["id"] for i in content["alahsa"]["pillars"] + content["alahsa"]["enablers"]}
    seen, rows = set(), []
    for row in payload["rows"]:
        if not isinstance(row, dict):
            raise HTTPException(422, "صف ربط غير صالح")
        sid = str(row.get("sector_id") or "")
        if not SECTOR_ID.match(sid) or sid in seen:
            raise HTTPException(422, "معرّف القطاع غير صالح أو مكرر")
        seen.add(sid)
        item = row.get("alahsa_item") or None
        objective = row.get("ahda_objective") or None
        if item is not None and item not in items:
            raise HTTPException(422, "ركيزة الأحساء غير معروفة")
        if objective is not None and objective not in objectives:
            raise HTTPException(422, "هدف البيت الاستراتيجي غير معروف")
        # The label is never taken from the client or kept from storage: it is the canonical label of the id.
        rows.append({"sector_label": _canonical_label(sid), "sector_id": sid, "alahsa_item": item, "ahda_objective": objective})
    return {"version": int(payload.get("version") or 1), "rows": rows}


# ---------- counts (the same definition as the overview's available KPI)

def compute_counts(db, conditions, content: dict, mapping: dict) -> dict:
    by_sector = {row["sector_id"]: row for row in mapping["rows"]}
    objectives = {o["id"]: 0 for p in content["ahda"]["pillars"] + content["ahda"]["enablers"] for o in p["objectives"]}
    items = {i["id"]: 0 for i in content["alahsa"]["pillars"] + content["alahsa"]["enablers"]}
    ahda_unlinked = alahsa_unlinked = ahda_no_direct = alahsa_no_direct = total = 0
    sectors = Counter()
    for _opp_id, raw in db.execute(select(Opportunity.id, AUTHORITY_SECTOR).where(*conditions)).all():
        sid = canonical_id("sector", raw) if raw else UNSPECIFIED
        total += 1
        sectors[sid] += 1
        row = by_sector.get(sid)
        # Each house: a pillar/objective, «لا ركيزة مباشرة» / «لا هدف مباشر» (a mapping row with no target on purpose),
        # or «غير مرتبط» (no mapping row at all). Every available opportunity lands in exactly one bucket per house.
        if row and row["ahda_objective"] in objectives:
            objectives[row["ahda_objective"]] += 1
        elif row:
            ahda_no_direct += 1
        else:
            ahda_unlinked += 1
        if row and row["alahsa_item"] in items:
            items[row["alahsa_item"]] += 1
        elif row:
            alahsa_no_direct += 1
        else:
            alahsa_unlinked += 1
    return {"available_total": total,
            "ahda": {"objectives": objectives, "no_direct": ahda_no_direct, "unlinked": ahda_unlinked,
                     "sum": sum(objectives.values()) + ahda_no_direct + ahda_unlinked},
            "alahsa": {"items": items, "no_direct": alahsa_no_direct, "unlinked": alahsa_unlinked,
                       "sum": sum(items.values()) + alahsa_no_direct + alahsa_unlinked},
            "sectors": [{"sector_id": sid, "count": n, "mapped": sid in by_sector and (by_sector[sid]["ahda_objective"] is not None or by_sector[sid]["alahsa_item"] is not None)}
                        for sid, n in sorted(sectors.items(), key=lambda pair: (-pair[1], pair[0]))]}


def sector_names(sector_ids) -> dict:
    """Canonical Arabic labels (the same labels the lists use), by sector id."""
    names = {}
    for sid in sector_ids:
        key = sid.split(":", 1)[1] if sid.startswith("sector:") else sid
        names[sid] = canonical_value("sector", key)
    return names


def page_state(db, conditions) -> dict:
    content = read_envelope(db, CONTENT_KEY)
    mapping = read_envelope(db, MAPPING_KEY)
    if content is None or mapping is None:
        return {"seeded": False, "message": "غير متاح بعد: لم تُزرع بيانات البيتين الاستراتيجيين بعد."}
    data = normalize_content(content["data"])
    counts = compute_counts(db, conditions, data, mapping["data"])
    return {"seeded": True, "edited_paths": sorted(read_edited_paths(db)),
            "approved": approval_flags(db), "numbering": numbering_flags(db),
            "content": data, "content_version": content["version"],
            "mapping": mapping["data"], "mapping_version": mapping["version"],
            "counts": counts,
            "sector_names": sector_names({row["sector_id"] for row in mapping["data"]["rows"]} | {s["sector_id"] for s in counts["sectors"]})}
