"""User decision D1: Furas DURATION shows only what the official source states.

Investment -> "<n> شهر" (months; years = n/12 internal). TemporaryRental -> "غير واضح المدة", no number anywhere public.
Other types, zero, negative or unit text -> unchanged, the review stays open."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import main, security
from app.adapters import RawOpportunity
from app.furas_duration import MONTHS, UNKNOWN, UNKNOWN_DURATION_LABEL, decide, display_duration
from app.models import (AuditEvent, Base, Opportunity, OpportunityConflict, Source, SourceOpportunity, SyncJob, User)
from app.service import _safe_record
from scripts import restandardize_furas_durations as cmd

NOW = datetime.now(timezone.utc)


# ------------------------------------------------------------------ the rule
@pytest.mark.parametrize("months,label,years", [(300, "300 شهر", 25.0), (36, "36 شهر", 3.0), ("120", "120 شهر", 10.0)])
def test_investment_bare_number_is_source_months(months, label, years):
    decision = decide({"OPPORTUNITYTYPE": "Investment", "DURATION": months})
    assert decision["status"] == MONTHS and decision["label"] == label and decision["years"] == years


@pytest.mark.parametrize("value", [366, 181, 62, "122"])
def test_temporary_rental_is_unknown_with_no_number(value):
    decision = decide({"OPPORTUNITYTYPE": "TemporaryRental", "DURATION": value})
    assert decision == {"status": UNKNOWN, "label": UNKNOWN_DURATION_LABEL}


@pytest.mark.parametrize("attrs", [
    {"OPPORTUNITYTYPE": "Sale", "DURATION": 300}, {"DURATION": 300},
    {"OPPORTUNITYTYPE": "Investment", "DURATION": 0}, {"OPPORTUNITYTYPE": "Investment", "DURATION": -12},
    {"OPPORTUNITYTYPE": "Investment", "DURATION": "300 شهر"}, {"OPPORTUNITYTYPE": "TemporaryRental", "DURATION": ""},
    {"OPPORTUNITYTYPE": "TemporaryRental", "DURATION": 0}])
def test_outside_the_rule_is_not_converted(attrs):
    assert decide(attrs) is None


# ------------------------------------------------------------------ sync path
def _sync_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = Session(engine)
    source = Source(source_key="furas", source_name_ar="فرص", organization_name="فرص", base_url="https://example.test",
                    opportunities_url="https://example.test", priority=1, polling_frequency_minutes=60, enabled=True,
                    extraction_method="test", notes="", sync_status="HEALTHY", last_record_count=0)
    db.add(source); db.flush()
    return engine, db, source


def _furas_raw(ext, title, kind, duration):
    attrs = {"CITYNAME": "الاحساء", "CITY_ID": "005020001", "OPPORTUNITYTYPE": kind, "DURATION": duration,
             "OPPORTUNITYID": ext, "AMANA": "أمانة محافظة الأحساء"}
    return RawOpportunity(ext, title, f"https://example.test/{ext}", owner="أمانة محافظة الأحساء",
                          location="الاحساء", area_text="500", deadline=None, status="Announced", reference=ext,
                          description=title, raw={"attributes": attrs})


def _collect(db, source, raw):
    _safe_record(db, source, raw, {"raw_count": 0, "ahsa_count": 0, "new_count": 0, "duplicate_count": 0,
                                   "update_count": 0, "rejected_count": 0})
    db.commit()


def test_future_sync_rental_opens_no_review_and_stores_no_number():
    engine, db, source = _sync_db()
    _collect(db, source, _furas_raw("02-26-017001-84001", "تأجير مؤقت لموقع عربة أطعمة بحي المزروعية", "TemporaryRental", 181))
    record = db.scalars(select(SourceOpportunity)).one()
    field = record.standardized_data_json["fields"]["contract_duration_years"]
    assert field["display_text"] == UNKNOWN_DURATION_LABEL and field["raw"] is None and field["normalized"] is None
    assert record.raw_data_json["attributes"]["DURATION"] == 181, "the raw value is kept in the source record"
    assert db.scalar(select(func.count(OpportunityConflict.id))) == 0
    master = db.get(Opportunity, record.master_opportunity_id)
    assert master.contract_duration_years is None
    assert display_duration(master) == {"duration": None, "duration_unit": None, "duration_text": UNKNOWN_DURATION_LABEL}
    db.close(); engine.dispose()


def test_future_sync_investment_is_months_without_review():
    engine, db, source = _sync_db()
    _collect(db, source, _furas_raw("01-26-017001-40002", "انشاء وتشغيل مركز تجاري بحي الراشدية", "Investment", 300))
    record = db.scalars(select(SourceOpportunity)).one()
    assert record.standardized_data_json["fields"]["contract_duration_years"]["provenance"] == "source_confirmed"
    assert db.scalar(select(func.count(OpportunityConflict.id))) == 0
    master = db.get(Opportunity, record.master_opportunity_id)
    assert master.contract_duration_years == 25.0
    assert display_duration(master) == {"duration": 300, "duration_unit": "month", "duration_text": "300 شهر"}
    db.close(); engine.dispose()


def test_future_sync_other_type_still_opens_the_review():
    engine, db, source = _sync_db()
    _collect(db, source, _furas_raw("05-26-017001-1", "بيع أرض بحي الحزم", "Sale", 300))
    conflict = db.scalars(select(OpportunityConflict)).one()
    assert conflict.conflict_type == "STANDARDIZATION_REVIEW" and conflict.status == "OPEN"
    db.close(); engine.dispose()


# ------------------------------------------------------------------ command on stored data
def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed_stored(factory) -> dict:
    """Records stored before D1: unverified duration fields and open duration reviews."""
    ids = {}
    with factory.begin() as db:
        furas = Source(source_key="furas", source_name_ar="فرص", organization_name="فرص", base_url="https://example.test",
                       opportunities_url="https://example.test/l", enabled=True, polling_frequency_minutes=360,
                       last_successful_sync=NOW)
        db.add(furas); db.flush()
        cases = {"inv300": ("Investment", 300, None), "inv36": ("Investment", 36, None),
                 "rentA": ("TemporaryRental", 366, None), "rentB": ("TemporaryRental", 181, None),
                 "rentC": ("TemporaryRental", 62, None), "sale": ("Sale", 300, None),
                 "inv_conflicting_master": ("Investment", 180, 20.0)}
        for key, (kind, value, master_years) in cases.items():
            master = Opportunity(canonical_id=key, title_ar=f"فرصة {key}", normalized_title=key, status="متاحة",
                                 primary_publication_platform="فرص", opportunity_owner="أمانة الأحساء", city="الأحساء",
                                 location_confidence_score=1, location_detection_method="f", location_evidence="f",
                                 data_quality_score=1, manual_review_required=False, first_seen_at=NOW, last_seen_at=NOW,
                                 last_updated_at=NOW, created_at=NOW, updated_at=NOW, submission_deadline="2027-06-01",
                                 contract_duration_years=master_years)
            db.add(master); db.flush()
            record = SourceOpportunity(
                source_id=furas.id, master_opportunity_id=master.id, source_opportunity_id=f"F-{key}",
                source_title=master.title_ar, normalized_source_title=key, source_url=f"https://example.test/{key}",
                raw_status="Announced", canonical_status="متاحة", first_seen_at=NOW, last_seen_at=NOW,
                content_hash=key, parser_version="t",
                raw_data_json={"attributes": {"OPPORTUNITYTYPE": kind, "DURATION": value}},
                standardized_data_json={"fields": {"contract_duration_years": {
                    "raw": value, "normalized": None, "mapping_status": "REVIEW_REQUIRED",
                    "rule": "furas_duration_unit_and_semantics_unverified_v1",
                    "review_flags": ["UNVERIFIED_DURATION_UNIT_OR_SEMANTICS"]}},
                    "issues": [{"field": "contract_duration_years", "code": "UNVERIFIED_DURATION_UNIT_OR_SEMANTICS"}]})
            db.add(record); db.flush()
            conflict = OpportunityConflict(opportunity_id=master.id, field_name="contract_duration_years",
                                           conflict_type="STANDARDIZATION_REVIEW", selected_value="",
                                           conflicting_value=str(value), source_id=furas.id, source_record_id=record.id,
                                           detected_at=NOW, status="OPEN")
            db.add(conflict); db.flush()
            ids[key] = {"master": master.id, "record": record.id, "conflict": conflict.id}
    return ids


def test_command_on_empty_database():
    result = cmd.run(apply=True, session_factory=_factory())
    assert result["records_to_update"] == result["reviews_to_close"] == 0 and result["leftovers"] == []


def test_command_closes_only_rule_items_and_is_idempotent():
    factory = _factory()
    ids = _seed_stored(factory)
    dry = cmd.run(apply=False, session_factory=factory)
    assert dry["reviews_by_decision"] == {MONTHS: 2, UNKNOWN: 3}
    assert {x["conflict_id"] for x in dry["leftovers"]} == {ids["sale"]["conflict"], ids["inv_conflicting_master"]["conflict"]}
    with factory() as db:
        assert db.scalar(select(func.count(AuditEvent.id))) == 0, "a dry run writes nothing"

    first = cmd.run(apply=True, session_factory=factory)
    assert first["applied"]["reviews_closed"] == 5 and first["after"]["open_duration_reviews"] == 2
    with factory() as db:
        status = {c.id: c.status for c in db.scalars(select(OpportunityConflict))}
        assert status[ids["inv300"]["conflict"]] == status[ids["inv36"]["conflict"]] == "RESOLVED_SOURCE"
        for key in ("rentA", "rentB", "rentC"):
            assert status[ids[key]["conflict"]] == "RESOLVED_KEEP"
            master = db.get(Opportunity, ids[key]["master"])
            assert master.contract_duration_years is None
            record = db.get(SourceOpportunity, ids[key]["record"])
            assert record.raw_data_json["attributes"]["DURATION"] in (366, 181, 62), "raw value kept"
            assert record.standardized_data_json["fields"]["contract_duration_years"]["raw"] is None
            assert record.standardized_data_json["issues"] == []
        assert status[ids["sale"]["conflict"]] == status[ids["inv_conflicting_master"]["conflict"]] == "OPEN"
        assert db.get(Opportunity, ids["inv300"]["master"]).contract_duration_years == 25.0
        assert db.get(Opportunity, ids["inv36"]["master"]).contract_duration_years == 3.0
        assert db.get(Opportunity, ids["inv_conflicting_master"]["master"]).contract_duration_years == 20.0, "never overwritten"
        assert db.get(Opportunity, ids["sale"]["master"]).contract_duration_years is None
        closed = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "REVIEW_FURAS_DURATION_D1")).all()
        assert len(closed) == 5
        assert json.dumps([e.before_json for e in db.scalars(select(AuditEvent))], ensure_ascii=False).count("366") == 0

    second = cmd.run(apply=True, session_factory=factory)
    assert second["records_to_update"] == second["reviews_to_close"] == 0
    assert second["applied"] == {} and second["before"] == second["after"] == first["after"]


def test_command_refuses_while_a_sync_is_running():
    factory = _factory()
    _seed_stored(factory)
    with factory.begin() as db:
        db.add(SyncJob(source_id=db.scalars(select(Source)).first().id, started_at=NOW, status="RUNNING", job_state="RUNNING"))
    with pytest.raises(cmd.SyncRunning):
        cmd.run(apply=True, session_factory=factory)


# ------------------------------------------------------------------ public API and exports
def _analyst(factory):
    with factory.begin() as db:
        user = User(email="analyst@example.test", display_name="analyst", role="analyst", password_hash="fixture",
                    is_active=True, created_at=NOW)
        db.add(user); db.flush()
        return {security.SESSION_COOKIE: security.new_session(db, user)}


def _viewer(factory):
    with factory.begin() as db:
        user = User(email="viewer@example.test", display_name="viewer", role="viewer", password_hash="fixture",
                    is_active=True, created_at=NOW)
        db.add(user); db.flush()
        return {security.SESSION_COOKIE: security.new_session(db, user)}


def test_api_and_exports_show_months_or_unknown_and_no_rental_number(monkeypatch):
    factory = _factory()
    ids = _seed_stored(factory)
    cmd.run(apply=True, session_factory=factory)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(security, "SessionLocal", factory)
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    client = TestClient(main.app, raise_server_exceptions=False)
    cookies = _viewer(factory)
    items = {i["id"]: i for i in client.get("/api/opportunities?page_size=50", cookies=cookies).json()["items"]}
    inv = items[ids["inv300"]["master"]]
    assert (inv["duration"], inv["duration_unit"], inv["duration_text"]) == (300, "month", "300 شهر")
    assert items[ids["inv36"]["master"]]["duration_text"] == "36 شهر"
    for key, number in (("rentA", "366"), ("rentB", "181"), ("rentC", "62")):
        item = items[ids[key]["master"]]
        assert (item["duration"], item["duration_unit"], item["duration_text"]) == (None, None, UNKNOWN_DURATION_LABEL)
        detail = client.get(f"/api/opportunities/{ids[key]['master']}", cookies=cookies).json()
        # Only the duration fields: the payload also carries timestamps, where a short number can occur by chance.
        duration_fields = {key: detail.get(key) for key in ("duration", "duration_unit", "duration_text")}
        assert detail["duration_text"] == UNKNOWN_DURATION_LABEL and number not in json.dumps(duration_fields, ensure_ascii=False)
    assert items[ids["inv_conflicting_master"]["master"]]["duration_text"] == "20 سنة"

    csv_text = client.get("/api/export.csv", cookies=_analyst(factory)).text
    assert "300 شهر" in csv_text and "36 شهر" in csv_text and csv_text.count(UNKNOWN_DURATION_LABEL) == 3
    csv_rows = list(csv.reader(io.StringIO(csv_text)))
    csv_header = next(i for i, row in enumerate(csv_rows) if "مدة العقد" in row)
    csv_column = csv_rows[csv_header].index("مدة العقد")
    csv_durations = [row[csv_column] for row in csv_rows[csv_header + 1:] if len(row) > csv_column]
    assert not any(value.startswith(("366", "181", "25.0")) for value in csv_durations)

    response = client.get("/api/export.xlsx", cookies=cookies)
    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.content)).worksheets[0]
    rows = [[cell.value for cell in row] for row in sheet.iter_rows()]
    header_row = next(i for i, row in enumerate(rows) if "مدة العقد" in row)
    column = rows[header_row].index("مدة العقد")
    values = [row[column] for row in rows[header_row + 1:] if row[column] is not None]
    assert sorted(values) == sorted(["300 شهر", "36 شهر", "20 سنة"] + [UNKNOWN_DURATION_LABEL] * 3)
    client.close()

pytestmark = pytest.mark.usefixtures("staff_analytics")  # staff analytics view; see tests/conftest.py
