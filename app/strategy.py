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

from .authority_sector import AUTHORITY_SECTOR
from .models import Opportunity, SyncJob, SystemSetting
from .security import audit
from .standardization import canonical_id

SEED_DIR = Path(__file__).resolve().parent / "seed"
CONTENT_KEY = "strategy.content"
MAPPING_KEY = "strategy.mapping"
APPROVAL_KEY = "strategy.approval"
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


def write_envelope(db, key: str, data, *, actor_id: int | None, event: str, now: datetime | None = None) -> dict:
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
          after={"version": envelope["version"], "hash": _digest(data)})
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
    for key, source in ((CONTENT_KEY, strategy["content"]), (MAPPING_KEY, strategy["mapping"]), (APPROVAL_KEY, {"approved": strategy["approval"]["approved"]})):
        exists = read_envelope(db, key) is not None
        items.append({"target": key, "action": "skip" if exists else "add", "reason": "exists: admin edits kept" if exists else "missing: seeded"})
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
    """Applies the plan. Idempotent: a second run finds everything present and changes nothing. Caller commits."""
    from . import permissions
    now = now or datetime.now(timezone.utc)
    plan = seed_plan(db, permissions.load_matrix)
    strategy = load_seed("strategy.json")
    written = []
    if read_envelope(db, CONTENT_KEY) is None:
        write_envelope(db, CONTENT_KEY, strategy["content"], actor_id=actor_id, event="SEED_STRATEGY_CONTENT", now=now); written.append(CONTENT_KEY)
    if read_envelope(db, MAPPING_KEY) is None:
        write_envelope(db, MAPPING_KEY, strategy["mapping"], actor_id=actor_id, event="SEED_STRATEGY_MAPPING", now=now); written.append(MAPPING_KEY)
    if read_envelope(db, APPROVAL_KEY) is None:
        write_envelope(db, APPROVAL_KEY, {"approved": bool(strategy["approval"]["approved"])}, actor_id=actor_id, event="SEED_STRATEGY_APPROVAL", now=now); written.append(APPROVAL_KEY)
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
              after={"version": new_version}, metadata={"grants": plan["grants"]})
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
        if house == "ahda":
            result["mission"] = _plain(new.get("mission"), LIMITS["mission"], "الرسالة")
            values = new.get("values")
            if not isinstance(values, list) or len(values) != len(spec["values"]):
                raise HTTPException(422, "عدد القيم لا يتغير")
            result["values"] = [_plain(v, LIMITS["value"], "قيمة") for v in values]
        for block in ("pillars", "enablers"):
            items_new = {str(i.get("id")): i for i in (new.get(block) or []) if isinstance(i, dict)}
            if set(items_new) != {str(i["id"]) for i in spec[block]} or len(new.get(block) or []) != len(spec[block]):
                raise HTTPException(422, "لا يمكن إضافة ركائز أو حذفها من هنا")
            rebuilt = []
            for item in spec[block]:
                src = items_new[str(item["id"])]
                entry = {"id": item["id"], "title": _plain(src.get("title"), LIMITS["title"], "عنوان الركيزة")}
                if "objectives" in item:
                    obj_new = {str(o.get("id")): o for o in (src.get("objectives") or []) if isinstance(o, dict)}
                    if set(obj_new) != {o["id"] for o in item["objectives"]} or len(src.get("objectives") or []) != len(item["objectives"]):
                        raise HTTPException(422, "لا يمكن إضافة أهداف أو حذفها من هنا")
                    entry["objectives"] = [{"id": o["id"], "text": _plain(obj_new[o["id"]].get("text"), LIMITS["text"], "نص الهدف")}
                                           for o in item["objectives"]]
                else:
                    entry["description"] = _plain(src.get("description") or "", LIMITS["description"], "الوصف")
                rebuilt.append(entry)
            result[block] = rebuilt
        out[house] = result
    return out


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
        rows.append({"sector_label": _plain(row.get("sector_label") or sid, LIMITS["label"], "اسم القطاع"),
                     "sector_id": sid, "alahsa_item": item, "ahda_objective": objective})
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


def page_state(db, conditions) -> dict:
    content = read_envelope(db, CONTENT_KEY)
    mapping = read_envelope(db, MAPPING_KEY)
    approval = read_envelope(db, APPROVAL_KEY)
    if content is None or mapping is None:
        return {"seeded": False, "message": "غير متاح بعد: لم تُزرع بيانات البيتين الاستراتيجيين بعد."}
    counts = compute_counts(db, conditions, content["data"], mapping["data"])
    return {"seeded": True,
            "approved": bool((approval or {}).get("data", {}).get("approved")),
            "approval_version": int((approval or {}).get("version") or 0),
            "content": content["data"], "content_version": content["version"],
            "mapping": mapping["data"], "mapping_version": mapping["version"],
            "counts": counts}
