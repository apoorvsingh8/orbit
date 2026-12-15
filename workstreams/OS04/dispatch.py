"""Project-local agent registry, dispatch planning, and lease transitions."""

import copy
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from graphlib import TopologicalSorter


class DispatchError(ValueError):
    """A proposed dispatch operation violates a contract."""


def _id(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise DispatchError("expected a nonblank string without surrounding space")
    return value


def _strings(values):
    if not isinstance(values, (list, tuple)):
        raise DispatchError("expected a list of strings")
    return sorted({_id(value) for value in values})


def _scope(value):
    _id(value)
    if value != "." and (
        any(part in {"", ".", ".."} for part in value.split("/"))
        or "\\" in value
        or ":" in value
        or any(ord(char) < 32 for char in value)
    ):
        raise DispatchError(f"invalid workspace-relative POSIX scope: {value!r}")
    folded = unicodedata.normalize("NFC", value.casefold())
    if folded.split("/")[0] in {".git", ".project-os"}:
        raise DispatchError(f"reserved workspace scope: {value!r}")
    return folded


def _covers(parent, child):
    return parent == "." or child == parent or child.startswith(parent + "/")


def conflicting_scopes(left, right):
    """Return overlapping scope pairs, including ancestor/descendant pairs."""
    left_paths = [(scope, _scope(scope)) for scope in _strings(left)]
    right_paths = [(scope, _scope(scope)) for scope in _strings(right)]
    return [
        (a, b)
        for a, a_path in left_paths
        for b, b_path in right_paths
        if _covers(a_path, b_path) or _covers(b_path, a_path)
    ]


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z",
        value,
    ):
        raise DispatchError("expected an ISO 8601 UTC timestamp ending in Z")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as error:
        raise DispatchError("invalid UTC timestamp") from error


def _utc(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _expiry(at, seconds):
    if type(seconds) is not int or seconds <= 0:
        raise DispatchError("lease_seconds must be a positive integer")
    try:
        return _utc(_time(at) + timedelta(seconds=seconds))
    except OverflowError as error:
        raise DispatchError("lease duration out of range") from error


def new_state(project_id):
    return {
        "schema_version": 1,
        "project_id": _id(project_id),
        "agents": {},
        "leases": {},
        "requests": {},
    }


def _task_field(task, root_name, portable_name):
    if root_name in task:
        values = _strings(task[root_name])
        if portable_name in task and values != _strings(task[portable_name]):
            raise DispatchError(f"task has conflicting fields: {root_name}, {portable_name}")
        return values
    return _strings(task.get(portable_name, []))


def _task_index(tasks):
    index = {}
    for task_id, task in tasks.items():
        _id(task_id)
        if task.get("id", task_id) != task_id:
            raise DispatchError(f"task key and ID differ: {task_id}")
        if task["status"] not in {"pending", "assigned", "completed"}:
            raise DispatchError(f"unknown task status: {task['status']}")
        index[task_id] = {
            **task,
            "id": task_id,
            "depends_on": _task_field(task, "dependencies", "depends_on"),
            "required_capabilities": _task_field(task, "capabilities", "required_capabilities"),
            "write_scopes": _task_field(task, "scopes", "write_scopes"),
        }
        for scope in index[task_id]["write_scopes"]:
            _scope(scope)
    graph = {task_id: task["depends_on"] for task_id, task in index.items()}
    unknown = {dep for dependencies in graph.values() for dep in dependencies} - index.keys()
    if unknown:
        raise DispatchError(f"unknown dependencies: {', '.join(sorted(unknown))}")
    try:
        tuple(TopologicalSorter(graph).static_order())
    except ValueError as error:
        raise DispatchError("task dependency cycle") from error
    return index


def _eligible(task, agent, authorize):
    return (
        agent["enabled"]
        and set(task["required_capabilities"]).issubset(agent["capabilities"])
        and all(
            any(_covers(_scope(parent), _scope(scope)) for parent in agent["write_scopes"])
            for scope in task["write_scopes"]
        )
        and authorize(task, agent) is True
    )


def _active(state):
    return [lease for lease in state["leases"].values() if lease["status"] == "active"]


def plan_dispatch(state, tasks, *, authorize, provider=None):
    """Return a deterministic, conflict-free next batch and per-task deferrals."""
    tasks = _task_index(tasks)
    reservations = _active(state)
    busy_agents = {lease["agent_id"] for lease in reservations}
    claimed_tasks = {lease["task_id"] for lease in reservations}
    selected = []
    deferred = {}
    agents = sorted(
        state["agents"].values(),
        key=lambda agent: (agent["session_ref"] is None, agent["id"]),
    )
    for task_id, task in sorted(tasks.items()):
        if task["status"] != "pending":
            continue
        if task_id in claimed_tasks:
            deferred[task_id] = "claimed"
        elif any(tasks[dep]["status"] != "completed" for dep in task["depends_on"]):
            deferred[task_id] = "dependencies"
        elif any(conflicting_scopes(lease["write_scopes"], task["write_scopes"])
                 for lease in reservations):
            deferred[task_id] = "write_conflict"
        else:
            agent = next(
                (
                    agent for agent in agents
                    if agent["id"] not in busy_agents
                    and (provider is None or agent["provider"] == provider)
                    and _eligible(task, agent, authorize)
                ),
                None,
            )
            if agent is None:
                deferred[task_id] = "no_available_authorized_agent"
                continue
            selected.append({
                "task_id": task_id,
                "agent_id": agent["id"],
                "provider": agent["provider"],
                "session_ref": agent["session_ref"],
                "write_scopes": list(task["write_scopes"]),
            })
            busy_agents.add(agent["id"])
            reservations.append(selected[-1])
    return {"assignments": selected, "deferred": deferred}


def _register(state, command):
    agent_id = _id(command["agent_id"])
    if any(lease["agent_id"] == agent_id for lease in _active(state)):
        raise DispatchError("agent registration is locked by an active lease")
    previous = state["agents"].get(agent_id)
    provider = _id(command["provider"])
    session_ref = command.get("session_ref")
    if previous and previous["provider"] == provider:
        session_ref = command.get("session_ref", previous["session_ref"])
    if session_ref is not None:
        _check_session(state, agent_id, provider, session_ref)
    enabled = command.get("enabled", True)
    if type(enabled) is not bool:
        raise DispatchError("enabled must be a boolean")
    agent = {
        "id": agent_id,
        "provider": provider,
        "capabilities": _strings(command.get("capabilities", [])),
        "write_scopes": _strings(command.get("write_scopes", [])),
        "enabled": enabled,
        "session_ref": session_ref,
    }
    for scope in agent["write_scopes"]:
        _scope(scope)
    state["agents"][agent_id] = agent
    return agent


def _check_session(state, agent_id, provider, session_ref):
    _id(session_ref)
    if any(
        agent["id"] != agent_id
        and agent["provider"] == provider
        and agent["session_ref"] == session_ref
        for agent in state["agents"].values()
    ):
        raise DispatchError("provider session is registered to another agent")


def _claim(state, tasks, command, at, authorize):
    lease_id = _id(command["lease_id"])
    if lease_id in state["leases"]:
        raise DispatchError("lease ID was already used")
    tasks = _task_index(tasks)
    task_id, agent_id = _id(command["task_id"]), _id(command["agent_id"])
    if task_id not in tasks or agent_id not in state["agents"]:
        raise DispatchError("unknown task or agent")
    task, agent = tasks[task_id], state["agents"][agent_id]
    if task["status"] != "pending" or any(
        tasks[dep]["status"] != "completed" for dep in task["depends_on"]
    ):
        raise DispatchError("task is not ready")
    if not _eligible(task, agent, authorize):
        raise DispatchError("agent is ineligible or unauthorized")
    for other in _active(state):
        if other["task_id"] == task_id or other["agent_id"] == agent_id:
            raise DispatchError("task or agent is already claimed")
        if conflicting_scopes(task["write_scopes"], other["write_scopes"]):
            raise DispatchError("write scope is already claimed")
    lease = {
        "id": lease_id,
        "task_id": task_id,
        "agent_id": agent_id,
        "provider": agent["provider"],
        "session_ref": agent["session_ref"],
        "dispatch_session_ref": agent["session_ref"],
        "write_scopes": list(task["write_scopes"]),
        "status": "active",
        "created_at": at,
        "updated_at": at,
        "expires_at": _expiry(at, command["lease_seconds"]),
    }
    state["leases"][lease_id] = lease
    return lease


def _update(state, command, at, authorize, tasks):
    lease_id = _id(command["lease_id"])
    lease = state["leases"].get(lease_id)
    if not lease or lease["status"] != "active":
        raise DispatchError("lease is not active")
    now = _time(at)
    if now < _time(lease["updated_at"]):
        raise DispatchError("lease update predates the previous update")
    expired = now >= _time(lease["expires_at"])
    action = command["action"]
    if action == "recover":
        if not expired:
            raise DispatchError("recovery requires an expired lease")
        lease["stop_evidence_ref"] = _id(command["stop_evidence_ref"])
        lease["status"] = "recovered"
        # A recovered agent needs operator review before reuse.
        agent = state["agents"][lease["agent_id"]]
        agent["enabled"] = False
        agent["session_ref"] = None
    else:
        if expired or command["agent_id"] != lease["agent_id"]:
            raise DispatchError("live lease and matching holder required")
        if action == "heartbeat":
            candidate = _expiry(at, command["lease_seconds"])
            if _time(candidate) > _time(lease["expires_at"]):
                lease["expires_at"] = candidate
        elif action == "bind_session":
            agent = state["agents"][lease["agent_id"]]
            task = _task_index(tasks).get(lease["task_id"])
            if (
                task is None
                or task["status"] != "assigned"
                or task["write_scopes"] != lease["write_scopes"]
                or not _eligible(task, agent, authorize)
            ):
                raise DispatchError("unchanged assignment and dispatch authorization required")
            ref = _id(command["session_ref"])
            if lease["session_ref"] not in (None, ref):
                raise DispatchError("lease is already bound to another session")
            _check_session(state, agent["id"], agent["provider"], ref)
            agent["session_ref"] = lease["session_ref"] = ref
        elif action == "release":
            lease["status"] = "released"
            lease["stop_evidence_ref"] = _id(command["stop_evidence_ref"])
    lease["updated_at"] = at
    return lease


_COMMAND_FIELDS = {
    "register": ({"agent_id", "provider"}, {"capabilities", "write_scopes", "enabled", "session_ref"}),
    "claim": ({"lease_id", "task_id", "agent_id", "lease_seconds"}, set()),
    "heartbeat": ({"lease_id", "agent_id", "lease_seconds"}, set()),
    "bind_session": ({"lease_id", "agent_id", "session_ref"}, set()),
    "release": ({"lease_id", "agent_id", "stop_evidence_ref"}, set()),
    "recover": ({"lease_id", "stop_evidence_ref"}, set()),
}


def apply(state, tasks, command, *, at, authorize):
    """Apply one accepted operation. Caller owns authorization and event locking."""
    request_id = _id(command.get("request_id"))
    action = _id(command.get("action"))
    if action not in _COMMAND_FIELDS:
        raise DispatchError(f"unknown dispatch action: {action}")
    required, optional = _COMMAND_FIELDS[action]
    required = required | {"action", "request_id"}
    if not required <= command.keys() or command.keys() - required - optional:
        raise DispatchError(f"invalid fields for dispatch action: {action}")
    fingerprint = json.dumps(command, sort_keys=True, allow_nan=False, separators=(",", ":"))
    prior = state["requests"].get(request_id)
    if prior:
        if prior["command"] != fingerprint:
            raise DispatchError("request ID reused with different command")
        return state, copy.deepcopy(prior["result"])
    _time(at)
    updated = copy.deepcopy(state)
    if action == "register":
        result = _register(updated, command)
    elif action == "claim":
        result = _claim(updated, tasks, command, at, authorize)
    else:
        result = _update(updated, command, at, authorize, tasks)
    updated["requests"][request_id] = {"command": fingerprint, "result": copy.deepcopy(result)}
    return updated, copy.deepcopy(result)


def expired_leases(state, *, at):
    """Observe expiration without freeing claims or changing project state."""
    now = _time(at)
    return sorted(lease["id"] for lease in _active(state) if now >= _time(lease["expires_at"]))


def replay_accepted(state, tasks, command, *, at):
    """Replay a canonical event already authorized when originally appended."""
    return apply(state, tasks, command, at=at, authorize=lambda task, agent: True)
