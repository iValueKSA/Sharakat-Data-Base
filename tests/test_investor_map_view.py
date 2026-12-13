"""Pure logic behind the investor map view (app/investors/map_view.py). No database, no browser.

Covers: pillar height and colour from the score and level, the closing-within-14-days flag, the top-5 arcs and
tour order, the filter sets, the oasis bounds, and the town label placement (no overlaps).
"""
from __future__ import annotations

import pytest

from app.investors.map_view import (CLOSING_DAYS, PILLAR_MAX_PX, PILLAR_MIN_PX, build_view, closing_soon, colour_of,
                                    filter_sets, oasis_view, pillar_px, place_labels, to_plane, top_ids)
from app.investors.towns import TOWN_CENTRES


def _point(pid, score, *, level="mid", source="matched", days=20, lat=25.37, lon=49.6, city="الهفوف"):
    return {"id": pid, "title": f"فرصة {pid}", "score": score, "level": level, "source": source,
            "deadline": {"days_left": days, "label": f"باقي {days} يوماً"}, "latitude": lat, "longitude": lon,
            "city": city}


def _towns(chosen=()):
    return [{"name": name, "latitude": lat, "longitude": lon, "chosen": name in chosen}
            for name, (lat, lon) in TOWN_CENTRES.items()]


# ---------- pillar height and colour ----------
def test_pillar_height_is_proportional_to_the_score_within_the_pillar_range():
    assert pillar_px(0) == PILLAR_MIN_PX and pillar_px(30) == PILLAR_MIN_PX
    assert pillar_px(100) == PILLAR_MAX_PX
    assert pillar_px(65) == round(PILLAR_MIN_PX + (PILLAR_MAX_PX - PILLAR_MIN_PX) * 0.5, 1)
    heights = [pillar_px(s) for s in range(0, 101, 5)]
    assert heights == sorted(heights), "a higher score never draws a shorter pillar"


def test_colour_follows_the_level_and_fallback_is_its_own_dim_colour():
    assert colour_of({"source": "matched", "level": "high"}) == "high"
    assert colour_of({"source": "matched", "level": "mid"}) == "mid"
    assert colour_of({"source": "matched", "level": "low"}) == "low"
    assert colour_of({"source": "fallback", "level": "high"}) == "fallback"
    assert colour_of({"source": "matched", "level": None}) == "low"


@pytest.mark.parametrize("days, expected", [(0, True), (CLOSING_DAYS, True), (CLOSING_DAYS + 1, False),
                                            (-1, False), (None, False)])
def test_closing_soon_means_a_deadline_within_fourteen_days_including_today(days, expected):
    assert closing_soon({"deadline": {"days_left": days}}) is expected


# ---------- top five arcs and the tour ----------
def test_the_top_five_are_the_best_scores_with_ties_by_id():
    points = [_point(i, s) for i, s in enumerate([50, 90, 90, 70, 60, 40, 95], start=1)]
    assert top_ids(points) == [7, 2, 3, 4, 5]


def test_fewer_than_five_points_gives_all_of_them_in_score_order():
    assert top_ids([_point(1, 40), _point(2, 80)]) == [2, 1]
    assert top_ids([]) == []


def test_the_tour_visits_the_same_five_as_the_arcs_in_the_same_order():
    points = [_point(i, 40 + i) for i in range(1, 9)]
    view = build_view(points, _towns(), 10, set())
    assert view["tour_ids"] == view["arc_ids"] == [8, 7, 6, 5, 4]


# ---------- filters ----------
def test_filter_sets_match_source_closing_and_saved():
    points = [_point(1, 80, source="matched", days=3), _point(2, 70, source="matched", days=40),
              _point(3, 60, source="fallback", days=10)]
    view = build_view(points, _towns(), 0, {2, 9})
    sets = view["filters"]
    assert sets["all"] == [1, 2, 3]
    assert sets["matched"] == [1, 2]
    assert sets["closing"] == [1, 3]
    assert sets["saved"] == [2]


def test_filter_sets_with_no_points_are_empty():
    assert filter_sets([], set()) == {"all": [], "matched": [], "closing": [], "saved": []}


# ---------- oasis bounds ----------
def test_the_oasis_view_contains_every_sourced_town_centre():
    view = build_view([], _towns(), 10, set())
    bounds = view["oasis"]["bounds"]
    for town in view["towns"]:
        assert bounds["minX"] <= town["x"] <= bounds["maxX"]
        assert bounds["minY"] <= town["y"] <= bounds["maxY"]


def test_the_oasis_view_is_at_least_twelve_km_across_and_centred_on_its_bounds():
    towns = [{"name": "a", "x": 0.0, "y": 0.0, "chosen": False}]
    bounds = oasis_view([], towns, 0)["bounds"]
    assert bounds["maxX"] - bounds["minX"] >= 12 and bounds["maxY"] - bounds["minY"] >= 12
    centre = oasis_view([], towns, 0)["centre"]
    assert centre["x"] == pytest.approx((bounds["minX"] + bounds["maxX"]) / 2)


def test_chosen_towns_enlarge_the_oasis_view_by_the_radius():
    plain = oasis_view([], [{"name": "a", "x": 0.0, "y": 0.0, "chosen": True}], 0)["bounds"]
    ringed = oasis_view([], [{"name": "a", "x": 0.0, "y": 0.0, "chosen": True}], 10)["bounds"]
    assert ringed["maxX"] - ringed["minX"] >= 20 and ringed["maxX"] - ringed["minX"] > plain["maxX"] - plain["minX"]


def test_a_point_outside_the_towns_is_included_in_the_oasis_view():
    far = _point(1, 80, lat=25.9, lon=49.6)
    view = build_view([far], _towns(), 0, set())
    bounds = view["oasis"]["bounds"]
    pillar = view["pillars"][0]
    assert bounds["minY"] <= pillar["y"] <= bounds["maxY"]


def test_the_plane_is_in_kilometres_from_the_engine_origin():
    x, y = to_plane(24.0, 45.0)
    assert x == pytest.approx(0.0) and y == pytest.approx(0.0)
    _, north = to_plane(25.0, 45.0)
    assert north == pytest.approx(110.574)


# ---------- label placement ----------
def _boxes(labels):
    out = []
    for label in labels:
        width = 13 * len(label["name"]) + 12
        x0, y0 = label["px"] + label["dx"], label["py"] + label["dy"]
        out.append((label["name"], x0, y0, x0 + width, y0 + 22))
    return out


def test_town_labels_never_overlap_each_other():
    view = build_view([], _towns(chosen=("الهفوف", "المبرز")), 10, set())
    boxes = _boxes(view["labels"])
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            overlap = a[1] < b[3] and b[1] < a[3] and a[2] < b[4] and b[2] < a[4]
            assert not overlap, (a[0], b[0])


def test_every_town_gets_a_label_and_chosen_towns_are_flagged():
    view = build_view([], _towns(chosen=("الجفر",)), 10, set())
    assert sorted(label["name"] for label in view["labels"]) == sorted(TOWN_CENTRES)
    assert [label["name"] for label in view["labels"] if label["chosen"]] == ["الجفر"]


def test_labels_do_not_cover_a_town_dot_other_than_their_own():
    view = build_view([], _towns(), 0, set())
    dots = [(label["px"], label["py"], label["name"]) for label in view["labels"]]
    for name, x0, y0, x1, y1 in _boxes(view["labels"]):
        for px, py, other in dots:
            if other == name:
                continue
            assert not (x0 - 6 < px < x1 + 6 and y0 - 6 < py < y1 + 6), (name, other)


def test_place_labels_is_empty_for_no_towns():
    assert place_labels([], {"minX": 0, "maxX": 10, "minY": 0, "maxY": 10}) == []


# ---------- the whole view model ----------
def test_the_view_has_one_pillar_per_point_with_colour_height_and_closing_flag():
    points = [_point(1, 90, level="high", days=5), _point(2, 50, level="low", days=60)]
    view = build_view(points, _towns(), 0, set())
    by_id = {p["id"]: p for p in view["pillars"]}
    assert by_id[1]["colour"] == "high" and by_id[1]["closing"] is True
    assert by_id[1]["px"] > by_id[2]["px"]
    assert by_id[2]["colour"] == "low" and by_id[2]["closing"] is False


def test_no_chosen_town_means_the_arcs_start_at_the_oasis_centre():
    view = build_view([_point(1, 80)], _towns(), 0, set())
    assert view["arc_sources"][0]["name"] == "مركز الواحة"


def test_chosen_towns_are_the_arc_sources_and_keep_the_radius():
    view = build_view([_point(1, 80)], _towns(chosen=("الهفوف",)), 10, set())
    assert [s["name"] for s in view["arc_sources"]] == ["الهفوف"]
    assert view["radius_km"] == 10


def test_an_empty_view_is_still_drawable():
    view = build_view([], _towns(), 0, set())
    assert view["pillars"] == [] and view["arc_ids"] == [] and view["tour_ids"] == []
    assert len(view["towns"]) == 5 and view["oasis"]["bounds"]["maxX"] > view["oasis"]["bounds"]["minX"]

