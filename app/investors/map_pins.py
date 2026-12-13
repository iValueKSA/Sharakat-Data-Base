"""Which opportunities the investor map draws, and the text that goes with them (2026-12-13).

- "matched": at least one matched opportunity has coordinates -> the located matched pins.
- "fallback": no matched opportunity has coordinates -> the located nearest opportunities
  ("أقرب الفرص لاهتماماتك" / "فرص أخرى قد تهمك"), in the secondary colour, with an overlay that says so.
- "none": nothing located to draw at all.

Pure logic: the caller turns each row into a pin dict through `make_point`, so this module needs no database.
"""
from __future__ import annotations

from typing import Callable

OVERLAY_FALLBACK = "لا توجد فرص مطابقة على الخريطة — نعرض أقرب الفرص لاهتماماتك"
OVERLAY_NONE = "لا توجد فرص مطابقة على الخريطة"
COUNTER_NONE = "لا توجد فرص معروضة على الخريطة"


def is_located(row: dict) -> bool:
    opportunity = row["opportunity"]
    return opportunity.latitude is not None and opportunity.longitude is not None


def select_pins(matched_rows: list[dict], fallback_rows: list[dict], *, make_point: Callable[[dict, str], dict],
                fallback_limit: int, max_points: int) -> dict:
    """`fallback_rows` must already be in display order (the same order as the nearest cards)."""
    total = len(matched_rows)
    located = [row for row in matched_rows if is_located(row)]
    without = total - len(located)
    if located:
        points = [make_point(row, "matched") for row in located[:max_points]]
        counter = f"على الخريطة {len(points)} من {total} فرصة مطابقة"
        if without:
            counter += f" · {without} بدون إحداثيات (ترى بطاقاتها في عرض البطاقات)"
        return {"mode": "matched", "points": points, "counter": counter, "overlay": None,
                "matched": total, "with_coordinates": len(located), "without_coordinates": without}
    nearest = [row for row in fallback_rows if is_located(row)][:fallback_limit]
    if nearest:
        points = [make_point(row, "fallback") for row in nearest]
        return {"mode": "fallback", "points": points, "counter": f"على الخريطة {len(points)} من أقرب الفرص لاهتماماتك",
                "overlay": OVERLAY_FALLBACK, "matched": total, "with_coordinates": 0, "without_coordinates": without}
    return {"mode": "none", "points": [], "counter": COUNTER_NONE, "overlay": OVERLAY_NONE,
            "matched": total, "with_coordinates": 0, "without_coordinates": without}
