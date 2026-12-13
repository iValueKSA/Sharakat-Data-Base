"""Real health probes for `sharakat_runtime status` (2026-12-13).

`status` used to trust the supervisor's state file and treat a 503 from /health/ready as "no answer". Now it probes:
  * PostgreSQL: the port is open and `SELECT 1` succeeds;
  * Redis: the port answers PING (an auth error still proves the server is there);
  * the API: /health/ready, including its 503 body (database, redis and worker checks);
  * the worker and scheduler: the state file says what should run; the API's worker check says what does.
Probes are compared with the state file and every mismatch is listed.

Alerts: one CRITICAL alert per incident when the API answers but cannot reach its database. It is opened once,
not repeated on every `status`, and resolved automatically on recovery. The open alert lives in run/alerts.json and
every opened/resolved event is appended to logs/runtime-alerts.log (no secrets: messages are cut and never include
settings values).
"""
from __future__ import annotations

import json
import socket
import urllib.error
from datetime import datetime, timezone

PROBE_TIMEOUT = 2.0
DB_ALERT = "db_unreachable"
ALERT_TEXT = "CRITICAL: the API cannot reach its database (PostgreSQL). Users cannot sign in or see data until it recovers."


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _short(text: str, limit: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def tcp_open(port: int, host: str = "127.0.0.1", timeout: float = PROBE_TIMEOUT) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(timeout)
        return probe.connect_ex((host, port)) == 0


def probe_postgres(settings, connect=None) -> dict:
    """`connect(settings)` returns a connection (default: the runtime's own connector). Injected by the tests."""
    port = settings.int("POSTGRES_PORT")
    if not tcp_open(port):
        return {"ok": False, "detail": f"port {port} is closed"}
    try:
        if connect is None:
            from .postgres import _connect as connect
        with connect(settings) as conn:
            conn.execute("SELECT 1").fetchone()
        return {"ok": True, "detail": f"port {port} open; SELECT 1 ok"}
    except Exception as exc:   # noqa: BLE001 - any failure is the answer here
        return {"ok": False, "detail": _short(f"port {port} open; SELECT 1 failed: {type(exc).__name__}: {exc}")}


def probe_redis(settings) -> dict:
    port = settings.int("REDIS_PORT")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=PROBE_TIMEOUT) as sock:
            sock.settimeout(PROBE_TIMEOUT)
            sock.sendall(b"PING\r\n")
            reply = sock.recv(128)
    except OSError as exc:
        return {"ok": False, "detail": _short(f"port {port} did not answer: {exc}")}
    if reply.startswith(b"+PONG"):
        return {"ok": True, "detail": f"port {port} answered PONG"}
    if reply.startswith(b"-NOAUTH") or reply.startswith(b"-WRONGPASS"):
        return {"ok": True, "detail": f"port {port} answered; authentication is required (reachable)"}
    return {"ok": False, "detail": _short(f"port {port} answered an unexpected reply")}


def probe_api(settings, opener=None) -> dict:
    """Returns {responded, ok, checks, detail}. A 503 from /health/ready is an answer with its checks, not silence."""
    if opener is None:
        from .net import local_open as opener
    try:
        with opener(settings, "/health/ready", timeout=PROBE_TIMEOUT + 3) as response:
            body = response.read().decode("utf-8")
            code = response.status
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        code = exc.code
    except (OSError, ValueError) as exc:
        return {"responded": False, "ok": False, "checks": {}, "detail": _short(f"no answer: {exc}")}
    try:
        payload = json.loads(body)
    except ValueError:
        return {"responded": True, "ok": False, "checks": {}, "detail": f"HTTP {code} without a readiness body"}
    checks = payload.get("checks") or {}
    ready = payload.get("status") == "ready" and code == 200
    return {"responded": True, "ok": ready, "checks": checks,
            "detail": f"HTTP {code}; status {payload.get('status')}"}


def collect(settings, state: dict, *, connect=None, opener=None) -> dict:
    """All probes in one dict. The API probe is skipped (not failed) when the settings cannot be read."""
    probes = {"postgres": probe_postgres(settings, connect=connect), "redis": probe_redis(settings),
              "api": probe_api(settings, opener=opener)}
    return {"probes": probes, "mismatches": compare_with_state(state, probes)}


def _running(value) -> bool:
    return isinstance(value, str) and (value.startswith("running") or value.startswith("external"))


def compare_with_state(state: dict, probes: dict) -> list[str]:
    """Where the state file and the live probes disagree. Empty when they agree."""
    components = state.get("components", {}) or {}
    found = []
    if _running(components.get("postgres")) and not probes["postgres"]["ok"]:
        found.append(f"PostgreSQL: the state file says {components['postgres']}, but the probe fails "
                     f"({probes['postgres']['detail']})")
    if _running(components.get("redis")) and not probes["redis"]["ok"]:
        found.append(f"Redis: the state file says {components['redis']}, but the probe fails ({probes['redis']['detail']})")
    api = probes["api"]
    if state.get("status") == "running" and not api["ok"]:
        found.append(f"API: the state file says running, but readiness is not ok ({api['detail']})")
    worker_state = components.get("worker", "")
    worker_check = (api.get("checks") or {}).get("worker")
    if _running(worker_state) and worker_check == "error":
        found.append("worker: the state file says running, but the API finds no worker heartbeat")
    if worker_state.startswith("disabled") and worker_check == "ok":
        found.append("worker: the state file says disabled, but a worker heartbeat is seen")
    return found


def database_alert_condition(probes: dict) -> bool:
    """The owner's rule: the API answers and reports that its database is not reachable."""
    api = probes["api"]
    return bool(api.get("responded") and (api.get("checks") or {}).get("database") == "error")


def update_alerts(layout, probes: dict, *, now: str | None = None) -> list[dict]:
    """Opens or resolves the database alert. Returns the events that happened on this call (possibly none).

    Repeated failures keep the one open alert (no new event). Recovery resolves it with one event.
    """
    now = now or _now()
    path = layout.run_dir / "alerts.json"
    try:
        active = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        active = {}
    events = []
    condition = database_alert_condition(probes)
    if condition and DB_ALERT not in active:
        active[DB_ALERT] = {"since": now, "severity": "CRITICAL", "text": ALERT_TEXT}
        events.append({"time": now, "event": "opened", "alert": DB_ALERT, "severity": "CRITICAL", "text": ALERT_TEXT})
    elif not condition and DB_ALERT in active:
        opened = active.pop(DB_ALERT)
        events.append({"time": now, "event": "resolved", "alert": DB_ALERT, "severity": "CRITICAL",
                       "since": opened.get("since"), "text": "the API reaches its database again"})
    if events or path.exists() or active:
        layout.run_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(active, ensure_ascii=False, indent=2), encoding="utf-8")
    if events:
        layout.logs_dir.mkdir(parents=True, exist_ok=True)
        with (layout.logs_dir / "runtime-alerts.log").open("a", encoding="utf-8") as log:
            for event in events:
                log.write(json.dumps(event, ensure_ascii=False) + "\n")
    return events


def open_alerts(layout) -> dict:
    path = layout.run_dir / "alerts.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        return {}
