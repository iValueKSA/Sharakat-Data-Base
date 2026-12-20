"""Structure of the two strategy houses: add, delete and reorder pillars, enablers, objectives and values; set a pillar's icon;
restore an earlier version of a house. Deterministic code only.

Ids are generated here, stable across reorders, and never shown. Numbers (الركيزة 01، الهدف 1.2) are computed from the
order on every read, by `codes`. Deleting a mapped item needs an explicit choice (move the sectors or leave them unlinked).
Structural changes to pillars, enablers or objectives on an approved strategy reset the approval, after the user confirms.
"""
from __future__ import annotations

import copy
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from . import strategy as S
from .arabic_count import counted
from .models import AuditEvent

ICON_KEYS = ("eye", "flag", "gem", "wave", "leaf", "landmark", "city", "briefcase", "shield", "network", "recycle", "spark")
ICON_LABELS = {"eye": "عين", "flag": "علم", "gem": "جوهرة", "wave": "موج", "leaf": "ورقة", "landmark": "مبنى تاريخي",
               "city": "مدينة", "briefcase": "حقيبة", "shield": "درع", "network": "شبكة", "recycle": "تدوير", "spark": "شرارة"}
LIMITS = {"pillars": (1, 6), "enablers": (0, 6), "objectives": (0, 6), "values": (0, 8)}
TEXT_LIMIT = {"title": 200, "text": 400, "value": 60}
BLOCK_NAME = {"pillars": "الركيزة", "enablers": "الممكّن"}
HOUSE_NAMES = {"alahsa": "البيت الاستراتيجي للأحساء", "ahda": "البيت الاستراتيجي لهيئة تطوير الأحساء"}
STRUCTURAL_EVENT = "STRATEGY_STRUCTURE_CHANGED"
MAPPING_EVENT = "STRATEGY_STRUCTURE_MAPPING"
RESTORE_EVENT = "STRATEGY_HOUSE_RESTORED"
OPS = {"add", "delete", "move", "add_objective", "delete_objective", "move_objective", "add_value", "delete_value",
       "move_value", "set_icon"}


class NeedsChoice(Exception):
    """A delete would unlink mapped sectors: the user must choose where they go (move to a target, or leave unlinked)."""

    def __init__(self, payload: dict):
        super().__init__("needs choice")
        self.payload = payload


class NeedsConfirm(Exception):
    """The change resets the approval of the strategy: the user must confirm first."""


def new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4)}"


def has_objectives(house: str, block: str) -> bool:
    return house == "ahda" or (house == "alahsa" and block == "pillars")


def has_description(house: str) -> bool:
    return house == "alahsa"


def is_structural(op: str, block: str | None) -> bool:
    """Add, delete and reorder of pillars, enablers and objectives reset the approval. Values and icons do not."""
    return op in {"add", "delete", "move", "add_objective", "delete_objective", "move_objective"} and (block in ("pillars", "enablers") or op.endswith("objective"))


def codes(house: str, data: dict) -> dict:
    """Numbers from the order: pillars 01, 02…; objectives <pillar>.1, <pillar>.2…; the foundation enablers continue after
    the pillars for هيئة التطوير (04…). Alahsa enablers have no number."""
    out = {"pillars": {}, "enablers": {}, "objectives": {}}
    for index, pillar in enumerate(data.get("pillars", []), start=1):
        out["pillars"][pillar["id"]] = f"{index:02d}"
        for k, objective in enumerate(pillar.get("objectives", []), start=1):
            out["objectives"][objective["id"]] = f"{index}.{k}"
    if house == "ahda":
        base = len(data.get("pillars", []))
        for index, enabler in enumerate(data.get("enablers", []), start=1):
            number = base + index
            out["enablers"][enabler["id"]] = f"{number:02d}"
            for k, objective in enumerate(enabler.get("objectives", []), start=1):
                out["objectives"][objective["id"]] = f"{number}.{k}"
    return out


def check_limits(house: str, data: dict) -> None:
    for block in ("pillars", "enablers"):
        low, high = LIMITS[block]
        count = len(data.get(block, []))
        if not low <= count <= high:
            raise HTTPException(422, f"عدد {'الركائز' if block == 'pillars' else 'الممكّنات'} يجب أن يكون بين {low} و{high}")
        if block == "enablers" and house == "alahsa":
            continue
        for item in data.get(block, []):
            if has_objectives(house, block) and len(item.get("objectives", [])) > LIMITS["objectives"][1]:
                raise HTTPException(422, f"عدد الأهداف لكل ركيزة لا يتجاوز {LIMITS['objectives'][1]}")
    if len(data.get("values", [])) > LIMITS["values"][1]:
        raise HTTPException(422, f"عدد القيم لا يتجاوز {LIMITS['values'][1]}")


def _text(value, limit: int, label: str) -> str:
    text = (value or "").strip() if isinstance(value, str) else ""
    if not text:
        raise HTTPException(422, f"اكتب {label} أولًا")
    return S._plain(text, limit, label)


def _find_item(house_data: dict, item_id: str):
    for block in ("pillars", "enablers"):
        for index, item in enumerate(house_data.get(block, [])):
            if item["id"] == item_id:
                return block, index, item
    raise HTTPException(422, "هذا البند لم يعد موجودًا. حدّث الصفحة وحاول مرة أخرى")


def _find_objective(house_data: dict, pillar_id: str, objective_id: str | None = None):
    _block, _index, pillar = _find_item(house_data, pillar_id)
    if objective_id is None:
        return pillar, None
    for index, objective in enumerate(pillar.get("objectives", [])):
        if objective["id"] == objective_id:
            return pillar, index
    raise HTTPException(422, "هذا الهدف لم يعد موجودًا. حدّث الصفحة وحاول مرة أخرى")


def _move(items: list, index: int, direction: str) -> None:
    target = index - 1 if direction == "up" else index + 1
    if direction not in ("up", "down") or not 0 <= target < len(items):
        raise HTTPException(422, "لا يمكن تحريك هذا البند أكثر في هذا الاتجاه")
    items[index], items[target] = items[target], items[index]


def _targets(house: str, house_data: dict, removed: set[str], numbered: bool = True) -> list[dict]:
    """Where mapped sectors can move after a delete: the remaining items of the same house. Numbers only when shown."""
    field = S.MAPPING_FIELD[house]
    out = []
    if field == "ahda_objective":
        codes_map = codes(house, house_data)["objectives"] if numbered else {}
        for block in ("pillars", "enablers"):
            for item in house_data.get(block, []):
                for objective in item.get("objectives", []):
                    if objective["id"] not in removed:
                        out.append({"id": objective["id"], "label": f"{codes_map.get(objective['id'], '')} {objective['text']}".strip()})
    else:
        for block in ("pillars", "enablers"):
            for item in house_data.get(block, []):
                if item["id"] not in removed:
                    out.append({"id": item["id"], "label": item["title"]})
    return out


def _affected(house: str, rows: list, removed: set[str]) -> list[str]:
    field = S.MAPPING_FIELD[house]
    return [row["sector_id"] for row in rows if row.get(field) in removed]


def _choice_payload(house: str, house_data_after: dict, rows: list, removed: set[str], numbered: bool = True) -> dict:
    sectors = _affected(house, rows, removed)
    names = S.sector_names(sectors)
    return {"sector_ids": sectors, "sectors": [names.get(sid, sid) for sid in sectors], "count": len(sectors),
            "targets": _targets(house, house_data_after, removed, numbered)}


def _resolve_mapping(house: str, rows: list, removed: set[str], house_data_after: dict, body: dict, numbered: bool = True) -> str:
    """Moves or unlinks the sectors that point at removed items. Returns the sentence part for the change log."""
    field = S.MAPPING_FIELD[house]
    affected = _affected(house, rows, removed)
    if not affected:
        return ""
    resolution = body.get("resolution") if isinstance(body.get("resolution"), dict) else None
    if resolution is None:
        raise NeedsChoice(_choice_payload(house, house_data_after, rows, removed, numbered))
    mode = resolution.get("mode")
    if mode == "move":
        target = resolution.get("target")
        valid = {t["id"]: t["label"] for t in _targets(house, house_data_after, removed, numbered)}
        if target not in valid:
            raise HTTPException(422, "اختر البند الذي تنتقل إليه القطاعات")
        for row in rows:
            if row.get(field) in removed:
                row[field] = target
        return f"؛ نُقلت {len(affected)} قطاعًا إلى «{valid[target]}»"
    if mode == "unlink":
        for row in rows:
            if row.get(field) in removed:
                row[field] = None
        return f"؛ {counted(len(affected), 'قطاع')} بلا ربط"
    raise HTTPException(422, "اختر ما يحدث للقطاعات المرتبطة")


def apply_operation(content: dict, rows: list, house: str, op: str, body: dict, *, numbered: bool = True) -> dict:
    """Applies one operation to a copy of the house. Returns {content, rows, sentence, structural}.
    `numbered` says whether the house shows its numbers: it only changes the labels offered in a delete choice."""
    if op not in OPS:
        raise HTTPException(422, "هذا الإجراء غير معروف")
    house_data = copy.deepcopy(content[house])
    rows = copy.deepcopy(rows)
    block = body.get("block") if body.get("block") in ("pillars", "enablers") else None
    sentence = ""
    if op == "add":
        if block is None:
            raise HTTPException(422, "اختر نوع البند")
        count = len(house_data.get(block, []))
        if count >= LIMITS[block][1]:
            raise HTTPException(422, f"وصلت إلى الحد الأقصى ({LIMITS[block][1]}) لهذا النوع")
        title = _text(body.get("title"), TEXT_LIMIT["title"], "الاسم")
        item = {"id": new_id("p" if block == "pillars" else "e"), "title": title}
        if has_description(house):
            item["description"] = ""
        if has_objectives(house, block):
            item["objectives"] = []
        house_data.setdefault(block, []).append(item)
        sentence = f"إضافة {'ركيزة' if block == 'pillars' else 'ممكّن'}: {title}"
    elif op == "delete":
        found_block, index, item = _find_item(house_data, body.get("id"))
        if found_block == "pillars" and len(house_data["pillars"]) <= LIMITS["pillars"][0]:
            raise HTTPException(422, "لا يمكن حذف آخر ركيزة. يجب أن تبقى ركيزة واحدة على الأقل")
        removed = {item["id"]}
        if has_objectives(house, found_block):
            removed |= {o["id"] for o in item.get("objectives", [])}
        del house_data[found_block][index]
        suffix = _resolve_mapping(house, rows, removed, house_data, body, numbered)
        sentence = f"حذف {BLOCK_NAME[found_block]}: {item['title']}{suffix}"
        block = found_block
    elif op == "move":
        found_block, index, item = _find_item(house_data, body.get("id"))
        _move(house_data[found_block], index, body.get("direction"))
        sentence = f"نقل {BLOCK_NAME[found_block]} «{item['title']}» {'إلى الأعلى' if body.get('direction') == 'up' else 'إلى الأسفل'}"
        block = found_block
    elif op == "add_objective":
        pillar, _ = _find_objective(house_data, body.get("pillar_id"))
        found_block, _index, _item = _find_item(house_data, body.get("pillar_id"))
        if not has_objectives(house, found_block):
            raise HTTPException(422, "لا يمكن إضافة أهداف لهذا البند")
        if len(pillar.get("objectives", [])) >= LIMITS["objectives"][1]:
            raise HTTPException(422, f"وصل هذا البند إلى الحد الأقصى ({LIMITS['objectives'][1]}) من الأهداف")
        text = _text(body.get("text"), TEXT_LIMIT["text"], "نص الهدف")
        pillar.setdefault("objectives", []).append({"id": new_id("o"), "text": text})
        sentence = f"إضافة هدف إلى «{pillar['title']}»: {text[:120]}"
        block = found_block
    elif op == "delete_objective":
        pillar, index = _find_objective(house_data, body.get("pillar_id"), body.get("id"))
        removed = {pillar["objectives"][index]["id"]}
        text = pillar["objectives"][index]["text"]
        del pillar["objectives"][index]
        suffix = _resolve_mapping(house, rows, removed, house_data, body, numbered)
        sentence = f"حذف هدف من «{pillar['title']}»: {text[:120]}{suffix}"
        block = "pillars"
    elif op == "move_objective":
        pillar, index = _find_objective(house_data, body.get("pillar_id"), body.get("id"))
        _move(pillar["objectives"], index, body.get("direction"))
        sentence = f"نقل هدف في «{pillar['title']}» {'إلى الأعلى' if body.get('direction') == 'up' else 'إلى الأسفل'}"
        block = "pillars"
    elif op == "add_value":
        text = _text(body.get("text"), TEXT_LIMIT["value"], "القيمة")
        values = house_data.setdefault("values", [])
        if len(values) >= LIMITS["values"][1]:
            raise HTTPException(422, f"وصلت إلى الحد الأقصى ({LIMITS['values'][1]}) من القيم")
        values.append(text)
        sentence = f"إضافة قيمة: {text}"
    elif op == "delete_value":
        values = house_data.get("values", [])
        index = body.get("index")
        if not isinstance(index, int) or not 0 <= index < len(values):
            raise HTTPException(422, "القيمة لم تعد موجودة. حدّث الصفحة وحاول مرة أخرى")
        sentence = f"حذف قيمة: {values[index] or 'بدون نص'}"
        del values[index]
    elif op == "move_value":
        values = house_data.get("values", [])
        index = body.get("index")
        if not isinstance(index, int) or not 0 <= index < len(values):
            raise HTTPException(422, "القيمة لم تعد موجودة. حدّث الصفحة وحاول مرة أخرى")
        _move(values, index, body.get("direction"))
        sentence = f"نقل قيمة {'إلى الأعلى' if body.get('direction') == 'up' else 'إلى الأسفل'}"
    elif op == "set_icon":
        pillar_block, _index, pillar = _find_item(house_data, body.get("pillar_id"))
        icon = body.get("icon")
        if pillar_block != "pillars" or icon not in ICON_KEYS:
            raise HTTPException(422, "اختر أيقونة من القائمة")
        if pillar.get("icon") == icon:
            return {"content": content, "rows": rows, "sentence": "", "structural": False, "changed": False}
        pillar["icon"] = icon
        sentence = f"تغيير أيقونة الركيزة «{pillar['title']}» إلى {ICON_LABELS[icon]}"
        block = "pillars"
    new_content = copy.deepcopy(content)
    new_content[house] = house_data
    check_limits(house, house_data)
    _check_references(house, house_data, rows)
    return {"content": new_content, "rows": rows, "sentence": sentence,
            "structural": is_structural(op, block), "changed": True}


def _check_references(house: str, house_data: dict, rows: list) -> None:
    field = S.MAPPING_FIELD[house]
    valid = {o["id"] for p in house_data.get("pillars", []) + house_data.get("enablers", []) for o in p.get("objectives", [])} \
        if field == "ahda_objective" else {p["id"] for p in house_data.get("pillars", []) + house_data.get("enablers", [])}
    ids = [item["id"] for item in house_data.get("pillars", []) + house_data.get("enablers", [])]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "معرّف مكرر. حدّث الصفحة وحاول مرة أخرى")
    for row in rows:
        value = row.get(field)
        if value and value not in valid:
            raise HTTPException(422, "الربط يشير إلى بند غير موجود. حدّث الصفحة وحاول مرة أخرى")


def _structure_signature(house_data: dict) -> list:
    return [(block, item["id"], [o["id"] for o in item.get("objectives", [])]) for block in ("pillars", "enablers")
            for item in house_data.get(block, [])]


def apply_structure(db, house: str, body: dict, *, actor_id: int | None, confirm_reset: bool, now: datetime | None = None) -> dict:
    """One structural change for one house, as a new version. Raises NeedsChoice / NeedsConfirm before anything is written."""
    if house not in S.HOUSES:
        raise HTTPException(422, "البيت غير معروف")
    content_row = S.read_envelope(db, S.CONTENT_KEY)
    mapping_row = S.read_envelope(db, S.MAPPING_KEY)
    if content_row is None or mapping_row is None:
        raise HTTPException(409, "غير متاح بعد: لم تُزرع بيانات البيتين الاستراتيجيين.")
    before = S.normalize_content(content_row["data"])
    rows_before = mapping_row["data"]["rows"]
    numbered = S.numbering_flags(db)[house]
    result = apply_operation(before, rows_before, house, str(body.get("op") or ""), body, numbered=numbered)
    if not result["changed"]:
        return {"changed": False}
    was_approved = S.approval_flags(db)[house]  # only this house's approval is reset
    if result["structural"] and was_approved and not confirm_reset:
        raise NeedsConfirm()
    now = now or datetime.now(timezone.utc)
    data = result["content"]
    rows_after = result["rows"]
    sentence = result["sentence"]
    S.write_envelope(db, S.CONTENT_KEY, data, actor_id=actor_id, event=STRUCTURAL_EVENT, now=now,
                     extra={"sentence": sentence, "house": house})
    if rows_after != rows_before:
        mapping_data = {"version": int(mapping_row["data"].get("version") or 1), "rows": rows_after}
        S.write_envelope(db, S.MAPPING_KEY, mapping_data, actor_id=actor_id, event=MAPPING_EVENT, now=now,
                         extra={"sentence": sentence, "house": house})
    if result["structural"] and was_approved:
        S.set_approval(db, house, False, actor_id=actor_id, now=now, extra={"reason": "structure"})
    S.record_versions(db, before, data, rows_before, rows_after, actor_id=actor_id, summaries={house: sentence})
    return {"changed": True, "structural": result["structural"], "reset_approval": result["structural"] and was_approved,
            "sentence": sentence}


def restore_version(db, event_id: int, *, actor_id: int | None, confirm_reset: bool, now: datetime | None = None) -> dict:
    """Restores a whole house (texts, structure and its mapping) from an earlier version, as a NEW version."""
    event = db.get(AuditEvent, event_id)
    if event is None or event.event_type != S.VERSION_EVENT or event.entity_id not in S.HOUSES:
        raise HTTPException(404, "هذه النسخة غير موجودة")
    snapshot = event.after_json or {}
    house = snapshot.get("house")
    if house not in S.HOUSES:
        raise HTTPException(422, "هذه النسخة غير صالحة للاسترجاع")
    content_row = S.read_envelope(db, S.CONTENT_KEY)
    mapping_row = S.read_envelope(db, S.MAPPING_KEY)
    if content_row is None or mapping_row is None:
        raise HTTPException(409, "غير متاح بعد: لم تُزرع بيانات البيتين الاستراتيجيين.")
    before = S.normalize_content(content_row["data"])
    rows_before = mapping_row["data"]["rows"]
    restored_house = copy.deepcopy(snapshot.get("content") or {})
    check_limits(house, restored_house)
    rows_after = copy.deepcopy(rows_before)
    field = S.MAPPING_FIELD[house]
    linked = snapshot.get("mapping") or {}
    for row in rows_after:
        row[field] = linked.get(row["sector_id"]) or None
    new_content = copy.deepcopy(before)
    new_content[house] = restored_house
    _check_references(house, restored_house, rows_after)
    structural = _structure_signature(before[house]) != _structure_signature(restored_house)
    was_approved = S.approval_flags(db)[house]
    if structural and was_approved and not confirm_reset:
        raise NeedsConfirm()
    now = now or datetime.now(timezone.utc)
    # The change log shows the version's date in Saudi time (UTC+3).
    when = (event.created_at + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M") if event.created_at else ""
    sentence = f"استرجاع نسخة من {when} لـ{HOUSE_NAMES[house]}" if when else f"استرجاع نسخة لـ{HOUSE_NAMES[house]}"
    S.write_envelope(db, S.CONTENT_KEY, new_content, actor_id=actor_id, event=RESTORE_EVENT, now=now,
                     extra={"sentence": sentence, "house": house, "from_version": event.id})
    if rows_after != rows_before:
        S.write_envelope(db, S.MAPPING_KEY, {"version": int(mapping_row["data"].get("version") or 1), "rows": rows_after},
                         actor_id=actor_id, event=MAPPING_EVENT, now=now, extra={"sentence": sentence, "house": house})
    if structural and was_approved:
        S.set_approval(db, house, False, actor_id=actor_id, now=now, extra={"reason": "structure"})
    S.record_versions(db, before, new_content, rows_before, rows_after, actor_id=actor_id, summaries={house: sentence})
    return {"house": house, "sentence": sentence, "reset_approval": structural and was_approved}


def version_list(db, house: str) -> list[dict]:
    if house not in S.HOUSES:
        raise HTTPException(422, "البيت غير معروف")
    return S.list_versions(db, house)

