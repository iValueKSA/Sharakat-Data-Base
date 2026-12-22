"""Long-running supervisor: ordered startup, restart-on-crash, graceful stop.

Replaces Compose's depends_on/healthcheck ordering and `restart: unless-stopped`:

    PostgreSQL ready -> Redis ready -> migrations -> API + worker + beat -> /health/ready

Dev mode (`start --dev`) starts only PostgreSQL, Redis/Garnet and the API: no
Celery worker, no beat, no migrations, so nothing collects, schedules or writes
in the background. The API is told the worker is intentionally disabled, and
/health/ready reports that explicitly.

`stop` is requested by creating run/stop.request (works identically on every
OS, without signals or consoles), which the supervisor polls.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import postgres, procs, redis_server, services
from .auto_migrate import MigrationStop
from .config import Settings, app_environment, load, validate_server_settings
from .home import PROJECT_ROOT, Layout
from .net import local_open

RESTART_LIMIT = 5            # crashes within RESTART_WINDOW before giving up on a component
RESTART_WINDOW = 600
WORKER_DRAIN_SECONDS = 120   # Compose stop_grace_period: 2m
MODE_DEFAULT = "default"
MODE_DEV = "dev"
# Read by app/main.py /health/ready; only ever set by the runtime in dev mode.
WORKER_DISABLED_ENV = "SHARAKAT_WORKER_DISABLED"
WORKER_DISABLED_DEV = "dev-mode"


STATE_REPLACE_ATTEMPTS = 5
STATE_REPLACE_BACKOFF_SECONDS = 0.1


def replace_with_retry(source, target, *, attempts: int = STATE_REPLACE_ATTEMPTS,
                       backoff: float = STATE_REPLACE_BACKOFF_SECONDS) -> None:
    """Atomic replace that tolerates a transient Windows lock on the target.

    On Windows os.replace fails with PermissionError while another process (e.g. `start` or
    `status` polling the state file) has the target open. That is momentary, not a startup
    failure: retry a bounded number of times, then raise.
    """
    for attempt in range(1, attempts + 1):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt == attempts:
                raise
            time.sleep(backoff * attempt)


def app_children(mode: str) -> tuple[str, ...]:
    """Application processes the supervisor owns in each mode."""
    return ("api",) if mode == MODE_DEV else ("api", "worker", "scheduler")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Child:
    name: str
    args: list[str]
    env: dict
    proc: subprocess.Popen | None = None
    crashes: list[float] = field(default_factory=list)
    failed: bool = False


PLAIN_START_FAILURE = "تعذّر تشغيل المنصة. لم تُخدم المنصة. راجع السجل."


class Supervisor:
    def __init__(self, layout: Layout, mode: str = MODE_DEFAULT):
        if mode not in (MODE_DEFAULT, MODE_DEV):
            raise ValueError(f"unknown supervisor mode: {mode}")
        self.layout = layout
        self.mode = mode
        self.settings: Settings = load(layout)
        self.state = {"status": "starting", "mode": mode, "started_at": _now(), "components": {}, "message": ""}
        self.children: dict[str, Child] = {}
        self.pg_bin = None
        self.redis_engine = None

    # ---------- state file (read by `status` / `start`) ----------
    def _set(self, status: str | None = None, message: str | None = None, **components) -> None:
        if status:
            self.state["status"] = status
        if message is not None:
            self.state["message"] = message
        self.state["components"].update(components)
        self.state["updated_at"] = _now()
        self.state["pid"] = os.getpid()
        temporary = self.layout.state_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, indent=2, ensure_ascii=False), encoding="utf-8")
        replace_with_retry(temporary, self.layout.state_file)

    def log(self, message: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}"
        with (self.layout.logs_dir / "supervisor.log").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    # ---------- startup ----------
    def run(self) -> int:
        self.layout.stop_request.unlink(missing_ok=True)
        procs.write_pid(self.layout.supervisor_pid, os.getpid())
        try:
            self._start_all()
        except MigrationStop as stop:
            # The platform is not served on a half-migrated database: keep one plain status page until the operator stops it.
            message = str(stop)
            self.log(f"start stopped: {message}")
            self._serve_failed_start(message, state_message=message)
            self.layout.supervisor_pid.unlink(missing_ok=True)
            return 1
        except Exception as exc:   # noqa: BLE001 - report any startup failure to the user
            detail = f"{type(exc).__name__}: {exc}"
            self.log(f"startup failed: {exc!r}")
            self._serve_failed_start(PLAIN_START_FAILURE, state_message=detail)
            self.layout.supervisor_pid.unlink(missing_ok=True)
            return 1
        self._set("running", "")
        self.log("platform running")
        try:
            self._watch()
        finally:
            self._set("stopping", "")
            self._stop_all()
            self._set("stopped", "")
            self.layout.supervisor_pid.unlink(missing_ok=True)
            self.layout.stop_request.unlink(missing_ok=True)
        return 0

    def _start_all(self) -> None:
        settings = self.settings
        problems = validate_server_settings(settings)
        if problems:
            raise RuntimeError("Server settings are invalid: " + "; ".join(problems))
        self.pg_bin = postgres.locate(settings)          # also provides pg_dump for backups
        if settings.manages_postgres:
            self._set(message="Starting PostgreSQL", postgres="starting")
            if not self.pg_bin:
                raise postgres.PostgresError("PostgreSQL binaries not found. Run the installer first.")
            postgres.init_cluster(settings, self.pg_bin, self.log)
            postgres.start(settings, self.pg_bin, self.log)
            postgres.ensure_database(settings)
            self._set(postgres="running")
        else:
            self._set(message="Connecting to the external PostgreSQL", postgres="external")
            postgres.wait_app_database(settings)
            self._set(postgres="external (reachable)")

        if settings.manages_redis:
            self._set(message="Starting Redis", redis="starting")
            self.redis_engine = redis_server.resolve(settings, install=False, log=self.log)
            if redis_server.port_in_use(settings.int("REDIS_PORT")) and not redis_server.ping(settings):
                raise redis_server.RedisError(f"Port {settings.int('REDIS_PORT')} is used by another program.")
            if not redis_server.ping(settings):
                child = Child("redis", self.redis_engine.command(settings), redis_server.engine_env(self.redis_engine))
                self.children["redis"] = child
                self._spawn(child)
                redis_server.wait_ready(settings, child.proc)
            self._set(redis=f"running ({self.redis_engine.kind})")
        else:
            self._set(message="Connecting to the external Redis", redis="external")
            redis_server.wait_ready(settings, None, timeout=60)
            self._set(redis="external (reachable)")

        env = app_environment(settings, extra_path=[p for p in (self.pg_bin,) if p])   # pg_dump for backups
        dev = self.mode == MODE_DEV
        if dev:
            env[WORKER_DISABLED_ENV] = WORKER_DISABLED_DEV
            # Dev mode never writes to the application database on its own.
            self._set(migrations="skipped (dev mode)", worker="disabled (dev mode)", scheduler="disabled (dev mode)")
        elif settings.flag("AUTO_MIGRATE"):
            # Only reached when an operator set AUTO_MIGRATE=true explicitly; the
            # default is an explicit `migrate` step. Still backup-gated.
            from . import migrate
            self.log("WARNING: AUTO_MIGRATE=true is set explicitly; migrating on start "
                     "(verified backup first). The default is the explicit `migrate` command.")
            self._set(message="WARNING: AUTO_MIGRATE=true - backing up, then applying migrations",
                      migrations="running (AUTO_MIGRATE=true)")
            summary = migrate.run_migration(settings, self.pg_bin, self.log)
            self._set(migrations=f"done (AUTO_MIGRATE=true; {summary['status']}; backup {summary.get('backup_path')})")
        else:
            # Published start: verified backup, then migrate to head before anything is served (sharakat_runtime/auto_migrate.py).
            from . import auto_migrate
            self._set(message="Checking the database before starting", migrations="checking")
            summary = auto_migrate.run_published(settings, self.pg_bin, self.log, on_wait=self._show_wait_page)
            self._set(migrations=f"{summary.get('status')}" + (f"; backup {summary.get('backup_path')}" if summary.get("backup_path") else ""))

        commands = {"api": services.api_command, "worker": services.worker_command, "scheduler": services.beat_command}
        if not dev:
            services.beat_pidfile(settings).unlink(missing_ok=True)   # we own beat; a stale file only blocks it
        for name in app_children(self.mode):
            child = Child(name, commands[name](settings), env)
            self.children[name] = child
            self._spawn(child)
            self._set(**{name: "starting"})

        self._set(message="Waiting for the platform to become ready")
        self._wait_http("/health/ready", timeout=180)
        for name in app_children(self.mode):
            self._set(**{name: "running"})

    def _end_worker_jobs(self, tree: list[int]) -> None:
        """Ends the sync jobs of the worker this run stopped, only once its whole process tree is gone.
        If any of its processes is still alive, the heartbeat rule in app/sync_recovery.py ends the jobs instead."""
        from . import sync_jobs
        if any(procs.pid_alive(pid) for pid in tree):
            self.log("the worker's processes are still running; its sync jobs are left to the heartbeat rule")
            return
        sync_jobs.interrupt_worker(self.settings, tree, self.log)

    def _show_wait_page(self):
        """Shown while a running sync finishes before the migration. The platform is not served meanwhile.
        Returns the function that closes the page."""
        from . import auto_migrate
        self._set(message=auto_migrate.WAIT_PAGE_MESSAGE)
        server = self._open_status_server(auto_migrate.WAIT_PAGE_MESSAGE)

        def close() -> None:
            if server:
                server.shutdown()
                server.server_close()
        return close

    def _serve_failed_start(self, page_message: str, *, state_message: str) -> None:
        """Every failed start: stop what started, then serve the plain status page. The state becomes «failed»
        (with the technical detail) only once the page answers. Stopping the children must not prevent the page."""
        try:
            self._stop_all()
        except Exception as exc:   # noqa: BLE001 - the page is what the people see; a stop error is logged, not fatal here
            self.log(f"stopping the started parts failed: {exc!r}")
        self._serve_status_page(page_message, on_ready=lambda: self._set("failed", state_message))

    def _open_status_server(self, message: str):
        """Starts the plain status server (503, every path) in its own thread and returns it (None if the port is busy)."""
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from . import auto_migrate
        page = auto_migrate.status_page(message)

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):   # every path, every method: the same static page
                self.send_response(503)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(page)

            do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _answer

            def log_message(self, *args):   # no request logging (no addresses in logs)
                return

        server = None
        try:
            server = ThreadingHTTPServer((self.settings.bind_address, self.settings.int("UI_PORT")), Handler)
        except OSError as exc:
            self.log(f"status page not served: port unavailable ({exc!r})")
        if server:
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
            self.log("status page served on the platform port (503)")
        return server

    def _serve_status_page(self, message: str, on_ready=None) -> None:
        """Serves ONLY the plain status page (503) on the platform port, for every path and method, until `stop`.

        No app, no data, no API: the page is static. The server runs in its own thread; the loop below only waits for the stop request.
        """
        server = self._open_status_server(message)
        if on_ready:
            on_ready()
        try:
            while not self.layout.stop_request.exists():
                time.sleep(1)
        finally:
            if server:
                server.shutdown()
                server.server_close()
            self._set("stopped", "")
            self.layout.stop_request.unlink(missing_ok=True)

    def _spawn(self, child: Child) -> None:
        child.proc = procs.spawn(child.args, self.layout.logs_dir / f"{child.name}.log", child.env, PROJECT_ROOT)
        procs.write_pid(self.layout.run_dir / f"{child.name}.pid", child.proc.pid)
        self.log(f"started {child.name} pid={child.proc.pid}")

    def _wait_http(self, path: str, timeout: float) -> None:
        url = self.settings.local_url + path
        deadline = time.monotonic() + timeout
        last = ""
        while time.monotonic() < deadline:
            api = self.children.get("api")
            if api and api.proc and api.proc.poll() is not None:
                raise RuntimeError(f"The API exited with code {api.proc.returncode}; see logs/api.log")
            try:
                with local_open(self.settings, path, timeout=5) as response:
                    if response.status == 200:
                        return
            except Exception as exc:   # noqa: BLE001
                last = str(exc)
            time.sleep(1)
        raise RuntimeError(f"The platform did not become ready at {url}: {last}")

    # ---------- watch loop ----------
    def _watch(self) -> None:
        last_pg_check = time.monotonic()
        while not self.layout.stop_request.exists():
            time.sleep(1)
            for child in self.children.values():
                if child.failed or child.proc is None or child.proc.poll() is None:
                    continue
                code = child.proc.returncode
                now = time.monotonic()
                child.crashes = [t for t in child.crashes if now - t < RESTART_WINDOW] + [now]
                self.log(f"{child.name} exited with code {code}")
                if len(child.crashes) > RESTART_LIMIT:
                    child.failed = True
                    self._set("degraded", f"{child.name} keeps crashing; see logs/{child.name}.log",
                              **{child.name: f"failed (exit {code})"})
                    continue
                time.sleep(min(30, 2 ** len(child.crashes)))
                self._spawn(child)
                self._set(**{child.name: f"restarted (after exit {code})"})
            if self.settings.manages_postgres and time.monotonic() - last_pg_check > 15:
                last_pg_check = time.monotonic()
                if not postgres.is_running(self.settings, self.pg_bin):
                    self.log("PostgreSQL is not running; restarting it")
                    try:
                        postgres.start(self.settings, self.pg_bin, self.log)
                        self._set(postgres="restarted")
                    except Exception as exc:   # noqa: BLE001
                        self._set("degraded", f"PostgreSQL restart failed: {exc}", postgres="failed")

    # ---------- shutdown (reverse order) ----------
    def _stop_all(self) -> None:
        worker = self.children.get("worker")
        worker_tree: list[int] = []
        if worker and worker.proc and worker.proc.poll() is None:
            worker_tree = procs.descendant_pids(worker.proc.pid)   # the processes this run owns, taken before the stop
            self._set(message="Letting running jobs finish", worker="stopping")
            self._celery_warm_shutdown()
            deadline = time.monotonic() + WORKER_DRAIN_SECONDS
            while worker.proc.poll() is None and time.monotonic() < deadline:
                time.sleep(1)
        for name in ("scheduler", "worker", "api"):
            child = self.children.get(name)
            if child and child.proc:
                procs.terminate(child.proc)
                self._set(**{name: "stopped"})
        if worker_tree:
            self._end_worker_jobs(worker_tree)
        redis_child = self.children.get("redis")
        if redis_child and redis_child.proc and redis_child.proc.poll() is None:
            redis_server.shutdown(self.settings)
            try:
                redis_child.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                procs.terminate(redis_child.proc)
            self._set(redis="stopped")
        if self.pg_bin and self.settings.manages_postgres:
            postgres.stop(self.settings, self.pg_bin)
            self._set(postgres="stopped")
        for name in ("api", "worker", "scheduler", "redis"):
            (self.layout.run_dir / f"{name}.pid").unlink(missing_ok=True)

    def _celery_warm_shutdown(self) -> None:
        """Ask the worker to finish its current tasks and exit (portable; no signals)."""
        env = app_environment(self.settings)
        code = ("from app.celery_app import celery_app; "
                f"celery_app.control.shutdown(destination=[{services.WORKER_NAME.replace('%h', '')!r}+__import__('socket').gethostname()])")
        try:
            procs.run([services.PYTHON, "-c", code], env=env, cwd=PROJECT_ROOT, timeout=30,
                      log_path=self.layout.logs_dir / "worker.log")
        except subprocess.TimeoutExpired:
            pass


def main(layout: Layout, mode: str = MODE_DEFAULT) -> int:
    return Supervisor(layout, mode).run()
