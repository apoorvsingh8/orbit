"""Serve Project OS state and opt-in workspace preferences on loopback."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .coordination import observations
from .model import monitor, utc_now
from .settings_api import PATH as SETTINGS_PATH, SettingsAPI, SettingsError, loopback_origin
from .store import Store, encode
from .projects import ProjectRegistry, public as project_directory
from .host_runtime import summary as host_summary

TOOLKIT = Path(__file__).resolve().parents[1]


HOST_FLAGS = {
    "waitingOnUserInput": "Codex thread is waiting for user input.",
    "waitingOnApproval": "Codex thread is waiting for approval.",
}


def enrich(row, observation):
    flags = observation.get("thread_flags", [])
    # The same UI displays authored questions and host observations with distinct labels.
    host_questions = [HOST_FLAGS.get(flag, f"Codex thread flag: {flag}") for flag in flags]
    return {**row, "thread_status": None, "thread_observed_at": None, "thread_flags": [],
            **observation, "thread_needs_attention": any(flag in HOST_FLAGS for flag in flags),
            "questions": [*row.get("questions", []), *host_questions]}


def registry(root):
    path = root / "registry/workstreams.yaml"
    if not path.is_file():
        return []
    cached = observations(root)
    return [
        enrich(row, cached.get(row["thread_ref"], {}))
        for row in json.loads(path.read_text(encoding="utf-8"))["workstreams"]
    ]


def status(root, *, federation=True):
    from .service import freshness, snapshot

    observed = utc_now()
    store = Store(root)
    rows = freshness(root, registry(root), observed)
    if store.events.is_dir():
        store.prepare(creating=False)
        _, state = store.replay()
    if not store.events.is_dir() or state["project"] is None:
        state = {"project": {"id": "project-os" if rows else root.name, "mode": "registry"},
                 "tasks": {}, "releases": {}}
    host = host_summary(root, observed)
    by_thread = {row["thread_id"]: row for row in host["activity"]["threads"]}
    for row in rows:
        activity = by_thread.get(row["thread_ref"], {})
        row.update(activity_observed_at=activity.get("observed_at"),
                   activity_updated_at=activity.get("updated_at"),
                   activity_freshness=activity.get("state", "unobserved"))
    report = monitor(state, observed, 900)
    tasks = [{**row, **{key: state["tasks"][row["id"]][key]
                        for key in ("title", "dependencies", "evidence")}} for row in report["tasks"]]
    return {"schema_version": 1, "observed_at": observed, "project": state["project"],
            "tasks": tasks, "agents": list(state.get("agents", {}).values()),
            "releases": list(state["releases"].values()), "workstreams": rows,
            "projects": project_directory(root) if federation else [],
            "host_sync": host, **snapshot(root, observed)}


def create_server(root, port, *, settings_writes=False):
    root = Path(root).resolve(strict=True)
    assets = (TOOLKIT / "workstreams/OS01/dashboard").resolve()
    settings = SettingsAPI(root, writable=settings_writes)

    class Handler(BaseHTTPRequestHandler):
        def send(self, code, payload, content_type):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
                             "frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(payload)

        def send_json(self, code, value):
            self.send(code, encode(value).encode("utf-8"), "application/json; charset=utf-8")

        def dashboard_origin(self):
            return loopback_origin(self.headers, self.server.server_port)

        def do_PUT(self):
            try:
                origin = self.dashboard_origin()
                if self.requestline.split()[1] != SETTINGS_PATH:
                    raise SettingsError(404, "Dashboard endpoint unavailable")
                self.connection.settimeout(5)
                self.send_json(200, settings.write(self.headers, self.rfile, origin))
            except SettingsError as error:
                self.send_json(error.status, {"error": str(error)})

        def do_GET(self):
            try:
                origin = self.dashboard_origin()
                parsed = urlsplit(self.path)
                path = unquote(parsed.path)
                if path == SETTINGS_PATH:
                    if self.requestline.split()[1] != SETTINGS_PATH:
                        raise SettingsError(404, "Dashboard endpoint unavailable")
                    self.send_json(200, settings.read(self.headers, origin))
                    return
            except SettingsError as error:
                self.send_json(error.status, {"error": str(error)})
                return
            except ValueError:
                self.send_json(400, {"error": "Invalid dashboard request"})
                return
            addressed = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9][A-Za-z0-9_.-]{0,79})/status", path)
            if addressed:
                try:
                    selected = ProjectRegistry(root).select(addressed[1])
                except (ValueError, KeyError, OSError):
                    self.send(404, b'{"error":"Project unavailable"}', "application/json")
                    return
            if addressed or path in {"/api/v1/status", "/api/v1/projects"}:
                try:
                    if addressed:
                        data = status(selected, federation=False)
                    elif path == "/api/v1/projects":
                        data = {"projects": project_directory(root)}
                    else:
                        data = status(root)
                    payload = encode(data).encode("utf-8")
                except (ValueError, KeyError, OSError):
                    self.send(500, b'{"error":"Unable to load workspace state"}', "application/json")
                else:
                    self.send(200, payload, "application/json; charset=utf-8")
                return
            resource = (assets / (path.lstrip("/") or "index.html")).resolve()
            if not resource.is_relative_to(assets) or not resource.is_file():
                self.send_error(404)
                return
            mime = mimetypes.guess_type(resource.name)[0] or "application/octet-stream"
            self.send(200, resource.read_bytes(), mime)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(root, port, *, settings_writes=False, on_ready=None):
    with create_server(root, port, settings_writes=settings_writes) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(url, flush=True)
        if on_ready is not None:
            on_ready(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return
