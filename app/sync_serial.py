"""One source sync writes at a time, across threads and processes (owner decision 3).

Why: the post-sync review step refuses to apply while another sync job is RUNNING. When several sources were
started together, every run found the others active and rolled back, so no source committed (alahsa-opportunities
had not succeeded since 28 Oct). Serial syncs remove the conflict at its source; the review step keeps its check
(it still refuses while another sync is RUNNING) and now ignores queued jobs, which are waiting, not writing.

Mechanism: a process-local lock (threads) plus a Redis key (other processes: the API and the worker), with a
waiting time and an expiry. Without Redis only the process-local lock applies; that is logged, not hidden.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
import uuid

logger = logging.getLogger("sharakat.sync_serial")
SERIAL_KEY = "source-sync:serial"
_PROCESS_LOCK = threading.Lock()
_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


class SyncQueueTimeout(RuntimeError):
    """Waited longer than SOURCE_SYNC_SERIAL_WAIT_SECONDS for the turn to sync."""


def _wait_seconds() -> float:
    return float(os.getenv("SOURCE_SYNC_SERIAL_WAIT_SECONDS", "1800"))


def wall_limit_seconds() -> int:
    """The longest one sync job may run (SYNC_JOB_WALL_LIMIT_SECONDS, default 20 minutes)."""
    return int(os.getenv("SYNC_JOB_WALL_LIMIT_SECONDS", "1200"))


def heartbeat_seconds() -> int:
    """How often a running job writes its heartbeat (SYNC_HEARTBEAT_SECONDS, default 60 s)."""
    return int(os.getenv("SYNC_HEARTBEAT_SECONDS", "60"))


def stale_after_seconds() -> int:
    """A RUNNING job whose heartbeat is older than this is stale (default 15 minutes: 15 missed heartbeats)."""
    return int(os.getenv("SYNC_STALE_AFTER_SECONDS", "900"))


def _expiry_seconds() -> int:
    # The lock outlives the longest legal run by a margin, so it can never expire under a live sync,
    # and it is released at once when a run ends or is cancelled (compare-and-delete).
    return wall_limit_seconds() + 120


def _redis():
    if not os.getenv("REDIS_URL"):
        return None
    try:
        import redis
        client = redis.Redis.from_url(os.getenv("REDIS_URL"), socket_connect_timeout=2, socket_timeout=5, decode_responses=True)
        client.ping()
        return client
    except Exception as error:  # noqa: BLE001 - the process lock still applies
        logger.warning("serial sync lock: Redis unavailable, process-local lock only (%s)", type(error).__name__)
        return None


class SerialSyncGate:
    """Async context manager: holds the serial turn for one source sync.

    The turn can be released from any thread and exactly once: the sync guard's watchdog releases it at the
    wall-clock limit, and the normal exit releases it when the sync returns. Whichever comes first wins.
    """

    def __init__(self, source_key: str):
        self.source_key = source_key
        self.token = None
        self.client = None
        self._held = False
        self._state = threading.Lock()

    def _acquire(self) -> None:
        wait = _wait_seconds()
        deadline = time.monotonic() + wait
        if not _PROCESS_LOCK.acquire(timeout=wait):
            raise SyncQueueTimeout(f"sync turn not available within {int(wait)} s")
        try:
            self.client = _redis()
            if self.client is not None:
                token = uuid.uuid4().hex
                while not self.client.set(SERIAL_KEY, token, nx=True, ex=_expiry_seconds()):
                    if time.monotonic() >= deadline:
                        raise SyncQueueTimeout(f"sync turn not available within {int(wait)} s")
                    time.sleep(0.5)
                self.token = token
            self._held = True
        except BaseException:
            _PROCESS_LOCK.release()
            raise

    def release_once(self) -> None:
        """Release the turn if this gate still holds it. Safe from any thread, any number of times."""
        with self._state:
            if not self._held:
                return
            self._held = False
        try:
            if self.client is not None and self.token is not None:
                self.client.eval(_RELEASE, 1, SERIAL_KEY, self.token)
        except Exception as error:  # noqa: BLE001 - the key expires at its TTL; the process lock must still go
            logger.error("serial turn for %s: Redis release failed (%s); the key expires at its TTL",
                         self.source_key, type(error).__name__)
        finally:
            self.token = None
            _PROCESS_LOCK.release()

    async def __aenter__(self):
        await asyncio.to_thread(self._acquire)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.release_once()
        return False
