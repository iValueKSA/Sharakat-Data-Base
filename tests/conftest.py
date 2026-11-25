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


@pytest.fixture(autouse=True)
def no_document_retry_delay(monkeypatch):
    """Official-source retry delays (404 and identity) are real-time waits; tests run without them."""
    monkeypatch.setenv("SHARAKAT_DOCUMENT_NOT_FOUND_RETRY_DELAY_SECONDS", "0")
    monkeypatch.setenv("SHARAKAT_DOCUMENT_IDENTITY_RETRY_DELAY_SECONDS", "0")
