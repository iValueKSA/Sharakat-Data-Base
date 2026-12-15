"""Booklet price as a derived display attribute (price and access are separate dimensions).

Price class, from the source's booklet price field only (never from the access channel):
- FREE        : price 0 ("الكراسة مجانية"), whatever the access channel is.
- PAID        : price at or above the plausible minimum ("بمقابل").
- NO_BOOKLET  : Furas temporary rental (TempRental): no booklet purchase exists ("لا تتطلب كراسة").
- UNKNOWN     : no price evidence, or a placeholder below the plausible minimum ("غير معروفة").

Furas RFPPRICE means two different things by opportunity type:
- Investment: the booklet price (SAR, owner confirmed 2026-12-07; the pages show the amount without a unit).
- TempRental: the rent per square metre ("سعر المتر"). Read on the public pages on 2026-12-07 (e.g. 0.1, 0.03,
  2.5): the pages state no unit, and "مدة العقد" shows 0 يوم. So the rent is shown with the fallback wording
  "(حسب منصة فرص)" and kept apart from the booklet price.
- Any other source: no price is derived (no price field is mapped), so nothing is displayed.

This module reads stored source data only. It writes nothing and does not change stored booklet levels.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Iterable



FREE = "FREE"
PAID = "PAID"
NO_BOOKLET = "NO_BOOKLET"
UNKNOWN = "UNKNOWN"
PRICE_CLASSES = (FREE, PAID, NO_BOOKLET, UNKNOWN)
PRICE_CLASS_LABELS_AR = {FREE: "مجانية", PAID: "بمقابل", NO_BOOKLET: "لا تتطلب كراسة", UNKNOWN: "غير محدد"}

FURAS_SOURCE_KEY = "furas"
FURAS_PRICE_FIELD = "RFPPRICE"
FURAS_PRICE_CURRENCY: str | None = "SAR"  # owner confirmed 2026-12-07; Furas pages show the amount without a unit
CURRENCY_WORDS_AR = {"SAR": "ريال"}
FREE_DISPLAY_AR = "الكراسة مجانية"
UNKNOWN_DISPLAY_AR = "قيمة الكراسة: غير محدد"
PAID_DISPLAY_AR = "الكراسة بمقابل"
NO_BOOKLET_DISPLAY_AR = "لا تتطلب كراسة"
PAID_NOTE_AR = "تتطلب المشاركة في المنافسة شراء كراسة الشروط من المنصة الرسمية"
RENT_UNIT_FALLBACK_AR = "(حسب منصة فرص)"


def _walk_values(value: Any, key: str):
    """Every value stored under `key` (case-insensitive), at any depth of the raw record."""
    if isinstance(value, dict):
        for name, item in value.items():
            if name.casefold() == key.casefold():
                yield item
            yield from _walk_values(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_values(item, key)


def classify_amount(amount: Decimal | None) -> str:
    """Owner decision 2026-12-08, for the booklet price of a Furas Investment record:

    - an amount above zero is the booklet price, and it is shown in riyals;
    - an amount that is present and exactly zero is a free booklet;
    - no amount at all is "غير محدد" — never "مجانية", because an absent field is not evidence of a free booklet.

    (The per-square-metre rents of a temporary rental never reach this function: price_by_master separates them.)
    """
    if amount is None:
        return UNKNOWN
    if amount == 0:
        return FREE
    return PAID


def _amount(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _field_amounts(raw_records: Iterable[Any]) -> list[Decimal]:
    amounts = []
    for raw in raw_records:
        for value in _walk_values(raw if isinstance(raw, (dict, list)) else {}, FURAS_PRICE_FIELD):
            amount = _amount(value)
            if amount is not None:
                amounts.append(amount)
    return amounts


def derive_price(source_key: str, raw_records: Iterable[Any]) -> dict:
    """Booklet price class and amount for one Master, from its (non-TempRental) source records.

    Conflicting values (different classes) are UNKNOWN: a disputed price is not shown as free or paid.
    """
    if source_key != FURAS_SOURCE_KEY:
        return {"class": UNKNOWN, "amount": None}
    amounts = _field_amounts(raw_records)
    if not amounts:
        return {"class": UNKNOWN, "amount": None}
    classes = {classify_amount(amount) for amount in amounts}
    if len(classes) != 1:
        return {"class": UNKNOWN, "amount": None}
    price_class = classes.pop()
    # Same class but different amounts (e.g. 500 and 1000): the class is kept, the amount is not shown.
    amount = amounts[0] if len(set(amounts)) == 1 and price_class != UNKNOWN else None
    return {"class": price_class, "amount": amount}


def derive_rent(raw_records: Iterable[Any]) -> Decimal | None:
    """Rent per square metre of a TempRental Master (its RFPPRICE); None when the values disagree."""
    amounts = _field_amounts(raw_records)
    if not amounts or len(set(amounts)) != 1:
        return None
    return amounts[0]


def public_price(price: dict | None, *, currency: str | None) -> dict | None:
    """Public booklet projection: class, the verified amount (only with a verified currency), and the display line.

    Returns None when there is no price evidence, so the UI shows nothing.
    """
    if not price or price.get("class") is None:
        return None
    price_class = price["class"]
    amount = price.get("amount")
    shown_amount = None
    display = {FREE: FREE_DISPLAY_AR, PAID: PAID_DISPLAY_AR, NO_BOOKLET: NO_BOOKLET_DISPLAY_AR,
               UNKNOWN: UNKNOWN_DISPLAY_AR}[price_class]
    if price_class == PAID and amount is not None and currency in CURRENCY_WORDS_AR:
        shown_amount = float(amount)
        display = f"قيمة الكراسة: {int(amount):,} {CURRENCY_WORDS_AR[currency]}" if amount == int(amount) else \
            f"قيمة الكراسة: {amount:,.2f} {CURRENCY_WORDS_AR[currency]}"
    return {"class": price_class, "label": PRICE_CLASS_LABELS_AR[price_class], "amount": shown_amount,
            "currency": currency if shown_amount is not None else None, "display": display,
            "note": PAID_NOTE_AR if price_class == PAID else None}


def rent_display(amount: Decimal | None, *, currency: str | None) -> str | None:
    """Rent per square metre wording. The unit is not stated on the source, so the fallback is always used."""
    if amount is None:
        return None
    number = format(Decimal(amount).normalize(), "f")
    words = CURRENCY_WORDS_AR.get(currency or "", "")
    return " ".join(part for part in (f"سعر المتر: {number}", words, RENT_UNIT_FALLBACK_AR) if part)


def currency_for(source_key: str) -> str | None:
    return FURAS_PRICE_CURRENCY if source_key == FURAS_SOURCE_KEY else None


def _is_temp_rental(raw: Any, source_url: str | None) -> bool:
    kind = next((str(value) for value in _walk_values(raw, "OPPORTUNITYTYPE")), "")
    return kind == "TemporaryRental" or "type=TempRental" in (source_url or "")


def price_by_master(db, master_ids=None) -> dict[int, dict]:
    """Booklet price and rent per Master, derived from its Furas source records (display attributes only).

    A Master whose Furas records are all TempRental is NO_BOOKLET and carries its rent per square metre.
    Masters with no Furas record are absent (UNKNOWN). Pass master_ids to limit the query.
    """
    from sqlalchemy import select
    from .models import Source, SourceOpportunity
    query = (select(SourceOpportunity.master_opportunity_id, SourceOpportunity.raw_data_json, SourceOpportunity.source_url,
                    Source.source_key)
             .join(Source, Source.id == SourceOpportunity.source_id)
             .where(SourceOpportunity.master_opportunity_id.is_not(None), Source.source_key == FURAS_SOURCE_KEY))
    if master_ids is not None:
        if not master_ids:
            return {}
        query = query.where(SourceOpportunity.master_opportunity_id.in_(master_ids))
    grouped: dict[int, dict] = {}
    for master_id, raw, source_url, source_key in db.execute(query).all():
        entry = grouped.setdefault(master_id, {"investment": [], "temp": [], "url": source_url, "source_key": source_key})
        (entry["temp"] if _is_temp_rental(raw, source_url) else entry["investment"]).append(raw)
    result: dict[int, dict] = {}
    for master_id, info in grouped.items():
        if info["investment"]:
            price = derive_price(info["source_key"], info["investment"])
        else:
            price = {"class": NO_BOOKLET, "amount": None}
        rent = derive_rent(info["temp"]) if info["temp"] else None
        result[master_id] = {**price, "source_key": info["source_key"], "official_page_url": info["url"], "rent": rent}
    return result


def public_price_for(price: dict | None) -> dict | None:
    """Public booklet projection: class, label, display line, and the official source page (never a file).

    A Master with no priced source record at all (no Furas record, so no RFPPRICE is mapped) has the same
    standing as a Furas record whose RFPPRICE is missing: the booklet price is "غير محدد" (owner decision
    2026-12-08). It is never "مجانية", and no amount is ever shown without an RFPPRICE value behind it.
    Projecting it as UNKNOWN instead of nothing is also what keeps the "غير محدد" facet count equal to the
    number of cards that show that line (app/main.py _price_option_counts).
    """
    if not price:
        return {"class": UNKNOWN, "label": PRICE_CLASS_LABELS_AR[UNKNOWN], "amount": None, "currency": None,
                "display": UNKNOWN_DISPLAY_AR, "note": None}
    payload = public_price(price, currency=currency_for(price["source_key"]))
    # The "buy / download the booklet" link belongs only to a booklet whose price the source states.
    if payload is not None and price.get("official_page_url") and price["class"] in (FREE, PAID):
        payload["official_page_url"] = price["official_page_url"]
    return payload


def public_rent_for(price: dict | None) -> dict | None:
    """Public rent per square metre, kept apart from the booklet price; None when there is no rent."""
    if not price or price.get("rent") is None:
        return None
    currency = currency_for(price["source_key"])
    return {"amount": float(price["rent"]), "display": rent_display(price["rent"], currency=currency),
            "unit_stated": False, "official_page_url": price.get("official_page_url")}


def excel_price_text(price: dict | None) -> str:
    """Appendix cell for the booklet: the verified amount in riyals, otherwise the class label, otherwise empty."""
    payload = public_price_for(price)
    if payload is None:
        return ""
    if payload["amount"] is not None:
        return f"{payload['amount']:,.0f} ريال" if float(payload["amount"]).is_integer() else f"{payload['amount']:,.2f} ريال"
    if payload["class"] == PAID:
        return PRICE_CLASS_LABELS_AR[PAID]
    return PRICE_CLASS_LABELS_AR[payload["class"]]


def excel_rent_text(price: dict | None) -> str:
    rent = public_rent_for(price)
    return rent["display"] if rent else ""
