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
from .service_store import timestamp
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


def goal_wake_status(root):
    """Read-only, failure-isolated view of the periodic goal wake (no paths, no mutation)."""
    try:
        from . import goal_wake

        store = Store(root)
        if not store.events.is_dir():
            return {"state": "off"}
        state = goal_wake.load(store)
        if state is None:
            return {"state": "off"}
        now = utc_now()
        expired = state["enabled"] and timestamp(state["expires_at"]) <= timestamp(now)
        label = ("expired" if expired else "paused" if state["enabled"] and state["paused"]
                 else "enabled" if state["enabled"] else "stopped")
        # Probing the runner lock would create its file; only probe when it already exists.
        runner_file = goal_wake.paths(store)[2]
        runner = goal_wake.running(store) if runner_file.exists() else False
        result = state.get("last_result") or {}
        text = lambda value: value if isinstance(value, str) and len(value) <= 80 else None
        return {"state": label, "runner_active": runner,
                "interval_seconds": state["interval_seconds"], "max_runs_per_wake": state["max_runs_per_wake"],
                "wakes": state["wakes"], "max_wakes": state["max_wakes"], "expires_at": state["expires_at"],
                "last_wake_at": state["last_wake_at"], "stop_reason": text(state.get("stop_reason")),
                "scope": [item for item in state.get("scope", []) if text(item)][:50],
                "after": {key: [dep for dep in value if text(dep)]
                          for key, value in list(state.get("after", {}).items())[:50] if text(key)},
                "last_result": {"at": result.get("at"),
                                "advanced": [item for item in result.get("advanced", []) if text(item)][:50],
                                "skipped": {key: text(value) for key, value in list(result.get("skipped", {}).items())[:50]},
                                "errors": {key: text(value) for key, value in list(result.get("errors", {}).items())[:50]}
                                } if result else None}
    except Exception:
        return {"state": "unavailable"}


QUEUE_QUIET = ("", "Waiting", "Requeued")
SAFE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def queue_status(root, tasks=None):
    """Read-only, sanitized team queue summary. Never creates files and never exposes briefs or notes."""
    try:
        store = Store(root)
        path = store.directory / "team-queue" / "queue.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 5_000_000:
            return {"state": "off"}
        queue = json.loads(path.read_text(encoding="utf-8"))
        counts = {"pending": 0, "steer": 0, "blocked": 0, "dispatched": 0}
        workers = []
        for item in queue["items"][:500]:
            state = item["state"]
            if state == "queued":
                counts["blocked" if item.get("note") not in QUEUE_QUIET else "pending"] += 1
                counts["steer"] += bool(item.get("follows")) or bool(item.get("steers"))
            elif state == "failed":
                counts["blocked"] += 1
            elif state in ("dispatching", "dispatched"):
                counts["dispatched"] += 1
                session = item.get("session")
                if state == "dispatched" and isinstance(session, str) and SAFE_REF.fullmatch(session) \
                        and SAFE_REF.fullmatch(str(item["id"])) and len(workers) < 20:
                    worker = {"task": item["id"], "session": session}
                    workers.append(worker)
        if workers:
            if tasks is None:
                tasks = store.replay()[1]["tasks"]
            for worker in workers:
                if worker["task"] in tasks:
                    route = _session_route(root, worker["task"], worker["session"])
                    if "session_type" in route:
                        worker["session_type"] = route["session_type"]
        paused = bool(queue.get("paused"))
        total = sum(counts.values()) - counts["steer"]
        return {"state": "paused" if paused else "active" if total else "idle", "paused": paused,
                **counts, "workers": workers, "error": bool(queue.get("error"))}
    except Exception:
        return {"state": "unavailable"}


QUEUE_STATES = ("queued", "dispatching", "dispatched", "completed", "failed")


def _safe_text(value, limit=200):
    if isinstance(value, str) and 0 < len(value.strip()) <= limit and all(c.isprintable() or c in "\n\r\t" for c in value):
        return value.strip()
    return None


def _queue_index(root):
    """Read-only task id -> (state, session) map plus paused flag for this project only; never raises."""
    try:
        path = Store(root).directory / "team-queue" / "queue.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 5_000_000:
            return {}, False
        queue = json.loads(path.read_text(encoding="utf-8"))
        index = {}
        for item in queue["items"][:500]:
            if (isinstance(item, dict) and isinstance(item.get("id"), str) and SAFE_REF.fullmatch(item["id"])
                    and item.get("state") in QUEUE_STATES):
                session = item.get("session")
                index[item["id"]] = (item["state"], session if isinstance(session, str)
                                     and SAFE_REF.fullmatch(session) else None)
        return index, bool(queue.get("paused"))
    except Exception:
        return {}, False


def _session_route(root, task_id, session_id):
    """Read selected routing only. Listing sessions here would reconcile runtime state."""
    from . import team, team_policy
    from .service_store import ServiceJournal, safe_path
    from .sessions import worker_type

    if session_id != team.session_id(task_id):
        return {}
    try:
        sessions = safe_path(ServiceJournal(root).path / "sessions")
        path = safe_path(safe_path(sessions / session_id) / "state.json")
        if not path.is_file() or path.stat().st_size > 5_000_000:
            return {}
        record = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(record, dict) or record.get("source") != "native_worker"
                or record.get("id") != session_id or record.get("worker") != session_id):
            return {}
        provider, model = record.get("provider"), record.get("model")
        if provider not in ("codex-subscription", "claude-subscription"):
            return {}
        team_policy.validate({provider.removesuffix("-subscription"): model})
        route = {"queue_provider": provider, "queue_model": model}
        if role := worker_type(record, task_id):
            route["session_type"] = role
        return route
    except (ValueError, OSError, RecursionError):
        return {}


def task_snapshots(state, report, root=None):
    """Monitor rows plus display fields; completed_at comes only from each completed task's own state.

    Optional milestone/role/acceptance come from the ledger task. Worker links include directly
    launched teams without inventing queue state. Briefs and notes are never exposed."""
    from .team import session_id
    index, paused = _queue_index(root) if root is not None else ({}, False)
    rows = []
    for row in report["tasks"]:
        task = state["tasks"][row["id"]]
        item = {**row, **{key: task[key] for key in ("title", "dependencies", "evidence")}}
        if task["status"] == "completed" and task.get("completed_at"):
            item["completed_at"] = task["completed_at"]
        if milestone := _safe_text(task.get("milestone"), 120):
            item["milestone"] = milestone
        role = task.get("role")
        if isinstance(role, str) and SAFE_REF.fullmatch(role):
            item["role"] = role
        acceptance = task.get("acceptance")
        if isinstance(acceptance, list):
            checks = [text for text in (_safe_text(entry) for entry in acceptance[:10]) if text]
            if checks:
                item["acceptance"] = checks
        elif check := _safe_text(acceptance, 4000):
            item["acceptance"] = check
        queued = index.get(row["id"])
        if queued:
            item["queue_state"], item["queue_paused"] = queued[0], paused
            if queued[1]:
                item["queue_session"] = queued[1]
                if queued[0] in ("dispatched", "completed", "failed"):
                    item.update(_session_route(root, row["id"], queued[1]))
        elif root is not None and (sid := session_id(row["id"])) in state.get("agents", {}):
            if route := _session_route(root, row["id"], sid):
                item.update(route, queue_session=sid)
        rows.append(item)
    return rows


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
    tasks = task_snapshots(state, report, root)
    return {"schema_version": 1, "observed_at": observed, "project": state["project"],
            "tasks": tasks, "agents": list(state.get("agents", {}).values()),
            "releases": list(state["releases"].values()), "workstreams": rows,
            "projects": project_directory(root) if federation else [],
            "host_sync": host, "goal_wake": goal_wake_status(root),
            "team_queue": queue_status(root, state["tasks"]), **snapshot(root, observed)}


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
