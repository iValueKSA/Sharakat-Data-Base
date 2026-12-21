"""Release-check sessions. No HTTP route creates them.

A token is made only in-process by the release check (sharakat_runtime/verify_release.py) with a direct call: there is
no endpoint, and a request's address or headers play no part. The token is signed with SECRET_KEY, names one role,
lasts 5 minutes, is GET-only (the middleware in app/main.py refuses every other method with it), and is single-use:
the release check revokes it at the end of its run by writing a revocation file in the logs folder. The server checks
that file on each request. No database row is written, and no user row exists: the identity has no user id.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

TOKEN_PREFIX = "sc1."
MAX_SECONDS = 300
MESSAGE_GET_ONLY = "فحص النشر لا يكتب بيانات: هذا الطلب غير مسموح."
_STORE: list[Path | None] = [None]   # the revocation folder; tests point it at a temporary folder


def store_dir() -> Path:
    if _STORE[0] is not None:
        return _STORE[0]
    from .release_check import result_file
    return result_file().parent / "release-sessions"


def set_store(path: Path | None) -> None:
    _STORE[0] = path


def _secret() -> bytes:
    return os.getenv("SECRET_KEY", "development-only-session-key").encode("utf-8")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(role: str, *, now: float | None = None, seconds: int = MAX_SECONDS) -> str:
    """Called only by the release check, in-process. Returns the token and its nonce is in the body."""
    issued = int(now if now is not None else time.time())
    payload = {"r": role, "i": issued, "e": issued + min(seconds, MAX_SECONDS), "n": secrets.token_urlsafe(12)}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{TOKEN_PREFIX}{body}.{sig}"


def nonce_of(token: str) -> str | None:
    try:
        body = token[len(TOKEN_PREFIX):].rsplit(".", 1)[0]
        return json.loads(_unb64(body)).get("n")
    except (ValueError, TypeError, AttributeError):
        return None


def is_revoked(nonce: str) -> bool:
    if not nonce or not nonce.replace("-", "").replace("_", "").isalnum():
        return True
    return (store_dir() / f"{nonce}.revoked").exists()


def identity_for_token(token: str | None, *, now: float | None = None) -> dict | None:
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    try:
        body, sig = token[len(TOKEN_PREFIX):].rsplit(".", 1)
    except ValueError:
        return None
    expected = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None
    current = now if now is not None else time.time()
    if current >= payload.get("e", 0) or payload.get("e", 0) - payload.get("i", 0) > MAX_SECONDS:
        return None
    if is_revoked(str(payload.get("n") or "")):
        return None
    role = str(payload.get("r") or "")
    return {"id": None, "email": "", "display_name": "فحص النشر", "role": role, "selfcheck": True,
            "nonce": payload.get("n")}


def revoke(token: str) -> bool:
    """Single-use: after this, the token is refused. Writes one small file in the logs folder, nothing else."""
    nonce = nonce_of(token)
    if not nonce:
        return False
    folder = store_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{nonce}.revoked").write_text(str(int(time.time())), encoding="utf-8")
    return True


def is_selfcheck(token: str | None) -> bool:
    return bool(token) and token.startswith(TOKEN_PREFIX)
