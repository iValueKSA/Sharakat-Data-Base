"""run_autonomous_review_resolution CLI: dry-run works without ADMIN_TOKEN (explicit SYSTEM identity);
--apply needs --i-understand-blanket-close."""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.models import Base
from scripts import run_autonomous_review_resolution as cli


@pytest.fixture()
def empty_db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(cli, "SessionLocal", factory)
    return factory


def test_dry_run_needs_no_admin_token_in_a_protected_environment(empty_db, monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "local_user")
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    out = tmp_path / "plan.json"
    cli.main_cli(["--output", str(out)])          # no --dry-run flag: planning is the default
    plan = json.loads(out.read_text(encoding="utf-8"))
    assert plan["open_reviews_before"] == 0 and plan["validated"] is True
    assert main.request_context.get() == {}, "the SYSTEM identity does not leak past the call"


def test_apply_without_acknowledgement_is_refused(empty_db, monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(cli, "apply_ledger", lambda *a, **k: called.append(1))
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"validated": True, "decisions": [], "expected_versions": {}}), encoding="utf-8")
    with pytest.raises(SystemExit) as refused:
        cli.main_cli(["--output", str(tmp_path / "out.json"), "--apply", str(plan)])
    assert "--i-understand-blanket-close" in str(refused.value)
    assert not called


def test_apply_with_acknowledgement_reaches_the_ledger(empty_db, monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(cli, "apply_ledger", lambda db, ledger, **k: called.append(ledger) or {"resolved": 0})
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"validated": True, "decisions": [], "expected_versions": {}}), encoding="utf-8")
    cli.main_cli(["--output", str(tmp_path / "out.json"), "--apply", str(plan), "--i-understand-blanket-close"])
    assert called == [[]]
