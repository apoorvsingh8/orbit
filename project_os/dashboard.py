"""Serve Orbit state and opt-in workspace preferences on loopback."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from hmac import compare_digest
import json
import mimetypes
import re
from pathlib import Path
from socketserver import TCPServer
import sqlite3
from threading import BoundedSemaphore
from time import monotonic, sleep
from urllib.parse import parse_qs, unquote, urlsplit

from . import commands, console_events
from .coordination import observations
from .model import monitor, utc_now
from .settings_api import (PATH as SETTINGS_PATH, CSRF_HEADER, SettingsAPI, SettingsError,
                           _check_origin, loopback_origin)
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


class LoopbackHTTPServer(ThreadingHTTPServer):
    def server_bind(self):
        # The listener uses a numeric address. HTTPServer's reverse DNS lookup can delay readiness.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def create_server(root, port, *, settings_writes=False):
    root = Path(root).resolve(strict=True)
    assets = (TOOLKIT / "workstreams/OS01/dashboard").resolve()
    settings = SettingsAPI(root, writable=settings_writes)
    stream_slots = BoundedSemaphore(8)

    class Handler(BaseHTTPRequestHandler):
        def log_request(self, code="-", size="-"):
            if unquote(self.path.partition("?")[0]).endswith("/api/deep-link"):
                self.log_message("dashboard link request %s %s", str(code), str(size))
            else:
                super().log_request(code, size)

        def send(self, code, payload, content_type):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; object-src 'none'; "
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

        def do_POST(self):
            try:
                origin = self.dashboard_origin()
                if self.requestline.split()[1] != "/api/commands":
                    raise SettingsError(404, "Dashboard endpoint unavailable")
                if settings.token is None:
                    raise SettingsError(403, "Dashboard commands are read-only")
                _check_origin(self.headers, origin, required=True)
                tokens = self.headers.get_all(CSRF_HEADER, [])
                if len(tokens) != 1 or not tokens[0].isascii() or not compare_digest(tokens[0], settings.token):
                    raise SettingsError(403, "Invalid dashboard command token")
                if (len(self.headers.get_all("Content-Type", [])) != 1
                        or self.headers.get_content_type() != "application/json"):
                    raise SettingsError(415, "Expected application/json")
                lengths = self.headers.get_all("Content-Length", [])
                if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0])
                        or self.headers.get_all("Transfer-Encoding") or self.headers.get_all("Content-Encoding")):
                    raise SettingsError(400, "Invalid command request length or encoding")
                size = int(lengths[0])
                if not 1 <= size <= commands.MAX_BODY:
                    raise SettingsError(413 if size else 400, "Invalid command request size")
                self.connection.settimeout(5)
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise SettingsError(400, "Incomplete command request")
                response = commands.dispatch(root, commands.decode(raw))
            except SettingsError as error:
                response = error.status, commands.failure(commands.CommandError("http_rejected", str(error), error.status))
            except commands.CommandError as error:
                response = error.status, commands.failure(error)
            except OSError:
                error = commands.CommandError("request_unavailable", "Unable to read command request", 400)
                response = error.status, commands.failure(error)
            self.send_json(*response)

        def stream_events(self, query, origin):
            if not re.fullmatch(r"/api/events(?:\?[^\s#]*)?", self.requestline.split()[1]):
                raise SettingsError(404, "Dashboard endpoint unavailable")
            _check_origin(self.headers, origin, required=False)
            options = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2) if query else {}
            if options.keys() - {"project", "after"} or any(len(values) != 1 for values in options.values()):
                raise SettingsError(400, "Use one project and one replay cursor")
            headers = self.headers.get_all("Last-Event-ID", [])
            previous = (headers or options.get("after", [None]))[0]
            if len(headers) > 1 or (previous is not None and not 0 < len(previous) <= 80):
                raise SettingsError(400, "Invalid replay cursor")
            if not stream_slots.acquire(blocking=False):
                raise SettingsError(503, "Event stream capacity reached")
            try:
                selection = options.get("project", [None])[0]
                store, project = commands.workspace(root, selection)
                try:
                    events = console_events.read_events(store, project, previous)
                except (OSError, ValueError, sqlite3.Error):
                    raise SettingsError(503, "Event feed unavailable") from None
                self.connection.settimeout(3)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.close_connection = True
                deadline = monotonic() + 15
                heartbeat = 0
                try:
                    while True:
                        for name, event in events:
                            previous = event["cursor"]
                            body = json.dumps(event, separators=(",", ":"))
                            self.wfile.write(f"id: {previous}\nevent: {name}\ndata: {body}\n\n".encode("utf-8"))
                        now = monotonic()
                        if now >= deadline:
                            return
                        if not events and now >= heartbeat:
                            self.wfile.write(b": heartbeat\n\n")
                            heartbeat = now + 4
                        self.wfile.flush()
                        sleep(0.4)
                        if selection is not None and ProjectRegistry(root).select(selection) != store.root:
                            return
                        events = console_events.read_events(store, project, previous)
                except (OSError, ValueError, KeyError, sqlite3.Error):
                    return
            finally:
                stream_slots.release()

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
                if path == "/api/console":
                    if not re.fullmatch(r"/api/console(?:\?[^\s#]*)?", self.requestline.split()[1]):
                        raise SettingsError(404, "Dashboard endpoint unavailable")
                    _check_origin(self.headers, origin, required=False)
                    arguments = (parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
                                 if parsed.query else {})
                    if arguments and set(arguments) != {"project"}:
                        raise SettingsError(400, "Use a single project query parameter")
                    data = commands.console(root, arguments["project"][0] if arguments else None)
                    self.send_json(200, {**data, "writable": settings.token is not None, "csrf_token": settings.token})
                    return
                if path == "/api/deep-link":
                    from .deep_links import LinkError, query_target

                    if not re.fullmatch(r"/api/deep-link\?[^\s#]+", self.requestline.split()[1]):
                        raise SettingsError(400, "Invalid dashboard link")
                    _check_origin(self.headers, origin, required=False)
                    try:
                        target = query_target(root, parsed.query)
                    except LinkError as error:
                        self.send_json(error.status, {"error": error.code, "message": str(error)})
                    else:
                        self.send_json(200, target)
                    return
                if path == "/api/events":
                    self.stream_events(parsed.query, origin)
                    return
                if self.requestline.split()[1] == "/api/monitor":
                    _check_origin(self.headers, origin, required=False)
                    from .governance import remote_snapshot

                    credentials = self.headers.get_all("Authorization", [])
                    try:
                        if len(credentials) != 1:
                            raise ValueError("Monitoring authorization required")
                        data = remote_snapshot(root, credentials[0])
                    except (OSError, ValueError):
                        raise SettingsError(403, "Monitoring authorization required") from None
                    self.send_json(200, data)
                    return
            except SettingsError as error:
                self.send_json(error.status, {"error": str(error)})
                return
            except commands.CommandError as error:
                self.send_json(error.status, commands.failure(error))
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
            mime = {".svg": "image/svg+xml", ".woff2": "font/woff2"}.get(resource.suffix)
            mime = mime or mimetypes.guess_type(resource.name)[0] or "application/octet-stream"
            self.send(200, resource.read_bytes(), mime)

    return LoopbackHTTPServer(("127.0.0.1", port), Handler)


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
