"""Fresh-install defaults from the owner's DEV decisions (2026-12-20). Fill-missing only; nothing stored is overwritten.
Test data is generated here; the texts are the seed file's own values."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.managed_defaults import apply_all_defaults, seed_for_tests
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import permissions, seed_settings, strategy
from app.models import Base, SystemSetting

SEED = json.loads((Path(__file__).resolve().parents[1] / "app" / "seed" / "role_features.json").read_text(encoding="utf-8"))
NOT_IN_SEED = ("alert_sound_severities", "HUMAN_REVIEW_PILOT_STATUS")


@pytest.fixture
def empty_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        yield db
    engine.dispose()


def _stored(db, key):
    return db.scalar(select(SystemSetting.value).where(SystemSetting.key == key))


def test_role_names_are_the_dev_names():
    assert permissions.DEFAULT_ROLES["exec-vp"]["label"] == "تنفيذي"
    assert permissions.DEFAULT_ROLES["general-director"]["label"] == "إدارة عامة"


def test_default_permissions_match_the_dev_matrix():
    roles = permissions.DEFAULT_ROLES
    assert "sources_view" in roles["exec-vp"]["permissions"]
    assert "alerts_business" not in roles["general-director"]["permissions"]
    assert "edit_why_text" not in roles["general-director"]["permissions"]
    assert "view_overview" in roles["it"]["permissions"]
    assert roles["viewer"]["permissions"] == [], "a viewer is never given view_overview by the seed defaults (owner decision)"
    for role, perm in (("exec-vp", "exec_view"), ("general-director", "ops_view"), ("it", "system_monitor_view")):
        assert perm in roles[role]["permissions"], f"{perm} is granted to {role}"


def test_seed_file_holds_the_decided_defaults():
    assert SEED["role_themes"]["landing"]["it"] == {"page": "system"}
    assert SEED["source_auto_publish"] == {"nhc": False, "zatca-elan": False}
    tiles = SEED["visitor_texts"]["visitor.why_alahsa_tiles"]
    assert isinstance(tiles, list) and len(tiles) == 4
    assert SEED["visitor_texts"]["visitor.why_alahsa_title"] == "الأحساء... واحة الفرص"
    for key in NOT_IN_SEED:
        assert key not in json.dumps(SEED, ensure_ascii=False), f"{key} is not a seed default"


def test_fresh_install_gets_the_texts_auto_publish_off_and_the_it_start_page(empty_db):
    apply_all_defaults(empty_db, actor_id=None)
    empty_db.commit()
    assert _stored(empty_db, "visitor.why_alahsa") == SEED["visitor_texts"]["visitor.why_alahsa"]
    assert _stored(empty_db, "visitor.why_alahsa_title") == SEED["visitor_texts"]["visitor.why_alahsa_title"]
    assert json.loads(_stored(empty_db, "visitor.why_alahsa_tiles")) == SEED["visitor_texts"]["visitor.why_alahsa_tiles"]
    assert _stored(empty_db, "source_auto_publish:nhc") == "false"
    assert _stored(empty_db, "source_auto_publish:zatca-elan") == "false"
    from app import new_sources
    assert new_sources.auto_publish_enabled(empty_db, "nhc") is False
    landing = json.loads(_stored(empty_db, "ui.role_landing"))["data"]
    assert landing["roles"]["it"]["page"] == "system"


def test_fresh_install_gets_the_default_matrix(empty_db):
    apply_all_defaults(empty_db, actor_id=None)
    empty_db.commit()
    matrix = permissions.load_matrix(empty_db)
    assert matrix["roles"]["general-director"]["label"] == "إدارة عامة"
    assert "sources_view" in matrix["roles"]["exec-vp"]["permissions"]
    assert "ops_view" in matrix["roles"]["general-director"]["permissions"]


def test_second_run_changes_nothing(empty_db):
    apply_all_defaults(empty_db, actor_id=None)
    empty_db.commit()
    before = {row.key: row.value for row in empty_db.scalars(select(SystemSetting))}
    again = apply_all_defaults(empty_db, actor_id=None)
    empty_db.commit()
    after = {row.key: row.value for row in empty_db.scalars(select(SystemSetting))}
    assert before == after
    assert not [k for k in again["written"] if k.startswith(("visitor.", "source_auto_publish"))]


def test_a_stored_value_is_never_overwritten(empty_db):
    empty_db.add(SystemSetting(key="source_auto_publish:nhc", value="true"))
    empty_db.add(SystemSetting(key="visitor.why_alahsa_title", value="عنوان من الإدارة"))
    empty_db.commit()
    items = {i["target"]: i for i in seed_settings.plan_items(empty_db, SEED)}
    assert items["setting:source_auto_publish:nhc"]["action"] == "skip"
    assert "setting:visitor.why_alahsa_title" not in items, "visitor texts are managed: the seed does not list them"
    apply_all_defaults(empty_db, actor_id=None)
    empty_db.commit()
    assert _stored(empty_db, "source_auto_publish:nhc") == "true"
    assert _stored(empty_db, "visitor.why_alahsa_title") == "عنوان من الإدارة"


def test_the_seed_does_not_write_the_alert_or_review_settings(empty_db):
    apply_all_defaults(empty_db, actor_id=None)
    empty_db.commit()
    keys = {row.key for row in empty_db.scalars(select(SystemSetting))}
    for key in NOT_IN_SEED:
        assert key not in keys
