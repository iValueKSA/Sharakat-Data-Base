"""No account may be created without an explicit role (2026-12-10 security fix).

Before this fix the model defaulted a missing role to "admin". Now a role is required, must be one of
admin / analyst / viewer, and is checked on assignment and again before every insert. The bootstrap admin
keeps its explicit "admin" role.
"""
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.models import ALLOWED_USER_ROLES, Base, User

NOW = datetime.now(timezone.utc)


@pytest.fixture()
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield factory
    engine.dispose()


def _user(**overrides):
    fields = dict(email="person@example.test", display_name="Person", password_hash="fixture",
                  is_active=True, created_at=NOW)
    fields.update(overrides)
    return User(**fields)


def test_the_built_in_roles_are_unchanged():
    assert ALLOWED_USER_ROLES == ("admin", "analyst", "viewer")


def test_a_matrix_role_key_is_accepted_at_the_model_level():
    # Any lowercase key is a role; the permissions matrix decides which keys exist (app/permissions.py).
    from app.models import require_user_role
    assert require_user_role("general-director") == "general-director"


@pytest.mark.parametrize("role", ["admin", "analyst", "viewer"])
def test_each_allowed_role_creates_an_account(session_factory, role):
    with session_factory.begin() as db:
        db.add(_user(role=role))
    with session_factory() as db:
        assert db.scalar(select(User.role).where(User.email == "person@example.test")) == role


def test_creating_a_user_without_a_role_is_refused(session_factory):
    # No role is set, so the check runs before the row is written: nothing reaches the database.
    with pytest.raises(ValueError, match="user role must be one of"):
        with session_factory.begin() as db:
            db.add(_user())
    with session_factory() as db:
        assert db.scalar(select(User).where(User.email == "person@example.test")) is None


def test_an_explicit_none_role_is_refused(session_factory):
    with pytest.raises(ValueError):
        _user(role=None)


@pytest.mark.parametrize("bad", ["", "Admin", "investor", "Bad Role", "x"])
def test_an_invalid_role_is_refused_at_construction(bad):
    with pytest.raises(ValueError):
        _user(role=bad)


def test_an_invalid_role_is_refused_when_changed_later(session_factory):
    with session_factory.begin() as db:
        db.add(_user(role="viewer"))
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == "person@example.test"))
        with pytest.raises(ValueError):
            user.role = "Bad Role"


def test_a_row_written_without_a_role_cannot_reach_the_database(session_factory):
    # Bypasses the constructor check: the insert hook still refuses it.
    with pytest.raises(ValueError):
        with session_factory.begin() as db:
            user = User(email="raw@example.test", display_name="Raw", password_hash="fixture",
                        is_active=True, created_at=NOW)
            user.role = None
            db.add(user)


def test_the_bootstrap_admin_is_created_with_its_explicit_admin_role(session_factory):
    with session_factory() as db:
        created = main.ensure_bootstrap_admin(db, "Owner@Example.Test", "a-long-initial-password")
        assert created is True
        user = db.scalar(select(User).where(User.email == "owner@example.test"))
        assert user.role == "admin" and user.is_active is True
    # A second run changes nothing.
    with session_factory() as db:
        assert main.ensure_bootstrap_admin(db, "owner@example.test", "another-password-123") is False
        assert db.scalar(select(User).where(User.email == "owner@example.test")).role == "admin"


def test_every_user_creation_path_passes_an_explicit_role():
    """Static guard: each User( call in app and runtime code names a role."""
    from pathlib import Path
    import re
    root = Path(__file__).resolve().parents[1]
    files = [root / "app" / "main.py", root / "sharakat_runtime" / "admin_tools.py", root / "scripts" / "local_database_setup.py"]
    def call_text(text, start):
        depth = 0
        for index in range(start + len("User"), len(text)):
            if text[index] == "(":
                depth += 1
            elif text[index] == ")":
                depth -= 1
                if depth == 0:
                    return text[start:index + 1]
        return text[start:]

    for path in files:
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"\bUser\(", text):
            call = call_text(text, match.start())
            assert "role=" in call, f"{path.name}: User( without an explicit role at offset {match.start()}: {call[:80]}"
    assert 'role="admin"' in (root / "app" / "main.py").read_text(encoding="utf-8")
