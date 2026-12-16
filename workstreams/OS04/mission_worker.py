"""Plan scoped mission assignments and invoke the isolated Codex worker."""

from pathlib import PurePosixPath

from workstreams.OS07.mission_policy import artifact_path

from . import claude_adapter, cli_adapter, local_adapter
from .dispatch import DispatchError, conflicting_scopes
from .skill_context import extend_instruction


_PROVIDERS = frozenset({"claude-subscription", "codex-subscription", "ollama", "lmstudio"})


def _covered(scope, path):
    if scope == ".":
        return True
    return path != "." and PurePosixPath(path).is_relative_to(PurePosixPath(scope))


def _available_workers(agents, task, job, artifact, busy_agents, authorize):
    required = set(task.get("capabilities", ())) | set(job.get("capabilities", ()))
    pool = job.get("eligible_agents", agents)
    pinned = job.get("agent")
    worker_provider = "claude" if job["provider"] == claude_adapter.PROVIDER else "codex"
    for agent_id, agent in sorted(agents.items()):
        if agent_id in busy_agents or agent_id not in pool or pinned not in (None, agent_id):
            continue
        if agent.get("enabled", True) is not True or agent.get("provider", "codex") != worker_provider:
            continue
        if not required.issubset(agent.get("capabilities", ())):
            continue
        scopes = agent.get("scopes", agent.get("write_scopes", (".",)))
        if (
            any(_covered(scope, artifact) for scope in scopes)
            and all(any(_covered(scope, required_scope) for scope in scopes)
                    for required_scope in task.get("scopes", ()))
            and authorize(job, agent) is True
        ):
            yield agent_id


def plan_assignments(state, jobs, *, authorize, reserved_paths=()):
    """Propose a deterministic parallel batch from the current root projection."""
    tasks, agents = state["tasks"], state["agents"]
    active = [task for task in tasks.values() if task["status"] == "assigned"]
    busy_agents = {task["assignment"]["agent"] for task in active}
    occupied = [artifact_path(path) for path in reserved_paths]
    occupied.extend(scope for task in active for scope in task.get("scopes", ()))
    candidates = []
    deferred = {}
    seen = set()
    for job in jobs:
        job_id, task_id = job["id"], job["task"]
        target = artifact_path(job["artifact"])
        if job_id in seen:
            raise DispatchError("duplicate mission job ID")
        seen.add(job_id)
        if job["provider"] not in _PROVIDERS:
            raise DispatchError("unsupported mission provider")
        task = tasks.get(task_id)
        if task is None:
            raise DispatchError("unknown mission task")
        scopes = [target, *task.get("scopes", ())]
        if task["status"] != "pending":
            deferred[job_id] = "task_not_pending"
        elif any(tasks[dep]["status"] != "completed" for dep in task.get("dependencies", ())):
            deferred[job_id] = "dependencies_incomplete"
        elif conflicting_scopes(scopes, occupied):
            deferred[job_id] = "artifact_conflict"
        else:
            workers = list(_available_workers(agents, task, job, target, busy_agents, authorize))
            candidates.append((len(workers), job_id, task_id, target, scopes, workers))

    assignments = []
    selected_tasks = set()
    # Consider jobs with fewer compatible workers first, then settle ties by job ID.
    for _, job_id, task_id, target, scopes, workers in sorted(candidates):
        agent_id = next((worker for worker in workers if worker not in busy_agents), None)
        if task_id in selected_tasks:
            deferred[job_id] = "task_already_selected"
        elif conflicting_scopes(scopes, occupied):
            deferred[job_id] = "artifact_conflict"
        elif agent_id is None:
            deferred[job_id] = "no_available_authorized_agent"
        else:
            assignments.append({"job": job_id, "task": task_id, "agent": agent_id, "artifact": target})
            selected_tasks.add(task_id)
            busy_agents.add(agent_id)
            occupied.extend(scopes)
    return {"assignments": assignments, "deferred": dict(sorted(deferred.items()))}


def produce_candidate(workspace, spec, *, run_id, authorized=False, artifact=None,
                      executable=None, runtime_dir=None, isolate_subscription_home=False,
                      usage_credits_disabled=False, approved_skills=()):
    """Return a private, exact-route candidate for controller verification."""
    request = dict(spec)
    if approved_skills:
        if authorized is not True:
            raise ValueError("Approved skill access requires execution authorization")
        request["instruction"] = extend_instruction(
            workspace, spec.get("provider"), spec.get("instruction"), approved_skills,
        )
    if artifact is not None:
        request["mission_artifact"] = artifact_path(artifact)
    if spec.get("provider") == claude_adapter.PROVIDER:
        return claude_adapter.run(
            workspace, request, run_id=run_id, authorized=authorized,
            executable="claude" if executable is None else executable, runtime_dir=runtime_dir,
            usage_credits_disabled=usage_credits_disabled,
        )
    if spec.get("provider") in ("ollama", "lmstudio"):
        return local_adapter.run(workspace, request, run_id=run_id, authorized=authorized,
                                 runtime_dir=runtime_dir)
    return cli_adapter.run(
        workspace, request, run_id=run_id, authorized=authorized,
        executable="codex" if executable is None else executable, runtime_dir=runtime_dir,
        isolate_subscription_home=isolate_subscription_home, isolate_workspace=True,
    )


def execute(workspace, spec, *, run_id, artifact, authorized=False, executable=None,
            runtime_dir=None, isolate_subscription_home=False, usage_credits_disabled=False):
    """Compatibility entry point for a candidate bound to an approved artifact."""
    return produce_candidate(
        workspace, spec, run_id=run_id, artifact=artifact_path(artifact), authorized=authorized,
        executable=executable, runtime_dir=runtime_dir, isolate_subscription_home=isolate_subscription_home,
        usage_credits_disabled=usage_credits_disabled,
    )
