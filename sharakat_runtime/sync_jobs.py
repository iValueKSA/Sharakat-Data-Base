"""The runtime's side of sync-job recovery: calls `python -m app.sync_recovery` with the platform's environment.

The rules are in app/sync_recovery.py. This module only runs them and reports what happened in plain terms.
"""
from __future__ import annotations

import json
import socket
import subprocess

from .config import Settings, app_environment
from .home import PROJECT_ROOT
from . import services


class SyncRecoveryError(RuntimeError):
    """The recovery command could not run or could not read the database."""


def run_helper(settings: Settings, args: list[str], timeout: int = 240) -> dict:
    result = subprocess.run([services.PYTHON, "-m", "app.sync_recovery", *args], cwd=str(PROJECT_ROOT),
                            env=app_environment(settings), capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout)
    if result.returncode != 0:
        raise SyncRecoveryError(result.stderr.strip()[-400:] or f"exit {result.returncode}")
    return json.loads(result.stdout.strip().splitlines()[-1])


def interrupt_worker(settings: Settings, pids: list[int], log=print) -> None:
    """Called after the runtime stopped its own worker and confirmed its process tree is gone."""
    if not pids:
        return
    try:
        result = run_helper(settings, ["interrupt-worker", "--host", socket.gethostname(),
                                       "--pids", ",".join(str(p) for p in pids)])
        log(f"sync jobs of the stopped worker: {len(result.get('ended', []))} ended")
    except Exception as exc:   # noqa: BLE001 - the stop goes on; the heartbeat rule still recovers the jobs later
        log(f"could not end the sync jobs of the stopped worker: {exc}")
