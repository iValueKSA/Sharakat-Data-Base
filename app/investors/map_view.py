"""Pure view logic for the investor map ("خريطة فرصي"), drawn in the browser on the geo-map engine.

Everything the browser must not decide for itself lives here and is tested without a browser:
  * pillar height and colour from the match score and level (`pillar_px`, `colour_of`);
  * the "closing within 14 days" flag (`closing_soon`);
  * the top-5 fan arcs and the tour, which share one order (`top_ids`);
  * the filter sets behind the chips (`filter_sets`);
  * the oasis view bounds around the chosen towns and the located opportunities (`oasis_view`);
  * the town label placement, so labels never overlap (`place_labels`).

Plane coordinates use the same origin and factors as app/static/geo-map.js (PLANE_ORIGIN, KM_PER_DEG_*).
Coordinates come only from the data: a town or an opportunity without a sourced point is never placed.
"""
from __future__ import annotations

import math

PLANE_LAT0 = 24.0
PLANE_LON0 = 45.0
KM_PER_DEG_LAT = 110.574
KM_PER_DEG_LON = 111.320
PITCH_DEG = 58.0
REF_W, REF_H = 960, 560          # reference stage used to place labels (px)
CLOSING_DAYS = 14                 # "تغلق قريباً": deadline within this many days (inclusive)
ARC_COUNT = 5                     # fan arcs and tour stops: the top five matches
PILLAR_MIN_PX, PILLAR_MAX_PX = 18.0, 120.0
FILTER_KEYS = ("all", "matched", "closing", "saved")
LABEL_H = 22
LABEL_CHAR_PX = 13
LABEL_PAD = 12


def to_plane(lat: float, lon: float) -> tuple[float, float]:
    kmx = KM_PER_DEG_LON * math.cos(math.radians(PLANE_LAT0))
    return (lon - PLANE_LON0) * kmx, (lat - PLANE_LAT0) * KM_PER_DEG_LAT


def clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def pillar_px(score: int | float) -> float:
    """Pillar height in px, proportional to the score: 30% (or less) gives the minimum, 100% the maximum."""
    share = clamp((float(score) - 30.0) / 70.0, 0.0, 1.0)
    return round(PILLAR_MIN_PX + (PILLAR_MAX_PX - PILLAR_MIN_PX) * share, 1)


def colour_of(point: dict) -> str:
    """Colour key drawn by the browser: fallback pins are dim cyan, otherwise the match level."""
    if point.get("source") == "fallback":
        return "fallback"
    level = point.get("level")
    return level if level in ("high", "mid", "low") else "low"


def closing_soon(point: dict) -> bool:
    days = (point.get("deadline") or {}).get("days_left")
    return days is not None and 0 <= days <= CLOSING_DAYS


def top_ids(points: list[dict], count: int = ARC_COUNT) -> list[int]:
    """The best `count` opportunities by score (ties by id). The fan arcs and the tour use this same order."""
    ranked = sorted(points, key=lambda p: (-p["score"], p["id"]))
    return [p["id"] for p in ranked[:count]]


def filter_sets(pillars: list[dict], saved_ids: set[int]) -> dict:
    return {
        "all": [p["id"] for p in pillars],
        "matched": [p["id"] for p in pillars if p["source"] == "matched"],
        "closing": [p["id"] for p in pillars if p["closing"]],
        "saved": [p["id"] for p in pillars if p["id"] in saved_ids],
    }


def fit_scale(bounds: dict, width: float, height: float) -> float:
    """Same rule as fitScale() in geo-map.js (px per km that fits the bounds with margins)."""
    span_x = bounds["maxX"] - bounds["minX"]
    span_y = (bounds["maxY"] - bounds["minY"]) * math.cos(math.radians(PITCH_DEG))
    return min(width * 0.72 / span_x, height * 0.6 / max(span_y, 0.5))


def oasis_view(points: list[dict], towns: list[dict], radius_km: float) -> dict:
    """Bounds of the oasis area: the five town centres and every located opportunity, with a minimum span."""
    xy = [(t["x"], t["y"]) for t in towns] + [(p["x"], p["y"]) for p in points]
    if not xy:
        xy = [(0.0, 0.0)]
    xs = [x for x, _ in xy]
    ys = [y for _, y in xy]
    min_x, max_x, min_y, max_y = min(xs) - 2, max(xs) + 2, min(ys) - 2, max(ys) + 2
    if radius_km and any(t.get("chosen") for t in towns):
        chosen = [t for t in towns if t.get("chosen")]
        for t in chosen:
            min_x, max_x = min(min_x, t["x"] - radius_km), max(max_x, t["x"] + radius_km)
            min_y, max_y = min(min_y, t["y"] - radius_km), max(max_y, t["y"] + radius_km)
    if max_x - min_x < 12:
        mid = (min_x + max_x) / 2
        min_x, max_x = mid - 6, mid + 6
    if max_y - min_y < 12:
        mid = (min_y + max_y) / 2
        min_y, max_y = mid - 6, mid + 6
    bounds = {"minX": min_x, "maxX": max_x, "minY": min_y, "maxY": max_y}
    return {"bounds": bounds, "centre": {"x": (min_x + max_x) / 2, "y": (min_y + max_y) / 2}}


def _label_box(name: str, dx: float, dy: float) -> tuple[float, float, float, float]:
    width = LABEL_CHAR_PX * len(name) + LABEL_PAD
    return dx, dy, dx + width, dy + LABEL_H


def _overlaps(a: tuple, b: tuple) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def place_labels(towns: list[dict], bounds: dict) -> list[dict]:
    """Place each town label beside its dot without overlapping another label or dot.

    Positions are in reference-stage px around the town dot (dx, dy is the label's top-left corner). Chosen towns
    are placed first so they keep the best spot. Candidates are tried in order; the first clear one wins.
    """
    scale = fit_scale(bounds, REF_W, REF_H)
    cx, cy = (bounds["minX"] + bounds["maxX"]) / 2, (bounds["minY"] + bounds["maxY"]) / 2
    cos_p = math.cos(math.radians(PITCH_DEG))
    dots = []
    for t in towns:
        dots.append({"name": t["name"], "chosen": bool(t.get("chosen")),
                     "px": REF_W / 2 + (t["x"] - cx) * scale, "py": REF_H / 2 - (t["y"] - cy) * cos_p * scale})
    order = sorted(dots, key=lambda d: (not d["chosen"], d["name"]))
    placed: list[tuple] = []
    result = []
    for d in order:
        dot_box = (d["px"] - 7, d["py"] - 7, d["px"] + 7, d["py"] + 7)
        w = LABEL_CHAR_PX * len(d["name"]) + LABEL_PAD
        candidates = [
            (12, -LABEL_H / 2), (-12 - w, -LABEL_H / 2), (-w / 2, -26), (-w / 2, 12),
            (12, -LABEL_H - 14), (-12 - w, -LABEL_H - 14), (12, 14), (-12 - w, 14),
        ]
        chosen_box = None
        for dx, dy in candidates:
            box = _label_box(d["name"], d["px"] + dx, d["py"] + dy)
            if any(_overlaps(box, other) for other in placed) or any(_overlaps(box, dot) for dot in
                                                                       [(x["px"] - 7, x["py"] - 7, x["px"] + 7, x["py"] + 7) for x in dots if x is not d]):
                continue
            chosen_box = (dx, dy, box)
            break
        if chosen_box is None:
            dx, dy = candidates[0]
            chosen_box = (dx, dy, _label_box(d["name"], d["px"] + dx, d["py"] + dy))
        dx, dy, box = chosen_box
        placed.append(box)
        placed.append(dot_box)
        result.append({"name": d["name"], "chosen": d["chosen"], "dx": round(dx, 1), "dy": round(dy, 1),
                       "px": round(d["px"], 1), "py": round(d["py"], 1)})
    by_name = {r["name"]: r for r in result}
    return [by_name[t["name"]] for t in towns]


def build_view(points: list[dict], towns: list[dict], radius_km: float, saved_ids: set[int]) -> dict:
    """The browser's view model. `points` are the map points (`id, title, score, level, source, deadline, latitude,
    longitude`). Towns carry latitude, longitude, chosen. Returns everything the map draws, without any layout."""
    pillars = []
    for p in points:
        x, y = to_plane(p["latitude"], p["longitude"])
        pillars.append({"id": p["id"], "title": p["title"], "score": p["score"], "level": p.get("level"),
                        "source": p["source"], "colour": colour_of(p), "px": pillar_px(p["score"]),
                        "closing": closing_soon(p), "x": round(x, 3), "y": round(y, 3),
                        "deadline_label": (p.get("deadline") or {}).get("label", ""), "city": p.get("city") or ""})
    plane_towns = []
    for t in towns:
        x, y = to_plane(t["latitude"], t["longitude"])
        plane_towns.append({"name": t["name"], "chosen": bool(t.get("chosen")), "x": round(x, 3), "y": round(y, 3)})
    oasis = oasis_view(pillars, plane_towns, radius_km)
    labels = place_labels(plane_towns, oasis["bounds"])
    chosen = [t for t in plane_towns if t["chosen"]]
    if chosen:
        sources = [{"x": t["x"], "y": t["y"], "name": t["name"]} for t in chosen]
    else:
        sources = [{"x": oasis["centre"]["x"], "y": oasis["centre"]["y"], "name": "مركز الواحة"}]
    arcs = top_ids(points)
    return {
        "pillars": pillars,
        "arc_ids": arcs,
        "tour_ids": arcs,
        "arc_sources": sources,
        "filters": filter_sets(pillars, saved_ids),
        "labels": [{k: v for k, v in lab.items()} for lab in labels],
        "towns": plane_towns,
        "oasis": oasis,
        "radius_km": radius_km,
        "pitch_deg": PITCH_DEG,
    }
