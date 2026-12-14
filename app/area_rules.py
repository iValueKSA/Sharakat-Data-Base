"""Land-area counter rules for the public overview (read-only; the counter changes nothing in the data).

- Each opportunity's area is counted once. Two masters are one opportunity only when their titles match (after the
  Furas taxonomy suffix is removed), their areas are equal, and their records come from different sources.
  A same-source pair is kept as two (it may be two real lots with the same wording).
- Areas under 10 m² are not counted (unit or entry errors, e.g. a rent value typed as the area).
- When the sources disagree on a master's area by more than 10%, that master's area is not counted until a staff
  member reviews it; it is listed for review instead.
"""
from __future__ import annotations

import re

from .entity_resolution import _title_similarity, strip_furas_taxonomy_suffix
from .normalization import normalize_arabic

MIN_AREA_SQM = 10.0
DISAGREEMENT_LIMIT = 0.10
TITLE_MATCH = 0.95


def area_value(raw) -> float | None:
    """A plain numeric area from a source's raw text: Arabic decimal separator and unit tolerated, no guessing."""
    if raw is None:
        return None
    text = str(raw).translate(str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,"))
    text = text.replace(",", "")
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def title_key(title: str | None) -> str:
    return normalize_arabic(strip_furas_taxonomy_suffix(title or ""))


def _cross_source(left: dict, right: dict) -> bool:
    """True when the two masters have records from more than one source between them."""
    return len(set(left.get("sources") or ()) | set(right.get("sources") or ())) > 1


def area_rule(items: list[dict], rejected_pairs=()) -> dict:
    """rejected_pairs: frozensets of two master ids that staff rejected as duplicates; those are never collapsed."""
    """items: {id, title, land_area_sqm, raw_areas: [raw text, ...], sources: {source_key, ...}}.

    Returns the counted total, the number of opportunities counted, the excluded small areas, the masters held for
    staff review, and the groups counted once."""
    counted, small, flagged = [], [], []
    for item in items:
        area = item.get("land_area_sqm")
        if area is None or area <= 0:
            continue
        if area < MIN_AREA_SQM:
            small.append(item["id"])
            continue
        values = [value for value in (area_value(raw) for raw in item.get("raw_areas", [])) if value]
        if values and (max(values) - min(values)) / min(values) > DISAGREEMENT_LIMIT:
            flagged.append({"id": item["id"], "title": item.get("title") or "", "land_area_sqm": area,
                            "source_values": sorted(set(values))})
            continue
        counted.append(item)

    # One opportunity, one area: union-find over equal areas, matching titles and different sources.
    parent = {item["id"]: item["id"] for item in counted}
    members = {item["id"]: [item] for item in counted}     # root -> masters in that cluster

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def may_join(root_a, root_b):
        # Every pair across the two clusters must be a cross-source pair, so no two same-source masters are ever merged
        # through a third one, and no rejected pair is joined.
        return all(_cross_source(a, b) and frozenset((a["id"], b["id"])) not in rejected_pairs
                   for a in members[root_a] for b in members[root_b])

    by_area: dict[float, list[dict]] = {}
    for item in counted:
        by_area.setdefault(round(item["land_area_sqm"], 2), []).append(item)
    for group in by_area.values():
        if len(group) < 2:
            continue
        # Titles are normalised once. Only cross-source pairs are compared, so large same-source groups cost nothing.
        keys = {item["id"]: title_key(item.get("title")) for item in group}
        for index, left in enumerate(group):
            for right in group[index + 1:]:
                if not _cross_source(left, right) or frozenset((left["id"], right["id"])) in rejected_pairs:
                    continue
                same = keys[left["id"]] == keys[right["id"]]
                if not (same or _title_similarity(keys[left["id"]], keys[right["id"]]) >= TITLE_MATCH):
                    continue
                root_left, root_right = find(left["id"]), find(right["id"])
                if root_left == root_right or not may_join(root_left, root_right):
                    continue
                parent[root_right] = root_left
                members[root_left].extend(members.pop(root_right))

    clusters: dict[int, list[dict]] = {}
    for item in counted:
        clusters.setdefault(find(item["id"]), []).append(item)
    total = sum(members[0]["land_area_sqm"] for members in clusters.values())
    once = [sorted(member["id"] for member in members) for members in clusters.values() if len(members) > 1]
    return {"total_sqm": round(total, 2), "counted_opportunities": len(clusters), "known_count": len(counted),
            "excluded_under_min": small, "flagged_for_review": flagged, "counted_once_groups": once}
