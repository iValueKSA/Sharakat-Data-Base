import os
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def sqlite_path_inside_repo(database_url: str, repo_root: Path = REPO_ROOT, cwd: Path | None = None) -> Path | None:
    """The SQLite file a DATABASE_URL points at, if it lies inside the repository; else None.

    Relative SQLite paths resolve against the working directory, as SQLAlchemy does.
    In-memory and non-SQLite URLs are never inside the repository.
    """
    from sqlalchemy.engine import make_url
    url = make_url(database_url)
    if not url.drivername.startswith("sqlite") or url.database in (None, "", ":memory:"):
        return None
    if url.database.startswith("file:"):   # sqlite URI form
        raw = url.database[len("file:"):].split("?", 1)[0]
    else:
        raw = url.database
    path = Path(raw)
    if not path.is_absolute():
        path = (cwd or Path.cwd()) / path
    path = path.resolve()
    root = repo_root.resolve()
    return path if path == root or root in path.parents else None


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    """Pick the test database before any test module imports app.database.

    DATABASE_URL wins when set; otherwise a SQLite file in a fresh temp directory.
    A database inside the repository is refused: tests must never touch tracked data.
    """
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        directory = Path(tempfile.mkdtemp(prefix="sharakat-pytest-db-"))
        url = f"sqlite:///{(directory / 'tests.db').as_posix()}"
        os.environ["DATABASE_URL"] = url
    inside = sqlite_path_inside_repo(url)
    if inside is not None:
        raise pytest.UsageError(
            f"DATABASE_URL points inside the repository ({inside}). Use a disposable database "
            "outside the repository, or leave DATABASE_URL unset for a temporary one.")


def _stamp_code_head(target, connection, **kwargs):
    """Tests build schemas with create_all; record them as being at the code head.

    The API refuses to start unless alembic_version equals the code head (app.schema_guard).
    Production never calls create_all; only test schemas are created and stamped this way.
    """
    from sqlalchemy import text
    from app.schema_guard import code_heads
    connection.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"))
    if not connection.execute(text("SELECT version_num FROM alembic_version")).fetchall():
        for head in code_heads():
            connection.execute(text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": head})


@pytest.fixture(scope="session", autouse=True)
def test_schema():
    """Create the session test database schema (what API startup used to do implicitly), stamped at head."""
    from sqlalchemy import event
    from app.database import Base, engine
    if not event.contains(Base.metadata, "after_create", _stamp_code_head):
        event.listen(Base.metadata, "after_create", _stamp_code_head)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture(autouse=True)
def no_document_retry_delay(monkeypatch):
    """Official-source retry delays (404 and identity) are real-time waits; tests run without them."""
    monkeypatch.setenv("SHARAKAT_DOCUMENT_NOT_FOUND_RETRY_DELAY_SECONDS", "0")
    monkeypatch.setenv("SHARAKAT_DOCUMENT_IDENTITY_RETRY_DELAY_SECONDS", "0")


# ----------------------------------------------------------------- isolation from real brokers and hangs
class TestTimeout(Exception):
    """Raised inside a test that runs longer than TEST_TIMEOUT_SECONDS (a broker retry loop, for example)."""


@pytest.fixture(autouse=True)
def no_real_celery_broker(monkeypatch):
    """No test reaches a Celery broker. Worker inspection fails at once, as with no broker, so the DQ gate
    never waits on a retry loop (the fixture hostname 'fixture' only resolves on a real network)."""
    try:
        from app.celery_app import celery_app
    except Exception:
        yield
        return

    def refuse(*args, **kwargs):
        raise ConnectionError("test isolation: no Celery broker in tests")

    monkeypatch.setattr(celery_app.control, "inspect", refuse)
    yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    """Per-test timeout (no pytest-timeout plugin here): a watchdog raises TestTimeout in the test thread."""
    import ctypes
    import threading
    limit = float(os.environ.get("TEST_TIMEOUT_SECONDS", "180"))
    finished = threading.Event()
    target = threading.get_ident()

    def watchdog():
        if not finished.wait(limit):
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(target), ctypes.py_object(TestTimeout))

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        yield
    finally:
        finished.set()


@pytest.fixture
def staff_analytics(monkeypatch):
    """Analytics and export parity tests read the staff view (admin or analyst). The visitor gate itself, and the
    anonymous 401 on every download, is tested in tests/test_visitor_overview.py."""
    from app import main as app_main
    monkeypatch.setattr(app_main, "require_staff_session", lambda: {"role": "analyst"})
    monkeypatch.setattr(app_main, "requester_sees_internal_detail", lambda: True)


@pytest.fixture(autouse=True)
def managed_settings_authoring_by_default(monkeypatch):
    """Tests run as a development build: managed settings stay writable. Published-mode tests opt in explicitly
    (tests/test_managed_settings_2026_12_21.py)."""
    from app import managed_settings
    monkeypatch.setattr(managed_settings, "is_published", lambda: False)
