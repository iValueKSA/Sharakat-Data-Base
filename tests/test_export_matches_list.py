"""The XLSX and CSV opportunity exports match the opportunities list: same rows, same cell values, same rules.

Seeds a temporary SQLite database, then compares /api/export.xlsx and /api/export.csv with /api/opportunities for the
same filters. Also pins the spreadsheet-safety and cell-type rules. Nothing touches a real database.
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.booklet_price import FREE, NO_BOOKLET, PAID, UNKNOWN, public_price_for
from app.excel_export import HEADERS, export_booklet_price
from app.models import Base, Opportunity, User

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
SHEET = "الفرص الاستثمارية"


def _seed(factory):
    common = dict(primary_publication_platform="fixture", location_confidence_score=0.9,
                  location_detection_method="fixture", location_evidence="fixture", data_quality_score=0.8,
                  manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW,
                  created_at=NOW, updated_at=NOW, currency="SAR")
    with factory() as db:
        investment = Opportunity(canonical_id="E-1", title_ar="مستودع صناعي أول", normalized_title="مستودع صناعي اول",
                                 opportunity_type="استثمار", sector="صناعي", status="متاحة", land_area_sqm=1250.5,
                                 investment_value=1250000.5, submission_deadline="2027-03-31", reference_number="REF-1",
                                 sub_activity=None, **common)
        # A value that Excel would read as a formula: must be escaped in both exports.
        rental = Opportunity(canonical_id="E-2", title_ar="=SUM(A1:A2) تأجير", normalized_title="sum تاجير",
                             opportunity_type="تأجير مؤقت", sector="تجاري", status="متاحة", land_area_sqm=120,
                             submission_deadline="2027-06-30", reference_number="REF-2", **common)
        unknown = Opportunity(canonical_id="E-3", title_ar="فرصة غير محددة النوع", normalized_title="غير محددة النوع",
                              opportunity_type=None, sector="تجاري", status="منتهية", reference_number="REF-3", **common)
        db.add_all([investment, rental, unknown])
        db.flush()
        # A merged duplicate must never appear in either export or in the list.
        db.add(Opportunity(canonical_id="E-4", title_ar="مكرر مدمج", normalized_title="مكرر مدمج",
                           opportunity_type="استثمار", sector="صناعي", status="متاحة", merged_into_id=investment.id,
                           **common))
        db.commit()


def _staff_cookies(factory):
    with factory.begin() as db:
        user = User(email="analyst@example.test", display_name="analyst", role="analyst", password_hash="fixture",
                    is_active=True, created_at=NOW)
        db.add(user)
        db.flush()
        return {security.SESSION_COOKIE: security.new_session(db, user)}


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    _seed(factory)
    return _StaffClient(TestClient(main.app), _staff_cookies(factory))


class _StaffClient:
    """Sends the analyst session cookie with every request, as a signed-in browser does."""

    def __init__(self, inner, cookies):
        self.inner = inner
        self.cookies = cookies

    def get(self, url, **kwargs):
        return self.inner.get(url, cookies=self.cookies, **kwargs)


def _list_items(client, params):
    response = client.get("/api/opportunities", params={**params, "limit": 500})
    assert response.status_code == 200
    body = response.json()
    return body["total"], {item["title"]: item for item in body["items"]}


def _xlsx_rows(client, params):
    response = client.get("/api/export.xlsx", params=params)
    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.content), read_only=False)[SHEET]
    header = [sheet.cell(6, c).value for c in range(1, len(HEADERS) + 1)]
    rows = []
    for r in range(7, sheet.max_row + 1):
        values = [sheet.cell(r, c) for c in range(1, len(HEADERS) + 1)]
        if values[0].value is None or values[0].value.startswith("لا توجد"):
            continue
        rows.append({header[i]: values[i] for i in range(len(HEADERS))})
    return rows


def _csv_rows(client, params):
    response = client.get("/api/export.csv", params=params)
    assert response.status_code == 200
    table = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    return table


def _escaped(title: str) -> str:
    """The spreadsheet-safety rule: a value starting with = + - @ gets one leading quote."""
    return "'" + title if title.startswith(("=", "+", "-", "@")) else title


# The list fields that each export column must equal. Left: export column; right: list item key.
COLUMN_TO_LIST = {
    "الجهة المالكة": "owner",
    "القطاع": "sector",
    "النشاط": "activity",
    "نوع الفرصة": "type",
    "المدينة": "city",
    "الحي / الموقع": "location",
    "نموذج الاستثمار": "investment_model",
    "القيمة الاستثمارية": "investment_value",
    "العملة": "currency",
    "مدة العقد": "duration_text",
    "الحالة": "status",
    "الرقم المرجعي الرسمي": "reference",
    "عدد المصادر": "source_count",
}

FILTER_CASES = [
    {},
    {"opportunity_type": "opportunity_type:investment"},
    {"opportunity_type": "__none__"},
    {"status": "منتهية"},
    {"deadline_after": "2027-01-01", "deadline_before": "2027-12-31"},
]


@pytest.mark.parametrize("params", FILTER_CASES, ids=["no-filter", "investment", "unspecified-type", "staff-status", "deadline-2027"])
def test_export_rows_equal_list_rows_for_the_same_filters(client, params):
    total, items = _list_items(client, params)
    xlsx_rows = _xlsx_rows(client, params)
    csv_rows = _csv_rows(client, params)
    assert len(xlsx_rows) == total == len(csv_rows)
    assert {row["اسم الفرصة"].value for row in xlsx_rows} == {_escaped(title) for title in items}
    assert {row["اسم الفرصة"] for row in csv_rows} == {_escaped(title) for title in items}
    for row in xlsx_rows:
        item = items[row["اسم الفرصة"].value.lstrip("'")]
        for column, key in COLUMN_TO_LIST.items():
            expected = item[key]
            actual = row[column].value
            if expected in (None, ""):
                assert actual in (None, ""), (column, actual)
            elif isinstance(expected, (int, float)):
                assert actual == pytest.approx(expected), column
            else:
                assert actual == expected, (column, actual, expected)


def test_merged_duplicate_never_appears(client):
    _, items = _list_items(client, {})
    xlsx_titles = {row["اسم الفرصة"].value for row in _xlsx_rows(client, {})}
    csv_titles = {row["اسم الفرصة"] for row in _csv_rows(client, {})}
    assert "مكرر مدمج" not in items and "مكرر مدمج" not in xlsx_titles and "مكرر مدمج" not in csv_titles


def test_sub_activity_is_blank_when_missing_not_an_invented_label(client):
    rows = _xlsx_rows(client, {})
    investment = next(row for row in rows if row["الرقم المرجعي الرسمي"].value == "REF-1")
    assert investment["النشاط الفرعي"].value in (None, "")
    assert "قيمة مفقودة" not in {cell.value for row in rows for cell in row.values()}


def test_formula_injection_is_escaped_in_both_exports(client):
    xlsx = next(row for row in _xlsx_rows(client, {}) if row["الرقم المرجعي الرسمي"].value == "REF-2")
    title = xlsx["اسم الفرصة"]
    assert title.value == "'=SUM(A1:A2) تأجير"
    assert title.data_type != "f"  # stored as text, never as a live formula
    csv_row = next(row for row in _csv_rows(client, {}) if row["الرقم المرجعي الرسمي"] == "REF-2")
    assert csv_row["اسم الفرصة"] == "'=SUM(A1:A2) تأجير"


def test_numbers_and_dates_are_stored_as_numbers_and_dates(client):
    row = next(row for row in _xlsx_rows(client, {}) if row["الرقم المرجعي الرسمي"].value == "REF-1")
    assert isinstance(row["المساحة (م²)"].value, (int, float))
    assert isinstance(row["القيمة الاستثمارية"].value, (int, float))
    assert isinstance(row["آخر موعد للتقديم"].value, (date, datetime))
    assert row["آخر موعد للتقديم"].value.date().isoformat() == "2027-03-31"
    assert row["آخر موعد للتقديم"].number_format.startswith("dd/mm/yyyy")


def test_csv_numbers_are_plain_and_headers_are_the_export_set(client):
    csv_rows = _csv_rows(client, {})
    assert set(csv_rows[0].keys()) == set(HEADERS)
    investment = next(row for row in csv_rows if row["الرقم المرجعي الرسمي"] == "REF-1")
    assert float(investment["المساحة (م²)"]) == pytest.approx(1250.5)
    assert float(investment["القيمة الاستثمارية"]) == pytest.approx(1250000.5)


def test_temporary_rental_shows_unknown_duration_when_none_is_stated(client):
    """Owner rule: a rental shows its duration only when the source states it; otherwise 'غير واضح المدة'."""
    _, items = _list_items(client, {})
    rental = next(row for row in _xlsx_rows(client, {}) if row["الرقم المرجعي الرسمي"].value == "REF-2")
    assert rental["مدة العقد"].value == "غير واضح المدة"
    assert items["=SUM(A1:A2) تأجير"]["duration_text"] == "غير واضح المدة"
    assert items["=SUM(A1:A2) تأجير"]["duration_unit"] is None


PRICE_HEADER = "سعر الكراسة (ريال)"


def _booklet_expected(item):
    price = item["booklet_price"]
    return price["amount"] if price["amount"] is not None else price["label"]


@pytest.mark.parametrize("params", FILTER_CASES, ids=["no-filter", "investment", "unspecified-type", "staff-status", "deadline-2027"])
def test_booklet_price_cell_equals_the_list_in_xlsx_and_csv(client, params):
    _, items = _list_items(client, params)
    for row in _xlsx_rows(client, params):
        item = items[row["اسم الفرصة"].value.lstrip("'")]
        actual = row[PRICE_HEADER].value
        expected = _booklet_expected(item)
        if isinstance(expected, (int, float)):
            assert actual == pytest.approx(expected)
        else:
            assert actual == expected
    for row in _csv_rows(client, params):
        item = items[row["اسم الفرصة"].lstrip("'")]
        expected = _booklet_expected(item)
        if isinstance(expected, (int, float)):
            assert float(row[PRICE_HEADER]) == pytest.approx(expected)
        else:
            assert row[PRICE_HEADER] == expected


def test_booklet_price_display_rules():
    assert export_booklet_price(public_price_for({"class": FREE, "amount": 0, "source_key": "furas"})) == "مجانية"
    assert export_booklet_price(public_price_for({"class": PAID, "amount": 1500.5, "source_key": "furas"})) == 1500.5
    assert export_booklet_price(public_price_for({"class": PAID, "amount": None, "source_key": "furas"})) == "بمقابل"
    assert export_booklet_price(public_price_for({"class": NO_BOOKLET, "amount": None, "source_key": "furas"})) == "لا تتطلب كراسة"
    assert export_booklet_price(None) == "غير محدد"
    assert export_booklet_price(public_price_for(None)) == "غير محدد"


def test_booklet_column_sits_after_the_source_link_in_both_exports(client):
    assert HEADERS.index(PRICE_HEADER) == HEADERS.index("رابط الفرصة") + 1
    csv_header = list(_csv_rows(client, {})[0].keys())
    assert csv_header.index(PRICE_HEADER) == csv_header.index("رابط الفرصة") + 1


def test_export_rejects_an_invalid_relisted_value(client):
    assert client.get("/api/export.xlsx", params={"relisted": "2"}).status_code == 422
    assert client.get("/api/export.csv", params={"relisted": "2"}).status_code == 422
