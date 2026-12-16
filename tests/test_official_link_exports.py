"""One official-link rule for every export and the dashboard (2026-12-10 owner, Part A).

The rule is source_links.preferred_official_record, the same as the public page (public_source_links):
  * a record with an active recorded 404 is withheld while a working sibling of its source exists;
  * if no sibling works, its link is kept and marked unavailable (never silently dropped);
  * Furas records come first, then working links, then unavailable ones.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

from app import source_links
from app.source_links import export_link_text, preferred_official_link, preferred_official_record

FURAS = SimpleNamespace(source_key="furas", source_name_ar="فرص", organization_name="الهيئة", base_url=None,
                        opportunities_url=None, id=1)
OTHER = SimpleNamespace(source_key="other", source_name_ar="مصدر", organization_name="جهة", base_url=None,
                        opportunities_url=None, id=2)
OLD = datetime(2026, 11, 29, tzinfo=timezone.utc)
NEW = datetime(2026, 12, 9, tzinfo=timezone.utc)


def _furas(rid, reference, seen):
    return SimpleNamespace(id=rid, source_id=1, source=FURAS, source_url=None, source_reference_number=reference,
                           source_opportunity_id=reference, official_source_id_original=None,
                           raw_data_json={"attributes": {"OPPORTUNITYID": reference, "OPPORTUNITYTYPE": "Investment"}},
                           last_seen_at=seen)


def _other(rid, url, seen):
    return SimpleNamespace(id=rid, source_id=2, source=OTHER, source_url=url, source_reference_number=None,
                           source_opportunity_id=str(rid), official_source_id_original=None, raw_data_json={},
                           last_seen_at=seen)


def test_master_693_shape_dead_newer_furas_record_and_working_older_sibling_export_the_working_link():
    dead_newer = _furas(3349, "26-11-2533087", NEW)
    working_older = _furas(3342, "06-26-185253-41003", OLD)
    chosen, link = preferred_official_record([dead_newer, working_older], frozenset({3349}))
    assert chosen.id == 3342
    assert link["url"] == "https://furas.momah.gov.sa/index.php/ar/opportunity/06-26-185253-41003?type=Investment"
    assert export_link_text(link) == link["url"], "a working link is exported as the plain URL"
    assert "26-11-2533087" not in (link["url"] or "")


def test_a_master_whose_only_record_is_dead_exports_the_labelled_publisher_page():
    only = _furas(3349, "26-11-2533087", NEW)
    link = preferred_official_link([only], frozenset({3349}))
    assert "label" not in link or link.get("label") == source_links.SOURCE_PAGE_LABEL
    assert link["url"] != "https://furas.momah.gov.sa/index.php/ar/opportunity/26-11-2533087"
    if link.get("label") == source_links.SOURCE_PAGE_LABEL:
        assert export_link_text(link).startswith(f"{source_links.SOURCE_PAGE_LABEL}: ")


def test_the_dead_record_of_one_source_does_not_hide_a_working_link_of_another_source():
    dead = _furas(7, "02-25-017001-7001", NEW)
    other = _other(8, "https://other.test/op/8", OLD)
    chosen, link = preferred_official_record([dead, other], frozenset({7}))
    assert chosen.id == 8 and link["url"] == "https://other.test/op/8"


def test_furas_records_come_first_when_both_sources_work():
    other = _other(8, "https://other.test/op/8", NEW)
    furas = _furas(9, "06-26-185253-41005", OLD)
    chosen, _link = preferred_official_record([other, furas], frozenset())
    assert chosen.id == 9


def test_no_records_gives_no_link_and_no_export_text():
    link = preferred_official_link([], frozenset())
    assert link == {"url": None, "link_health": source_links.MISSING}
    assert export_link_text(link) is None


def test_the_exports_and_the_dashboard_call_the_one_rule_with_the_not_found_set():
    """Wiring: no export or the dashboard keeps its own ordering; each passes the active 404 set to the shared rule."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    excel = (root / "excel_export.py").read_text(encoding="utf-8")
    main = (root / "main.py").read_text(encoding="utf-8")
    dashboard = (root / "dashboard_workbook.py").read_text(encoding="utf-8")
    assert "export_link_text(resolve_preferred_source_link(opportunity.source_records, not_found_ids))" in excel
    assert "resolve_preferred_source_link(o.source_records,dead_ids)" in main
    assert "export_link_text(source_link)" in main
    assert "not_found_ids=dead_ids)" in main
    assert "preferred_official_record(records, dead_ids)" in dashboard
    # The old per-export ordering (Furas-first loop over records in id order) is gone from the dashboard.
    assert 'preferred[2] != "furas"' not in dashboard


def test_every_workbook_builder_accepts_the_not_found_set_and_passes_it_down():
    """Regression: the streaming XLSX path failed with NameError when the set was not threaded to the inner builder."""
    import inspect
    from app import excel_export
    for function in (excel_export.build_opportunities_workbook, excel_export.build_opportunities_workbook_write_only,
                     excel_export._build_opportunities_workbook_write_only, excel_export._opportunity_export_values):
        assert "not_found_ids" in inspect.signature(function).parameters, function.__name__
    source = inspect.getsource(excel_export.build_opportunities_workbook_write_only)
    assert "not_found_ids=not_found_ids" in source
