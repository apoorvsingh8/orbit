"""Start, verify, and stop one installed loopback dashboard per workspace."""

import argparse
from contextlib import contextmanager
import errno
import fcntl
from hashlib import sha256
from hmac import compare_digest
import json
import os
from pathlib import Path
import re
from secrets import token_urlsafe
import socket
from socketserver import StreamRequestHandler, TCPServer
import subprocess
import sys
from threading import Event, Thread
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from .service_store import read, replace, safe_path
from .store import Store


LOOPBACK = "127.0.0.1"
RELEASE = re.compile(r"[0-9a-f]{64}")
STARTUP_TIMEOUT = 12


def current_release(install_dir):
    key = safe_path(install_dir / "current").read_text(encoding="utf-8").strip()
    if not RELEASE.fullmatch(key):
        raise ValueError("Invalid installation record")
    root = install_dir / "releases" / key
    if root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError("Invalid installed release")
    return root


@contextmanager
def worker_lock(runtime):
    path = safe_path(runtime / "worker.lock")
    desc = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(desc, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(desc)


def control(state, command):
    port = state.get("control_port")
    key = state.get("key")
    if type(port) is not int or not 1 <= port <= 65535 or not isinstance(key, str):
        return False
    payload = json.dumps({"key": key, "command": command}).encode("ascii") + b"\n"
    try:
        with socket.create_connection((LOOPBACK, port), timeout=1) as client:
            client.sendall(payload)
            with client.makefile("rb") as response:
                return response.readline(16) == b"ok\n"
    except OSError:
        return False


def working(state):
    url = state.get("url", "")
    if not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/", url) or not control(state, "status"):
        return False
    try:
        with build_opener(ProxyHandler({})).open(url + "api/v1/status", timeout=2) as response:
            data = json.load(response)
        project = data.get("project") if isinstance(data, dict) else None
        return isinstance(project, dict) and bool(state.get("project_id")) and project.get("id") == state["project_id"]
    except (OSError, URLError, ValueError):
        return False


def worker(root, runtime, preferred_port, key):
    from .dashboard import create_server

    project = Store(root).replay()[1]["project"]
    if not project:
        raise ValueError("Dashboard workspace is incomplete")

    stop_requested = Event()

    class Handler(StreamRequestHandler):
        def handle(self):
            self.request.settimeout(2)
            try:
                request = json.loads(self.rfile.readline(2048))
                if (not isinstance(request, dict) or not isinstance(request.get("key"), str)
                        or not compare_digest(request["key"], key)):
                    return
                command = request.get("command")
                if command not in ("status", "stop"):
                    return
                if command == "stop":
                    stop_requested.set()
                self.wfile.write(b"ok\n")
            except (OSError, ValueError, TypeError):
                return

    with worker_lock(runtime):
        try:
            http_server = create_server(root, preferred_port, settings_writes=True)
        except OSError as error:
            if not preferred_port or error.errno != errno.EADDRINUSE:
                raise
            http_server = create_server(root, 0, settings_writes=True)

        with http_server, TCPServer((LOOPBACK, 0), Handler) as control_server:
            thread = Thread(target=control_server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://{LOOPBACK}:{http_server.server_port}"
                replace(runtime / "state.json", {"key": key, "control_port": control_server.server_address[1],
                        "url": url + "/", "workspace": str(root), "project_id": project["id"],
                        "release": Path(__file__).resolve().parents[1].name})
                print(url, flush=True)
                http_server.timeout = 0.25
                while not stop_requested.is_set():
                    http_server.handle_request()
            except KeyboardInterrupt:
                pass
            finally:
                control_server.shutdown()
                thread.join()


def stop(runtime, state):
    if not control(state, "stop"):
        if worker_active(runtime):
            raise ValueError("The dashboard is running without a reachable control connection")
        return
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            with worker_lock(runtime):
                return
        except BlockingIOError:
            time.sleep(0.1)
    raise ValueError("The dashboard did not stop in time")


def worker_active(runtime):
    try:
        with worker_lock(runtime):
            return False
    except BlockingIOError:
        return True


def dashboard(install_dir, workspace, action, port):
    key = sha256(os.fsencode(workspace)).hexdigest()
    runtime = install_dir / "dashboards" / key
    if not runtime.exists() and action != "open":
        return {"status": "stopped", "workspace": str(workspace)}
    for path in (runtime.parent, runtime):
        if path.is_symlink():
            raise ValueError("Dashboard state cannot be a symlink")
        path.mkdir(mode=0o700, exist_ok=True)
        if path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
            raise ValueError("Dashboard state must be private")
    state_path = runtime / "state.json"
    state = read(state_path, {})
    if not isinstance(state, dict) or (state and state.get("workspace") != str(workspace)):
        raise ValueError("Dashboard workspace does not match saved state")
    running = control(state, "status")
    if action == "stop":
        stop(runtime, state)
        return {"status": "stopped", "workspace": str(workspace)}
    if action == "status":
        if running:
            return {"status": "running" if working(state) else "unavailable",
                    "url": state["url"], "workspace": str(workspace)}
        return {"status": "unavailable" if worker_active(runtime) else "stopped", "workspace": str(workspace)}
    release = current_release(install_dir)
    if not (workspace / ".project-os" / "events").is_dir():
        raise ValueError("Run setup for this workspace before opening its dashboard")
    if running and state.get("release") == release.name and working(state):
        return {"status": "running", "url": state["url"], "workspace": str(workspace), "reused": True}
    if running:
        stop(runtime, state)
    if worker_active(runtime):
        raise ValueError("Another dashboard is starting or unreachable for this workspace")
    token = token_urlsafe(32)
    replace(runtime / "launch.json", {"key": token})
    runner = ("import runpy,sys; sys.path.insert(0,sys.argv.pop(1));"
              "runpy.run_module('project_os.dashboard_launcher', run_name='__main__')")
    fd = os.open(safe_path(runtime / "dashboard.log"), os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as log:
        process = subprocess.Popen([sys.executable, "-I", "-B", "-c", runner, str(release),
                                    str(workspace), str(runtime), str(port)], cwd=release,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + STARTUP_TIMEOUT
    try:
        while process.poll() is None and time.monotonic() < deadline:
            state = read(state_path, {})
            if state.get("key") == token and working(state):
                return {"status": "running", "url": state["url"], "workspace": str(workspace), "reused": False}
            time.sleep(0.1)
    except BaseException:
        if process.poll() is None:
            process.terminate()
        raise
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    raise ValueError(f"Dashboard did not become ready. See {runtime / 'dashboard.log'}")


def dashboard_for_link(install_dir, workspace, port, *, start):
    """Reuse a verified managed dashboard or explicitly open a stopped one."""
    from .onboarding import verify_release

    verify_release(install_dir)
    state = dashboard(install_dir, workspace, "status", port)
    if state["status"] == "running":
        return state["url"]
    if state["status"] != "stopped":
        raise ValueError("The managed dashboard is unavailable")
    if not start:
        return None
    return dashboard(install_dir, workspace, "open", port)["url"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("port", type=int)
    args = parser.parse_args()
    worker(args.workspace, args.runtime, args.port, read(args.runtime / "launch.json", {})["key"])


if __name__ == "__main__":
    main()
