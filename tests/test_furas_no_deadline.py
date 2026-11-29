"""Regression (Round B-6): the Furas adapter never takes a deadline from ENDDATE or any other date field."""
import re
from pathlib import Path

ADAPTERS = (Path(__file__).resolve().parents[1] / "app" / "adapters.py").read_text(encoding="utf-8")
DATE_ATTRIBUTES = ("ENDDATE", "LASTBIDATE", "LASTRFPSELLDATE", "ENVELOPESOPENDATE", "STARTDATE", "CREATED_DATE")


def _furas_section():
    """The module-level Furas record mapping (shared by sync and promotion) plus the FurasAdapter class."""
    mapping_start = ADAPTERS.index("def furas_raw_from_feature")
    start = ADAPTERS.index("class FurasAdapter")
    rest = ADAPTERS[start + 1:]
    end = re.search(r"^(class |def )", rest, re.M)
    class_text = ADAPTERS[start:start + 1 + end.start()] if end else ADAPTERS[start:]
    return ADAPTERS[mapping_start:start] + class_text


def test_the_furas_adapter_sets_no_deadline():
    furas = _furas_section()
    assert "deadline=None" in furas
    assert "furas_closing_date" not in ADAPTERS


def test_the_furas_deadline_variable_is_only_ever_none():
    assignments = re.findall(r"^\s*deadline\s*=\s*(.+)$", _furas_section(), re.M)
    assert assignments == ["None"], assignments


def test_no_furas_date_attribute_is_read_into_the_deadline():
    furas = _furas_section()
    for attribute in DATE_ATTRIBUTES:
        for line in furas.splitlines():
            if "deadline" in line.lower():
                assert f'"{attribute}"' not in line, (attribute, line.strip())


def test_enddate_is_documented_as_not_the_deadline():
    furas = _furas_section()
    assert "ENDDATE is NOT the submission deadline" in furas
    assert "2027-10-16" in furas and "record 163" in furas
