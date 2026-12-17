"""Preview and bind a host-owned worker without starting a managed session."""
from hashlib import sha256
import json

from workstreams.OS03.project_registry import _identity
from workstreams.OS07.ledger import spec_digest
from . import sessions, team, team_handoff, team_host, team_policy
from .model import get_task, identifier, overlap, ready, require
from .portability import file_lock
from .service_store import ServiceJournal, read, safe_path
from .workflows import dispatch_request


def _request(root, request):
    sessions._keys(request, {"coordinator", "provider", "model", "brief"}, {"role", "host_project"})
    team_host.visible(root, request["coordinator"])


def _plan(journal, state, task_id, request):
    root = journal.store.root
    task = get_task(state, task_id)
    provider, model = request["provider"], request["model"]
    require(provider in ("codex", "claude"), "Choose a visible Codex or Claude worker")
    team_policy.validate({provider: model})
    host_project = request.get("host_project")
    if provider == "codex":
        identifier(host_project)
    else:
        require(host_project is None, "Claude workers are bound by workspace and session ID")
    coordinator = sessions._load(sessions._path(root, request["coordinator"]))
    require(coordinator["source"] == "adopted" and coordinator.get("session_type") == "orchestrator",
            "Track the coordinating chat before planning visible work")
    brief = request["brief"]
    require(isinstance(brief, str) and brief.strip() and len(brief.encode()) <= 11000 and "\0" not in brief,
            "Provide a non-empty worker brief up to 11000 bytes")
    role = request.get("role") or team.role_for(task, brief)
    require(isinstance(role, str) and role in team.SPECIALTIES, "Unknown worker role")
    scope = json.dumps(task["scopes"], ensure_ascii=True)
    instruction = (f"Task {task_id}. Role: {role}. {team.SPECIALTIES[role][1]} "
                   f"Candidate work only. Do not edit the workspace or perform external actions. "
                   f"Limit the proposed changes to these paths: {scope}.\n{brief}")
    require(len(instruction.encode()) <= 12000, "Shorten the brief or narrow the task scope")
    instruction = team_handoff.briefing(journal, state, task, None, instruction)
    project = state["project"]["id"]
    return {"schema_version": 1, "project": project, "workspace": _identity(root, project), "task": task_id,
            "coordinator": request["coordinator"], "coordinator_ref_sha256": spec_digest(coordinator["reference"]),
            "role": role, "provider": provider, "model": model, "host_project": host_project,
            "scopes": task["scopes"], "capabilities": task["capabilities"], "instruction": instruction}


def _ready(journal, state, task_id):
    task = get_task(state, task_id)
    require(ready(state, task), "Task is claimed, settled or waiting for dependencies")
    require(not any(other["status"] == "assigned" and any(
        overlap(a, b) for a in task["scopes"] for b in other["scopes"]) for other in state["tasks"].values()),
        "A current assignment overlaps this task")
    root = journal.store.root
    managed = sessions._load(sessions._path(root, team.session_id(task_id)), required=False)
    queue_dir = safe_path(journal.store.directory / "team-queue")
    queue = read(queue_dir / "queue.json", {"items": []})
    require(managed is None and not any(item["id"] == task_id and item["state"] != "failed"
                                       for item in queue["items"]),
            "Task already has a managed session or queue entry")
    require(not any(agent.get("visible_task") == task_id for agent in state["agents"].values()),
            "Task already has a visible session. Reconcile and reuse that session.")


def _bootstrap(digest):
    return f"Orbit worker registration {digest}. Reply READY. Do not read files, call tools or begin the task."


def preview(root, task_id, request):
    _request(root, request)
    journal = ServiceJournal(root)
    journal.store.prepare(creating=False)
    _, state = journal.store.replay()
    _ready(journal, state, task_id)
    plan = _plan(journal, state, task_id, request)
    digest = spec_digest(plan)
    return {"status": "awaiting_host_creation", "plan": plan, "digest": digest, "bootstrap": _bootstrap(digest),
            "host_creation": "codex_desktop_create_thread" if plan["provider"] == "codex"
            else "claude_code_interactive_session_id"}


def _verify(root, state, plan, reference, observation, digest):
    provider = plan["provider"]
    prior = {agent["session_ref"] for agent in state["agents"].values()
             if agent.get("provider") == provider and agent.get("session_ref")}
    parent = sessions._base(root)
    for path in parent.iterdir() if parent.exists() else ():
        if path.is_dir() and not path.is_symlink():
            row = sessions._load(path, required=False)
            if row and row["source"] == "adopted" and row["provider"] == provider + "-subscription":
                prior.add(row["reference"])
    require(reference not in prior, "Host session is already bound")
    if provider == "codex":
        from . import codex_visible

        sessions._keys(observation, {"before", "sidebar", "detail"})
        before = observation["before"]
        require(isinstance(before, list) and all(isinstance(value, str) for value in before),
                "Provide the pre-creation Desktop IDs")
        require(codex_visible.visible_worker(root, reference, project_id=plan["host_project"],
                                             before=prior.union(before), sidebar=observation["sidebar"],
                                             detail=observation["detail"]), "Codex Desktop visibility is unverified")
    else:
        from . import claude_wake

        require(observation == {}, "Claude verification reads the exact workspace transcript locally")
        transcript = claude_wake._session(root, reference)
        require(claude_wake._bound(transcript, root, reference), "Claude workspace session is unverified")
        with transcript.open(encoding="utf-8") as stream:
            first_user = next((event for event in map(json.loads, stream) if event.get("type") == "user"), {})
        content = first_user.get("message", {}).get("content")
        require(first_user.get("cwd") == str(root) and first_user.get("sessionId") == reference
                and content in (_bootstrap(digest), [{"type": "text", "text": _bootstrap(digest)}]),
                "Claude session did not start with this preview's registration prompt")


def attach(root, task_id, request):
    sessions._keys(request, {"request", "digest", "reference", "observation", "confirm_user_approved"})
    require(request["confirm_user_approved"] is True, "Explicit approval of the visible worker plan is required")
    _request(root, request["request"])
    reference, digest = request["reference"], request["digest"]
    identifier(reference)
    journal = ServiceJournal(root)
    journal.prepare()
    root = journal.store.root
    with file_lock(journal.path / "team.lock"):
        _, state = journal.store.replay()
        task = get_task(state, task_id)
        assignment = task.get("assignment")
        attached = state["agents"].get(assignment["agent"], {}) if assignment else {}
        if (task["status"] == "assigned" and attached.get("visible_task") == task_id
                and attached.get("session_ref") == reference and attached.get("plan_digest") == digest):
            require(attached.get("coordinator", request["request"]["coordinator"]) == request["request"]["coordinator"],
                    "Visible worker is already attached by a different coordinator.")
            return dispatch_request(state, task_id, assignment["claim"])
        _ready(journal, state, task_id)
        plan = _plan(journal, state, task_id, request["request"])
        require(spec_digest(plan) == digest, "Visible worker plan changed. Preview and approve it again.")
        _verify(root, state, plan, reference, request["observation"], digest)
        provider = plan["provider"]
        agent = {"id": "visible-" + provider + "-" + sha256(reference.encode()).hexdigest()[:24],
                 "provider": provider, "session_ref": reference, "visible_task": task_id, "plan_digest": digest,
                 "coordinator": plan["coordinator"], "role": plan["role"], "selected_model": plan["model"], "scopes": plan["scopes"],
                 "capabilities": plan["capabilities"]}
        def bind(current):
            _ready(journal, current, task_id)
            require(spec_digest(_plan(journal, current, task_id, request["request"])) == digest,
                    "Visible worker plan changed. Preview and approve it again.")
            return "task.host_attached", {"task": task_id, "agent": agent}

        state, event = journal.store.transact(bind)
        return dispatch_request(state, task_id, str(event["sequence"]))


def bindings(state):
    rows = []
    for task in state["tasks"].values():
        agent = state["agents"].get((task.get("assignment") or {}).get("agent"), {})
        if agent.get("visible_task") == task["id"]:
            rows.append({"task": task["id"], "task_status": task["status"], "provider": agent["provider"],
                         "reference": agent["session_ref"], "role": agent["role"], "model": agent["selected_model"],
                         "status": "host_delivery_unconfirmed"})
    return rows
