"""The deployed version, read ONCE when the platform starts (never per request, never by running git).

The short commit id comes from the checkout's git metadata files (HEAD, the branch file or packed-refs), or from a
version.json that the deploy step writes next to the code. The Alembic revision is read from the database at the
same moment. Anything that cannot be determined is None, and the monitor shows «غير معروف».
Deterministic code only; no runtime AI.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
SHORT_SHA = re.compile(r"^[0-9a-f]{7,40}$")

# Filled once by record_at_start(). Read-only afterwards.
BUILD: dict = {"commit": None, "alembic": None, "recorded_at": None, "source": None}


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _git_dir(root: Path) -> Path | None:
    dot_git = root / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():  # a worktree: "gitdir: <path>"
        text = _read(dot_git) or ""
        if text.startswith("gitdir:"):
            target = Path(text.split(":", 1)[1].strip())
            return target if target.is_absolute() else (root / target)
    return None


def commit_from_git(root: Path) -> str | None:
    """The full commit id the checkout is on, from files only. None when it cannot be read."""
    git = _git_dir(root)
    if git is None:
        return None
    head = _read(git / "HEAD") or ""
    if FULL_SHA.match(head):  # detached HEAD
        return head
    if not head.startswith("ref: "):
        return None
    ref = head[5:].strip()
    loose = _read(git / ref)
    if loose and FULL_SHA.match(loose):
        return loose
    packed = _read(git / "packed-refs") or ""
    for line in packed.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref and FULL_SHA.match(parts[0]):
            return parts[0]
    return None


def commit_from_version_file(root: Path) -> str | None:
    text = _read(root / "version.json")
    if not text:
        return None
    try:
        commit = str(json.loads(text).get("commit") or "")
    except ValueError:
        return None
    return commit if SHORT_SHA.match(commit) else None


def record_at_start(root: Path = PROJECT_ROOT, alembic_revisions: list[str] | None = None) -> dict:
    """Records the version. Called once from the application's startup. Safe to call again (it re-records)."""
    full = commit_from_git(root)
    source = "git" if full else None
    short = full[:7] if full else None
    if short is None:
        version = commit_from_version_file(root)
        if version:
            short, source = version[:7], "version-file"
    BUILD.clear()
    BUILD.update({
        "commit": short,
        "alembic": ", ".join(sorted(alembic_revisions)) if alembic_revisions else None,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "source": source,
    })
    return dict(BUILD)


def recorded() -> dict:
    """What was recorded at start. Reads memory only: no file, no command, no database."""
    return dict(BUILD)
