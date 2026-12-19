"""Where an audited change came from: the route, the HTTP method, and a client tag. Never an IP address or a token.

client = "editor" when the platform's own page sent the request (it sends the header X-Sharakat-Client: editor),
         "script" for any other caller, "seed" for the seed command.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

CLIENT_HEADER = "x-sharakat-client"
SEED_ORIGIN = {"client": "seed", "route": "scripts/seed_role_features.py", "method": "CLI"}
_ORIGIN: ContextVar[dict | None] = ContextVar("audit_origin", default=None)


def origin_from_request(request) -> dict:
    client = "editor" if request.headers.get(CLIENT_HEADER) == "editor" else "script"
    return {"client": client, "route": request.url.path, "method": request.method}


def current_origin() -> dict:
    return dict(_ORIGIN.get() or {"client": "script", "route": "unknown", "method": "unknown"})


@contextmanager
def origin_set(origin: dict):
    token = _ORIGIN.set(origin)
    try:
        yield
    finally:
        _ORIGIN.reset(token)
