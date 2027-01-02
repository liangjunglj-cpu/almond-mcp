"""The background Almond that the command line talks to (``almond-mcp read`` / ``edit`` / ``tools``).

Loading Almond takes several seconds, and a simulation started with background=true lives in the process that
started it. So the first command starts one Almond in the background, the next ones reuse it, and it closes
itself after ALMOND_IDLE_MINUTES (30) without a command. It listens on 127.0.0.1 only, on a free port, and
answers only requests that carry the token it wrote to the user's own data folder (tools-server.json).

Client functions use the standard library only, so a command starts fast.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import __version__, paths

HOST = "127.0.0.1"
RUN_DIR_ENV = "ALMOND_RUN_DIR"
IDLE_ENV = "ALMOND_IDLE_MINUTES"
START_TIMEOUT_S = 120.0
MAX_REQUEST_BYTES = 20_000_000


class BackgroundError(RuntimeError):
    """The background Almond could not be started or reached."""


def run_dir() -> Path:
    folder = Path(os.environ.get(RUN_DIR_ENV) or paths.user_data_dir())
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def state_path() -> Path:
    return run_dir() / "tools-server.json"


def log_path() -> Path:
    return run_dir() / "tools-server.log"


def identity() -> str:
    """Changes with Almond's version, code or settings, so a command never talks to an outdated process."""
    package = Path(__file__).resolve().parent
    newest = max(p.stat().st_mtime_ns for p in package.rglob("*.py"))
    settings = sorted((k, v) for k, v in os.environ.items()
                      if k.startswith(("RHINO_MCP_", "ALMOND_")) or k == "CHESTNUT_URL")
    text = json.dumps([__version__, str(package), newest, settings])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ── Client ──────────────────────────────────────────────────────────────────

def _state() -> dict | None:
    try:
        state = json.loads(state_path().read_text(encoding="utf-8"))
        return state if {"port", "token"} <= state.keys() else None
    except (OSError, ValueError, AttributeError):
        return None


def _post(state: dict, message: dict, timeout: float | None) -> dict:
    connection = http.client.HTTPConnection(HOST, state["port"], timeout=timeout)
    try:
        connection.request("POST", "/", json.dumps(message).encode("utf-8"),
                           {"Authorization": f"Bearer {state['token']}", "Content-Type": "application/json"})
        reply = connection.getresponse()
        body = reply.read()
        if reply.status != 200:
            raise BackgroundError(f"background Almond refused the request ({reply.status})")
        return json.loads(body)
    finally:
        connection.close()


def ping() -> dict | None:
    """The running background Almond's status, or None."""
    state = _state()
    if state is None:
        return None
    try:
        return _post(state, {"op": "ping"}, 5.0)
    except (OSError, ValueError, http.client.HTTPException, BackgroundError):
        return None


def stop(timeout: float = 15.0) -> bool:
    """Close the background Almond. False when none was running."""
    state = _state()
    if state is None or ping() is None:
        return False
    try:
        _post(state, {"op": "stop"}, 5.0)
    except (OSError, http.client.HTTPException):
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _state() != state or ping() is None:
            return True
        time.sleep(0.1)
    raise BackgroundError("the background Almond did not close; try again in a moment")


def _spawn() -> subprocess.Popen:
    command = [sys.executable, "-m", "almond_mcp.background"]
    env = dict(os.environ)
    root = str(Path(__file__).resolve().parents[1])  # so a checkout that is only on sys.path works too
    env["PYTHONPATH"] = os.pathsep.join(p for p in (root, env.get("PYTHONPATH")) if p)
    options: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stderr": subprocess.STDOUT,
                               "cwd": str(run_dir()), "env": env}
    with open(log_path(), "ab") as log:
        options["stdout"] = log
        if sys.platform != "win32":
            return subprocess.Popen(command, start_new_session=True, **options)
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:  # outlive a terminal that closes everything started in it
            return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
        except OSError:
            return subprocess.Popen(command, creationflags=flags, **options)


def ensure(notify=None) -> dict:
    """The connection to a current background Almond, starting one when needed."""
    wanted = identity()
    status = ping()
    if status and status.get("identity") == wanted:
        return _state()
    if status:
        if status.get("busy"):
            raise BackgroundError("Almond was updated or its settings changed while a simulation is still running in "
                                  "the background. Wait for it, or run: almond-mcp background stop")
        stop()
    if notify:
        notify("Starting Almond in the background (first command only)...")
    if log_path().exists() and log_path().stat().st_size > 2_000_000:
        try:
            log_path().unlink()
        except OSError:
            pass
    child, spawned = _spawn(), time.monotonic()
    deadline = spawned + START_TIMEOUT_S
    while time.monotonic() < deadline:
        status = ping()
        if status and status.get("identity") == wanted:
            return _state()
        if child.poll() not in (None, 0):
            raise BackgroundError(f"Almond could not start in the background. Its log: {log_path()}")
        # Exit 0 means another Almond held the lock: one that is starting, so wait for it, or one that was
        # just closing, so after a while try again.
        if child.poll() == 0 and time.monotonic() - spawned > 3:
            child, spawned = _spawn(), time.monotonic()
        time.sleep(0.15)
    raise BackgroundError(f"Almond took too long to start in the background. Its log: {log_path()}")


def request(message: dict, notify=None) -> dict:
    state = ensure(notify)
    try:
        return _post(state, message, None)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise BackgroundError(f"lost contact with the background Almond ({exc}). If the command changes the model, "
                              f"check Rhino before repeating it. Its log: {log_path()}") from exc


# ── Server ──────────────────────────────────────────────────────────────────

def _take_lock():
    """An OS lock held until this process ends, or None when another background Almond holds it."""
    handle = open(run_dir() / "tools-server.lock", "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def _patiently(action) -> None:
    """Windows refuses to replace or delete a file while a command is reading it, so try for a moment."""
    for _ in range(100):
        try:
            return action()
        except FileNotFoundError:
            return None
        except PermissionError:
            time.sleep(0.02)
    return action()


def _write_state(state: dict) -> None:
    temporary = state_path().with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f)
    _patiently(lambda: os.replace(temporary, state_path()))


def _simulations_running() -> bool:
    from . import environment_tools
    return any(job.get("state") == "running" for job in list(environment_tools.JOBS.values()))


def make_handler(token: str, port_of, answer):
    """The HTTP handler: one POST with the token; everything else is refused."""
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def _reply(self, status: int, data: dict) -> None:
            body = json.dumps(data, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802 - the base class names it
            sent = self.headers.get("Authorization", "")
            # Web pages cannot read the token; refusing browser requests and other host names is a second lock.
            if (self.headers.get("Origin") or self.headers.get("Host") != f"{HOST}:{port_of()}"
                    or not hmac.compare_digest(sent.encode("utf-8", "replace"), f"Bearer {token}".encode())):
                return self._reply(403, {"error": "refused"})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._reply(411, {"error": "length required"})
            if not 0 < length <= MAX_REQUEST_BYTES:
                return self._reply(413, {"error": "too large"})
            try:
                message = json.loads(self.rfile.read(length))
                if not isinstance(message, dict):
                    raise ValueError
            except ValueError:
                return self._reply(400, {"error": "not a JSON object"})
            try:
                return self._reply(200, answer(message))
            except Exception as exc:  # noqa: BLE001 - one bad request must not end the process
                import traceback
                traceback.print_exc()
                return self._reply(200, {"ok": False, "data": {"status": "error",
                                                               "message": f"{type(exc).__name__}: {exc}"}})

        def log_message(self, *args) -> None:
            pass

    return Handler


def serve() -> int:
    lock = _take_lock()
    if lock is None:
        return 0
    import asyncio
    from http.server import ThreadingHTTPServer

    started_as = identity()
    for env_var in paths.LIBRARY_DIRS:
        paths.resolve_dir(env_var)
    from . import compact, server as almond, tool_catalogue, tool_cli

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True, name="almond-tools").start()

    def wait(coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, loop).result()

    tools = wait(tool_catalogue.records(almond.mcp))
    token = secrets.token_urlsafe(32)
    idle_s = float(os.environ.get(IDLE_ENV) or 30) * 60
    last, active, guard = [time.monotonic()], [0], threading.Lock()

    def answer(message: dict) -> dict:
        op = message.get("op")
        if op == "ping":
            return {"ok": True, "pid": os.getpid(), "version": __version__, "identity": started_as,
                    "busy": active[0] > 0 or _simulations_running(), "tools": len(tools)}
        if op == "stop":
            threading.Thread(target=httpd.shutdown, daemon=True).start()
            return {"ok": True}
        with guard:
            active[0] += 1
        try:
            if op == "guide":
                return {"ok": True, "data": almond.mcp.instructions}
            if op == "find":
                return {"ok": True, "data": compact.find_text(tools, message.get("query", ""), message.get("names"),
                                                              message.get("limit", 5))}
            if op == "call":
                name = message.get("tool", "")
                arguments = message.get("arguments")
                if name in tools:
                    try:
                        arguments = tool_cli.build_arguments(tools[name].schema, arguments, message.get("pairs") or [],
                                                             message.get("cwd") or "")
                    except ValueError as exc:
                        return {"ok": False, "data": {"status": "error", "message": str(exc),
                                                      "usage": tool_catalogue.signature(tools[name])}}
                data, ok = wait(compact.run_named(almond.mcp, name, arguments, bool(message.get("read_only")),
                                                  "almond-mcp edit"))
                return {"ok": ok, "data": data}
            return {"ok": False, "data": {"status": "error", "message": f"unknown request {op!r}"}}
        finally:
            with guard:
                active[0] -= 1
                last[0] = time.monotonic()

    port = [0]
    httpd = ThreadingHTTPServer((HOST, 0), make_handler(token, lambda: port[0], answer))
    httpd.daemon_threads = True
    port[0] = httpd.server_address[1]

    def close_when_idle() -> None:
        while True:
            time.sleep(min(15.0, max(0.2, idle_s / 4)))
            if active[0] == 0 and time.monotonic() - last[0] > idle_s and not _simulations_running():
                httpd.shutdown()
                return

    threading.Thread(target=close_when_idle, daemon=True).start()
    _write_state({"port": port[0], "token": token, "pid": os.getpid(), "version": __version__})
    try:
        httpd.serve_forever(poll_interval=0.2)
    finally:
        try:
            _patiently(state_path().unlink)
        except OSError:
            pass
        lock.close()
    return 0


if __name__ == "__main__":
    # A simulation thread must not keep a closed process alive.
    code = serve()
    sys.stdout.flush()
    os._exit(code)
