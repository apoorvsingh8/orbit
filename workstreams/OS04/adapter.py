"""Provider-neutral interface for explicitly authorized chat dispatch."""

from typing import Protocol, TypedDict

from .dispatch import DispatchError, _eligible, _task_index, _time


class DispatchRequest(TypedDict):
    project_id: str
    task_id: str
    agent_id: str
    lease_id: str
    provider: str
    session_ref: str | None
    write_scopes: list[str]


class ChatAdapter(Protocol):
    def dispatch(self, request: DispatchRequest, *, instruction: str) -> str:
        """Start or resume once per (project_id, lease_id) and return a session reference."""
        ...


def adapter_request(state, tasks, lease_id, *, at, authorize) -> DispatchRequest:
    """Build an immutable-target request after rechecking a committed live claim."""
    lease = state["leases"].get(lease_id)
    if (
        not lease
        or lease["status"] != "active"
        or not _time(lease["updated_at"]) <= _time(at) < _time(lease["expires_at"])
    ):
        raise DispatchError("a current live claim is required for dispatch")
    task = _task_index(tasks).get(lease["task_id"])
    agent = state["agents"][lease["agent_id"]]
    if (
        task is None
        or task["status"] != "assigned"
        or task["write_scopes"] != lease["write_scopes"]
        or not _eligible(task, agent, authorize)
    ):
        raise DispatchError("claim scope, assignment, or dispatch authorization changed")
    return {
        "project_id": state["project_id"],
        "task_id": lease["task_id"],
        "agent_id": lease["agent_id"],
        "lease_id": lease_id,
        "provider": lease["provider"],
        "session_ref": lease["dispatch_session_ref"],
        "write_scopes": list(lease["write_scopes"]),
    }
