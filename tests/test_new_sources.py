"""New online sources (feature/new-sources): parsing on recorded fixtures, probe-only behaviour, review before publish.

No live network: every HTTP call goes through httpx.MockTransport and the headless Chrome call is replaced.
"""
from __future__ import annotations

import asyncio
import datetime as dt
from pathlib import Path

import httpx
import pytest

import app.adapters  # noqa: F401  (registers the adapters; must load before app.new_source_adapters)
from app import new_source_adapters as na
from app import new_sources as ns
from app.adapters import RawOpportunity

FIXTURES = Path(__file__).parent / "fixtures" / "new_sources"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------- parsing

def test_zatca_list_links_are_unique_detail_pages_only():
    links = ns.zatca_list_links(_fixture("zatca_elan_list_rendered.html"))
    assert len(links) == len(set(links)) and links
    assert all("/MediaCenter/Elan/Pages/" in link and link.endswith(".aspx") for link in links)
    assert not any("default.aspx" in link for link in links)


def test_zatca_detail_reads_reference_deadline_contact_and_site():
    detail = ns.parse_zatca_detail(_fixture("zatca_detail_salwa.html"), "https://zatca.gov.sa/x")
    assert detail is not None
    assert detail["reference"].endswith("046/1448")
    assert detail["deadline"] == "2026-12-08 10:00"
    assert detail["contact_email"] == "investment@zatca.gov.sa"
    assert detail["site"] == "منفذ سلوى"
    assert ns.ahsa_terms_in(detail["title"] + " " + detail["site"])


def test_al_ahsa_filter_keeps_only_the_listed_places():
    assert ns.ahsa_terms_in("فرصة تأجير واستثمار في (منفذ البطحاء)")
    assert ns.ahsa_terms_in("Investment Opportunity at Salwa Port")
    assert ns.ahsa_terms_in("مزاد في الهفوف") and ns.ahsa_terms_in("المبرز")
    assert ns.ahsa_terms_in("فرصة تأجير واستثمار في منفذ الحديثة") == []


@pytest.mark.parametrize("text,expected", [
    ("8 ديسمبر 2026م", "2026-12-08"),
    ("28‏/10‏/2026م", "2026-10-28"),
    ("31 يناير 2027", "2027-01-31"),
    ("30 فبراير 2027", None),
    ("لا يوجد تاريخ", None),
])
def test_arabic_and_numeric_dates(text, expected):
    assert ns.parse_arabic_date(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("10:00 صباحًا", "10:00"),
    ("01:00 مساءً", "13:00"),
    ("(10:00) صباحًا", "10:00"),
    ("12:30 مساءً", "12:30"),
])
def test_arabic_times(text, expected):
    assert ns.parse_arabic_time(text) == expected


def test_uqn_listing_yields_unique_advertisements():
    ads = ns.parse_uqn_listing(_fixture("uqn_advertisements_listing.html"))
    ids = [ad["ad_id"] for ad in ads]
    assert len(ids) == len(set(ids)) and "4002517" in ids


def test_uqn_notice_splits_into_one_item_per_row_with_the_notice_deadline():
    notice = ns.parse_uqn_notice(_fixture("uqn_notice_health_cluster.html"), "4001999")
    assert notice["entity"] == "تجمع الأحساء الصحي"
    assert len(notice["items"]) == 13
    assert notice["items"][0]["title"].startswith("تأجير موقع (مقهى)")
    assert notice["deadline"] == "2026-10-28"
    assert len({item["no"] for item in notice["items"]}) == 13


def test_uqn_watchlist_or_al_ahsa_mention_with_an_investment_term_is_accepted():
    notice = ns.parse_uqn_notice(_fixture("uqn_notice_health_cluster.html"), "4001999")
    assert ns.uqn_accepts(notice) == (True, "WATCHLIST_AHSA")
    other = {"entity": "جهة أخرى", "notice_text": "تعلن جهة عن مزايدة لتأجير موقع في الهفوف", "items": []}
    assert ns.uqn_accepts(other) == (True, "AHSA_MENTION")
    unrelated = {"entity": "جهة أخرى", "notice_text": "تعلن جهة عن مزايدة لتأجير موقع في الرياض", "items": []}
    assert ns.uqn_accepts(unrelated) == (False, "NOT_AHSA")
    national = {"entity": "وزارة الحرس الوطني", "notice_text": "تعلن وزارة الحرس الوطني عن مزايدة لتأجير موقع في الرياض", "items": []}
    assert ns.uqn_accepts(national) == (False, "WATCHLIST_NOT_AHSA")
    no_investment = {"entity": "تجمع الأحساء الصحي", "notice_text": "تعلن عن تحديث البيانات", "items": []}
    assert ns.uqn_accepts(no_investment) == (False, "NO_INVESTMENT_TERM")


# ---------------------------------------------------------------- adapters over a mock transport (no network)

def _zatca_transport(list_html: str, detail_html: str):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /_layouts/\nDisallow: /_vti_bin/\n")
        if request.url.path.endswith(".aspx"):
            return httpx.Response(200, text=detail_html)
        return httpx.Response(404, text="")
    return httpx.MockTransport(handler)


def _clock(monkeypatch, when: dt.datetime) -> None:
    """Pin 'today' for the adapters so the recorded deadlines are judged on a fixed date."""
    monkeypatch.setattr(na, "deadline_expired", lambda deadline, now=None: ns.deadline_expired(deadline, now=when))


RIYADH = dt.timezone(dt.timedelta(hours=3))


@pytest.mark.parametrize("deadline,now,expected", [
    (None, dt.datetime(2030, 1, 1, tzinfo=RIYADH), False),                       # undated: allowed
    ("2026-12-08 10:00", dt.datetime(2026, 12, 7, 12, tzinfo=RIYADH), False),   # still open
    ("2026-12-08 10:00", dt.datetime(2026, 12, 8, 10, 0, tzinfo=RIYADH), False), # same minute: not yet passed
    ("2026-12-08 10:00", dt.datetime(2026, 12, 8, 10, 1, tzinfo=RIYADH), True),  # passed one minute ago
    ("2026-11-09 10:00", dt.datetime(2026, 12, 7, tzinfo=RIYADH), True),        # the ZATCA item of 9 Nov 2026
    ("2026-12-07", dt.datetime(2026, 12, 7, 23, 0, tzinfo=RIYADH), False),      # date only: open until end of day
    ("2026-12-06", dt.datetime(2026, 12, 7, 0, 5, tzinfo=RIYADH), True),
    ("not a date", dt.datetime(2026, 12, 7, tzinfo=RIYADH), False),             # unparsed: kept, not dropped
])
def test_deadline_expiry_in_riyadh_time(deadline, now, expected):
    assert ns.deadline_expired(deadline, now=now) is expected


def test_zatca_expired_item_is_skipped_at_ingestion_and_counted(monkeypatch):
    monkeypatch.setattr(na, "chrome_dump_dom", lambda url: _fixture("zatca_elan_list_rendered.html"))
    monkeypatch.setattr(na, "DETAIL_DELAY_SECONDS", 0)
    _clock(monkeypatch, dt.datetime(2026, 12, 9, 9, 0, tzinfo=RIYADH))   # the recorded item (due 8 Dec) has passed
    detail = _fixture("zatca_detail_salwa.html")

    async def run():
        async with httpx.AsyncClient(transport=_zatca_transport("", detail)) as client:
            adapter = na.ZatcaElanAdapter()
            return adapter, await adapter.fetch(client)

    adapter, (records, _) = asyncio.run(run())
    assert records == []
    assert adapter.metrics["expired_skipped"] >= 1 and adapter.metrics["records"] == 0


def test_zatca_open_item_is_kept_and_no_expired_count_is_reported(monkeypatch):
    monkeypatch.setattr(na, "chrome_dump_dom", lambda url: _fixture("zatca_elan_list_rendered.html"))
    monkeypatch.setattr(na, "DETAIL_DELAY_SECONDS", 0)
    _clock(monkeypatch, dt.datetime(2026, 12, 7, 12, tzinfo=RIYADH))
    detail = _fixture("zatca_detail_salwa.html")

    async def run():
        async with httpx.AsyncClient(transport=_zatca_transport("", detail)) as client:
            adapter = na.ZatcaElanAdapter()
            return adapter, await adapter.fetch(client)

    adapter, (records, _) = asyncio.run(run())
    assert len(records) >= 1 and adapter.metrics["expired_skipped"] == 0


def test_zatca_adapter_builds_tender_records_from_the_recorded_pages(monkeypatch):
    monkeypatch.setattr(na, "chrome_dump_dom", lambda url: _fixture("zatca_elan_list_rendered.html"))
    monkeypatch.setattr(na, "DETAIL_DELAY_SECONDS", 0)
    _clock(monkeypatch, dt.datetime(2026, 12, 7, 12, tzinfo=RIYADH))
    detail = _fixture("zatca_detail_salwa.html")

    async def run():
        async with httpx.AsyncClient(transport=_zatca_transport("", detail)) as client:
            return await na.ZatcaElanAdapter().fetch(client)

    records, pages = asyncio.run(run())
    assert pages >= 1
    assert len(records) >= 1
    first = records[0]
    assert isinstance(first, RawOpportunity)
    assert first.owner == "هيئة الزكاة والضريبة والجمارك"
    assert first.raw["opportunity_type"] == "منافسة"
    assert first.external_id.startswith("zatca:") and "046/1448" in first.external_id
    assert first.location_source_filtered is True


def test_uqn_expired_notice_is_skipped_at_ingestion_and_every_row_counted(monkeypatch):
    monkeypatch.setattr(na, "DETAIL_DELAY_SECONDS", 0)
    _clock(monkeypatch, dt.datetime(2026, 12, 7, 12, tzinfo=RIYADH))   # the notice deadline 2026-10-28 has passed
    listing = _fixture("uqn_advertisements_listing.html") + '<a href="/advertisements/4001999">تعلن إدارة تجمع الأحساء الصحي</a>'
    notice = _fixture("uqn_notice_health_cluster.html")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /*page=\n")
        if request.url.path == "/advertisements":
            return httpx.Response(200, text=listing)
        if request.url.path == "/advertisements/4001999":
            return httpx.Response(200, text=notice)
        return httpx.Response(200, text="<html><body>لا شيء</body></html>")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = na.UmmAlQuraWatchlistAdapter()
            return adapter, await adapter.fetch(client)

    adapter, (records, _) = asyncio.run(run())
    assert not any(r.external_id.startswith("uqn:4001999:") for r in records)
    assert adapter.metrics["expired_skipped"] == 13


def test_uqn_adapter_splits_the_notice_into_one_opportunity_per_item(monkeypatch):
    monkeypatch.setattr(na, "DETAIL_DELAY_SECONDS", 0)
    _clock(monkeypatch, dt.datetime(2026, 10, 1, tzinfo=RIYADH))   # before the notice deadline 2026-10-28
    # The recorded listing fixture lists other notices; the health-cluster notice is added as one more listing link.
    listing = _fixture("uqn_advertisements_listing.html") + '<a href="/advertisements/4001999">تعلن إدارة تجمع الأحساء الصحي</a>'
    notice = _fixture("uqn_notice_health_cluster.html")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /*page=\n")
        if request.url.path == "/advertisements":
            return httpx.Response(200, text=listing)
        if request.url.path == "/advertisements/4001999":
            return httpx.Response(200, text=notice)
        return httpx.Response(200, text="<html><body>لا شيء</body></html>")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await na.UmmAlQuraWatchlistAdapter().fetch(client)

    records, _ = asyncio.run(run())
    from_notice = [r for r in records if r.external_id.startswith("uqn:4001999:")]
    assert len(from_notice) == 13
    assert len({r.external_id for r in from_notice}) == 13
    assert all(r.owner == "تجمع الأحساء الصحي" and r.raw["opportunity_type"] == "مزايدة" for r in from_notice)


def test_probe_only_source_without_an_entry_url_never_creates_records():
    adapter = na.NEW_ADAPTERS["national-guard-alahsa"]()
    adapter.entry_urls = ()   # the owner's entry URLs are configured now; this checks the empty state

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
            return await adapter.fetch(client)

    records, pages = asyncio.run(run())
    assert records == [] and pages == 0
    assert adapter.metrics["probe_status"] == "NEEDS_SETUP"


def test_probe_only_source_records_status_robots_and_structure_without_records(monkeypatch):
    monkeypatch.setattr(na, "DETAIL_DELAY_SECONDS", 0)
    page = "<html><head><title>الصفحة الرئيسية</title></head><body><a href='/x'>x</a><table></table> مزايدة الأحساء</body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, text="")
        return httpx.Response(200, text=page)

    adapter = na.ProbeOnlyAdapter()
    adapter.key = "probe-test"
    adapter.entry_urls = ("https://probe.example.sa/",)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await adapter.fetch(client)

    records, pages = asyncio.run(run())
    assert records == [] and pages == 1
    entry = adapter.metrics["pages"][0]
    assert entry["http_status"] == 200 and entry["robots_status"] == "NO_ROBOTS_FILE"
    assert entry["title"] == "الصفحة الرئيسية" and entry["links"] == 1 and entry["tables"] == 1
    assert entry["ahsa_matches"] >= 1 and entry["investment_matches"] >= 1


def test_every_new_source_is_registered_with_an_adapter_and_scheduled_by_one_list():
    from app.adapters import ADAPTERS
    from app.source_scope import SCHEDULED_SOURCE_KEYS
    for key in na.NEW_ADAPTERS:
        assert key in ADAPTERS
        assert key in SCHEDULED_SOURCE_KEYS
    # Every review-gated source has an adapter. Most are new-source adapters; NHC's lives in app/adapters.py
    # and gained heuristic extraction on 2026-12-08, so the registry to check is ADAPTERS.
    assert set(ns.REVIEW_SOURCE_KEYS) <= set(ADAPTERS)
    # The four pages that the shared heuristic adapter reads are scheduled and are no longer probe-only. NHC keeps
    # its own adapter and its own place in the schedule, which this change did not touch.
    from app.heuristic_listing import LISTING_SOURCES
    for key in LISTING_SOURCES:
        assert key in SCHEDULED_SOURCE_KEYS and key not in na.PROBE_ONLY, key


def test_new_public_sources_are_tender_kind():
    from app.opportunity_kind import TENDER_SOURCES
    assert "zatca-elan" in TENDER_SOURCES and "umm-al-qura-watchlist" in TENDER_SOURCES


def test_probe_summary_is_plain_arabic_for_setup_and_for_a_probe_result():
    from types import SimpleNamespace

    from app.main import _probe_summary
    assert _probe_summary(None) is None
    assert "لم يُحدَّد" in _probe_summary(SimpleNamespace(metrics_json={"probe_status": "NEEDS_SETUP"}))
    job = SimpleNamespace(metrics_json={"probe_status": "PROBED", "pages": [
        {"url": "https://x.example/", "http_status": 200, "robots_status": "ALLOWED", "links": 12}]})
    summary = _probe_summary(job)
    assert "ردّت بنجاح" in summary and "يسمح بالقراءة" in summary and "12" in summary
