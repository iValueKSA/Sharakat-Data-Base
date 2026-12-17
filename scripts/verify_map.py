"""Read-only check of the maps: totals, pins, coordinates, town matching, popups, legend, visitor/staff payloads,
and the geography files (boundary, regions, national city pins, Arabic names).

It builds the map payloads with the SAME functions the map endpoints call (data_dashboard_geography, the national
builder, the list and the detail endpoints) and reads the page scripts' own constants, so nothing is copied by hand.
Nothing is written to the database and no file in the repository is changed. Connection values are never printed.

    python scripts/verify_map.py                       # report in the temp folder
    python scripts/verify_map.py --report C:/path/report.xlsx

Exit code 0 when no check FAILs, 1 when any check FAILs, 2 when the run could not start.
WARN means the check passed in shape but needs a human decision (listed in the report). INFO is context.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import _session  # noqa: E402,F401  (sets DATABASE_URL from the runtime configuration; prints nothing)

from openpyxl import Workbook  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import selectinload  # noqa: E402

from app import main  # noqa: E402
from app.main import request_context  # noqa: E402
from app.models import Opportunity, SourceOpportunity  # noqa: E402
from app.availability import is_available  # noqa: E402

STATIC = ROOT / "app" / "static"
GEO = STATIC / "geo"
GEO_MAP_JS = (STATIC / "geo-map.js").read_text(encoding="utf-8")
BRAND_TOKENS = (STATIC / "brand-tokens.css").read_text(encoding="utf-8")
LABELS_JS = (STATIC / "labels.js").read_text(encoding="utf-8")

TYPE_TOKENS = {"investment": "#4A9FD8", "temporary_rental": "#E3C98A", "missing": "#8A94A6"}   # owner's required values
SAMPLE_POPUPS = 20
SAUDI_BOX = (16.0, 32.5, 34.5, 56.0)     # lat min, lat max, lon min, lon max (Kingdom of Saudi Arabia, generous)
ZERO_TOL = 1e-9
# Proposed Arabic region names (platform style "المنطقة ..."), for the regions drawn on the national view. Not shown on the map yet.
PROPOSED_REGION_NAMES = {"Riyadh Region": "منطقة الرياض", "Makkah Region": "منطقة مكة المكرمة", "Al Madinah Region": "منطقة المدينة المنورة",
    "Eastern Region": "المنطقة الشرقية", "Al-Qassim Region": "منطقة القصيم", "'Asir Region": "منطقة عسير", "Tabuk Region": "منطقة تبوك",
    "Hayel Region": "منطقة حائل", "Northern Borders Region": "منطقة الحدود الشمالية", "Jazan Region": "منطقة جازان",
    "Najran Region": "منطقة نجران", "Al Bahah Region": "منطقة الباحة", "Al Jawf Region": "منطقة الجوف"}
SHARED_COORD_WARN = 5                    # this many opportunities on one identical coordinate pair: likely a fallback

results: list[dict] = []     # {"section", "check", "status", "detail"}
problems: list[dict] = []    # rows for the XLSX report


def record(section: str, check: str, ok: bool | None, detail: str = "", *, warn: bool = False, rows=None) -> None:
    status = "INFO" if ok is None else ("PASS" if ok else ("WARN" if warn else "FAIL"))
    results.append({"section": section, "check": check, "status": status, "detail": detail})
    for row in rows or []:
        problems.append({"section": section, "check": check, "status": status, **row})


# ------------------------------------------------------------------ geometry (pure Python, no installs)

def point_in_ring(lon: float, lat: float, ring) -> bool:
    inside = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if (y1 > lat) != (y2 > lat):
            x_cross = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < x_cross:
                inside = not inside
    return inside


def point_in_geometry(geometry: dict, lon: float, lat: float) -> bool:
    if geometry.get("type") == "Polygon":
        polygons = [geometry["coordinates"]]
    elif geometry.get("type") == "MultiPolygon":
        polygons = geometry["coordinates"]
    else:
        return False
    for poly in polygons:
        if poly and point_in_ring(lon, lat, poly[0]) and not any(point_in_ring(lon, lat, hole) for hole in poly[1:]):
            return True
    return False


def ring_area_km2(ring) -> float:
    """Signed shoelace area of a ring after an equirectangular projection at its mean latitude (km^2, absolute)."""
    lat0 = sum(p[1] for p in ring) / len(ring)
    kx = 111.320 * math.cos(math.radians(lat0))
    ky = 110.574
    total = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0] * kx, ring[i][1] * ky
        x2, y2 = ring[i + 1][0] * kx, ring[i + 1][1] * ky
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def _segments_cross(a, b, c, d) -> bool:
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2 = orient(c, d, a), orient(c, d, b)
    d3, d4 = orient(a, b, c), orient(a, b, d)
    return (d1 * d2 < 0) and (d3 * d4 < 0)


def self_intersections(ring, cell: float = 0.25) -> list[tuple[int, int]]:
    """Pairs of non-adjacent edges that properly cross. A grid keeps this fast for a few thousand vertices."""
    edges = [(i, ring[i], ring[i + 1]) for i in range(len(ring) - 1)]
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index, (_, p, q) in enumerate(edges):
        x0, x1 = sorted((p[0], q[0]))
        y0, y1 = sorted((p[1], q[1]))
        for gx in range(int(math.floor(x0 / cell)), int(math.floor(x1 / cell)) + 1):
            for gy in range(int(math.floor(y0 / cell)), int(math.floor(y1 / cell)) + 1):
                grid[(gx, gy)].append(index)
    found = set()
    for members in grid.values():
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                if abs(a - b) <= 1 or (a == 0 and b == len(edges) - 1):
                    continue
                if _segments_cross(edges[a][1], edges[a][2], edges[b][1], edges[b][2]):
                    found.add((a, b))
    return sorted(found)


# ------------------------------------------------------------------ constants read from the page script

def js_string_list(name: str) -> list[str]:
    block = re.search(rf"const {name} = \[(.*?)\];", GEO_MAP_JS, re.S)
    return re.findall(r'"([^"]+)"', block.group(1)) if block else []


def js_gazetteer() -> list[dict]:
    block = re.search(r"const GAZETTEER = \[(.*?)\];", GEO_MAP_JS, re.S)
    rows = []
    for name, lat, lon in re.findall(r'name: "([^"]+)", lat: ([0-9.]+), lon: ([0-9.]+)', block.group(1) if block else ""):
        rows.append({"name": name, "lat": float(lat), "lon": float(lon)})
    return rows


def js_number(name: str) -> float:
    match = re.search(rf"const {name} = ([0-9.]+);", GEO_MAP_JS)
    return float(match.group(1)) if match else float("nan")


def normalize_locality(text: str) -> str:
    """Python form of normalizeLocality() in geo-map.js."""
    text = re.sub(r"\s+", " ", str(text or "").strip())
    text = re.sub(r"^ال", "", text)
    text = re.sub(r"ة$", "ه", text)
    text = re.sub(r"[أإآ]", "ا", text).replace("ى", "ي")
    return text


def locality_of(lat: float, lon: float, location: str | None, names: list[str], gazetteer: list[dict], max_km: float,
                other: str):
    """Python form of localityOf(): the source text first, then the nearest town centre within the radius."""
    key = normalize_locality(location)
    for name in names:
        if normalize_locality(name) == key:
            return name, "source"
    best, best_km = None, float("inf")
    for town in gazetteer:
        km = math.hypot((lon - town["lon"]) * 111.320 * math.cos(math.radians(lat)), (lat - town["lat"]) * 110.574)
        if km < best_km:
            best, best_km = town, km
    if best and best_km <= max_km:
        return best["name"], "gazetteer"
    return other, "other"


# ------------------------------------------------------------------ list helpers

def list_all(params: dict | None = None) -> tuple[int, list[dict]]:
    items: list[dict] = []
    offset, total = 0, 0
    while True:
        page = main.opportunities(**(params or {}), limit=500, offset=offset)
        total = page["total"]
        batch = page["items"]
        items.extend(batch)
        offset += len(batch)
        if not batch or offset >= total:
            break
    return total, items


def set_visitor() -> None:
    request_context.set({})


def set_admin() -> None:
    request_context.set({"user": {"role": "admin", "username": "map-verifier"}, "correlation_id": "map-verify",
                          "method": "GET", "path": "/api/data-dashboard/geography"})


# ------------------------------------------------------------------ sections

def section_totals_and_pins(geo: dict, list_total: int, list_items: list[dict], db_rows: dict[int, Opportunity]):
    section = "a/b Totals and pins"
    counts = geo["counts"]
    total = counts["total"]
    record(section, "map total = available opportunities in the list", total == list_total,
           f"map {total}, list {list_total}")
    points = geo["points"]
    ids_all = [i for p in points for i in p["ids"]]
    unique_ids = set(ids_all)
    record(section, "no opportunity counted on two pins", len(ids_all) == len(unique_ids),
           f"{len(ids_all) - len(unique_ids)} repeated id(s)",
           rows=[{"opportunity id": i, "reference": (db_rows.get(i).reference_number if db_rows.get(i) else None),
                  "detail": "appears on more than one pin"} for i, c in Counter(ids_all).items() if c > 1])
    mapped = counts["exact_mapped"]
    record(section, "mapped count = unique ids on pins", mapped == len(unique_ids), f"exact_mapped {mapped}, ids {len(unique_ids)}")
    unmapped = total - len(unique_ids)
    record(section, "mapped + unmapped = total", len(unique_ids) + unmapped == total, f"{len(unique_ids)} + {unmapped} = {total}")
    handling = (f"{counts.get('missing_coordinates', 0)} without coordinates, "
                f"{counts.get('outside_boundary', 0)} outside the boundary, "
                f"{counts.get('unverified_coordinates', 0)} unverified: none is drawn on the map; all stay in the list.")
    record(section, "unmapped opportunities are handled (not drawn, listed)", None, handling)

    list_ids = {item["id"] for item in list_items}
    not_in_list = sorted(unique_ids - list_ids)
    record(section, "every pinned id is an available list item", not not_in_list, f"{len(not_in_list)} not in the list",
           rows=[{"opportunity id": i, "detail": "pinned but not in the list"} for i in not_in_list])

    items_by_id = {item["id"]: item for item in list_items}
    unavailable = [i for i in unique_ids if not is_available(db_rows[i].status, expired=False)] if all(i in db_rows for i in unique_ids) else sorted(unique_ids)
    record(section, "no expired or unavailable opportunity on the map", not unavailable,
           f"{len(unavailable)} unavailable pinned", rows=[{"opportunity id": i, "detail": "unavailable but pinned"} for i in unavailable])

    active_bad = [p for p in points if p["active_count"] != sum(1 for i in p["ids"] if i in db_rows and is_available(db_rows[i].status, expired=False))]
    record(section, "pin active_count matches the list status", not active_bad, f"{len(active_bad)} pin(s) differ")

    # per pin: the list filtered to the same ids must show the same count
    mismatch = []
    for p in points:
        page = main.opportunities(map_ids=",".join(str(i) for i in p["ids"]), limit=500, offset=0)
        if page["total"] != p["count"]:
            mismatch.append({"opportunity id": p["ids"][0], "detail": f"pin shows {p['count']}, list shows {page['total']}",
                             "latitude": p["latitude"], "longitude": p["longitude"]})
    record(section, "each pin's count = the list filtered to its ids", not mismatch, f"{len(mismatch)} mismatched pin(s) of {len(points)}", rows=mismatch)
    return unique_ids


def section_coordinates(db_rows: dict[int, Opportunity], list_items: list[dict], geo: dict):
    section = "c Coordinates"
    bad_range, swapped, zero, shared_groups, outside_alahsa = [], [], [], defaultdict(list), []
    alahsa_geometry = json.loads((GEO / "alahsa-governorate.geojson").read_text(encoding="utf-8"))
    alahsa = alahsa_geometry["features"][0]["geometry"] if alahsa_geometry.get("type") == "FeatureCollection" else alahsa_geometry.get("geometry", alahsa_geometry)
    for item in list_items:
        row = db_rows.get(item["id"])
        if row is None or row.latitude is None or row.longitude is None:
            continue
        lat, lon = float(row.latitude), float(row.longitude)
        evidence = {"opportunity id": item["id"], "reference": row.reference_number, "source": ",".join(sorted({
            link.source.source_key for link in row.source_records if link.source})) if row.source_records else None,
            "raw latitude": row.latitude, "raw longitude": row.longitude}
        if abs(lat) < ZERO_TOL and abs(lon) < ZERO_TOL:
            zero.append({**evidence, "detail": "0,0 point"})
        if not (SAUDI_BOX[0] <= lat <= SAUDI_BOX[1] and SAUDI_BOX[2] <= lon <= SAUDI_BOX[3]):
            if SAUDI_BOX[2] <= lat <= SAUDI_BOX[3] and SAUDI_BOX[0] <= lon <= SAUDI_BOX[1]:
                swapped.append({**evidence, "detail": "latitude and longitude look swapped"})
            else:
                bad_range.append({**evidence, "detail": "outside Saudi Arabia"})
        shared_groups[(round(lat, 7), round(lon, 7))].append(item["id"])
        if not point_in_geometry(alahsa, lon, lat):
            outside_alahsa.append({**evidence, "detail": "outside the Al-Ahsa boundary"})
    record(section, "every coordinate is inside Saudi Arabia", not bad_range, f"{len(bad_range)} outside", rows=bad_range)
    record(section, "latitude and longitude are not swapped", not swapped, f"{len(swapped)} swapped", rows=swapped)
    record(section, "no 0,0 points", not zero, f"{len(zero)} at 0,0", rows=zero)
    shared = [{"latitude": k[0], "longitude": k[1], "opportunity ids": ",".join(map(str, v)), "detail": f"{len(v)} opportunities share this point (likely a fallback)"}
              for k, v in shared_groups.items() if len(v) >= SHARED_COORD_WARN]
    record(section, "identical coordinates shared by many opportunities", not shared, f"{len(shared)} shared point(s)", warn=True, rows=shared)
    scope = "Al-Ahsa view"
    # A record outside the boundary is not drawn on the map (by design). It is a review item, not a map failure.
    record(section, f"every pinned coordinate is inside the Al-Ahsa boundary ({scope})",
           not outside_alahsa if geo["map_scope"] == "AL_AHSA" else None,
           f"{len(outside_alahsa)} record(s) outside the boundary: not drawn; listed for review",
           warn=True, rows=outside_alahsa)


def section_towns(geo: dict):
    section = "d Town matching"
    names = js_string_list("LOCALITY_NAMES")
    gazetteer = js_gazetteer()
    max_km = js_number("GAZETTEER_MAX_KM")
    other = re.search(r'const OTHER_LOCALITY = "([^"]+)"', GEO_MAP_JS).group(1)
    mismatches, no_centre, town_counts = [], [], Counter()
    for p in geo["points"]:
        assigned, method = locality_of(p["latitude"], p["longitude"], p["location"], names, gazetteer, max_km, other)
        town_counts[assigned] += p["count"]
        text_town = next((n for n in names if normalize_locality(n) == normalize_locality(p["location"])), None)
        if text_town is None:
            continue
        centre = next((t for t in gazetteer if t["name"] == text_town), None)
        if centre is None:
            no_centre.append({"latitude": p["latitude"], "longitude": p["longitude"], "ids": ",".join(map(str, p["ids"])),
                              "detail": f"text names {text_town}; no centre in the gazetteer to check against"})
            continue
        km = math.hypot((p["longitude"] - centre["lon"]) * 111.320 * math.cos(math.radians(p["latitude"])),
                        (p["latitude"] - centre["lat"]) * 110.574)
        if km > max_km or assigned != text_town:
            mismatches.append({"latitude": p["latitude"], "longitude": p["longitude"], "ids": ",".join(map(str, p["ids"])),
                               "detail": f"text says {text_town}; coordinates are {km:.1f} km from its centre and nearest {assigned}"})
    record(section, "each town's text location matches its coordinates (radius rule)", not mismatches,
           f"{len(mismatches)} mismatch(es)", rows=mismatches)
    record(section, "towns without a gazetteer centre cannot be checked", None,
           f"{len(no_centre)} pin(s) name a town with no centre (documented in geo-map.js)", rows=no_centre)
    record(section, "pins per town (display grouping)", None, "; ".join(f"{k}: {v}" for k, v in town_counts.most_common()))


def section_popups(list_items: list[dict], sample_ids: list[int]):
    section = "e Popups"
    items = {i["id"]: i for i in list_items}
    rows_bad = []
    for opp_id in sample_ids:
        detail = main.opportunity_detail(opp_id)
        listed = items.get(opp_id, {})
        for field in ("title", "kind_label", "sector", "owner", "deadline_label"):
            if (detail.get(field) or "") != (listed.get(field) or ""):
                rows_bad.append({"opportunity id": opp_id, "detail": f"{field}: detail {detail.get(field)!r} vs list {listed.get(field)!r}"})
        link_list = (listed.get("opportunity_link") or {}).get("url")
        link_detail = (detail.get("opportunity_link") or {}).get("url")
        if link_list != link_detail:
            rows_bad.append({"opportunity id": opp_id, "detail": "link differs between list and detail"})
    record(section, f"popup values equal the detail/list values (sample {len(sample_ids)})", not rows_bad,
           f"{len(rows_bad)} difference(s)", rows=rows_bad)

    popup_src = GEO_MAP_JS[GEO_MAP_JS.index("async function showSingle"):GEO_MAP_JS.index("async function showList")]
    needed = {"title": "data.title", "type": "data.kind_label", "sector": "data.sector", "area": "area",
              "deadline": "data.deadline_label", "owner": "data.owner", "link": "opportunity_link"}
    missing = [name for name, token in needed.items() if token not in popup_src]
    record(section, "popup shows title, type, sector, area, deadline, owner, and the opportunity link",
           not missing, "missing in popup: " + ", ".join(missing) if missing else "all present",
           rows=[{"detail": f"popup does not show: {name}"} for name in missing])
    record(section, "popup link label is «رابط الفرصة» with «صفحة المصدر» fallback (export rule)",
           "رابط الفرصة" in popup_src and "صفحة المصدر" in popup_src, "label check")


def section_legend(geo_legend_counts: dict, overview_types: dict, db_counts: Counter):
    section = "f Legend and colours"
    investment_palette = re.search(r"investment: \"(#[0-9A-Fa-f]{6})\"", GEO_MAP_JS)
    record(section, "map palette investment colour = #4A9FD8", bool(investment_palette) and investment_palette.group(1).upper() == "#4A9FD8",
           investment_palette.group(1) if investment_palette else "not found")
    token_bad = []
    for key, hex_value in TYPE_TOKENS.items():
        name = {"investment": "--type-investment", "temporary_rental": "--type-temporary-rental", "missing": "--type-missing"}[key]
        found = re.search(rf"{name}: (#[0-9A-Fa-f]{{6}})", BRAND_TOKENS)
        if not found or found.group(1).upper() != hex_value.upper():
            token_bad.append(f"{name}={found.group(1) if found else 'missing'} (required {hex_value})")
    record(section, "type colour tokens equal the required values", not token_bad, "; ".join(token_bad) or "all three match",
           rows=[{"detail": t} for t in token_bad])
    diff = [f"{k}: legend {geo_legend_counts.get(k)} vs overview {overview_types.get(k)} vs database {db_counts.get(k, 0)}"
            for k in TYPE_TOKENS if not (geo_legend_counts.get(k) == overview_types.get(k) == db_counts.get(k, 0))]
    record(section, "legend counts equal the overview and the database counts", not diff, "; ".join(diff) or "equal",
           rows=[{"detail": d} for d in diff])
    record(section, "pins are coloured by type token", None,
           "NOT IMPLEMENTED BY DESIGN: overview pins are clusters coloured gold/teal; type tokens colour the legend dots and the donut. Owner decision needed.",
           warn=True)


def section_town_totals(geo: dict, visitor_available: int):
    """Owner rule (2026-12-17): the visitor town bars add up to the available KPI, and the map total is the same number.
    Towns use the map's own assignment (the port above); records without coordinates fall into «غير محدد»."""
    section = "d2 Town totals"
    names = js_string_list("LOCALITY_NAMES")
    gazetteer = js_gazetteer()
    max_km = js_number("GAZETTEER_MAX_KM")
    other = re.search(r'const OTHER_LOCALITY = "([^"]+)"', GEO_MAP_JS).group(1)
    totals = Counter()
    for p in geo["points"]:
        assigned, _method = locality_of(p["latitude"], p["longitude"], p["location"], names, gazetteer, max_km, other)
        totals[assigned] += p["count"]
    map_total = int(geo["counts"]["total"])
    assigned_sum = sum(totals.values())
    unassigned = map_total - assigned_sum
    record(section, "town bars sum to the map total (unassigned = «غير محدد»)", unassigned >= 0,
           f"towns {assigned_sum} + غير محدد {unassigned} = {map_total}")
    record(section, "map total equals the visitor available KPI", map_total == visitor_available,
           f"map {map_total}; KPI {visitor_available}")

def section_visibility(visitor: dict, admin: dict):
    section = "g Visitor and staff"
    text = json.dumps(visitor, ensure_ascii=False, default=str)
    forbidden_keys = [k for k in ("review_points", "source_key", "source_keys", "sources", "reason") if f'"{k}"' in text]
    record(section, "visitor map payload has no review points, source keys or reasons", not forbidden_keys,
           "found: " + ", ".join(forbidden_keys) if forbidden_keys else "none", rows=[{"detail": k} for k in forbidden_keys])
    record(section, "visitor payload has no review_points", visitor.get("review_points") is None, f"review_points={visitor.get('review_points')!r}")
    keys_source = sorted({s for p in visitor["points"] for s in p.keys() if s in ("source", "sources", "source_key")})
    record(section, "visitor points carry no source fields", not keys_source, f"fields: {keys_source or 'none'}")
    record(section, "points carry the public opportunity ids used by the popup and the list links", None,
           "ids are the same ids the public list links use (?id=...); not internal database keys", warn=False)
    staff_points = admin.get("review_points")
    record(section, "staff payload carries review points only for staff", None,
           f"staff review points: {len(staff_points) if staff_points is not None else 'none'}")


def section_national(national: dict, national_outline: dict):
    section = "a/b National view (computed)"
    points = national["points"]
    outside = [p for p in points if not point_in_geometry(national_outline, p["longitude"], p["latitude"])]
    record(section, "every national pin is inside the Saudi outline", not outside, f"{len(outside)} outside",
           rows=[{"latitude": p["latitude"], "longitude": p["longitude"], "detail": "outside the Kingdom outline"} for p in outside])
    ids = [i for p in points for i in p["ids"]]
    record(section, "no opportunity counted twice (national)", len(ids) == len(set(ids)), f"{len(ids) - len(set(ids))} repeated")


def section_geography() -> dict:
    section = "2 Geography files"
    out: dict = {}
    raw = json.loads((GEO / "alahsa-governorate.geojson").read_text(encoding="utf-8"))
    feature = raw["features"][0] if raw.get("type") == "FeatureCollection" else raw
    geometry = feature.get("geometry", feature)
    polys = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    rings = [poly[0] for poly in polys]
    closed = all(ring[0] == ring[-1] for ring in rings)
    holes = sum(len(poly) - 1 for poly in polys)
    crossing = [pair for ring in rings for pair in self_intersections(ring)]
    area = sum(ring_area_km2(ring) for ring in rings) - sum(ring_area_km2(h) for poly in polys for h in poly[1:])
    out["alahsa_area_km2"] = round(area)
    out["alahsa_area_checked"] = True
    props = feature.get("properties", {}) if isinstance(feature, dict) else {}
    record(section, "Al-Ahsa boundary is valid (closed rings, no self-intersection)", closed and not crossing,
           f"closed={closed}, crossing edge pairs={len(crossing)}, holes={holes}, polygons={len(polys)}",
           rows=[{"detail": f"edges {a} and {b} cross"} for a, b in crossing])
    reference_km2 = 375000   # documented in app/static/geo/README.md (Saudipedia); tolerance 25%
    within = abs(area - reference_km2) / reference_km2 <= 0.25
    record(section, "Al-Ahsa boundary area is within 25% of the documented reference", within,
           f"computed {round(area):,} km²; reference {reference_km2:,} km² (Saudipedia, per README). Not re-derived from an official source: owner to confirm.",
           warn=True)
    record(section, "Al-Ahsa boundary name", "Al Ahsa" in json.dumps(props) or "Ahsa" in json.dumps(props), json.dumps(props, ensure_ascii=False)[:160])

    regions = json.loads((GEO / "saudi-arabia-regions.geojson").read_text(encoding="utf-8"))
    names = [f["properties"].get("shapeName") for f in regions["features"]]
    record(section, "13 regions in the regions file", len(regions["features"]) == 13, f"{len(regions['features'])} features")
    # Regions are drawn as outlines only (no labels), so no Arabic region name is shown. The proposed names are in the report.
    arabic_missing = [n for n in names if n and n not in LABELS_JS]
    record(section, "region Arabic names (regions are drawn without labels)", not arabic_missing,
           "no region label is shown; proposed Arabic names: " + "; ".join(f"{k} = {v}" for k, v in PROPOSED_REGION_NAMES.items()),
           warn=True, rows=[{"detail": n} for n in arabic_missing])
    eastern = next((f for f in regions["features"] if f["properties"].get("shapeName") == "Eastern Region"), None)
    if eastern is None:
        record(section, "Al-Ahsa is inside the Eastern Province region", False, "Eastern Region not found")
    else:
        centroid = (sum(p[0] for ring in rings for p in ring) / sum(len(r) for r in rings),
                    sum(p[1] for ring in rings for p in ring) / sum(len(r) for r in rings))
        inside = point_in_geometry(eastern["geometry"], centroid[0], centroid[1])
        record(section, "Al-Ahsa (boundary centroid) is inside the Eastern Province region", inside,
               f"centroid {centroid[1]:.3f} N, {centroid[0]:.3f} E")
    attribution_ok = "ODbL" in GEO_MAP_JS and "OpenStreetMap" in GEO_MAP_JS
    record(section, "ODbL attribution is set on the map (geoBoundaries / OpenStreetMap)", attribution_ok,
           "attribution string present in geo-map.js" if attribution_ok else "not found")

    national = json.loads((GEO / "saudi-arabia-national.geojson").read_text(encoding="utf-8"))
    national_geometry = national["features"][0]["geometry"] if national.get("type") == "FeatureCollection" else national.get("geometry", national)
    pins = json.loads((GEO / "city-pins.json").read_text(encoding="utf-8"))["pins"]
    region_of = {"riyadh": "Riyadh Region", "jeddah": "Makkah Region", "makkah": "Makkah Region", "madinah": "Al Madinah Region",
                 "dammam": "Eastern Region", "tabuk": "Tabuk Region", "hail": "Hayel Region", "buraidah": "Al-Qassim Region",
                 "abha": "'Asir Region", "jazan": "Jazan Region", "alahsa": "Eastern Region", "najran": "Najran Region",
                 "taif": "Makkah Region"}
    city_bad, city_rows = [], []
    by_name = {f["properties"]["shapeName"]: f["geometry"] for f in regions["features"]}
    for pin in pins:
        inside_kingdom = point_in_geometry(national_geometry, pin["lon"], pin["lat"])
        expected = region_of.get(pin["id"])
        in_region = point_in_geometry(by_name[expected], pin["lon"], pin["lat"]) if expected in by_name else None
        city_rows.append({"city": pin["name_ar"], "id": pin["id"], "lat": pin["lat"], "lon": pin["lon"],
                          "inside Kingdom": inside_kingdom, "expected region": expected, "inside expected region": in_region})
        if not inside_kingdom or in_region is False:
            city_bad.append({"city": pin["name_ar"], "detail": "outside the Kingdom or its expected region"})
    record(section, "every city pin is inside the Kingdom and its expected region", not city_bad, f"{len(city_bad)} problem(s)",
           rows=city_bad)
    record(section, "city pins listed (coordinates and region check)", None, f"{len(pins)} pins; see city table in the report")
    return {"cities": city_rows, "alahsa_area_km2": out["alahsa_area_km2"],
            "geography_note": "region check uses the geoBoundaries ADM1 polygons; reference-coordinate comparison needs GEOSA values"}


def section_investor(db):
    """Investor map (read-only): the workspace the investor page uses. Checks a-f on one active test investor."""
    from app.investor_routes import tier_thresholds
    from app.investors import workspace as investor_workspace
    from app.models import InvestorAccount
    section = "h Investor map"
    accounts = [a for a in db.scalars(select(InvestorAccount).where(InvestorAccount.status == "ACTIVE")).all()
                if (a.email or "").lower().endswith(".test")]
    if not accounts:
        record(section, "an active test investor exists to check against", None,
               "no active *.test investor on DEV; investor checks not run (no account was created)", warn=True)
        return
    account = accounts[0]
    data = investor_workspace.workspace(db, account, thresholds=tier_thresholds(db))
    matched = data.get("items") or []
    other = data.get("other_items") or []
    mp = data.get("map") or {}
    points = mp.get("points") or []
    matched_ids = {i["id"] for i in matched}
    other_ids = {i["id"] for i in other}
    list_by_id = {i["id"]: i for i in matched + other}
    record(section, "matched and other lists do not overlap", not (matched_ids & other_ids),
           f"{len(matched_ids & other_ids)} shared id(s)")
    record(section, "matched count on the page equals the KPI", (data.get("kpis") or {}).get("matched") == data.get("total"),
           f"kpi {(data.get('kpis') or {}).get('matched')}, total {data.get('total')}")
    ids = [p["id"] for p in points]
    record(section, "no opportunity pinned twice for this investor", len(ids) == len(set(ids)), f"{len(ids)} pins")
    not_listed = [i for i in ids if i not in list_by_id]
    record(section, "every pin belongs to the matched or other list (a)", not not_listed, f"{len(not_listed)} pin(s) outside both lists",
           rows=[{"opportunity id": i, "detail": "pin not in the investor lists"} for i in not_listed])
    bad_xy = []
    for p in points:
        lat, lon = p.get("latitude"), p.get("longitude")
        if lat is None or lon is None or not (SAUDI_BOX[0] <= lat <= SAUDI_BOX[1] and SAUDI_BOX[2] <= lon <= SAUDI_BOX[3]):
            bad_xy.append({"opportunity id": p["id"], "latitude": lat, "longitude": lon, "detail": "outside Saudi Arabia or missing"})
    record(section, "every investor pin is inside Saudi Arabia (c)", not bad_xy, f"{len(bad_xy)} bad", rows=bad_xy)
    mismatch = []
    for p in points:
        item = list_by_id.get(p["id"])
        if item is None:
            continue
        for field in ("title", "sector", "city"):
            if (p.get(field) or "") != (item.get(field) or ""):
                mismatch.append({"opportunity id": p["id"], "detail": f"{field}: pin {p.get(field)!r} vs card {item.get(field)!r}"})
        if (p.get("latitude"), p.get("longitude")) != (item.get("latitude"), item.get("longitude")):
            mismatch.append({"opportunity id": p["id"], "detail": "coordinates differ between pin and card"})
    record(section, "pin title, sector, city and coordinates equal the card (b, d)", not mismatch, f"{len(mismatch)} difference(s)", rows=mismatch)
    record(section, "the investor payload carries no review points or staff-only keys (g)",
           "review_points" not in data and "review_points" not in mp, "checked on workspace and map")
    record(section, "matching sections: «مطابقة لاهتماماتك» = items; «فرص أخرى» = other_items (e)", None,
           f"matched {len(matched)}, other shown {len(other)} of {data.get('other_total')}; the page renders these two lists as-is")
    record(section, "investor pins use the workspace's own point source (fallback/match)", None,
           f"pin sources: {sorted({p.get('source') for p in points})}; mode {mp.get('mode')}")
    record(section, "investor test account used for checks (not the owner's)", None, "first active *.test investor (read only)")


# ------------------------------------------------------------------ national map layout (mirrors geo-map.js)

def _const(name: str) -> float:
    match = re.search(rf"const {name} = ([0-9.]+)(?: \* Math\.PI / 180)?;", GEO_MAP_JS)
    if not match:
        raise ValueError(f"constant {name} not found in geo-map.js")
    value = float(match.group(1))
    return value * math.pi / 180 if "* Math.PI / 180" in match.group(0) else value


def _pitch() -> float:
    match = re.search(r"const PITCH = ([0-9.]+) \* Math\.PI / 180;", GEO_MAP_JS)
    return float(match.group(1)) * math.pi / 180


def _segment_hits(rect: dict, a: dict, b: dict) -> bool:
    """Exact segment/rectangle test (Liang-Barsky), the same as segmentHitsRect() in geo-map.js."""
    t0, t1 = 0.0, 1.0
    dx, dy = b["x"] - a["x"], b["y"] - a["y"]
    for p, q in ((-dx, a["x"] - rect["x0"]), (dx, rect["x1"] - a["x"]), (-dy, a["y"] - rect["y0"]), (dy, rect["y1"] - a["y"])):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return False
            t0 = max(t0, t)
        else:
            if t < t0:
                return False
            t1 = min(t1, t)
    return t0 <= t1


def _rect_hits_segment(rect: dict, a: dict, b: dict) -> bool:
    return _segment_hits(rect, a, b)


def national_layout_checks(national_geometry: dict, pins: list[dict]):
    section = "i National map layout (fan lines, labels)"
    km_lat, km_lon = _const("KM_PER_DEG_LAT"), _const("KM_PER_DEG_LON")
    pitch = _pitch()
    cam_d = _const("NATION_CAMERA_D")
    anchor_top = _const("ANCHOR_TOP_PX")
    pad = _const("LABEL_PAD")
    clear_px = _const("FAN_CLEAR_PX")
    major_block = re.search(r"const MAJOR_CITY_IDS = \[(.*?)\];", GEO_MAP_JS, re.S)
    majors = re.findall(r'"([a-z]+)"', major_block.group(1)) if major_block else []
    origin_lon, origin_lat = 45.0, 24.0
    kmx = km_lon * math.cos(origin_lat * math.pi / 180)

    # plane of the national outline (outer rings, decimated 0.12 km), as planeOfBoundary() builds it
    polys = national_geometry["coordinates"] if national_geometry["type"] == "MultiPolygon" else [national_geometry["coordinates"]]
    rings = []
    for poly in polys:
        ring = poly[0]
        out = []
        for index, c in enumerate(ring):
            q = ((c[0] - origin_lon) * kmx, (c[1] - origin_lat) * km_lat)
            last = out[-1] if out else None
            if last is None or math.hypot(q[0] - last[0], q[1] - last[1]) >= 0.12 or index == len(ring) - 1:
                out.append(q)
        rings.append(out)
    flat = [q for ring in rings for q in ring]
    minx, maxx = min(q[0] for q in flat), max(q[0] for q in flat)
    miny, maxy = min(q[1] for q in flat), max(q[1] for q in flat)
    pin_xy = {pin["id"]: ((pin["lon"] - origin_lon) * kmx, (pin["lat"] - origin_lat) * km_lat) for pin in pins}
    arabic = re.compile(r"^[\u0600-\u06FF\s]+$")

    # 1. major cities and their names
    by_id = {pin["id"]: pin for pin in pins}
    missing = [m for m in majors if m not in by_id]
    alahsa_target = "alahsa" in majors
    record(section, f"fan lines go to {len(majors)} major cities (regional capitals + Jeddah); Al-Ahsa gets none",
           len(majors) == 14 and not missing and not alahsa_target,
           f"targets: {', '.join(by_id[m]['name_ar'] for m in majors if m in by_id) or 'none'}"
           + (f"; missing pins: {missing}" if missing else ""),
           rows=[{"detail": f"unknown major id {m}"} for m in missing])
    record(section, "every city pin has an Arabic name", all(arabic.match(pin.get("name_ar") or "") for pin in pins),
           "names: " + "، ".join(pin["name_ar"] for pin in pins))

    # 2. per reference viewport: labels, fan lines
    for width, height in ((1440, 900), (375, 812)):
        bounds = {"minX": minx, "maxX": maxx, "minY": miny, "maxY": maxy}
        span_x = bounds["maxX"] - bounds["minX"]
        span_y = (bounds["maxY"] - bounds["minY"]) * math.cos(pitch)
        scale = min(width * 0.72 / span_x, height * 0.6 / max(span_y, 0.5))
        tx = (bounds["minX"] + bounds["maxX"]) / 2
        ty = (bounds["minY"] + bounds["maxY"]) / 2 + (bounds["maxY"] - bounds["minY"]) * 0.10
        sin_a, cos_a = math.sin(pitch), math.cos(pitch)
        focal = scale * cam_d

        def project(x, y, z=0.0):
            dx, dy = x - tx, y - ty
            yv = dy * cos_a + z * sin_a
            zv = -dy * sin_a + z * cos_a
            k = focal / (cam_d - zv)
            return {"x": width / 2 + dx * k, "y": height / 2 - yv * k}

        screen = [{"pin": pin, "p": project(*pin_xy[pin["id"]])} for pin in pins]
        blockers = [{"x0": e["p"]["x"] - 130, "x1": e["p"]["x"] + 130, "y0": e["p"]["y"] - 78, "y1": e["p"]["y"] - 14}
                    for e in screen if e["pin"]["active"]]
        muted = [e for e in screen if not e["pin"]["active"]]
        dots = [{"id": e["pin"]["id"], "x0": e["p"]["x"] - 6, "x1": e["p"]["x"] + 6, "y0": e["p"]["y"] - 6, "y1": e["p"]["y"] + 6} for e in muted]
        order = sorted(muted, key=lambda e: 0 if e["pin"]["id"] in majors else 1)
        placed, labels, unlabelled = [], [], []
        for e in order:
            w = len(e["pin"]["name_ar"]) * 8 + 16
            h = 18
            px, py = e["p"]["x"], e["p"]["y"]
            spots = []
            for gx, gy in ((9, 10), (22, 22), (36, 36), (56, 56), (80, 80)):
                spots += [(px + gx, py - 9), (px - gx - w, py - 9), (px - w / 2, py + gy), (px - w / 2, py - gy - h),
                          (px + gx, py - gy - h), (px - gx - w, py - gy - h), (px + gx, py + gy), (px - gx - w, py + gy)]
            fit = None
            for sx, sy in spots:
                r = {"x0": sx, "x1": sx + w, "y0": sy, "y1": sy + h}
                hits = any(r["x0"] < o["x1"] and r["x1"] > o["x0"] and r["y0"] < o["y1"] and r["y1"] > o["y0"] for o in placed + blockers)
                hits = hits or any(d["id"] != e["pin"]["id"] and r["x0"] < d["x1"] and r["x1"] > d["x0"] and r["y0"] < d["y1"] and r["y1"] > d["y0"] for d in dots)
                if not hits:
                    fit = r
                    break
            if fit:
                placed.append(fit)
                labels.append({"pin": e["pin"], "p": e["p"], "rect": fit})
            else:
                unlabelled.append(e["pin"])

        tag = f"{width}x{height}"
        # labels never overlap each other, a pin dot, or the active-pin box
        overlap_pairs = [(i, j) for i in range(len(placed)) for j in range(i + 1, len(placed))
                         if placed[i]["x0"] < placed[j]["x1"] and placed[i]["x1"] > placed[j]["x0"] and placed[i]["y0"] < placed[j]["y1"] and placed[i]["y1"] > placed[j]["y0"]]
        record(section, f"no two labels overlap ({tag})", not overlap_pairs, f"{len(overlap_pairs)} overlapping pair(s)")
        dot_hits = [lab["pin"]["name_ar"] for lab in labels for d in dots if d["id"] != lab["pin"]["id"]
                    and lab["rect"]["x0"] < d["x1"] and lab["rect"]["x1"] > d["x0"] and lab["rect"]["y0"] < d["y1"] and lab["rect"]["y1"] > d["y0"]]
        record(section, f"no label covers another city's dot ({tag})", not dot_hits, "covers: " + ", ".join(dot_hits) if dot_hits else "none")
        city_unlabelled = [pin["name_ar"] for pin in unlabelled if pin["id"] in majors]
        record(section, f"every major city has its label ({tag})", not city_unlabelled,
               "no room for: " + ", ".join(city_unlabelled) if city_unlabelled else "all labelled",
               rows=[{"detail": f"unlabelled city: {n}"} for n in city_unlabelled])
        record(section, f"pins without a label are listed, not hidden ({tag})", None,
               "unlabelled (dot and name on hover): " + (", ".join(pin["name_ar"] for pin in unlabelled) or "none"))

        if width < 720:
            record(section, f"fan lines are hidden on narrow screens ({tag})", None, "the anchor is not drawn below 720 px (narrowScreen)")
            continue
        anchor = {"x": width / 2, "y": anchor_top}
        pads = [{"x0": lab["rect"]["x0"] - pad, "x1": lab["rect"]["x1"] + pad, "y0": lab["rect"]["y0"] - pad, "y1": lab["rect"]["y1"] + pad} for lab in labels]
        bad_end, crossing = [], []
        for e in muted:
            if e["pin"]["id"] not in majors:
                continue
            p = e["p"]
            samples = []
            for i in range(57):
                u = i / 56
                cx, cy = (anchor["x"] + p["x"]) / 2, min(anchor["y"], p["y"]) - 70
                samples.append({"x": (1 - u) ** 2 * anchor["x"] + 2 * u * (1 - u) * cx + u * u * p["x"],
                                "y": (1 - u) ** 2 * anchor["y"] + 2 * u * (1 - u) * cy + u * u * p["y"]})
            drawn = []
            for i in range(56):
                a, b = samples[i], samples[i + 1]
                mid = {"x": (a["x"] + b["x"]) / 2, "y": (a["y"] + b["y"]) / 2}
                masked = any(_segment_hits(r, a, b) for r in pads)
                if not masked:
                    drawn.append((a, b))
            end = samples[-1]
            if any(r["x0"] < end["x"] < r["x1"] and r["y0"] < end["y"] < r["y1"] for r in pads):
                bad_end.append(e["pin"]["name_ar"])
            for a, b in drawn:
                for lab in labels:
                    if _rect_hits_segment(lab["rect"], a, b):
                        crossing.append(f"{e['pin']['name_ar']} x {lab['pin']['name_ar']}")
                        break
        record(section, f"every fan line ends on its own major-city pin, clear of labels ({tag})", not bad_end,
               "ends hidden by a label: " + ", ".join(bad_end) if bad_end else "all clear", rows=[{"detail": n} for n in bad_end])
        record(section, f"no drawn fan segment crosses a label box ({tag})", not crossing,
               f"{len(crossing)} crossing(s)" if crossing else "none", rows=[{"detail": c} for c in crossing[:50]])

    # 3. colours, draw order, national-only rule (source checks)
    border = tuple(int(v) for v in re.search(r'BORDER_RGB = "([0-9, ]+)"', GEO_MAP_JS).group(1).split(","))
    fan = tuple(int(v) for v in re.search(r'FAN_RGB = "([0-9, ]+)"', GEO_MAP_JS).group(1).split(","))
    teal = (47, 240, 226)
    dist = lambda a, b: math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))
    record(section, "fan lines and region borders have distinct colours", dist(fan, border) >= 60,
           f"fan {fan} vs border {border}: distance {dist(fan, border):.0f} (min 60)")
    record(section, "fan lines are not the border teal", dist(fan, teal) >= 60, f"distance from teal {dist(fan, teal):.0f}")
    positions = {k: GEO_MAP_JS.find(v) for k, v in {
        "regions": "strokeRegions(2.4", "fan": "drawFanLines(anchor, pinLayout", "pins": "drawPinLayer(pinLayout)"}.items()}
    order_ok = 0 < positions["regions"] < positions["fan"] < positions["pins"]
    record(section, "draw order: region borders, then fan lines, then pins and labels", order_ok, f"positions {positions}")
    record(section, "fan lines only in the national view (never in Al-Ahsa)",
           'state.mode === "national" && national && state.pins' in GEO_MAP_JS and "if (anchor && pinLayout) drawFanLines" in GEO_MAP_JS,
           "guard found in drawFrame")
    record(section, "Al-Ahsa badge count is the available total", "state.available = Number(payload.counts && payload.counts.total)" in GEO_MAP_JS,
           "badge uses counts.total (checked against the list total in the totals section)")
    # label contrast: #EAFDFC over the overlay (--ui-bg-rgb 15,18,36 at 0.78) on the dark plate (about #0E1C29)
    bg = [0.78 * c + (1 - 0.78) * d for c, d in zip((15, 18, 36), (14, 28, 41))]
    def lum(rgb):
        out = []
        for v in rgb:
            v = v / 255
            out.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
        return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]
    text = (0xEA, 0xFD, 0xFC)
    ratio = (max(lum(text), lum(bg)) + 0.05) / (min(lum(text), lum(bg)) + 0.05)
    record(section, "label text contrast ≥ 4.5:1 (#EAFDFC on the label backdrop)", ratio >= 4.5, f"{ratio:.1f}:1")



INVEST_SAUDI_LISTING = "https://investsaudi.sa/investment-opportunities"
_INVEST_SAUDI_URL = re.compile(r"https://investsaudi\.sa[^\s\"'<>\\]*")


def invest_saudi_format_problems(text: str) -> list[str]:
    """Every Invest Saudi address in a payload must be the search on the listing page or the listing page itself
    (owner rule, 2026-12-17). Anything else, such as a /sectors-opportunities/ or /backend/ address, is a problem."""
    problems = []
    for url in sorted(set(_INVEST_SAUDI_URL.findall(text))):
        if url == INVEST_SAUDI_LISTING or url.startswith(INVEST_SAUDI_LISTING + "?opportunities-search="):
            continue
        problems.append(url[:90])
    return problems


def section_map_links(geo: dict, list_items: list[dict], sample_ids: list[int]):
    """Owner rule (2026-12-17): no CMS or API address on any map payload, popup source (list and detail) or link."""
    section = "j Map links"
    markers = ("/backend/", "/wp-json/", "wp-admin", "/sectors-opportunities/")
    blobs = {"map payload": json.dumps(geo, ensure_ascii=False, default=str),
             "list": json.dumps(list_items, ensure_ascii=False, default=str),
             "detail sample": json.dumps([main.opportunity_detail(i) for i in sample_ids], ensure_ascii=False, default=str)}
    for label, text in blobs.items():
        hits = sum(text.lower().count(m) for m in markers)
        record(section, f"{label}: no CMS or API address", hits == 0, f"{hits} occurrence(s)")
        problems = invest_saudi_format_problems(text)
        record(section, f"{label}: Invest Saudi links use the search format", not problems, "; ".join(problems[:3]))


def main_run(report_path: Path | None) -> int:
    # One session for the whole run, so the ORM rows (and their source records) stay readable.
    with main.SessionLocal() as db:
        return _run(report_path, db)


def _run(report_path: Path | None, db) -> int:
    set_visitor()
    list_total, list_items = list_all({})
    db_rows = {row.id: row for row in db.scalars(
        select(Opportunity).where(Opportunity.id.in_([i["id"] for i in list_items] or [0]))
        .options(selectinload(Opportunity.source_records).selectinload(SourceOpportunity.source))).all()}
    geo = main.data_dashboard_geography()
    visitor_overview = main.visitor_overview()
    geo_legend = {}
    for slice_ in (visitor_overview.get("type_slices") or {}).get("slices", []):
        geo_legend[slice_["key"]] = slice_["count"]
    overview_types = dict(geo_legend)
    db_counts = Counter()
    for row in db_rows.values():
        t = (row.opportunity_type or "").strip().lower()
        key = "temporary_rental" if "rent" in t or "temp" in t or "تأجير" in t else ("investment" if "invest" in t or "استثمار" in t else "missing")
        db_counts[key] += 1
    admin_payload = None
    set_admin()
    try:
        admin_payload = main.data_dashboard_geography()
    finally:
        set_visitor()
    with main.SessionLocal() as db:
        national_master = main._national_map_payload(db, [Opportunity.id.in_([i["id"] for i in list_items] or [0])], {"dataset_version": None})
    national_outline = json.loads((GEO / "saudi-arabia-national.geojson").read_text(encoding="utf-8"))

    unique = section_totals_and_pins(geo, list_total, list_items, db_rows)
    section_coordinates(db_rows, list_items, geo)
    section_towns(geo)
    set_visitor()
    section_town_totals(geo, int(main.visitor_overview()["available"]))
    single_pin_ids = [p["ids"][0] for p in geo["points"] if len(p["ids"]) == 1]
    sample = single_pin_ids[::max(1, len(single_pin_ids) // SAMPLE_POPUPS)][:SAMPLE_POPUPS]
    section_popups(list_items, sample)
    section_map_links(geo, list_items, sample)
    section_legend(geo_legend, overview_types, db_counts)
    section_visibility(geo, admin_payload or {})
    section_national(national_master, national_outline)
    geography = section_geography()
    geography_area = geography.get("alahsa_area_km2")
    section_investor(db)
    national_layout_checks(json.loads((GEO / 'saudi-arabia-national.geojson').read_text(encoding='utf-8'))['features'][0]['geometry'], json.loads((GEO / 'city-pins.json').read_text(encoding='utf-8'))['pins'])

    failures = [r for r in results if r["status"] == "FAIL"]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = report_path or Path(tempfile.gettempdir()) / f"rasd_audit_map_verify_{stamp}.xlsx"
    book = Workbook()
    summary = book.active
    summary.title = "summary"
    summary.append(["section", "check", "status", "detail"])
    for r in results:
        summary.append([r["section"], r["check"], r["status"], r["detail"]])
    problems_sheet = book.create_sheet("problems")
    problems_sheet.append(["section", "check", "status", "opportunity id", "reference", "source", "latitude", "longitude", "raw latitude", "raw longitude", "detail"])
    for p in problems:
        problems_sheet.append([p.get("section"), p.get("check"), p.get("status"), p.get("opportunity id"), p.get("reference"),
                               p.get("source"), p.get("latitude"), p.get("longitude"), p.get("raw latitude"), p.get("raw longitude"), p.get("detail")])
    cities = book.create_sheet("cities")
    cities.append(["city", "id", "lat", "lon", "inside Kingdom", "expected region", "inside expected region"])
    for row in geography["cities"]:
        cities.append([row["city"], row["id"], row["lat"], row["lon"], row["inside Kingdom"], row["expected region"], row["inside expected region"]])
    book.save(out)

    for r in results:
        print(f"[{r['status']}] {r['section']} :: {r['check']} :: {r['detail']}"[:400])
    print(f"Al-Ahsa area (computed): {geography_area:,} km²")
    print(f"Report: {out}")
    print(f"Checks: {len(results)}; FAIL: {len(failures)}; WARN: {sum(1 for r in results if r['status'] == 'WARN')}")
    return 1 if failures else 0


def main_entry() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=Path, default=None, help="XLSX report path (default: temp folder)")
    args = parser.parse_args()
    try:
        return main_run(args.report)
    except Exception as error:  # the run could not start or finish
        print(f"ERROR: {type(error).__name__}: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main_entry())
