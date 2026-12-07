"""Booklet price: derived display attribute (free / paid / unknown), currency rule, wording, filter parity."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from decimal import Decimal

from app import booklet_price as bp
from app import main, security
from app.booklet_price import FREE, NO_BOOKLET, PAID, UNKNOWN
from tests.test_booklet_coverage import add_record, db, first_page_phrase_found  # noqa: F401  (fixtures and helper)


def _furas(value):
    return {"feature": {"RFPPRICE": value}}


# ---------------------------------------------------------------- derivation (pure)

@pytest.mark.parametrize("value, expected", [
    (0, FREE), ("0", FREE), ("0.00", FREE),
    (10, PAID), ("1500", PAID), (20000, PAID), ("10.5", PAID),
    ("0.10", UNKNOWN), (9.99, UNKNOWN), (0.003, UNKNOWN),   # placeholders below the plausible minimum
    (None, UNKNOWN), ("", UNKNOWN), ("abc", UNKNOWN), (True, UNKNOWN), (-5, UNKNOWN),
])
def test_price_class_from_the_furas_field(value, expected):
    assert bp.derive_price("furas", [_furas(value)])["class"] == expected


def test_no_price_field_at_all_is_unknown():
    assert bp.derive_price("furas", [{"attributes": {"OBJECTID": 1}}]) == {"class": UNKNOWN, "amount": None}


def test_conflicting_classes_across_records_are_unknown_not_free_or_paid():
    assert bp.derive_price("furas", [_furas(0), _furas(1500)])["class"] == UNKNOWN


def test_same_class_with_different_amounts_keeps_the_class_and_hides_the_amount():
    result = bp.derive_price("furas", [_furas(500), _furas(1000)])
    assert result["class"] == PAID and result["amount"] is None


def test_only_furas_publishes_a_price():
    assert bp.derive_price("zatca-elan", [_furas(0)]) == {"class": UNKNOWN, "amount": None}


# ---------------------------------------------------------------- currency rule and wording

def test_furas_currency_is_sar_by_owner_confirmation_and_the_amount_is_shown():
    assert bp.currency_for("furas") == "SAR"
    paid = bp.public_price(bp.derive_price("furas", [_furas(1500)]), currency=bp.currency_for("furas"))
    assert paid["class"] == PAID and paid["amount"] == 1500.0 and paid["display"] == "قيمة الكراسة: 1,500 ريال"


def test_temp_rental_records_are_no_booklet_and_carry_the_rent_only(db):
    temp = add_record(db, "PR-TEMP", raw={"attributes": {"OPPORTUNITYTYPE": "TemporaryRental", "RFPPRICE": "0.10"}})[1]
    with db() as session:
        price = bp.price_by_master(session, [temp])[temp]
    assert price["class"] == NO_BOOKLET and price["amount"] is None and price["rent"] == Decimal("0.10")
    assert bp.public_price_for(price)["display"] == "لا تتطلب كراسة"
    assert bp.public_price_for(price).get("official_page_url") is None  # no booklet link for a rental


def test_amount_is_shown_only_with_a_verified_currency():
    price = {"class": PAID, "amount": 1500, "source_key": "furas"}
    shown = bp.public_price(price, currency="SAR")
    assert shown["display"] == "قيمة الكراسة: 1,500 ريال" and shown["amount"] == 1500.0 and shown["currency"] == "SAR"
    assert bp.public_price(price, currency=None)["amount"] is None
    assert bp.public_price(price, currency="USD")["amount"] is None


def test_decimal_amounts_keep_two_places_and_free_has_no_amount():
    assert bp.public_price({"class": PAID, "amount": 1000.5}, currency="SAR")["display"] == "قيمة الكراسة: 1,000.50 ريال"
    free = bp.public_price({"class": FREE, "amount": 0}, currency="SAR")
    assert free["display"] == "الكراسة مجانية" and free["amount"] is None


def test_unknown_price_shows_nothing_and_paid_carries_the_purchase_note():
    assert bp.public_price({"class": UNKNOWN, "amount": None}, currency="SAR") is None
    assert bp.public_price(None, currency="SAR") is None
    assert bp.public_price({"class": PAID, "amount": 1}, currency=None)["note"] == bp.PAID_NOTE_AR
    assert bp.public_price({"class": FREE, "amount": 0}, currency=None)["note"] is None


def test_label_mapping_for_the_four_price_options():
    assert bp.PRICE_CLASS_LABELS_AR == {FREE: "مجانية", PAID: "بمقابل", NO_BOOKLET: "لا تتطلب كراسة", UNKNOWN: "غير معروفة"}


def test_excel_cell_text_is_amount_free_label_or_empty(monkeypatch):
    assert bp.excel_price_text({"class": FREE, "amount": 0, "source_key": "furas"}) == "مجانية"
    assert bp.excel_price_text({"class": PAID, "amount": 1500, "source_key": "furas"}) == "1,500 ريال"
    assert bp.excel_price_text({"class": UNKNOWN, "amount": None, "source_key": "furas"}) == ""
    assert bp.excel_price_text(None) == ""
    monkeypatch.setattr(bp, "FURAS_PRICE_CURRENCY", None)
    assert bp.excel_price_text({"class": PAID, "amount": 1500, "source_key": "furas"}) == "بمقابل"


# ---------------------------------------------------------------- API: counts = list totals, role parity

@pytest.fixture
def priced(db, monkeypatch):
    monkeypatch.setattr(main, "SessionLocal", db)
    monkeypatch.setattr(security, "SessionLocal", db)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    ids = {
        "free": add_record(db, "PR-FREE", raw=_furas(0))[1],
        "paid": add_record(db, "PR-PAID", raw=_furas(1500))[1],
        "paid_other": add_record(db, "PR-PAID2", raw=_furas(500))[1],
        "placeholder": add_record(db, "PR-PLACEHOLDER", raw=_furas("0.10"))[1],
        "no_field": add_record(db, "PR-NONE", raw={"attributes": {"OBJECTID": 9}})[1],
        "temp": add_record(db, "PR-TEMP2", raw={"attributes": {"OPPORTUNITYTYPE": "TemporaryRental", "RFPPRICE": "0.10"}})[1],
    }
    client = TestClient(main.app)
    try:
        yield client, ids
    finally:
        client.close()


def _as_role(monkeypatch, role):
    identity = None if role is None else {"id": 1, "role": role}
    monkeypatch.setattr(main, "user_for_session", lambda token: identity)


@pytest.mark.parametrize("role", [None, "viewer", "admin"])
def test_each_price_option_count_equals_its_list_total(priced, monkeypatch, role):
    client, ids = priced
    _as_role(monkeypatch, role)
    counts = client.get("/api/filters").json()["option_counts"]["prices"]
    expected = {"free": {ids["free"]}, "paid": {ids["paid"], ids["paid_other"]}, "no_booklet": {ids["temp"]},
                "unknown": {ids["placeholder"], ids["no_field"]}}
    for option, members in expected.items():
        body = client.get(f"/api/opportunities?price_class={option}&limit=50").json()
        assert body["total"] == counts[option] == len(members), option
        assert {item["id"] for item in body["items"]} == members, option
    assert client.get("/api/opportunities?limit=50").json()["total"] == sum(counts.values()) == 6


def test_list_items_carry_the_public_price_projection_only(priced):
    client, ids = priced
    items = {item["id"]: item for item in client.get("/api/opportunities?limit=50").json()["items"]}
    assert items[ids["free"]]["booklet_price"]["display"] == "الكراسة مجانية"
    assert items[ids["paid"]]["booklet_price"]["display"] == "قيمة الكراسة: 1,500 ريال"
    assert items[ids["paid"]]["booklet_price"]["amount"] == 1500.0          # Furas currency is SAR
    assert items[ids["no_field"]]["booklet_price"] is None                 # unknown: nothing shown
    assert items[ids["temp"]]["booklet_price"]["display"] == "لا تتطلب كراسة"
    assert items[ids["temp"]]["rent_per_m2"]["display"] == "سعر المتر: 0.1 ريال (حسب منصة فرص)"
    assert items[ids["temp"]]["rent_per_m2"]["unit_stated"] is False
    assert items[ids["placeholder"]]["booklet_price"] is None
    allowed = {"class", "label", "amount", "currency", "display", "note", "official_page_url"}
    assert set(items[ids["paid"]]["booklet_price"]) <= allowed            # no raw source values, no file links


def test_detail_points_to_the_official_source_page_and_hosts_no_file(priced):
    client, ids = priced
    detail = client.get(f"/api/opportunities/{ids['paid']}").json()
    price = detail["booklet_price"]
    assert price["class"] == PAID and price["official_page_url"].startswith("https://furas.momah.gov.sa/")
    assert "file_url" not in price and "url" not in price


def test_unknown_price_option_is_rejected(priced):
    client, _ids = priced
    assert client.get("/api/opportunities?price_class=bogus").status_code == 422


def test_price_filter_composes_with_the_booklet_filter(priced):
    client, ids = priced
    body = client.get("/api/opportunities?price_class=paid&booklet=any").json()
    assert body["total"] == 0  # no approved booklet documents in this fixture; the two filters intersect, never widen


def test_frontend_wires_the_price_filter_into_state_chips_reset_and_cards():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (root / "index.html").read_text(encoding="utf-8")
    js = (root / "app.js").read_text(encoding="utf-8")
    geo = (root / "geo-map.js").read_text(encoding="utf-8")
    assert 'id="priceFilter"' in html
    for label in ("قيمة الكراسة: مجانية", "قيمة الكراسة: بمقابل", "قيمة الكراسة: غير معروفة"):
        assert label in html
    assert 'كراسة منشورة: الكل' in html  # the existing booklet filter is labelled apart from the price filter
    assert 'price_class: $("priceFilter").value' in js           # request
    assert '["price_class","priceFilter"]' in js                  # URL state
    assert 'params.get("price_class")' in js                      # restore from a shared link
    assert '"priceFilter","ownerFilter"' in js                    # chips and reset
    assert 'apply("priceFilter", value => counts.prices?.[value], { keepZero: true })' in js  # zero options stay listed
    assert 'value="no_booklet"' in html and "لا تتطلب كراسة (تأجير مؤقت)" in html
    assert "rentMarkup(item.rent_per_m2)" in js and "rentLine" in geo
    assert "opportunityPriceMarkup(item.booklet_price)" in js     # list card
    assert "bookletPriceBlock(item.booklet_price, item.rent_per_m2)" in js          # detail
    assert "priceLine" in geo and "data.booklet_price" in geo     # map card


def test_appendix_opportunity_sheet_has_the_price_column_with_free_paid_and_blank(priced, db):
    from io import BytesIO
    from openpyxl import load_workbook
    from app.data_appendix import build
    with db() as session:
        content = build(session)
    sheet = load_workbook(BytesIO(content))["الفرص"]
    headers = [cell.value for cell in sheet[3]]
    column = headers.index("قيمة الكراسة") + 1
    values = [sheet.cell(row=row, column=column).value for row in range(4, sheet.max_row + 1)]
    assert values.count("مجانية") == 1          # the free Master
    assert sorted(v for v in values if v and v not in ("مجانية", "لا تتطلب كراسة")) == ["1,500 ريال", "500 ريال"]  # the paid Masters
    assert values.count("لا تتطلب كراسة") == 1
    assert sum(1 for value in values if value in (None, "")) == 2   # placeholder and no-evidence: blank


def test_rent_wording_uses_the_fallback_unit_and_is_kept_apart_from_the_booklet_price():
    assert bp.rent_display(Decimal("0.10"), currency="SAR") == "سعر المتر: 0.1 ريال (حسب منصة فرص)"
    assert bp.rent_display(Decimal("2.5"), currency="SAR") == "سعر المتر: 2.5 ريال (حسب منصة فرص)"
    assert bp.rent_display(Decimal("500"), currency="SAR") == "سعر المتر: 500 ريال (حسب منصة فرص)"


def test_rent_is_none_when_the_records_disagree():
    assert bp.derive_rent([{"attributes": {"RFPPRICE": "0.1"}}, {"attributes": {"RFPPRICE": "2.5"}}]) is None


def test_the_rent_shows_no_purchase_wording_and_no_booklet_amount():
    rent = bp.public_rent_for({"rent": Decimal("0.1"), "source_key": "furas"})
    assert rent["unit_stated"] is False and "شراء" not in rent["display"] and "قيمة الكراسة" not in rent["display"]
