"""Round B-4: the Furas parser reads the closing date from ENDDATE (ArcGIS epoch ms, Riyadh date)."""
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.adapters import furas_closing_date


def _ms(year, month, day, hour=0, minute=0, tz=timezone.utc):
    return int(datetime(year, month, day, hour, minute, tzinfo=tz).timestamp() * 1000)


def test_enddate_epoch_becomes_the_closing_date():
    assert furas_closing_date({"ENDDATE": _ms(2026, 12, 15, 9, 0)}) == "2026-12-15"


def test_the_date_is_read_in_riyadh_time_not_utc():
    # 22:30 UTC on 14 Dec is 01:30 on 15 Dec in Riyadh (UTC+3).
    assert furas_closing_date({"ENDDATE": _ms(2026, 12, 14, 22, 30)}) == "2026-12-15"


@pytest.mark.parametrize("attributes", [{}, {"ENDDATE": None}, {"ENDDATE": ""}, {"ENDDATE": 0},
                                        {"ENDDATE": -5}, {"ENDDATE": True}, {"ENDDATE": "2026-12-15"},
                                        {"LASTBIDATE": _ms(2026, 12, 15)}, None])
def test_missing_or_non_epoch_values_give_no_deadline(attributes):
    assert furas_closing_date(attributes) is None


def test_the_observed_stored_value_maps_to_the_observed_deadline():
    # Stored ENDDATE 1793192400000 (dry run, 370 records) and the 12 records that already carry a deadline.
    assert furas_closing_date({"ENDDATE": 1793192400000}) == "2026-10-28"


def test_the_furas_adapter_uses_the_helper_for_the_deadline():
    source = (Path(__file__).resolve().parents[1] / "app" / "adapters.py").read_text(encoding="utf-8")
    furas = source[source.index("class FurasAdapter"):]
    assert "deadline=furas_closing_date(attrs)" in furas
    assert "deadline=None" not in furas[:furas.index("def ", furas.index("deadline=furas_closing_date(attrs)") + 10)]
