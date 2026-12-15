"""Lot, plot and unit numbers in an opportunity title.

Two same-scheme opportunities with equal areas can be different lots: "القطعة رقم 428" and "القطعة رقم 426", or unit (2) and
unit (3). A title's number set is the evidence. Two titles that both carry numbers and carry different sets are different
opportunities, whatever their areas and titles say.
"""
from __future__ import annotations

import re

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def lot_numbers(title: str | None) -> frozenset[str]:
    return frozenset(re.findall(r"\d+", (title or "").translate(_DIGITS)))


def lot_numbers_conflict(left_title: str | None, right_title: str | None) -> bool:
    """True when both titles carry numbers and the numbers differ."""
    left, right = lot_numbers(left_title), lot_numbers(right_title)
    return bool(left) and bool(right) and left != right
