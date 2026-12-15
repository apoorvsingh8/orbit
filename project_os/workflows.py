"""Bridge portable workstream workflows through the root CLI."""

from dataclasses import asdict
import json
from pathlib import Path
import runpy
import sys

from workstreams.OS04.dispatch import new_state, plan_dispatch
from workstreams.OS07.policy import (
    Grant, Principal, Request, Resources, Runtime, load_model_catalog, preflight,
)

from .model import get_task, require, utc_now

ROOT = Path(__file__).resolve().parents[1]


ENTRY_POINTS = {
    "workspace": "OS02/project-orchestrator/scaffold.py",
    "graph": "OS03/graph.py",
    "knowledge": "OS05/knowledge.py",
    "recovery": "OS06/monitor.py",
}


def delegate(command, args):
    script = ROOT / "workstreams" / ENTRY_POINTS[command]
    original = sys.argv
    sys.argv = [str(script), *args]
    try:
        runpy.run_path(str(script), run_name="__main__")
    finally:
        sys.argv = original


def scaffold(root, mode):
    namespace = runpy.run_path(str(ROOT / "workstreams" / ENTRY_POINTS["workspace"]))
    return namespace[f"{mode}_workspace"](root)


def assess(config, base):
    decision = preflight(
        Request(**config["request"]), Principal(**config["principal"]), Runtime(**config["runtime"]),
        limits=Resources(**config["limits"]), committed=Resources(**config["committed"]),
        estimate=Resources(**config["estimate"]) if "estimate" in config else None,
        models=load_model_catalog(base / config["model_catalog"]) if "model_catalog" in config else (),
        now=config.get("now") or utc_now(),
        grant=Grant(**config["grant"]) if config.get("grant") else None,
        authorized_approvers=frozenset(config.get("authorized_approvers", [])),
    )
    return asdict(decision)


def load_object(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


def dispatch_plan(state):
    dispatch_state = new_state(state["project"]["id"])
    dispatch_state["agents"] = {
        key: {**agent, "provider": agent.get("provider", "codex"), "enabled": True,
              "write_scopes": agent.get("scopes", ["."])}
        for key, agent in state["agents"].items()
    }
    dispatch_state["leases"] = {
        task["assignment"]["claim"]: {
            "agent_id": task["assignment"]["agent"], "task_id": key,
            "write_scopes": task["scopes"], "status": "active",
        }
        for key, task in state["tasks"].items() if task["status"] == "assigned"
    }
    return plan_dispatch(dispatch_state, state["tasks"], authorize=lambda task, agent: True)


def dispatch_request(state, task_id, claim):
    task = get_task(state, task_id)
    assignment = task["assignment"]
    require(task["status"] == "assigned" and assignment["claim"] == claim,
            "Active assignment claim does not match")
    agent = state["agents"][assignment["agent"]]
    require(agent["session_ref"], "No host session is bound to the assigned agent")
    return {"schema_version": 1, "status": "awaiting_host_delivery",
            "project": state["project"]["id"], "task": task_id, "title": task["title"],
            "claim": claim, "agent": agent["id"], "provider": agent.get("provider", "codex"),
            "session_ref": agent["session_ref"], "write_scopes": task["scopes"]}
