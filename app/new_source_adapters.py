"""New online source adapters (feature/new-sources): ZATCA Elan, Umm Al-Qura watchlist, probe-only entries.

Parsing and the review gate live in app/new_sources.py. This module holds the adapter classes and is registered in
app/adapters.py (ADAPTERS). Import app.adapters before this module.
"""
from __future__ import annotations

import asyncio
import re
from collections import Counter

import httpx
from bs4 import BeautifulSoup

from .adapters import BaseSourceAdapter, RawOpportunity, SourceBlocked
from .new_sources import (
    AHSA_TERMS, DETAIL_DELAY_SECONDS, MAX_DETAIL_PAGES, USER_AGENT, UQN_BASE, UQN_LIST_PATH, UQN_WATCHLIST,
    ZATCA_BASE, ZATCA_LIST_PATH, ZATCA_OWNER, ahsa_terms_in, chrome_dump_dom, clean, deadline_expired, investment_terms_in,
    ahsa_evidence, parse_uqn_listing, parse_uqn_notice, parse_zatca_detail, uqn_accepts, zatca_list_links, _robots_allows,
    _robots_text,
)

from .heuristic_listing import LISTING_SOURCES

ZATCA_KEY = "zatca-elan"
UQN_KEY = "umm-al-qura-watchlist"
MAX_ENTRY_PAGES = 4



def _record_from_zatca(detail: dict, path: str) -> RawOpportunity:
    site = detail.get("site") or ""
    location = site or "الأحساء"
    external = detail.get("reference") or path.rsplit("/", 1)[-1]
    return RawOpportunity(
        external_id=f"zatca:{external}", title=detail["title"], url=ZATCA_BASE + path, owner=ZATCA_OWNER,
        location=location, deadline=detail.get("deadline"), status="Announced" if detail.get("deadline") else None,
        reference=detail.get("reference"), description=detail.get("description"),
        raw={"opportunity_type": "منافسة", "source_list_path": path, "site": site,
             "contact_email": detail.get("contact_email"), "deadline_text": detail.get("deadline_text"),
             "opening_text": detail.get("opening_text"), "ahsa_terms": ahsa_terms_in(detail["title"] + " " + site)},
        location_source_filtered=bool(ahsa_terms_in(detail["title"] + " " + site)))


class ZatcaElanAdapter(BaseSourceAdapter):
    """ZATCA Elan investment leases (منافسات وفرص استثمارية).

    Access path chosen (owner order), with the evidence recorded on 2026-12-07:
    1) RSS/Atom: not used. The page has no feed link, and the SharePoint list feed lives under /_layouts/,
       which robots.txt disallows.
    2) SharePoint REST items endpoint for the Elan list: not used. An anonymous request answered HTTP 401.
       No authentication was attempted.
    3) Headless Chrome render of the list page (CHROME_PATH; one process per sync; hard timeout). USED.
       The list is rendered by SharePoint script, so the static HTML has no items.
    Announcement pages are static and are fetched directly, one at a time, with a polite delay.
    robots.txt is read first; a disallowed list path stops the sync.

    Keeps only Al-Ahsa items (Salwa, Al-Batha, Al-Ahsa, Hofuf, Mubarraz, Al-Uqair ...). Kind: tender (منافسة).
    Owner: هيئة الزكاة والضريبة والجمارك.
    """
    key = ZATCA_KEY
    url = ZATCA_BASE + ZATCA_LIST_PATH

    def __init__(self):
        self.metrics = {}
        self.diagnostics = []
        self.raw_candidates = []

    async def fetch(self, client):
        if not _robots_allows(await _robots_text(client, ZATCA_BASE), ZATCA_LIST_PATH):
            raise SourceBlocked("ZATCA robots.txt disallows the Elan list path")
        html = await asyncio.to_thread(chrome_dump_dom, self.url)
        paths = zatca_list_links(html)[:MAX_DETAIL_PAGES]
        records, counts = [], Counter()
        for index, path in enumerate(paths):
            if index:
                await asyncio.sleep(DETAIL_DELAY_SECONDS)
            response = await client.get(ZATCA_BASE + path, headers={"User-Agent": USER_AGENT, "Accept-Language": "ar"})
            counts["detail_requests"] += 1
            if response.status_code != 200:
                counts["detail_http_errors"] += 1
                continue
            detail = parse_zatca_detail(response.text, ZATCA_BASE + path)
            if not detail:
                counts["detail_unparsed"] += 1
                continue
            if not ahsa_terms_in(detail["title"] + " " + (detail.get("site") or "")):
                counts["not_ahsa"] += 1
                continue
            if deadline_expired(detail.get("deadline")):
                counts["expired_skipped"] += 1
                continue
            records.append(_record_from_zatca(detail, path))
        self.metrics = {"list_links": len(paths), **dict(counts), "expired_skipped": counts["expired_skipped"],
                        "records": len(records)}
        return records, max(1, len(paths))


class UmmAlQuraWatchlistAdapter(BaseSourceAdapter):
    """Umm Al-Qura advertisements: watchlist entities or Al-Ahsa mentions, with an investment term.

    Reads the first listing page only (robots.txt disallows ?page=). One opportunity per item row of a notice.
    Kind: tender (مزايدة).
    """
    key = UQN_KEY
    url = UQN_BASE + UQN_LIST_PATH

    def __init__(self):
        self.metrics = {}
        self.diagnostics = []
        self.raw_candidates = []

    async def fetch(self, client):
        if not _robots_allows(await _robots_text(client, UQN_BASE), UQN_LIST_PATH):
            raise SourceBlocked("Umm Al-Qura robots.txt disallows the advertisements path")
        listing = await client.get(self.url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ar"})
        if listing.status_code != 200:
            raise RuntimeError(f"Umm Al-Qura listing returned HTTP {listing.status_code}")
        ads = parse_uqn_listing(listing.text)[:MAX_DETAIL_PAGES]
        records, counts = [], Counter({"listing_ads": len(ads)})
        for index, ad in enumerate(ads):
            if index:
                await asyncio.sleep(DETAIL_DELAY_SECONDS)
            response = await client.get(f"{UQN_BASE}/advertisements/{ad['ad_id']}",
                                        headers={"User-Agent": USER_AGENT, "Accept-Language": "ar"})
            counts["detail_requests"] += 1
            if response.status_code != 200:
                counts["detail_http_errors"] += 1
                continue
            notice = parse_uqn_notice(response.text, ad["ad_id"])
            accepted, reason = uqn_accepts(notice)
            counts[reason] += 1
            if not accepted:
                continue
            if deadline_expired(notice["deadline"]):
                counts["expired_skipped"] += len(notice["items"])
                continue
            for item in notice["items"]:
                records.append(RawOpportunity(
                    external_id=f"uqn:{ad['ad_id']}:{item['no']}", title=item["title"],
                    url=f"{UQN_BASE}/advertisements/{ad['ad_id']}", owner=notice["entity"],
                    location="الأحساء" if ahsa_evidence(notice) else None,
                    deadline=notice["deadline"], status="Announced" if notice["deadline"] else None,
                    description=item["title"],
                    raw={"opportunity_type": "مزايدة", "ad_id": ad["ad_id"], "item_no": item["no"],
                         "fee_text": item.get("fee"), "entity": notice["entity"], "acceptance": reason,
                         "notice_opening_text": notice.get("opening_text")},
                    location_source_filtered=bool(ahsa_evidence(notice))))
        self.metrics = {**dict(counts), "expired_skipped": counts["expired_skipped"], "records": len(records)}
        return records, max(1, len(ads))


# ---------------------------------------------------------------- probe-only sources ("بحاجة لإعداد")

# Still probe-only: these three cannot be reached from the office network, so there is no sample to build a parser
# from yet. They become heuristic listing sources (LISTING_SOURCES) once a live sample arrives (2026-12-08).
PROBE_ONLY = {
    "health-cluster-alahsa": {"name": "تجمع الأحساء الصحي", "entry": ["https://www.moh.gov.sa/"]},
    "ksau-hs-alahsa": {"name": "جامعة الملك سعود بن عبدالعزيز للعلوم الصحية", "entry": ["https://ksau-hs.edu.sa/"]},
    "national-guard-alahsa": {"name": "وزارة الحرس الوطني", "entry": ["https://www.sang.gov.sa/pages/default.aspx", "https://www.sang.gov.sa/MediaAffairs/maininvestment/Pages/default.aspx"]},
}


class HeuristicListingAdapter(BaseSourceAdapter):
    """One adapter for every official page that publishes announcements without a structured listing.

    Per-source configuration (entry URLs and the publishing entity) is in app/heuristic_listing.py; the extraction
    itself is shared, so there is one rule to read and to fix. robots.txt is read before each page.

    A page with no opportunity-like item is not a failure: the sync succeeds with 0 records. Records that would
    create a new Master are staged for review (REVIEW_SOURCE_KEYS), never published by the sync.
    """
    key = ""
    entry_urls: tuple = ()
    owner: str | None = None
    parser_version = "2026.12.08-heuristic-1"

    def __init__(self):
        self.metrics = {}
        self.diagnostics = []
        self.raw_candidates = []

    async def fetch(self, client):
        from .heuristic_listing import records_from_page
        records, pages, counts, seen = [], [], Counter(), set()
        for index, url in enumerate(self.entry_urls[:MAX_ENTRY_PAGES]):
            if index:
                await asyncio.sleep(DETAIL_DELAY_SECONDS)
            base = "/".join(url.split("/")[:3])
            path = "/" + "/".join(url.split("/")[3:]) if url.count("/") > 2 else "/"
            if not _robots_allows(await _robots_text(client, base), path):
                raise SourceBlocked(f"robots.txt disallows {url}")
            response = await client.get(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ar"})
            pages.append({"url": url, "http_status": response.status_code})
            if response.status_code != 200:
                counts["page_http_errors"] += 1
                continue
            page_records, page_counts = records_from_page(self.key, response.text, str(response.url), owner=self.owner)
            for name, value in page_counts.items():
                counts[name] += value
            for record in page_records:
                if record.external_id in seen:
                    continue
                seen.add(record.external_id)
                records.append(record)
        self.metrics = {"extraction": "heuristic_listing_v1", "pages": pages, **dict(counts),
                        "records": len(records), "parser_version": self.parser_version,
                        "coverage_status": "COMPLETE_FOR_DEFINED_SCOPE", "review_before_publish": True}
        return records, max(1, len(pages))


def _listing_class(source_key: str, config: dict) -> type:
    return type(f"Listing_{re.sub(r'[^A-Za-z0-9]', '_', source_key)}", (HeuristicListingAdapter,),
                {"key": source_key, "url": config["entry"][0], "entry_urls": tuple(config["entry"]),
                 "owner": config.get("owner")})


class ProbeOnlyAdapter(BaseSourceAdapter):
    """Fetches the configured entry pages once and records diagnostics. Never returns records."""
    key = ""
    entry_urls: tuple = ()

    def __init__(self):
        self.metrics = {}
        self.diagnostics = []
        self.raw_candidates = []

    async def fetch(self, client):
        if not self.entry_urls:
            self.metrics = {"probe_status": "NEEDS_SETUP", "reason": "no entry URL configured yet"}
            return [], 0
        pages = []
        for index, url in enumerate(self.entry_urls[:3]):
            if index:
                await asyncio.sleep(DETAIL_DELAY_SECONDS)
            base = "/".join(url.split("/")[:3])
            path = "/" + "/".join(url.split("/")[3:]) if url.count("/") > 2 else "/"
            try:
                robots = await _robots_text(client, base)
                allowed = _robots_allows(robots, path)
                response = await client.get(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "ar"})
                text = response.text if response.status_code == 200 else ""
                soup = BeautifulSoup(text, "html.parser") if text else None
                robots_status = ("NO_ROBOTS_FILE" if robots is None else "ALLOWED" if allowed else "DISALLOWED")
                pages.append({"url": url, "http_status": response.status_code, "robots_status": robots_status,
                              "title": clean(soup.title.get_text()) if soup and soup.title else None,
                              "links": len(soup.find_all("a")) if soup else 0, "tables": len(soup.find_all("table")) if soup else 0,
                              "ahsa_matches": len(ahsa_terms_in(text)), "investment_matches": len(investment_terms_in(text)),
                              "bytes": len(response.content)})
            except httpx.HTTPError as error:
                pages.append({"url": url, "error": type(error).__name__})
        self.metrics = {"probe_status": "PROBED", "pages": pages}
        return [], len(pages)


def _probe_class(source_key: str, config: dict) -> type:
    return type(f"Probe_{re.sub(r'[^A-Za-z0-9]', '_', source_key)}", (ProbeOnlyAdapter,),
                {"key": source_key, "url": (config["entry"] or [""])[0], "entry_urls": tuple(config["entry"])})


NEW_ADAPTERS = {ZATCA_KEY: ZatcaElanAdapter, UQN_KEY: UmmAlQuraWatchlistAdapter,
                **{key: _probe_class(key, config) for key, config in PROBE_ONLY.items()},
                **{key: _listing_class(key, config) for key, config in LISTING_SOURCES.items()}}
NEW_SOURCE_KEYS = tuple(NEW_ADAPTERS)


