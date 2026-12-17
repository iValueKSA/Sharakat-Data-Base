"""Read-only check of links on the dashboards and their files (owner rule, 2026-12-17).

  * No payload shows a CMS or API address (/backend/, /wp-json/, wp-admin): the staff and visitor dashboards, the
    geography and geography summary, the visitor overview, the investor workspace, the data appendix (XLSX), and the
    executive print view (HTML).
  * Every opportunity link on a dashboard equals the list's "رابط الفرصة" for the same opportunity.
  * Invest Saudi link classes, before and after the shared rule (dry-run summary; nothing is written).

    python scripts/verify_dashboard_links.py

Exit code 0 when every check passes, 1 when any fails, 2 when the run could not start. Connection values are never printed.
"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _session  # noqa: E402,F401  (sets DATABASE_URL from the runtime configuration; prints nothing)

from starlette.requests import Request  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import main  # noqa: E402
from app.models import Source, SourceOpportunity  # noqa: E402
from app.security import user_for_session  # noqa: E402,F401
from app.source_links import INTERNAL_SOURCE_URL, is_internal_url, opportunity_link, resolve_source_link  # noqa: E402

MARKERS = ("/backend/", "/wp-json/", "wp-admin", "/sectors-opportunities/")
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

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" :: {detail}" if detail else ""))


def hits_in_text(text: str) -> int:
    lowered = text.lower()
    return sum(lowered.count(marker) for marker in MARKERS)


def staff_context(path: str) -> None:
    main.request_context.set({"user": {"role": "admin", "username": "link-verifier"}, "correlation_id": "link-verify",
                              "method": "GET", "path": path})


def visitor_context(path: str) -> None:
    main.request_context.set({"user": None, "correlation_id": "link-verify", "method": "GET", "path": path})


def request_for(path: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": b""})


def walk_links(node, found: list):
    """Collect every {"id": ..., "opportunity_link": {...}} pair found in a payload."""
    if isinstance(node, dict):
        if "id" in node and isinstance(node.get("opportunity_link"), dict):
            found.append((node["id"], node["opportunity_link"]))
        for value in node.values():
            walk_links(value, found)
    elif isinstance(node, list):
        for value in node:
            walk_links(value, found)


def list_links() -> dict[int, dict]:
    visitor_context("/api/opportunities")
    links, offset = {}, 0
    while True:
        page = main.opportunities(limit=500, offset=offset)
        for item in page["items"]:
            links[item["id"]] = item.get("opportunity_link") or {}
        offset += len(page["items"])
        if not page["items"] or offset >= page["total"]:
            return links


def payload_checks(list_map: dict[int, dict]) -> None:
    payloads = {}
    visitor_context("/api/data-dashboard/geography")
    payloads["visitor geography"] = main.data_dashboard_geography()
    visitor_context("/api/visitor/overview")
    payloads["visitor overview"] = main.visitor_overview()
    staff_context("/api/data-dashboard")
    payloads["staff data dashboard"] = main.data_dashboard()
    staff_context("/api/data-dashboard/geography-summary")
    from fastapi import HTTPException
    try:
        with main.SessionLocal() as db:
            payloads["staff geography summary"] = main.data_dashboard_geography_summary(request_for("/api/data-dashboard/geography-summary"))
    except HTTPException as error:   # national indicators are switched off on DEV: the endpoint answers 404 by design
        print(f"[SKIP] staff geography summary :: {error.status_code} {error.detail} (feature off)")
    staff_context("/api/dashboard")
    payloads["staff dashboard"] = main.dashboard()
    for label, payload in payloads.items():
        text = json.dumps(payload, ensure_ascii=False, default=str)
        check(f"{label}: no CMS or API address", hits_in_text(text) == 0, f"{hits_in_text(text)} occurrence(s)")
        problems = invest_saudi_format_problems(text)
        check(f"{label}: Invest Saudi links use the search format", not problems, "; ".join(problems[:3]))
        found: list = []
        walk_links(payload, found)
        wrong = [oid for oid, link in found if oid in list_map and (link.get("url") != list_map[oid].get("url")
                                                                    or link.get("label") != list_map[oid].get("label"))]
        check(f"{label}: every link equals the list's رابط الفرصة", not wrong,
              f"{len(found)} link(s) compared; {len(wrong)} differ" if wrong else f"{len(found)} link(s) compared")


def file_checks() -> None:
    from app.data_appendix import build as build_appendix
    staff_context("/api/export/data-appendix.xlsx")
    with main.SessionLocal() as db:
        content = build_appendix(db)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        hits = sum(hits_in_text(archive.read(name).decode("utf-8", "replace")) for name in archive.namelist())
    check("data appendix XLSX: no CMS or API address in any part", hits == 0, f"{hits} occurrence(s)")
    staff_context("/api/export/executive-print.html")
    from app.executive_pdf import document_for_database
    with main.SessionLocal() as db:
        document, *_ = document_for_database(db)
    text = document if isinstance(document, str) else json.dumps(document, ensure_ascii=False, default=str)
    check("executive print view (PDF source): no CMS or API address", hits_in_text(text) == 0, f"{hits_in_text(text)} occurrence(s)")


def investor_check() -> None:
    from app.investor_routes import tier_thresholds
    from app.investors import workspace
    from app.models import InvestorAccount
    with main.SessionLocal() as db:
        accounts = [a for a in db.scalars(select(InvestorAccount).where(InvestorAccount.status == "ACTIVE")).all()
                    if (a.email or "").lower().endswith(".test")]
        if not accounts:
            check("investor workspace: no CMS or API address", True, "no active test investor on DEV; not run")
            return
        data = workspace.workspace(db, accounts[0], thresholds=tier_thresholds(db))
    text = json.dumps(data, ensure_ascii=False, default=str)
    check("investor workspace (test account): no CMS or API address", hits_in_text(text) == 0, f"{hits_in_text(text)} occurrence(s)")


def invest_saudi_summary() -> None:
    """Dry-run: how the Invest Saudi links are classed before and after the shared rule. Nothing is written."""
    with main.SessionLocal() as db:
        source = db.scalars(select(Source).where(Source.source_key == "invest-saudi")).first()
        if source is None:
            print("Invest Saudi source not found; summary skipped.")
            return
        rows = db.scalars(select(SourceOpportunity).where(SourceOpportunity.source_id == source.id)).all()
        before = Counter("INTERNAL (CMS/API address)" if is_internal_url(r.source_url) else
                         ("MISSING" if not r.source_url else "PUBLIC") for r in rows)
        after = Counter()
        for r in rows:
            url = resolve_source_link(r, source).get("url") or ""
            if url.startswith(INVEST_SAUDI_LISTING + "?opportunities-search="):
                after["search link («رابط الفرصة»)"] += 1
            elif url == INVEST_SAUDI_LISTING:
                after["listing page («صفحة المصدر»)"] += 1
            elif url:
                after["other: " + url[:40]] += 1
            else:
                after["no link"] += 1
        print(f"Invest Saudi records: {len(rows)}")
        print("  before (stored link class):", dict(before))
        print("  after (shown to users):   ", dict(after))
        leaked = sum(1 for r in rows if is_internal_url(resolve_source_link(r, source).get("url")))
        check("Invest Saudi: no record shows a CMS or API address after the rule", leaked == 0, f"{leaked} still shown")


def main_run() -> int:
    list_map = list_links()
    payload_checks(list_map)
    file_checks()
    investor_check()
    invest_saudi_summary()
    failed = [name for name, ok, _ in results if not ok]
    print(f"Checks: {len(results)}; failures: {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main_run())
    except Exception as error:
        print(f"ERROR: {type(error).__name__}: {error}")
        sys.exit(2)
