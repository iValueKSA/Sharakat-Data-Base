"""Towns an investor can pick for location matching, and the distance rule (2026-12-13).

The centres are the same sourced values as GAZETTEER in app/static/geo-map.js (a test keeps them equal).
No centre is invented: a town without a sourced centre is not offered on the map.

Matching: an opportunity with its own coordinates is a location match when it lies within the radius
(an admin setting, default DEFAULT_RADIUS_KM) of any town the investor chose. Opportunities without
coordinates get no location points.
"""
from __future__ import annotations

import math

TOWN_CENTRES: dict[str, tuple[float, float]] = {
    "الهفوف": (25.3647, 49.5876),
    "المبرز": (25.4077, 49.5903),
    "المنيزلة": (25.3833, 49.6667),
    "الجفر": (25.3769, 49.7236),
    "العمران": (25.4218, 49.7162),
}
ANY_LOCATION = "*"
DEFAULT_RADIUS_KM = 10.0
MAX_RADIUS_KM = 100.0
EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres between two WGS84 points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def nearest_chosen_town(latitude: float, longitude: float, chosen) -> tuple[str, float] | None:
    """The chosen town whose centre is closest to the point, with the distance in km. None if no chosen town is known."""
    best = None
    for town in chosen:
        centre = TOWN_CENTRES.get(town)
        if centre is None:
            continue
        km = haversine_km(latitude, longitude, centre[0], centre[1])
        if best is None or km < best[1]:
            best = (town, km)
    return best


def validate_radius(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("location radius must be a number of kilometres")
    if not (0 < float(value) <= MAX_RADIUS_KM):
        raise ValueError(f"location radius must be above 0 and at most {MAX_RADIUS_KM:g} km")
    return float(value)
