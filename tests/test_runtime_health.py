"""Runtime health probes and the database alert (sharakat_runtime/health.py), with simulated failures.

No real PostgreSQL or Redis is needed: closed ports are real closed ports, reachable ports are local test sockets,
and API replies are fakes. The alert is checked across a failure, repeated failures and recovery.
"""
from __future__ import annotations

import io
import json
import socket
import threading
import urllib.error
from types import SimpleNamespace

from sharakat_runtime import health


class _Settings:
    def __init__(self, postgres_port: int, redis_port: int):
        self._ports = {"POSTGRES_PORT": postgres_port, "REDIS_PORT": redis_port}
        self.local_url = "http://127.0.0.1:1"

    def int(self, key: str) -> int:
        return self._ports[key]


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class _Listener:
    """A local TCP server that answers each connection with `reply` (or accepts and stays silent when None)."""

    def __init__(self, reply: bytes | None):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.reply = reply
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                if self.reply is not None:
                    conn.recv(64)
                    conn.sendall(self.reply)

    def close(self):
        self.sock.close()


class _Response:
    def __init__(self, body: dict, status: int = 200):
        self._body = json.dumps(body).encode("utf-8")
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _api_opener(status: int, body: dict):
    def opener(settings, path, timeout=10):
        if status == 200:
            return _Response(body, 200)
        raise urllib.error.HTTPError(settings.local_url + path, status, "Service Unavailable", {},
                                     io.BytesIO(json.dumps(body).encode("utf-8")))
    return opener


def _unreachable_opener(settings, path, timeout=10):
    raise urllib.error.URLError("connection refused")


_NOT_READY = {"status": "not_ready", "checks": {"database": "error", "redis": "ok", "worker": "error"}}
_READY = {"status": "ready", "checks": {"database": "ok", "redis": "ok", "worker": "ok"}}


def _layout(tmp_path):
    run, logs = tmp_path / "run", tmp_path / "logs"
    run.mkdir()
    logs.mkdir()
    return SimpleNamespace(run_dir=run, logs_dir=logs)


def _probes(postgres_ok=True, api=None, redis_ok=True):
    api = api or {"responded": True, "ok": True, "checks": {"database": "ok"}, "detail": "HTTP 200"}
    return {"postgres": {"ok": postgres_ok, "detail": "x"}, "redis": {"ok": redis_ok, "detail": "x"}, "api": api}


# ---------- PostgreSQL and Redis ----------
def test_a_closed_postgres_port_is_reported_as_closed_not_as_ok():
    settings = _Settings(_closed_port(), _closed_port())
    result = health.probe_postgres(settings)
    assert result["ok"] is False and "closed" in result["detail"]


def test_postgres_ok_needs_the_port_and_a_successful_select():
    listener = _Listener(reply=None)
    try:
        class _Conn:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql):
                assert sql == "SELECT 1"
                return SimpleNamespace(fetchone=lambda: (1,))

        result = health.probe_postgres(_Settings(listener.port, 1), connect=lambda settings: _Conn())
        assert result["ok"] is True and "SELECT 1 ok" in result["detail"]
    finally:
        listener.close()


def test_postgres_port_open_but_query_fails_is_a_failure_with_the_reason():
    listener = _Listener(reply=None)
    try:
        def broken(settings):
            raise RuntimeError("the database system is starting up")

        result = health.probe_postgres(_Settings(listener.port, 1), connect=broken)
        assert result["ok"] is False and "starting up" in result["detail"] and "SELECT 1 failed" in result["detail"]
    finally:
        listener.close()


def test_redis_pong_is_ok_and_a_silent_or_closed_port_is_not():
    listener = _Listener(reply=b"+PONG\r\n")
    try:
        assert health.probe_redis(_Settings(1, listener.port))["ok"] is True
    finally:
        listener.close()
    assert health.probe_redis(_Settings(1, _closed_port()))["ok"] is False


def test_redis_that_asks_for_a_password_is_reachable_not_broken():
    listener = _Listener(reply=b"-NOAUTH Authentication required.\r\n")
    try:
        result = health.probe_redis(_Settings(1, listener.port))
        assert result["ok"] is True and "authentication" in result["detail"]
    finally:
        listener.close()


# ---------- the API readiness body, including its 503 ----------
def test_a_503_readiness_answer_is_read_not_treated_as_silence():
    result = health.probe_api(_Settings(1, 1), opener=_api_opener(503, _NOT_READY))
    assert result["responded"] is True and result["ok"] is False
    assert result["checks"]["database"] == "error"


def test_a_ready_api_is_ok_and_an_unreachable_api_has_not_responded():
    ready = health.probe_api(_Settings(1, 1), opener=_api_opener(200, _READY))
    assert ready["ok"] is True and ready["responded"] is True
    gone = health.probe_api(_Settings(1, 1), opener=_unreachable_opener)
    assert gone["responded"] is False and gone["ok"] is False


# ---------- comparison with the state file ----------
def test_state_file_claims_that_disagree_with_the_probes_are_listed():
    state = {"status": "running", "components": {"postgres": "running", "redis": "running", "worker": "running"}}
    probes = _probes(postgres_ok=False, redis_ok=True, api={"responded": True, "ok": False,
                                                           "checks": {"database": "error", "worker": "error"},
                                                           "detail": "HTTP 503"})
    found = health.compare_with_state(state, probes)
    assert any(item.startswith("PostgreSQL:") for item in found)
    assert any(item.startswith("API:") for item in found)
    assert any(item.startswith("worker:") for item in found)
    assert not any(item.startswith("Redis:") for item in found)


def test_a_consistent_state_and_probes_give_no_mismatch():
    state = {"status": "running", "components": {"postgres": "running", "redis": "running", "worker": "disabled (dev mode)"}}
    assert health.compare_with_state(state, _probes()) == []


def test_a_disabled_worker_seen_alive_is_a_mismatch():
    state = {"status": "running", "components": {"worker": "disabled (dev mode)"}}
    probes = _probes(api={"responded": True, "ok": True, "checks": {"worker": "ok"}, "detail": "HTTP 200"})
    assert health.compare_with_state(state, probes) == ["worker: the state file says disabled, but a worker heartbeat is seen"]


# ---------- the database alert: one, deduplicated, resolved on recovery ----------
def _db_down():
    return _probes(api={"responded": True, "ok": False, "checks": {"database": "error"}, "detail": "HTTP 503"})


def test_one_critical_alert_opens_once_then_resolves_on_recovery(tmp_path):
    layout = _layout(tmp_path)
    opened = health.update_alerts(layout, _db_down(), now="2026-12-13T10:00:00+00:00")
    assert [e["event"] for e in opened] == ["opened"] and opened[0]["severity"] == "CRITICAL"

    again = health.update_alerts(layout, _db_down(), now="2026-12-13T10:01:00+00:00")
    assert again == [], "a repeated failure must not add a second alert"
    assert list(health.open_alerts(layout)) == [health.DB_ALERT]

    recovered = health.update_alerts(layout, _probes(), now="2026-12-13T10:05:00+00:00")
    assert [e["event"] for e in recovered] == ["resolved"] and recovered[0]["since"] == "2026-12-13T10:00:00+00:00"
    assert health.open_alerts(layout) == {}
    log_lines = (layout.logs_dir / "runtime-alerts.log").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["event"] for line in log_lines] == ["opened", "resolved"]


def test_an_unreachable_api_does_not_open_the_database_alert(tmp_path):
    layout = _layout(tmp_path)
    silent = _probes(api={"responded": False, "ok": False, "checks": {}, "detail": "no answer"})
    assert health.update_alerts(layout, silent) == []
    assert health.open_alerts(layout) == {}


def test_recovery_without_an_open_alert_writes_nothing(tmp_path):
    layout = _layout(tmp_path)
    assert health.update_alerts(layout, _probes()) == []
    assert not (layout.run_dir / "alerts.json").exists()
    assert not (layout.logs_dir / "runtime-alerts.log").exists()


def test_the_alert_text_has_no_settings_values_or_secrets(tmp_path):
    layout = _layout(tmp_path)
    health.update_alerts(layout, _db_down())
    text = (layout.run_dir / "alerts.json").read_text(encoding="utf-8")
    assert "password" not in text.lower() and "secret" not in text.lower()
