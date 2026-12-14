"""Opens a database session for the duplicate and NCP commands, using the same runtime configuration as the app.

Importing this module sets DATABASE_URL (the app's database module reads it at import time), so a script must import
it before any `app` module. Prints no connection values.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from sharakat_runtime.config import app_environment, load  # noqa: E402
from sharakat_runtime.home import layout as resolve_layout  # noqa: E402

os.environ["DATABASE_URL"] = app_environment(load(resolve_layout()))["DATABASE_URL"]


def open_session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    return sessionmaker(bind=create_engine(os.environ["DATABASE_URL"]), expire_on_commit=False)()
