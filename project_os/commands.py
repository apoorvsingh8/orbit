"""Workspace-bound commands shared by the local CLI, agents, and dashboard."""

from contextlib import contextmanager
from hashlib import sha256
from importlib import import_module
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3

from . import console_events
from .model import utc_now
from .portability import WINDOWS, file_lock, sync_directory
from .projects import ProjectRegistry, public as enrolled_projects
from .service_store import read, replace, safe_path
from .store import Store


VERSION = 1
MAX_BODY = 64 * 1024
NAMESPACES = {"lifecycle": "lifecycle", "planning": "planning", "capabilities": "capabilities",
              "memory": "memory", "parallel": "parallel", "governance": "governance",
              "tools": "tools_runtime", "integrations": "integrations", "sessions": "sessions",
              "intelligence": "intelligence", "orchestrator": "orchestrator", "portfolio": "portfolio",
              "repository": "repository", "quality": "quality", "workspace": "workspace",
              "subscriptions": "subscriptions", "pathways": "pathways"}
ACTION = re.compile(r"[a-z][a-z0-9_]{0,31}(?:\.[a-z][a-z0-9_-]{0,47}){1,3}")
IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
CONSOLE_VIEWS = {"planning": "planning.list", "capabilities": "capabilities.list",
                 "governance": "governance.inbox", "parallel": "parallel.status",
                 "memory": "memory.status", "integrations": "integrations.list",
                 "sessions": "sessions.list", "intelligence": "intelligence.list",
                 "orchestrator": "orchestrator.list", "portfolio": "portfolio.list",
                 "repository": "repository.list", "quality": "quality.list",
                 "workspace": "workspace.list", "subscriptions": "subscriptions.list"}
LIVE_READS = frozenset({
    *CONSOLE_VIEWS.values(), "planning.show", "planning.trace", "planning.artifact",
    "memory.list", "memory.context", "memory.search", "memory.resume", "memory.export-preview",
    "memory.workflow-preview",
    "memory.export", "governance.status", "governance.audit", "parallel.summary",
    "parallel.notifications", "parallel.preview", "capabilities.usage", "lifecycle.diagnostics",
    "lifecycle.projects.list", "lifecycle.projects.select", "lifecycle.templates.list",
    "lifecycle.onboarding.status", "lifecycle.guide.status", "lifecycle.templates.show",
    "tools.list", "tools.preview", "tools.status",
    "integrations.catalog", "integrations.recommend", "integrations.select", "integrations.validate",
    "integrations.preview", "integrations.receipt",
    "sessions.status", "sessions.show", "sessions.preview", "sessions.result",
    "orchestrator.show", "orchestrator.events", "orchestrator.suggest",
    "portfolio.status", "portfolio.route", "portfolio.readiness",
    "intelligence.status", "intelligence.search", "intelligence.context-pack", "intelligence.resolve-pack",
    "intelligence.impact", "intelligence.reuse", "intelligence.performance", "intelligence.advise",
    "repository.inspect", "repository.show", "repository.pr", "quality.preview", "quality.status", "quality.gate",
    "workspace.show", "subscriptions.history", "subscriptions.route",
    "pathways.preview", "pathways.show",
})


class CommandError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def failure(error, *, request_id=None, action=None, project_id=None):
    return {"schema_version": VERSION, "request_id": request_id, "action": action,
            "project_id": project_id, "ok": False,
            "error": {"code": error.code, "message": str(error)}}


def _object(entries):
    value = {}
    for key, item in entries:
        if key in value:
            raise ValueError("Duplicate JSON key")
        value[key] = item
    return value


def _constant(value):
    raise ValueError("Invalid JSON constant")


def _float(value):
    number = float(value)
    if not isfinite(number):
        raise ValueError("Invalid JSON number")
    return number


def decode(raw):
    if not raw or len(raw) > MAX_BODY:
        raise CommandError("invalid_size", "Provide one JSON request of up to 64 KiB", 413 if raw else 400)
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                           parse_constant=_constant, parse_float=_float)
        json.dumps(value, ensure_ascii=False).encode("utf-8")
        return value
    except (ValueError, RecursionError):
        raise CommandError("invalid_json", "Expected one UTF-8 JSON object") from None


def _valid_id(value):
    return isinstance(value, str) and IDENTITY.fullmatch(value) is not None


def envelope(request):
    fields = {"action", "request_id", "payload"}
    if not isinstance(request, dict) or not fields <= request.keys() <= fields | {"schema_version"}:
        raise CommandError("invalid_envelope", "Expected action, request_id and payload")
    version = request.get("schema_version", VERSION)
    if type(version) is not int or version != VERSION:
        raise CommandError("unsupported_version", "Only command schema version 1 is supported")
    request_id, action, payload = (request[key] for key in ("request_id", "action", "payload"))
    if not _valid_id(request_id) or not isinstance(action, str) or not ACTION.fullmatch(action):
        raise CommandError("invalid_identity", "Use a valid request ID and dotted action name")
    if not isinstance(payload, dict):
        raise CommandError("invalid_payload", "Command payload must be an object")
    return request_id, action, payload


def workspace(root, project=None):
    try:
        if project is not None and not _valid_id(project):
            raise ValueError("Invalid enrollment ID")
        base = Store(root)
        selected = base.root if project is None else ProjectRegistry(base.root).select(project)
        store = Store(selected)
        store.prepare(creating=False)
        state = store.replay()[1]
        return store, state["project"]["id"]
    except (OSError, ValueError, KeyError, TypeError):
        raise CommandError("workspace_unavailable", "The selected workspace is unavailable", 404) from None


@contextmanager
def _journal(store):
    directory = safe_path(store.directory / "commands")
    directory.mkdir(mode=0o700, exist_ok=True)
    with file_lock(directory / ".writer"):
        yield directory


def handler(action):
    namespace = action.split(".")[0]
    if WINDOWS and (namespace in {"parallel", "governance", "tools"}
                    or action in {"planning.expand", "planning.verify"}):
        raise CommandError("platform_unavailable", "Isolated execution and authority require a POSIX host", 503)
    if namespace not in NAMESPACES:
        raise CommandError("unknown_action", "Unknown command namespace", 404)
    module_name = f"project_os.{NAMESPACES[namespace]}"
    try:
        module = import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name != module_name:
            raise
        raise CommandError("action_unavailable", "This command module is unavailable", 503) from None
    callback = getattr(module, "handle", None)
    if callback is None:
        raise CommandError("action_unavailable", "This command module is unavailable", 503)
    return callback


def _persist(path, value):
    replace(path, value)
    sync_directory(path.parent)


def _receipt(store, project_id, args):
    if set(args) != {"id"} or not _valid_id(args["id"]):
        raise CommandError("invalid_payload", "Provide the command receipt ID")
    directory = safe_path(store.directory / "commands")
    saved = read(directory / (args["id"] + ".json"), None)
    if saved is None or saved.get("project_id") != project_id:
        raise CommandError("receipt_unavailable", "Command receipt unavailable", 404)
    return {key: saved[key] for key in ("action", "at", "state", "status") if key in saved}


def _invoke(callback, store, action, payload, metadata):
    try:
        result = callback(store.root, action, payload)
    except CommandError as error:
        return error.status, failure(error, **metadata)
    except (ValueError, KeyError, TypeError):
        error = CommandError("command_rejected", "The command did not satisfy its input or policy requirements", 422)
        return error.status, failure(error, **metadata)
    except (OSError, sqlite3.Error):
        error = CommandError("command_uncertain", "Command outcome could not be confirmed", 503)
        return error.status, failure(error, **metadata)
    try:
        if not isinstance(result, dict):
            raise TypeError("Invalid result")
        json.dumps(result, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        error = CommandError("command_uncertain", "Command result could not be recorded", 503)
        return error.status, failure(error, **metadata)
    return 200, {"schema_version": VERSION, **metadata, "ok": True, "result": result}


def dispatch(root, request):
    """Return (HTTP status, reply). Persist intent before invoking a mutation."""
    metadata = {}
    try:
        request_id, action, payload = envelope(request)
        metadata.update(request_id=request_id, action=action)
        args = dict(payload)
        project = args.pop("_project", None)
        if "_project" in payload and not _valid_id(project):
            raise CommandError("invalid_project", "Use an enrolled project ID")
        store, project_id = workspace(root, project)
        metadata["project_id"] = project_id
        if action == "console.status" and not args:
            return 200, {"schema_version": VERSION, **metadata, "ok": True,
                         "result": console(root, project)}
        if action == "console.receipt":
            return 200, {"schema_version": VERSION, **metadata, "ok": True,
                         "result": _receipt(store, project_id, args)}
        callback = handler(action)
        if action in LIVE_READS:
            return _invoke(callback, store, action, args, metadata)
        try:
            body = json.dumps([VERSION, action, args], allow_nan=False, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError):
            raise CommandError("invalid_payload", "Payload must contain JSON values") from None
        digest = sha256(body.encode("utf-8")).hexdigest()
        with _journal(store) as directory:
            path = directory / (request_id + ".json")
            existing = read(path, None)
            if existing is not None:
                if existing.get("project_id") != project_id or existing["digest"] != digest:
                    raise CommandError("request_conflict", "Request ID already belongs to a different command", 409)
                if existing["state"] in {"completed", "uncertain"}:
                    return existing["status"], existing["reply"]
                raise CommandError("outcome_unconfirmed", "Request has an unfinished intent. Inspect workspace state before retrying.", 409)
            record = {"schema_version": VERSION, "digest": digest, "state": "pending",
                      "action": action, "project_id": project_id, "at": utc_now()}
            _persist(path, record)
        status, reply = _invoke(callback, store, action, args, metadata)
        with _journal(store):
            outcome = "uncertain" if reply.get("error", {}).get("code") == "command_uncertain" else "completed"
            _persist(path, {**record, "state": outcome, "status": status, "reply": reply})
            console_events.notify(store, action, outcome, status)
        return status, reply
    except CommandError as error:
        return error.status, failure(error, **metadata)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        error = CommandError("command_state_unavailable", "Command state could not be confirmed", 503)
        return error.status, failure(error, **metadata)


def console(root, project=None):
    """Read the selected workspace and the server's public enrollment choices."""
    from .dashboard import status

    if project is not None and not _valid_id(project):
        raise CommandError("invalid_project", "Use an enrolled project ID")
    anchor = Path(root).resolve(strict=True)
    store, project_id = workspace(anchor, project)
    views = {}
    for name, action in CONSOLE_VIEWS.items():
        try:
            views[name] = handler(action)(store.root, action, {})
        except (CommandError, ValueError, TypeError, KeyError, OSError, sqlite3.Error):
            views[name] = {"available": False}
    try:
        legacy_status = status(store.root, federation=False)
        delivery = legacy_status.get("notifications", {"state": "unavailable"})
        return {"schema_version": VERSION, "project_id": project_id, "selected_project": project,
                "projects": enrolled_projects(anchor), "status": legacy_status,
                "notifications": {**delivery, "configurable": not WINDOWS and delivery.get("configurable") is True},
                **views}
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error):
        raise CommandError("console_unavailable", "Unable to load workspace status", 503) from None
