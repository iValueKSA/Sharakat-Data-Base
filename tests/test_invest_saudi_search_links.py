"""Invest Saudi public link (owner rule, 2026-12-17): the search on the listing page, built from the API title.
There is no per-opportunity public page; /sectors-opportunities/ and /backend/ must never appear in any output."""
from types import SimpleNamespace

import pytest

from app.source_links import (INVEST_SAUDI_SEARCH_BASE, SOURCE_PAGE_LABEL, invest_saudi_search_url, link_target,
                              opportunity_link, resolve_source_link, source_entry_link)

SOURCE = SimpleNamespace(source_key="invest-saudi", base_url="https://investsaudi.sa/",
                         opportunities_url="https://investsaudi.sa/investment-opportunities",
                         source_name_ar="استثمر في السعودية", organization_name="Invest Saudi")


def record(title, source_url="https://investsaudi.sa/backend/opportunity/some-slug/"):
    raw = {"id": 44826, "slug": "some-slug", "sector_name": "Recycling", "link": source_url,
           "source_record_family": "opportunity"}
    if title is not None:
        raw["title"] = title
    return SimpleNamespace(id=1, source=SOURCE, source_url=source_url, raw_data_json=raw, source_reference_number=None,
                           official_source_id_original=None, source_opportunity_id="44826", link_checked_at=None,
                           link_final_url=None, link_status=None, master_opportunity_id=1)


@pytest.mark.parametrize("title, expected", [
    ("AL AHSA CONSTRUCTION AND DEMOLITION WASTE TREATMENT FACILITY 2",
     "AL+AHSA+CONSTRUCTION+AND+DEMOLITION+WASTE+TREATMENT+FACILITY+2"),
    ("  AL AHSA INERT LANDFILL  ", "AL+AHSA+INERT+LANDFILL"),
    ("A & B / C", "A+%26+B+%2F+C"),
    ("100% ready?", "100%25+ready%3F"),
    ("مرفق معالجة", "%D9%85%D8%B1%D9%81%D9%82+%D9%85%D8%B9%D8%A7%D9%84%D8%AC%D8%A9"),
])
def test_title_becomes_search_query_with_plus_and_percent_encoding(title, expected):
    assert invest_saudi_search_url(title) == f"{INVEST_SAUDI_SEARCH_BASE}?opportunities-search={expected}"


@pytest.mark.parametrize("title", [None, "", "   "])
def test_missing_title_has_no_search_url(title):
    assert invest_saudi_search_url(title) is None


def test_record_with_title_shows_search_link_labelled_as_opportunity_link():
    link = opportunity_link([record("AL AHSA INERT LANDFILL")])
    assert link["url"] == f"{INVEST_SAUDI_SEARCH_BASE}?opportunities-search=AL+AHSA+INERT+LANDFILL"
    assert link["label"] is None   # None = the own link, shown as «رابط الفرصة»


def test_record_without_title_falls_back_to_listing_labelled_as_source_page():
    link = opportunity_link([record(None)])
    assert link == {"url": "https://investsaudi.sa/investment-opportunities", "label": SOURCE_PAGE_LABEL}


def test_stored_backend_address_is_never_returned():
    resolved = resolve_source_link(record("AL AHSA INERT LANDFILL"), SOURCE)
    for value in resolved.values():
        assert "/backend/" not in str(value)
        assert "/sectors-opportunities/" not in str(value)


def test_source_entry_for_missing_title_is_the_labelled_publisher_page():
    rec = record(None)
    url, label = source_entry_link(rec, resolve_source_link(rec, SOURCE))
    assert (url, label) == ("https://investsaudi.sa/investment-opportunities", SOURCE_PAGE_LABEL)


def test_source_entry_with_title_is_the_search_link_labelled_as_opportunity_link():
    rec = record("AL AHSA INERT LANDFILL")
    url, label = source_entry_link(rec, resolve_source_link(rec, SOURCE))
    assert label == "رابط الفرصة"
    assert url.startswith(f"{INVEST_SAUDI_SEARCH_BASE}?opportunities-search=")


def test_link_cell_text_is_a_real_hyperlink_for_search_and_fallback():
    search = f"{INVEST_SAUDI_SEARCH_BASE}?opportunities-search=AL+AHSA+INERT+LANDFILL"
    assert link_target(search) == search
    assert link_target(f"{SOURCE_PAGE_LABEL}: https://investsaudi.sa/investment-opportunities") == \
        "https://investsaudi.sa/investment-opportunities"
    assert link_target("https://investsaudi.sa/backend/opportunity/x/") is None
    assert link_target("https://investsaudi.sa/sectors-opportunities/environment-services/10186") is None


FURAS = SimpleNamespace(source_key="furas", base_url="https://furas.momah.gov.sa/", opportunities_url=None,
                        source_name_ar="فرص – البوابة الموحدة للاستثمار", organization_name="Furas")
FURAS_URL = "https://furas.momah.gov.sa/index.php/ar/opportunity/06-26-185253-41004?type=Investment"


def furas_record(title=None):
    raw = {"title": title} if title else {}
    return SimpleNamespace(id=9, source=FURAS, source_url=FURAS_URL, raw_data_json=raw, source_reference_number=None,
                           official_source_id_original=None, source_opportunity_id="x", link_checked_at=None,
                           link_final_url=None, link_status=None, master_opportunity_id=5)


def test_master_with_furas_and_invest_saudi_shows_the_furas_deep_link_first():
    link = opportunity_link([record("AL AHSA INERT LANDFILL"), furas_record()])
    assert link == {"url": FURAS_URL, "label": None}


def test_master_with_only_invest_saudi_still_gets_the_search_link():
    link = opportunity_link([record("AL AHSA INERT LANDFILL")])
    assert link["url"].startswith(f"{INVEST_SAUDI_SEARCH_BASE}?opportunities-search=")


def test_non_opportunity_family_record_gets_no_search_link():
    for family in ("project", "pif", "regional"):
        rec = record("استثمار جزء من متنزه الاحساء 9")
        rec.raw_data_json["source_record_family"] = family
        assert resolve_source_link(rec, SOURCE)["url"] is None, family
        assert invest_saudi_search_url(rec.raw_data_json["title"]) is not None   # building the text is not showing it


def test_opportunity_family_record_gets_the_search_link():
    rec = record("AL AHSA INERT LANDFILL")
    rec.raw_data_json["source_record_family"] = "opportunity"
    assert resolve_source_link(rec, SOURCE)["url"].startswith(f"{INVEST_SAUDI_SEARCH_BASE}?opportunities-search=")


def test_search_link_is_never_built_from_another_sources_title():
    # A Furas record whose stored title reads like an Invest Saudi title must never get an Invest Saudi search link.
    rec = furas_record("AL AHSA INERT LANDFILL")
    assert INVEST_SAUDI_SEARCH_BASE not in resolve_source_link(rec, FURAS).get("url", "")
    assert opportunity_link([rec])["url"] == FURAS_URL


def test_record_whose_search_failed_in_browser_falls_back_to_the_listing_page():
    from app.source_links import INVEST_SAUDI_SEARCH_NOT_FOUND
    rec = record("Al Ahsaa Independent Strategic Water Reservoir (ISWR)")
    rec.raw_data_json["id"] = next(iter(INVEST_SAUDI_SEARCH_NOT_FOUND))
    rec.raw_data_json["source_record_family"] = "opportunity"
    assert opportunity_link([rec]) == {"url": f"{INVEST_SAUDI_SEARCH_BASE}", "label": SOURCE_PAGE_LABEL}
