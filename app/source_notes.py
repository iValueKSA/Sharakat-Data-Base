"""Clean the source descriptions that older syncs filled with repeated run notes (2026-12-22).

Before this change every sync that produced no records appended «آخر فحص لم ينتج سجلات؛ لم تُحذف البيانات.» and
its detail to the source's description, so the same sentence repeated on every run. The latest result now lives on
the run itself (metrics_json.latest_run_note), and the description keeps only what a person wrote or the seed set.

The cleanup is a dry run by default. It reports what would change and changes nothing unless apply=True is given.
Usage (read the report first):
    python -m app.source_notes            (dry run: prints what would change)
    python -m app.source_notes --apply    (writes the cleaned descriptions)
"""
from __future__ import annotations

import sys

from sqlalchemy import select

RUN_NOTE_MARKER = "آخر فحص لم ينتج سجلات؛ لم تُحذف البيانات."
OLD_TBC_NOTE = ("TBC Estithmar: investment competitions for Ministry of Education assets. Al-Ahsa cards only. "
                "Owner is not stated on the listing; the booklet is an ASP.NET postback and is not read.")
NEW_TBC_NOTE = "شركة تطوير للمباني: مسابقات استثمار أصول وزارة التعليم. تُقرأ بطاقات الموقع ويُختار منها ما في الأحساء."


def cleaned_notes(source_key: str, text: str | None) -> str:
    """The description without run-note repeats, and with the outdated English TBC description replaced."""
    value = (text or "").strip()
    if source_key == "tbc-estithmar" and value.startswith(OLD_TBC_NOTE):
        value = NEW_TBC_NOTE
    if RUN_NOTE_MARKER in value:
        value = value.split(RUN_NOTE_MARKER, 1)[0].strip()
    return value


def cleanup_plan(rows) -> list[dict]:
    """rows: (source_key, notes) pairs. Returns one entry per source whose description would change."""
    plan = []
    for source_key, notes in rows:
        after = cleaned_notes(source_key, notes)
        if after != (notes or "").strip():
            plan.append({"source_key": source_key, "before_length": len(notes or ""), "after_length": len(after),
                         "after": after})
    return plan


def run(apply: bool = False) -> dict:
    from .database import SessionLocal
    from .models import Source
    with SessionLocal() as db:
        sources = db.scalars(select(Source)).all()
        plan = cleanup_plan([(source.source_key, source.notes) for source in sources])
        if apply:
            by_key = {source.source_key: source for source in sources}
            for item in plan:
                by_key[item["source_key"]].notes = item["after"] or None
            db.commit()
    return {"applied": apply, "sources_to_change": len(plan),
            "changes": [{k: v for k, v in item.items() if k != "after"} for item in plan]}


if __name__ == "__main__":
    result = run(apply="--apply" in sys.argv[1:])
    print(result)
