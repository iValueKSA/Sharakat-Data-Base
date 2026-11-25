"""SYNC_REMOVAL_RECONCILIATION_ENABLED: a dev workstation can never mark records removed."""
from datetime import datetime, timezone

import pytest

from app.models import Opportunity, SourceOpportunityDatasetMembership
from app.service import reconcile_investsaudi_memberships, reconcile_missing_records, removal_reconciliation_enabled
from sharakat_runtime import config, home
from test_investsaudi_mass_removal_guard import _db, _source_row

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
REMOVED = "أزيلت من المصدر"


def _master(db):
    master = Opportunity(canonical_id="M-REM-1", title_ar="فرصة", normalized_title="فرصة", status="متاحة",
                         primary_publication_platform="استثمر في السعودية",
                         first_seen_at=NOW, last_seen_at=NOW, last_updated_at=NOW, created_at=NOW, updated_at=NOW)
    db.add(master); db.flush()
    return master


def _confirmed_mass_removal(db, source):
    """Ten linked records already one miss short of the confirmation threshold (3)."""
    master = _master(db)
    rows = [_source_row(db, source, key=f"investsaudi:{n}", status="متاحة", misses=2, linked=master.id) for n in range(10)]
    for row in rows:
        db.add(SourceOpportunityDatasetMembership(source_opportunity_id=row.id, dataset_name="Investment projects",
               endpoint="https://investsaudi.sa/backend/wp-json/v3/investment-projects", is_current=True,
               missing_successful_checks=2, first_seen_at=NOW, last_seen_at=NOW))
    db.flush()
    return master, rows


def test_disabled_setting_removes_nothing_but_still_counts_misses(monkeypatch):
    monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", "false")
    assert removal_reconciliation_enabled() is False
    engine, db, source = _db()
    master, rows = _confirmed_mass_removal(db, source)
    assert reconcile_missing_records(db, source, set(), NOW) == []
    assert reconcile_investsaudi_memberships(db, source, {"Investment projects": set()}, NOW) == 0
    db.flush()
    for row in rows:
        assert row.canonical_status == "متاحة"                       # never marked removed
        assert row.missing_successful_checks == 3 and row.last_missing_at is not None   # misses still recorded
    assert all(m.is_current for m in db.query(SourceOpportunityDatasetMembership).all())
    assert master.status == "متاحة"
    db.close(); engine.dispose()


@pytest.mark.parametrize("value", [None, "true"])
def test_enabled_setting_keeps_existing_behavior(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", raising=False)   # app default: unchanged
    else:
        monkeypatch.setenv("SYNC_REMOVAL_RECONCILIATION_ENABLED", value)
    engine, db, source = _db()
    _master_, rows = _confirmed_mass_removal(db, source)
    removed = reconcile_missing_records(db, source, set(), NOW)
    assert len(removed) == 10 and all(row.canonical_status == REMOVED for row in rows)
    assert reconcile_investsaudi_memberships(db, source, {"Investment projects": set()}, NOW) == 10
    db.close(); engine.dispose()


def test_native_runtime_disables_removal_reconciliation_by_default(tmp_path):
    settings, _ = config.load_or_create(home.Layout(tmp_path / "home"))
    assert config.DEFAULTS["SYNC_REMOVAL_RECONCILIATION_ENABLED"] == "false"
    assert config.app_environment(settings)["SYNC_REMOVAL_RECONCILIATION_ENABLED"] == "false"
