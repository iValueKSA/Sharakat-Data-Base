"""Read-only check: the XLSX and CSV opportunity exports against the opportunities list, field by field.

It calls the SAME endpoint functions the app serves (export_xlsx, export_csv, opportunities) in-process, as an
analyst, with the same filter parameters. Nothing is written to the database: it only reads, and the export files
it builds are removed again. Connection values are never printed.

    python scripts/verify_opportunity_export.py                 # report in the temp folder
    python scripts/verify_opportunity_export.py --report C:/path/report.xlsx

Exit code 0 when every check passes, 1 when any check fails, 2 when the run could not start.
The mismatch report is an XLSX file with a "summary" sheet (one row per check) and a "mismatches" sheet (one row
per mismatched cell: case, opportunity id, reference, column, export value, platform value).
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import datetime as dt
import io
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _session  # noqa: E402,F401  (sets DATABASE_URL from the runtime configuration; prints nothing)

from openpyxl import Workbook, load_workbook  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import main  # noqa: E402
from app.excel_export import HEADERS  # noqa: E402
from app.source_links import export_link_text  # noqa: E402
from app.models import GeographicReferenceUnit, Opportunity, SourceOpportunity  # noqa: E402
from app.standardization import canonical_identity  # noqa: E402
from app.status_filter import ADMIN_ONLY_GROUPS  # noqa: E402

SHEET = "الفرص الاستثمارية"
HEADER_ROW = 6
FIRST_DATA_ROW = 7
EMPTY_MESSAGE = "لا توجد فرص مطابقة لعوامل التصفية المحددة."
TRIGGERS = ("=", "+", "-", "@")
MOJIBAKE = re.compile(r"[\u00C0-\u00FF][\u0080-\u00BF]|\uFFFD")
ARABIC = re.compile(r"[\u0600-\u06FF]")
NUMERIC_COLUMNS = {"المساحة (م²)", "القيمة الاستثمارية", "عدد المصادر", "عدد الفرص"}
DATE_COLUMNS = {"تاريخ النشر", "آخر موعد للتقديم"}
PRICE_HEADER = "سعر الكراسة (ريال)"  # booklet price: amount in SAR, or the list label (مجانية / بمقابل / لا تتطلب كراسة / غير محدد)
UNKNOWN_DURATION = "غير واضح المدة"

CSV_HEADERS_EXPECTED = list(HEADERS)
INVEST_SAUDI_SEARCH = "https://investsaudi.sa/investment-opportunities"
INTERNAL_MARKERS = ("/backend/", "/wp-json/", "wp-admin", "/sectors-opportunities/")   # never shown anywhere (owner rule, 2026-12-17)
SOURCE_PAGE_PREFIX = "صفحة المصدر: "


# ---------------------------------------------------------------- platform side (the list API)

def set_staff_context(method: str = "GET", path: str = "/api/opportunities") -> None:
    """An analyst request for the endpoint being called. The permission check reads the method and path (the same
    values the middleware sets for a real request), so the analyst's real permissions decide the access."""
    main.request_context.set({"user": {"role": "analyst", "username": "export-verifier"},
                              "correlation_id": "export-verify", "method": method, "path": path})


def list_all(params: dict) -> tuple[int, list[dict]]:
    items: list[dict] = []
    offset = 0
    total = 0
    while True:
        page = main.opportunities(**params, limit=500, offset=offset)
        total = page["total"]
        items.extend(page["items"])
        offset += len(page["items"])
        if not page["items"] or offset >= total:
            break
    return total, items


# ---------------------------------------------------------------- export side (the same endpoints)

def read_xlsx(params: dict) -> dict:
    set_staff_context("GET", "/api/export.xlsx")
    response = main.export_xlsx(**params)
    try:
        workbook = load_workbook(response.path, data_only=True)
        sheet = workbook[SHEET]
        header = [sheet.cell(HEADER_ROW, c).value for c in range(1, len(HEADERS) + 1)]
        rows = []
        for r in range(FIRST_DATA_ROW, sheet.max_row + 1):
            cells = [sheet.cell(r, c) for c in range(1, len(HEADERS) + 1)]
            if all(cell.value is None for cell in cells) or cells[0].value == EMPTY_MESSAGE:
                continue
            link_targets = {header[i]: (cells[i].hyperlink.target if cells[i].hyperlink else None) for i in range(len(HEADERS))}
            rows.append({"row": r, "cells": {header[i]: cells[i] for i in range(len(HEADERS))}, "link_targets": link_targets})
        # Whole-file scan: every XML part of the workbook (cells, hyperlinks, relationships, comments).
        import zipfile
        with zipfile.ZipFile(response.path) as archive:
            internal_hits = sum(archive.read(name).decode("utf-8", "replace").lower().count(marker)
                                for name in archive.namelist() for marker in INTERNAL_MARKERS)
        meta = {"rtl": bool(sheet.sheet_view.rightToLeft), "header": header, "internal_hits": internal_hits,
                "count_cell": sheet.cell(4, 9).value,
                "widths": {k: v.width for k, v in sheet.column_dimensions.items()}}
        workbook.close()
        return {"rows": rows, "meta": meta}
    finally:
        response.cleanup_export_file()


def read_csv(params: dict) -> dict:
    set_staff_context("GET", "/api/export.csv")
    response = main.export_csv(**params)
    iterator = response.body_iterator

    async def collect() -> str:
        return "".join([chunk async for chunk in iterator]) if hasattr(iterator, "__aiter__") else "".join(iterator)

    text = asyncio.run(collect()).lstrip("\ufeff")
    table = list(csv.reader(io.StringIO(text)))
    header = table[0]
    rows = [{"row": i + 2, "cells": dict(zip(header, record))} for i, record in enumerate(table[1:])]
    internal_hits = sum(text.lower().count(marker) for marker in INTERNAL_MARKERS)
    return {"rows": rows, "meta": {"header": header, "internal_hits": internal_hits}}


# ---------------------------------------------------------------- the platform value for every export column

def token(key: str, external_id: str) -> str:
    return external_id if ":" in external_id else f"{key}:{external_id}"


def _booklet_cell(price: dict | None):
    """The list's booklet price as the export shows it: the amount when the source states one, else the label."""
    price = price or {}
    return price.get("amount") if price.get("amount") is not None else price.get("label")


def platform_values(item: dict, master, staff: bool = True) -> dict:
    """Expected export value per column, taken from the list item (and the Master row for two fields the list does not show)."""
    geography = item.get("geography") or {}
    facts = item.get("source_facts") or {}
    sources = item.get("sources") or []
    # "رابط الفرصة" = the shared rule (app/source_links.opportunity_link), printed exactly as the export prints it.
    first_link = export_link_text(item.get("opportunity_link") or {})
    return {
        "اسم الفرصة": item.get("title"),
        "الجهة المالكة": item.get("owner"),
        "القطاع": item.get("sector"),
        "النشاط": item.get("activity"),
        "النشاط الفرعي": item.get("sub_activity"),
        "القطاع الفرعي": item.get("subsector"),
        "نوع الفرصة": item.get("type"),
        "المدينة": item.get("city"),
        "الحي / الموقع": item.get("location"),
        "المواقع التفصيلية": facts.get("locations") or None,
        "مرحلة المشروع": facts.get("stages") or None,
        "نموذج الاستثمار": item.get("investment_model"),
        "المساحة (م²)": item.get("area"),
        "القيمة الاستثمارية": item.get("investment_value"),
        "العملة": item.get("currency"),
        "مدة العقد": item.get("duration_text"),
        "تاريخ النشر": master.publication_date if master is not None else None,
        "آخر موعد للتقديم": item.get("deadline"),
        "الحالة": item.get("status"),
        "الرقم المرجعي الرسمي": item.get("reference"),
        "معرّفات المصدر التقنية": " | ".join(sorted(token(s["key"], s["source_external_id"]) for s in sources
                                                      if s.get("source_external_id"))) if staff else None,
        "المصدر الرئيسي": (main.canonical_value("publication_platform", master.primary_publication_platform)
                           if master is not None and master.primary_publication_platform else None),
        "عدد المصادر": item.get("source_count"),
        "المصادر": " | ".join(s.get("name") for s in sources if s.get("name")) or None,
        "رابط الفرصة": first_link,
        PRICE_HEADER: _booklet_cell(item.get("booklet_price")),
        "نوع الأصل أو الموقع": item.get("asset_facility_type"),
        "الدولة": geography.get("country"),
        "المنطقة": geography.get("region"),
        "المحافظة": geography.get("governorate"),
        "المدينة / الموقع": geography.get("display_location"),
        "الحي": geography.get("district"),
        "حالة الموقع الجغرافي": geography.get("status_ar"),
    }


KIND = {h: "text" for h in HEADERS}
KIND.update({"المساحة (م²)": "num", "القيمة الاستثمارية": "num", "عدد المصادر": "num", PRICE_HEADER: "num",
             "تاريخ النشر": "date", "آخر موعد للتقديم": "date"})


def _text_equal(expected: str, actual) -> bool:
    if actual is None:
        return False
    actual = str(actual)
    if expected == actual:
        return True
    # Spreadsheet-safe escape: a leading quote is added in front of a value that starts with = + - @
    return expected.lstrip(" \t\r\n").startswith(TRIGGERS) and actual == "'" + expected


def cell_matches(column: str, expected, actual, is_xlsx: bool) -> bool:
    if expected in (None, "") and actual in (None, ""):
        return True
    if expected in (None, "") or actual in (None, ""):
        return False
    kind = KIND.get(column, "text")
    if kind == "num" and isinstance(expected, (int, float)):
        try:
            return abs(float(actual) - float(expected)) < 1e-9
        except (TypeError, ValueError):
            return False
    if kind == "date":
        if isinstance(expected, dt.date):
            expected_text = expected.isoformat()
        else:
            expected_text = str(expected)[:10]
        if is_xlsx:
            if isinstance(actual, dt.datetime):
                return actual.date().isoformat() == expected_text
            if isinstance(actual, dt.date):
                return actual.isoformat() == expected_text
            return False
        return str(actual)[:10] == expected_text
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        if isinstance(actual, (int, float)) and not isinstance(actual, bool):
            return float(actual) == float(expected)
        return _text_equal(str(expected), actual)
    return _text_equal(str(expected), actual)


# ---------------------------------------------------------------- checks

class Report:
    def __init__(self) -> None:
        self.checks: list[tuple[str, str, str]] = []  # (case, check, PASS/FAIL/SKIP + detail)
        self.mismatches: list[tuple] = []
        self.failures = 0

    def check(self, case: str, name: str, ok: bool, detail: str = "") -> None:
        status = "PASS" if ok else "FAIL"
        if not ok:
            self.failures += 1
        self.checks.append((case, name, f"{status} {detail}".rstrip()))
        print(f"[{status}] {case} | {name}{(' - ' + detail) if detail else ''}")

    def skip(self, case: str, name: str, why: str) -> None:
        self.checks.append((case, name, f"SKIP {why}"))
        print(f"[SKIP] {case} | {name} - {why}")


def link_checks(report: Report, case: str, label: str, export_rows: list[dict], is_xlsx: bool) -> None:
    """Owner rule (2026-12-17): no cell shows a CMS/API address, and the XLSX hyperlink of the link cell is the same URL."""
    leaks = []
    mismatched = []
    for row in export_rows:
        for column, cell in row["cells"].items():
            text = cell.value if hasattr(cell, "value") else cell
            if isinstance(text, str) and any(marker in text.lower() for marker in INTERNAL_MARKERS):
                leaks.append(f"row {row['row']} {column}")
        if is_xlsx and "رابط الفرصة" in row["cells"]:
            text = row["cells"]["رابط الفرصة"].value
            target = (row.get("link_targets") or {}).get("رابط الفرصة")
            url = str(text or "").split(": ", 1)[1] if str(text or "").startswith(SOURCE_PAGE_PREFIX) else str(text or "")
            if url.startswith("http") and target != url:
                mismatched.append(f"row {row['row']}: cell {url[:60]!r} vs hyperlink {str(target)[:60]!r}")
    # Invest Saudi links are the search on the listing page (owner rule, 2026-12-17) or, without a title, the labelled listing.
    bad_format = []
    for row in export_rows:
        cell = row["cells"].get("رابط الفرصة")
        text = str((cell.value if hasattr(cell, "value") else cell) or "")
        url = text.split(": ", 1)[1] if text.startswith(SOURCE_PAGE_PREFIX) else text
        if "investsaudi.sa" in url and not (url.startswith(INVEST_SAUDI_SEARCH + "?opportunities-search=")
                                            or (text.startswith(SOURCE_PAGE_PREFIX) and url == INVEST_SAUDI_SEARCH)):
            bad_format.append(f"row {row['row']}: {url[:70]}")
    report.check(case, f"{label}: every Invest Saudi link is the search format or the labelled listing page",
                 not bad_format, f"{len(bad_format)} bad: " + "; ".join(bad_format[:3]) if bad_format else "")
    report.check(case, f"{label}: no CMS or API address in any cell", not leaks,
                 f"{len(leaks)} cell(s): " + ", ".join(leaks[:5]) if leaks else "")
    if is_xlsx:
        report.check(case, f"{label}: every link cell is a real hyperlink to the same URL", not mismatched,
                     f"{len(mismatched)} mismatch(es): " + "; ".join(mismatched[:3]) if mismatched else "")


def compare_rows(report: Report, case: str, label: str, export_rows: list[dict], items: list[dict],
                 masters: dict, is_xlsx: bool) -> None:
    link_checks(report, case, label, export_rows, is_xlsx)
    expected_tokens = {}
    for item in items:
        expected_tokens[item["id"]] = {token(s["key"], s["source_external_id"]) for s in item.get("sources", [])
                                       if s.get("source_external_id")}
    token_to_master = {tk: mid for mid, tks in expected_tokens.items() for tk in tks}
    seen = Counter()
    row_sets: list[frozenset] = []
    for row in export_rows:
        raw = row["cells"].get("معرّفات المصدر التقنية")
        raw_text = raw.value if hasattr(raw, "value") else raw
        tks = frozenset(x.strip() for x in str(raw_text or "").split("|") if x.strip())
        row_sets.append(tks)
        for tk in tks:
            seen[tk] += 1
    duplicates = [tk for tk, n in seen.items() if n > 1]
    report.check(case, f"{label}: no opportunity appears twice", not duplicates,
                 f"{len(duplicates)} repeated source ids" if duplicates else "")
    missing_rows = [mid for mid, tks in expected_tokens.items() if not tks or not any(seen.get(tk) for tk in tks)]
    extra = [tk for tk in seen if tk not in token_to_master]
    report.check(case, f"{label}: no missing opportunity", not missing_rows, f"{len(missing_rows)} missing" if missing_rows else "")
    report.check(case, f"{label}: no extra opportunity", not extra, f"{len(extra)} extra source ids" if extra else "")

    column_fail = Counter()
    for row in export_rows:
        raw = row["cells"].get("معرّفات المصدر التقنية")
        raw_text = raw.value if hasattr(raw, "value") else raw
        tks = {x.strip() for x in str(raw_text or "").split("|") if x.strip()}
        mid = token_to_master.get(next(iter(tks)), None) if tks else None
        if mid is None:
            continue
        item = items_by_id[mid]
        master = masters.get(mid)
        expected = platform_values(item, master, staff=True)
        for column in HEADERS:
            if column == "معرّفات المصدر التقنية":
                continue
            cell = row["cells"].get(column)
            actual = cell.value if hasattr(cell, "value") else cell
            exp = expected.get(column)
            if not cell_matches(column, exp, actual, is_xlsx):
                column_fail[column] += 1
                report.mismatches.append((case, label, mid, item.get("reference"), column,
                                          "" if actual is None else str(actual),
                                          "" if exp is None else str(exp)))
    for column in HEADERS:
        if column == "معرّفات المصدر التقنية":
            continue
        report.check(case, f"{label}: column '{column}' equals the platform value", column_fail[column] == 0,
                     f"{column_fail[column]} cell(s) differ" if column_fail[column] else "")


items_by_id: dict[int, dict] = {}


def format_checks(report: Report, case: str, xlsx: dict) -> None:
    hits = xlsx["meta"].get("internal_hits", 0)
    report.check(case, "XLSX file: no CMS or API address anywhere in the file", hits == 0, f"{hits} occurrence(s)" if hits else "")
    meta = xlsx["meta"]
    report.check(case, "XLSX headers are the Arabic export headers in order", meta["header"] == HEADERS)
    report.check(case, "XLSX sheet is right-to-left", meta["rtl"])
    narrow = [k for k, w in meta["widths"].items() if w is not None and w < 10]
    report.check(case, "XLSX column widths readable (>= 10)", not narrow, f"narrow: {narrow}" if narrow else "")
    bad_text, bad_types, bad_dates, text_formula, empty_strings = [], [], [], [], 0
    for row in xlsx["rows"]:
        for column, cell in row["cells"].items():
            value = cell.value
            if isinstance(value, str):
                if MOJIBAKE.search(value):
                    bad_text.append((row["row"], column))
                if value.startswith(TRIGGERS):
                    text_formula.append((row["row"], column))
                if value == "":
                    empty_strings += 1
            if cell.data_type == "f":
                text_formula.append((row["row"], column))
            if column in NUMERIC_COLUMNS and value is not None and not isinstance(value, (int, float)):
                bad_types.append((row["row"], column))
            if column in DATE_COLUMNS and value is not None and not isinstance(value, (dt.date, dt.datetime)):
                bad_dates.append((row["row"], column))
    report.check(case, "XLSX Arabic text intact (no mojibake)", not bad_text, f"{len(bad_text)} cell(s)" if bad_text else "")
    report.check(case, "XLSX numbers stored as numbers", not bad_types, f"{len(bad_types)} text number(s)" if bad_types else "")
    report.check(case, "XLSX dates stored as dates", not bad_dates, f"{len(bad_dates)} text date(s)" if bad_dates else "")
    report.check(case, "XLSX no formula or unescaped = + - @ cell", not text_formula,
                 f"{len(text_formula)} cell(s)" if text_formula else "")
    report.check(case, "XLSX empty values stored as blank (not empty text)", empty_strings == 0,
                 f"{empty_strings} empty-text cell(s)" if empty_strings else "")


def csv_format_checks(report: Report, case: str, csv_data: dict) -> None:
    hits = csv_data["meta"].get("internal_hits", 0)
    report.check(case, "CSV file: no CMS or API address anywhere in the file", hits == 0, f"{hits} occurrence(s)" if hits else "")
    header = csv_data["meta"]["header"]
    # The CSV column order differs from the XLSX (its own contract); the set of headers must match.
    report.check(case, "CSV headers are the same set of Arabic export headers", set(header) == set(HEADERS),
                 f"missing {sorted(set(HEADERS) - set(header))}, extra {sorted(set(header) - set(HEADERS))}"
                 if set(header) != set(HEADERS) else "")
    bad_numbers, unescaped, bad_text = [], [], []
    for row in csv_data["rows"]:
        for column, value in row["cells"].items():
            if column in NUMERIC_COLUMNS and value not in ("", None):
                try:
                    float(value)
                except ValueError:
                    bad_numbers.append((row["row"], column))
            if value and value.startswith(TRIGGERS):
                unescaped.append((row["row"], column))
            if MOJIBAKE.search(value or ""):
                bad_text.append((row["row"], column))
    report.check(case, "CSV numbers plain (parse as numbers)", not bad_numbers, f"{len(bad_numbers)} cell(s)" if bad_numbers else "")
    report.check(case, "CSV no unescaped = + - @ cell", not unescaped, f"{len(unescaped)} cell(s)" if unescaped else "")
    report.check(case, "CSV Arabic text intact (no mojibake)", not bad_text, f"{len(bad_text)} cell(s)" if bad_text else "")


def duration_rule_checks(report: Report, case: str, items: list[dict]) -> None:
    """Owner rule: a temporary rental shows its duration only when the source states it explicitly
    (duration_unit set); otherwise it shows "غير واضح المدة". Investments show months or years, or nothing."""
    rentals = [i for i in items if i.get("type") == "تأجير مؤقت"]
    unstated_wrong = [i["reference"] for i in rentals if i.get("duration_unit") is None
                      and i.get("duration_text") != UNKNOWN_DURATION]
    report.check(case, "duration rule: rental without a stated duration shows 'غير واضح المدة' (list)", not unstated_wrong,
                 f"{len(unstated_wrong)} rental(s) show something else, e.g. {unstated_wrong[:3]}" if unstated_wrong else
                 f"{len(rentals)} rental(s) checked")
    investment_units = Counter(i.get("duration_unit") for i in items if i.get("type") == "استثمار")
    report.check(case, "duration rule: investments show months or years or nothing (list)",
                 set(investment_units) <= {"month", "year", None}, f"units seen: {dict(investment_units)}")


def booklet_price_column_check(report: Report, case: str) -> None:
    report.check(case, "booklet price column present in export (XLSX and CSV)", PRICE_HEADER in HEADERS)


# ---------------------------------------------------------------- run

def discover_cases(all_items: list[dict]) -> list[tuple[str, dict]]:
    cases: list[tuple[str, dict]] = [("no filter", {})]
    cases.append(("type: استثمار", {"opportunity_type": "opportunity_type:investment"}))
    cases.append(("type: تأجير مؤقت", {"opportunity_type": "opportunity_type:temporary_rental"}))
    cases.append(("type: غير محدد", {"opportunity_type": "__none__"}))
    sector_label = next((i["sector"] for i in all_items if i.get("sector") not in (None, "", "غير محدد")), None)
    if sector_label:
        identity = canonical_identity("sector", sector_label)
        if identity:
            cases.append((f"sector: {sector_label}", {"sector": identity["id"]}))
    cases.append(("deadline 2026", {"deadline_after": "2026-01-01", "deadline_before": "2026-12-31"}))
    cases.append(("deadline 2027", {"deadline_after": "2027-01-01", "deadline_before": "2027-12-31"}))
    cities = {i.get("city") for i in all_items if i.get("city") not in (None, "", "غير محدد")}
    return cases, cities


def main_run(report_path: Path | None) -> int:
    set_staff_context()
    total_all, all_items = list_all({})
    cases, cities = discover_cases(all_items)
    with main.SessionLocal() as db:
        town_units = db.scalars(select_town_units()).all()
    town = next((u for u in town_units if u.name_ar in cities), None)
    if town is not None:
        cases.append((f"town: {town.name_ar}", {"city_id": town.external_id}))
    cases.append(("booklet: direct", {"booklet": "direct"}))
    cases.append(("booklet: purchase", {"booklet": "purchase"}))
    for group in sorted(ADMIN_ONLY_GROUPS)[:2]:
        cases.append((f"staff status: {group}", {"status": group}))

    report = Report()
    global items_by_id
    for case_name, params in cases:
        total, items = list_all(params)
        items_by_id = {i["id"]: i for i in items}
        with main.SessionLocal() as db:
            ids = list(items_by_id) or [0]
            masters = {m.id: m for m in db.scalars(select(Opportunity).where(Opportunity.id.in_(ids))).all()}
            news_masters = {r.master_opportunity_id for r in db.scalars(
                select(SourceOpportunity).where(SourceOpportunity.master_opportunity_id.in_(ids))).all()
                if (r.standardized_data_json or {}).get("record_class") == "NEWS_ARTICLE"}
        xlsx = read_xlsx(params)
        csv_data = read_csv(params)
        report.check(case_name, "row count: XLSX = list total", len(xlsx["rows"]) == total,
                     f"XLSX {len(xlsx['rows'])} / list {total}")
        report.check(case_name, "row count: CSV = list total", len(csv_data["rows"]) == total,
                     f"CSV {len(csv_data['rows'])} / list {total}")
        report.check(case_name, "count cell: XLSX meta count = list total", xlsx["meta"]["count_cell"] == total,
                     f"meta {xlsx['meta']['count_cell']} / list {total}")
        report.check(case_name, "no NCP news record in the list", not news_masters,
                     f"{len(news_masters)} master(s) linked to a news record" if news_masters else "")
        compare_rows(report, case_name, "XLSX", xlsx["rows"], items, masters, is_xlsx=True)
        compare_rows(report, case_name, "CSV", csv_data["rows"], items, masters, is_xlsx=False)
        if case_name == "no filter":
            format_checks(report, case_name, xlsx)
            csv_format_checks(report, case_name, csv_data)
            duration_rule_checks(report, case_name, items)
            booklet_price_column_check(report, case_name)
    write_report(report, report_path)
    print(f"\nChecks: {len(report.checks)}; failures: {report.failures}; mismatched cells: {len(report.mismatches)}")
    return 0 if report.failures == 0 else 1


def select_town_units():
    return select(GeographicReferenceUnit).where(GeographicReferenceUnit.level == "city")


def write_report(report: Report, path: Path | None) -> None:
    out = path or Path(tempfile.gettempdir()) / f"rasd_audit_export_verify_{dt.datetime.now():%Y%m%d_%H%M%S}.xlsx"
    book = Workbook()
    summary = book.active
    summary.title = "summary"
    summary.append(["case", "check", "result"])
    for case, name, result in report.checks:
        summary.append([case, name, result])
    mismatches = book.create_sheet("mismatches")
    mismatches.append(["case", "source", "opportunity id", "reference", "column", "export value", "platform value"])
    for row in report.mismatches:
        mismatches.append(list(row))
    book.save(out)
    print(f"Report: {out}")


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
    raise SystemExit(main_entry())
