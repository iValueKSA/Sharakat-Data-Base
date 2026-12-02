"""One default for every outbound HTTP call a source sync makes (connect, read, write and pool all bounded).

The sync clients (app/service.py) and the Furas listing lookup (app/furas_listing.py) use these values. Adapters
make their calls through the shared client, so they inherit the same limits. A sync as a whole is also bounded by
SYNC_JOB_WALL_LIMIT_SECONDS (app/sync_serial.py).
"""
from __future__ import annotations

import httpx

CONNECT_SECONDS = 15.0
READ_SECONDS = 35.0
WRITE_SECONDS = 30.0
POOL_SECONDS = 30.0
SOURCE_HTTP_TIMEOUT = httpx.Timeout(READ_SECONDS, connect=CONNECT_SECONDS, write=WRITE_SECONDS, pool=POOL_SECONDS)
# Used by the Furas identifier lookup, which uses the standard library (urllib): one value, the same read limit.
URLLIB_TIMEOUT_SECONDS = READ_SECONDS
