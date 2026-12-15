"""Public official link for Masters with more than one source record (2026-12-10 owner decision 3).

A record with an active recorded 404 never shows its link while a working sibling of the same source exists.
Otherwise the most recently seen record comes first, so the first link with a URL is the working one.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

from app import source_links
from app.source_links import public_source_links

OTHER = SimpleNamespace(source_key="other", source_name_ar="مصدر", organization_name="جهة", base_url=None, opportunities_url=None)
OTHER_2 = SimpleNamespace(source_key="other2", source_name_ar="مصدر ٢", organization_name="جهة ٢", base_url=None, opportunities_url=None)


def _rec(rid, source, seen, url="https://example.test/op"):
    return SimpleNamespace(id=rid, source_id=source.source_key, source=source, source_url=f"{url}/{rid}",
                           raw_data_json={}, last_seen_at=seen, source_opportunity_id=str(rid))


def _urls(pairs):
    return [(record.id, link.get("url")) for record, link in pairs]


def test_newest_record_comes_first_and_both_links_show_when_nothing_is_recorded_as_404():
    old = _rec(1, OTHER, datetime(2026, 11, 29, tzinfo=timezone.utc))
    new = _rec(2, OTHER, datetime(2026, 12, 9, tzinfo=timezone.utc))
    pairs = public_source_links([old, new], frozenset())
    assert [r.id for r, _ in pairs] == [2, 1]
    assert all(url for _, url in _urls(pairs))


def test_a_recorded_404_is_withheld_when_a_working_sibling_of_the_same_source_exists():
    old = _rec(1, OTHER, datetime(2026, 11, 29, tzinfo=timezone.utc))
    new = _rec(2, OTHER, datetime(2026, 12, 9, tzinfo=timezone.utc))
    pairs = public_source_links([old, new], frozenset({2}))
    urls = dict(_urls(pairs))
    assert urls[2] is None and urls[1] == "https://example.test/op/1"
    dead_link = next(link for record, link in pairs if record.id == 2)
    assert dead_link["link_health"] == source_links.UNAVAILABLE_CONFIRMED
    assert dead_link["historical_url"] == "https://example.test/op/2"
    assert [r.id for r, _ in pairs][0] == 1, "the working record comes first"


def test_a_recorded_404_is_kept_when_no_sibling_of_its_source_works():
    only_dead = _rec(5, OTHER, datetime(2026, 12, 9, tzinfo=timezone.utc))
    working_other_source = _rec(6, OTHER_2, datetime(2026, 12, 9, tzinfo=timezone.utc))
    pairs = public_source_links([only_dead, working_other_source], frozenset({5}))
    assert dict(_urls(pairs))[5] == "https://example.test/op/5"


def test_a_404_on_one_source_does_not_hide_a_link_from_another_source():
    dead = _rec(7, OTHER, datetime(2026, 12, 9, tzinfo=timezone.utc))
    other = _rec(8, OTHER_2, datetime(2026, 11, 1, tzinfo=timezone.utc))
    pairs = public_source_links([dead, other], frozenset({7}))
    assert dict(_urls(pairs)) == {7: "https://example.test/op/7", 8: "https://example.test/op/8"}


def test_missing_last_seen_sorts_last_and_empty_input_is_empty():
    undated = _rec(9, OTHER, None)
    dated = _rec(10, OTHER, datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert [r.id for r, _ in public_source_links([undated, dated])] == [10, 9]
    assert public_source_links([]) == []
