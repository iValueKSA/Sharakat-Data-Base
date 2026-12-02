"""Executive summary (لوحة العرض التنفيذي): one pure function over the available opportunities.

Every number on the executive page and in the single-file export comes from `summarize`.
The live page reads it through GET /api/executive; the offline export embeds the rows and
runs the same rules in its own script (checked against this function in the browser).

Definitions
- total: available opportunities that match the filters (sector, owner, kind).
- share: count / total, rounded to one decimal place in percent; 0 when total is 0.
- priority sectors: السياحة، الخدمات اللوجستية، الزراعة، الثقافة (each always present, even at 0).
- asset types: the top 4 by count, then one "أنواع أخرى" bucket for the rest.
- deadline buckets: days until the last submission date: 0–7, 8–14, 15–30 (missing dates are not
  counted in these buckets).
- nearest: the three soonest future deadlines.

Insight rules (deterministic; applied in this order; each yields at most one sentence)
- R1 priority gap: a priority sector with count 0 while total > 0 -> "فجوة" sentence.
- R2 dominant asset: the top asset type holds >= 50% of total -> share in words.
- R3 top owner: the top owner holds >= 50% -> share in words; otherwise the top owner with its %.
- R4 closing soon: at least one deadline within 30 days -> count and the nearest date.
- R5 booklet coverage: published booklets below 10% of total -> low-coverage sentence.
"""
from __future__ import annotations

from collections import Counter
from datetime import date

from .asset_display import asset_chart_rows

PRIORITY = ["السياحة", "الخدمات اللوجستية", "الزراعة", "الثقافة"]
KINDS = {"tender": "منافسة", "open": "فرصة ترويجية", "uncertain": "قيد التحقق"}
ALL = "الكل"


def share(count: int, total: int) -> float:
    return round(count / total * 100, 1) if total else 0.0


def _matches(row, sector, owner, kind):
    return ((sector in (None, "", ALL) or row["authority"] == sector)
            and (owner in (None, "", ALL) or row["owner"] == owner)
            and (kind in (None, "", ALL) or row["kind"] == kind))


def summarize(rows, *, sector=ALL, owner=ALL, kind=ALL):
    """rows: dicts from dashboard_workbook.gather (keys: id, title, deadline, kind, authority, owner, assets, days, booklet)."""
    selected = [r for r in rows if _matches(r, sector, owner, kind)]
    total = len(selected)
    kinds = Counter(r["kind"] for r in selected)
    priority_counts = Counter(r["authority"] for r in selected)
    priority = [{"sector": s, "count": priority_counts.get(s, 0), "share": share(priority_counts.get(s, 0), total)}
                for s in PRIORITY]
    priority_total = sum(p["count"] for p in priority)
    asset_counts = Counter(a for r in selected for a in (r["assets"].split("؛ ") if r["assets"] else []))
    top_assets, other_assets = asset_chart_rows(asset_counts.items())
    assets = {"top": [{"name": a["name"], "count": a["count"], "values": a["values"], "share": share(a["count"], total)} for a in top_assets],
              "other": {"count": other_assets, "share": share(other_assets, total)}}
    buckets = {"d7": 0, "d14": 0, "d30": 0, "later": 0, "undated": 0}
    closing_30 = 0
    dated = []
    for r in selected:
        days = r["days"]
        if days is None:
            buckets["undated"] += 1
            continue
        if days < 0:
            continue
        if days <= 7: buckets["d7"] += 1
        elif days <= 14: buckets["d14"] += 1
        elif days <= 30: buckets["d30"] += 1
        else: buckets["later"] += 1
        if days <= 30:
            closing_30 += 1
        dated.append((days, r))
    nearest = [{"id": r["id"], "title": r["title"], "owner": r["owner"], "deadline": r["deadline"], "days": days}
               for days, r in sorted(dated, key=lambda item: (item[0], item[1]["id"]))[:3]]
    booklets = sum(1 for r in selected if r["booklet"])
    owner_counts = Counter(r["owner"] for r in selected)
    top_owner = owner_counts.most_common(1)[0] if owner_counts else (None, 0)
    top = {"name": top_owner[0], "count": top_owner[1], "share": share(top_owner[1], total)}
    result = {
        "filters": {"sector": sector or ALL, "owner": owner or ALL, "kind": kind or ALL},
        "total": total,
        "kinds": {"tender": kinds.get(KINDS["tender"], 0), "open": kinds.get(KINDS["open"], 0),
                  "uncertain": kinds.get(KINDS["uncertain"], 0)},
        "closing_30": closing_30,
        "closing_nearest": nearest[0]["deadline"] if nearest else None,
        "booklets": booklets,
        "booklet_share": share(booklets, total),
        "priority": priority,
        "priority_total": priority_total,
        "priority_share": share(priority_total, total),
        "assets": assets,
        "deadline_buckets": buckets,
        "months": [{"month": m, "count": c} for m, c in sorted(Counter(r["deadline"][:7] for _d, r in dated).items())],
        "no_asset": sum(1 for r in selected if not r["assets"]),
        "nearest": nearest,
        "top_owner": top,
    }
    return result


def rows_for_snapshot(rows):
    """Public row fields for the executive page and the offline export. No links, no raw source values."""
    return [{"id": r["id"], "title": r["title"], "deadline": r["deadline"], "kind": r["kind"], "authority": r["authority"],
             "owner": r["owner"], "assets": r["assets"], "days": r["days"], "booklet": bool(r["booklet"])} for r in rows]


def today_iso(today: date) -> str:
    return today.isoformat()
