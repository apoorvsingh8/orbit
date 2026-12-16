"""Resolve exact project-local dashboard links without granting any action."""

from hashlib import sha256
import http.client
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlencode

from workstreams.OS03.project_registry import _identity
from workstreams.OS07.ledger import spec_digest

from . import commands
from .portability import WINDOWS


ROUTE = "/api/deep-link"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
LOOPBACK_URL = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/\Z")
KINDS = {
    "task": ("tasks", "Task"),
    "approval": ("inbox", "Approval"),
    "decision": ("inbox", "Decision"),
    "deliverable": ("deliverables", "Deliverable"),
    "evidence": ("deliverables", "Evidence"),
    "thread": ("workspace", "Thread"),
    "session": ("sessions", "Session"),
    "onboarding": ("onboarding", "Onboarding"),
}
PARENT_KINDS = {"task", "decision", "deliverable"}


class LinkError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def _valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _target(kind, identity, parent):
    if not isinstance(kind, str) or kind not in KINDS:
        raise LinkError("invalid_target", "Choose a supported link target.")
    if kind == "onboarding":
        if identity is not None or parent is not None:
            raise LinkError("invalid_target", "Onboarding does not take an item ID.")
    elif not _valid_id(identity):
        raise LinkError("invalid_target", "Use a valid item ID.")
    if parent is not None and (kind not in PARENT_KINDS or not _valid_id(parent)):
        raise LinkError("invalid_target", "Use a valid parent ID for this target.")
    if kind == "deliverable" and parent is None:
        raise LinkError("invalid_target", "Use the plan ID as the deliverable’s parent.")
    return kind, identity, parent


def _project(root, enrolled=None):
    try:
        store, project_id = commands.workspace(root, enrolled)
        fingerprint = spec_digest(_identity(store.root, project_id))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error):
        raise LinkError("workspace_unavailable", "The selected project is unavailable.", 404) from None
    return store, project_id, fingerprint


def _field(value, default=None, *, limit=120):
    if not isinstance(value, str) or not value.strip():
        return default
    return "".join(char for char in value if char.isprintable()).strip()[:limit] or default


def _choose(rows, identity):
    return next((item for item in rows if item.get("id") == identity), None)


def _stale():
    return LinkError("target_stale", "This link no longer points to a current item.", 410)


def _record(store, kind, identity, parent):
    root = store.root
    if kind == "onboarding":
        return {"title": "Workspace setup"}
    if kind == "task":
        if parent is None:
            return store.replay()[1]["tasks"].get(identity)
        from . import planning

        plan = planning.handle(root, "planning.show", {"id": parent})
        task = _choose(plan["tasks"], identity)
        return {**task, "revision": plan["digest"]} if task else None
    if kind in {"approval", "decision"}:
        if parent is not None:
            from . import orchestrator

            question = _choose(orchestrator.handle(root, "orchestrator.show", {"id": parent})["questions"], identity)
            return {**question, "title": question["text"]} if question else None
        from . import governance

        state = governance._read(root)
        if kind == "decision":
            question = state["questions"].get(identity)
            return {**question, "title": question["question"]} if question else None
        grant = state["grants"].get(identity)
        if grant is None:
            return None
        scope = grant["scope"]
        view = governance._grant_view(state, grant, governance.utc_now())
        if view["status"] == "superseded" or state["plans"].get(scope["plan"]) != scope["digest"]:
            raise _stale()
        return {**view, "revision": view["fingerprint"]}
    if kind == "deliverable":
        from . import planning

        plan = planning.handle(root, "planning.show", {"id": parent})
        receipt = plan.get("receipts", {}).get(identity)
        if receipt is None:
            return None
        try:
            current = planning.handle(root, "planning.artifact", {"id": parent, "job_id": identity})["artifact"]
        except (OSError, ValueError):
            raise _stale() from None
        return {"title": current["path"], "status": "verified", "revision": current["sha256"]}
    if kind == "evidence":
        return _evidence(root, identity)
    if kind == "thread":
        from . import workspace

        return workspace.handle(root, "workspace.show", {"id": identity})["thread"]
    from . import sessions

    return sessions.handle(root, "sessions.status", {"id": identity})


def _evidence(root, identity):
    from . import governance, quality

    row = governance._read(root)["runs"].get(identity)
    receipt = row.get("verification") if row else None
    if receipt is not None:
        try:
            digest = sha256(governance._artifact_bytes(root, receipt["artifact"])).hexdigest()
        except (OSError, ValueError):
            raise _stale() from None
        if digest != receipt["sha256"]:
            raise _stale()
        return {"title": receipt["artifact"], "status": "verified", "revision": digest}
    item = quality.handle(root, "quality.status", {"run_id": identity})
    return {"title": "Quality evidence", "status": item.get("status"),
            "revision": item.get("evidence_sha256"), "detail": "quality"}


def resolve(store, project_id, kind, identity=None, parent=None, *, revision=None):
    """Project only metadata for a known target; never create a receipt or action."""
    _target(kind, identity, parent)
    if revision is not None and (not isinstance(revision, str) or not DIGEST.fullmatch(revision)):
        raise LinkError("invalid_target", "The evidence revision is invalid.")
    try:
        row = _record(store, kind, identity, parent)
    except LinkError:
        raise
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error):
        row = None
    if row is None:
        raise LinkError("target_unavailable", "This item is unavailable in the linked project.", 404)
    current_revision = row.get("revision")
    current_revision = current_revision if isinstance(current_revision, str) and DIGEST.fullmatch(current_revision) else None
    if revision is not None and revision != current_revision:
        raise _stale()
    page, label = KINDS[kind]
    status = row.get("status")
    if status is None and kind == "decision":
        status = "answered" if row.get("answer") is not None else "open"
    return {"schema_version": 1, "project_id": project_id, "kind": kind, "id": identity, "parent": parent,
            "page": page, "title": _field(row.get("title"), label), "status": _field(status, limit=36),
            "revision": current_revision, "detail": row.get("detail")}


def query_target(root, query):
    try:
        values = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=6)
    except ValueError:
        raise LinkError("invalid_target", "Invalid dashboard link.") from None
    required = {"project", "workspace", "kind"}
    if not required <= values.keys() <= required | {"id", "parent", "revision"} or any(len(v) != 1 for v in values.values()):
        raise LinkError("invalid_target", "Invalid dashboard link.")
    values = {key: entries[0] for key, entries in values.items()}
    if not _valid_id(values["project"]) or not DIGEST.fullmatch(values["workspace"]):
        raise LinkError("invalid_target", "Invalid linked project identity.")
    store, project_id, workspace = _project(root)
    if values["project"] != project_id or values["workspace"] != workspace:
        raise LinkError("wrong_project", "This link belongs to a different dashboard workspace.", 404)
    target = resolve(store, project_id, values["kind"], values.get("id"), values.get("parent"),
                     revision=values.get("revision"))
    if target["revision"] is not None and "revision" not in values:
        raise LinkError("invalid_target", "The linked item is missing its revision.")
    return target


def _installation(override):
    if override is not None:
        return Path(override).expanduser().resolve(strict=True)
    source = Path(__file__).resolve().parents[1]
    if source.parent.name == "releases" and DIGEST.fullmatch(source.name):
        return source.parent.parent
    return (Path.home() / ".local/share/project-os").resolve(strict=True)


def _verify_http(origin, query, expected):
    match = LOOPBACK_URL.fullmatch(origin)
    if not match or int(match[1]) > 65535:
        raise LinkError("dashboard_unverified", "Orbit did not report a verified loopback dashboard.", 503)
    connection = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=3)
    try:
        connection.request("GET", f"{ROUTE}?{query}", headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError("Missing compatible link endpoint")
        content = response.read(16385)
        if len(content) > 16384 or json.loads(content) != expected:
            raise ValueError("Dashboard link target changed")
    except (OSError, ValueError, http.client.HTTPException, TypeError):
        raise LinkError("dashboard_unverified", "Orbit could not verify this item on the running dashboard. Open the current installed dashboard and try again.", 503) from None
    finally:
        connection.close()


def create(root, kind, identity=None, *, parent=None, project=None, install_dir=None, port=8765, start=True):
    """Resolve the target, then verify the actual installed loopback listener."""
    _target(kind, identity, parent)
    if type(port) is not int or not 0 <= port <= 65535:
        raise LinkError("invalid_port", "Choose a dashboard port from 0 to 65535.")
    store, project_id, fingerprint = _project(root, project)
    expected = resolve(store, project_id, kind, identity, parent)
    if WINDOWS:
        raise LinkError("dashboard_unavailable", "Managed dashboard links require the POSIX Orbit launcher.", 503)
    from .dashboard_launcher import dashboard_for_link

    try:
        selected_install = _installation(install_dir)
    except (OSError, ValueError, RuntimeError):
        raise LinkError("installation_unavailable", "Run Orbit setup or choose an existing installation.", 404) from None
    try:
        origin = dashboard_for_link(selected_install, store.root, port, start=start)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        raise LinkError("dashboard_unavailable", "Orbit could not verify or open this project’s managed dashboard.", 503) from error
    if not origin:
        raise LinkError("dashboard_stopped", "The managed dashboard is stopped. Run the link command without --no-start.", 503)
    values = {"project": project_id, "workspace": fingerprint, "kind": kind}
    for key, value in (("id", identity), ("parent", parent), ("revision", expected["revision"])):
        if value is not None:
            values[key] = value
    query = urlencode(values)
    _verify_http(origin, query, expected)
    url = f"{origin}#{expected['page']}//link?{query}"
    display = KINDS[kind][1] + (f" {identity}" if identity is not None else "")
    return {"schema_version": 1, "project_id": project_id, "kind": kind, "id": identity, "parent": parent,
            "url": url, "markdown": f"[Open {display} in Orbit]({url})"}
