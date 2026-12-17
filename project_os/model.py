"""Project event types and replay rules."""

from datetime import datetime, timezone
from pathlib import PurePosixPath, PureWindowsPath
import re


class ProjectError(ValueError):
    """A rejected project operation."""


def require(condition, message):
    if not condition:
        raise ProjectError(message)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", value),
            f"Invalid identifier {value!r}")


def relative_path(value):
    path = PurePosixPath(value)
    require(value and "\\" not in value and not path.is_absolute()
            and not PureWindowsPath(value).drive and ".." not in path.parts,
            f"Expected a workspace-relative path, got {value!r}")
    require(not path.parts or path.parts[0].casefold() not in {".git", ".project-os"},
            f"Reserved path {value!r}")
    return path.as_posix()


def new_state():
    return {"project": None, "tasks": {}, "agents": {}, "releases": {}}


def ready(state, task):
    return task["status"] == "pending" and all(
        state["tasks"][dep]["status"] == "completed" for dep in task["dependencies"]
    )


def overlap(left, right):
    first = tuple(part.casefold() for part in PurePosixPath(left).parts)
    second = tuple(part.casefold() for part in PurePosixPath(right).parts)
    common = min(len(first), len(second))
    return first[:common] == second[:common]


def contains(parent, child):
    first = tuple(part.casefold() for part in PurePosixPath(parent).parts)
    second = tuple(part.casefold() for part in PurePosixPath(child).parts)
    return second[:len(first)] == first


def get_task(state, key):
    require(key in state["tasks"], f"Unknown task {key!r}")
    return state["tasks"][key]


def apply_event(state, event):
    kind, data, at = event["kind"], event["data"], event["at"]
    tasks, agents = state["tasks"], state["agents"]
    if kind == "project.created":
        identifier(data["id"])
        require(state["project"] is None, "Project already exists")
        state["project"] = {**data, "created_at": at}
        return
    require(state["project"] is not None, "Project has not been initialized")

    if kind == "project.pathway.recorded":
        from .pathways import apply_record

        apply_record(state, event)
    elif kind == "task.added":
        key = data["id"]
        identifier(key)
        require(key not in tasks, f"Task {key!r} already exists")
        for dep in data["dependencies"]:
            get_task(state, dep)
        for scope in data["scopes"]:
            relative_path(scope)
        tasks[key] = {**data, "status": "pending", "assignment": None, "evidence": []}
    elif kind == "agent.registered":
        key = data["id"]
        identifier(key)
        require(key not in agents, f"Agent {key!r} already exists")
        require(data.get("session_ref") is None or not any(
            other.get("provider", "codex") == data.get("provider", "codex")
            and other.get("session_ref") == data["session_ref"] for other in agents.values()),
            "Session reference belongs to another agent")
        agents[key] = data
    elif kind == "task.host_attached":
        task = get_task(state, data["task"])
        agent = data["agent"]
        require(agent["scopes"] == task["scopes"] and agent["capabilities"] == task["capabilities"]
                and agent["session_ref"], "Visible worker binding must match the exact task scope")
        apply_event(state, {**event, "kind": "agent.registered", "data": agent})
        apply_event(state, {**event, "kind": "task.assigned", "data": {"task": task["id"], "agent": agent["id"]}})
    elif kind == "task.assigned":
        task = get_task(state, data["task"])
        agent = data["agent"]
        require(agent in agents, f"Unknown agent {agent!r}")
        require(ready(state, task), f"Task {task['id']!r} is not ready")
        missing = sorted(set(task["capabilities"]) - set(agents[agent]["capabilities"]))
        require(not missing, f"Agent {agent!r} lacks capabilities {missing}")
        grants = agents[agent].get("scopes", ["."])
        require(all(any(contains(grant, scope) for grant in grants) for scope in task["scopes"]),
                "Agent write grant does not cover task scopes")
        for other in tasks.values():
            if other["status"] != "assigned":
                continue
            require(other["assignment"]["agent"] != agent, "Agent already holds an active claim")
            require(not any(overlap(scope, claimed) for scope in task["scopes"]
                            for claimed in other["scopes"]),
                    f"Write scope overlaps active task {other['id']!r}")
        task["status"] = "assigned"
        task["assignment"] = {**data, "claim": str(event["sequence"]), "assigned_at": at,
                              "heartbeat_at": at}
    elif kind in {"task.heartbeat", "task.requeued", "task.evidence", "task.completed"}:
        task = get_task(state, data["task"])
        require(task["status"] == "assigned" and task["assignment"]["claim"] == data["claim"],
                "Active assignment claim does not match")
        if kind == "task.heartbeat":
            task["assignment"]["heartbeat_at"] = at
        elif kind == "task.requeued":
            task["status"] = "pending"
            task["assignment"] = None
            task["evidence"] = []
        elif kind == "task.evidence":
            relative_path(data["path"])
            require(data["path"] != ".", "Evidence requires a workspace file")
            require(not any(item["path"] == data["path"] for item in task["evidence"]),
                    "Evidence path already recorded for this claim")
            task["evidence"].append({**data, "at": at})
        else:
            require(task["evidence"], "Completion requires artifact evidence")
            task["status"] = "completed"
            task["completed_at"] = at
    elif kind == "release.recorded":
        key = data["id"]
        identifier(key)
        require(key not in state["releases"], f"Release {key!r} already exists")
        require(data["tasks"], "Release requires completed tasks")
        for task_id in data["tasks"]:
            require(get_task(state, task_id)["status"] == "completed",
                    f"Release task {task_id!r} is not completed")
        state["releases"][key] = {**data, "released_at": at}
    else:
        raise ProjectError(f"Unknown event type {kind!r}")


def monitor(state, now, stale_after):
    current = datetime.fromisoformat(now.replace("Z", "+00:00"))
    result = []
    for task in state["tasks"].values():
        observed = {"id": task["id"], "status": task["status"], "ready": ready(state, task)}
        if task["assignment"] and task["status"] == "assigned":
            assignment = task["assignment"]
            heartbeat = datetime.fromisoformat(assignment["heartbeat_at"].replace("Z", "+00:00"))
            age = max(0, int((current - heartbeat).total_seconds()))
            observed.update(agent=assignment["agent"], claim=assignment["claim"],
                            heartbeat_at=assignment["heartbeat_at"], age_seconds=age,
                            stale=age >= stale_after)
        result.append(observed)
    return {"project": state["project"]["id"], "observed_at": now,
            "stale_after_seconds": stale_after, "tasks": result}
