"""Select independent project tasks and supervise their approved native turns."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import sys
import re
import time

from workstreams.OS07.ledger import spec_digest
from . import governance, sessions, team_handoff, team_host, team_policy
from .model import get_task, identifier, overlap, ready, require
from .portability import file_lock
from .service_store import ServiceJournal, safe_path
from .store import Store

ESTIMATE = {"cost_microusd": 0, "slots": 1, "tokens": 20000, "wall_seconds": 120}
# The host agent can supply a semantic role. Infer one for plain briefs.
SPECIALTIES = {
    "research": ("research|investigate|compare|explore", "Analyze supplied evidence, distinguish unknowns and suggest next checks."),
    "review": ("review|audit|critique", "Independently review the supplied material for concrete defects and risks."),
    "test": ("test|tests|qa|regression|verify", "Design independent checks including failure and boundary cases."),
    "design": ("design|prototype|ux|wireframe", "Propose interaction details, states and accessibility considerations."),
    "documentation": ("document|docs|guide|readme", "Write clear, verifiable documentation for the intended audience."),
    "build": ("build|implement|fix|create|refactor", "Produce a focused implementation candidate for integration."),
}


def role_for(task, brief):
    if task.get("role") in SPECIALTIES:
        return task["role"]
    for source in [*task.get("capabilities", []), task["title"], task["id"], brief]:
        matches = [(m.start(), role) for role, (words, _) in SPECIALTIES.items()
                   if (m := re.search(r"\b(" + words + r")\b", source.lower().replace("_", " ")))]
        if matches:
            return min(matches)[1]
    return "build"


def arguments(commands):
    parser = commands.add_parser("team", help="Preview or run independent tasks as native worker sessions")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--track", nargs="?", const="current", metavar="PROVIDER=ID",
                       help="Record the coordinating chat reference without messages")
    group.add_argument("--models", action="store_true", help="List local model inventory and approved routes")
    group.add_argument("--recommend", action="store_true", help="Recommend approved models for task briefs without dispatch")
    group.add_argument("--visible-plan", metavar="TASK", help="Preview a scoped brief for a host-created session")
    group.add_argument("--visible-attach", metavar="TASK", help="Attach an approved plan to a verified host session")
    group.add_argument("--auto", action="store_true", help="Schedule and follow work authorized during setup")
    group.add_argument("--status", action="store_true", help="Show workspace permission and worker progress")
    group.add_argument("--disable", action="store_true", help="Revoke future automatic batches")
    group.add_argument("--approve", metavar="DIGEST", help="Authorize the exact preview supplied on stdin")
    group.add_argument("--watch", nargs="+", metavar="SESSION", help="Monitor selected sessions to settlement")
    group.add_argument("--initialize", action="store_true", help="Opt a new workspace into approved subscription turns")
    group.add_argument("--enqueue", action="store_true",
                       help="Queue the --auto tasks JSON on stdin without running anything here")
    group.add_argument("--start-now", action="store_true",
                       help="Queue the --auto tasks JSON on stdin and wake the detached queue consumer")
    group.add_argument("--steer", metavar="TASK", help='Replace or follow up a queued task; stdin {"brief": "..."}')
    group.add_argument("--queue-status", action="store_true", help="Show queue metadata without prompt text")
    group.add_argument("--queue-pause", action="store_true", help="Stop dispatching queued work")
    group.add_argument("--queue-resume", action="store_true", help="Resume dispatching and wake the consumer")
    parser.add_argument("--claude-credits-off", action="store_true", help="Attest Claude usage credits are disabled")
    parser.add_argument(team_host.HEADLESS_FLAG, action="store_true",
                        help="Attest explicit user authorization for this managed headless invocation")
    parser.add_argument("--follow", action="store_true", help="Monitor automatically after an approved launch")
    parser.add_argument("--results", action="store_true", help="Include verified candidate text when watching")


def initialize(root, claude, turns=team_policy.DEFAULT_TURNS):
    """Explicit local opt-in only. Never replace an operator's policy or config."""
    journal = ServiceJournal(root)
    journal.prepare()
    config = safe_path(journal.path / "config.json")
    settings = {"schema_version": 1, "allow_subscription": True, "isolate_subscription_home": True,
                "claude_usage_credits_disabled": claude}

    def configure(state, now):
        require(state["policy"]["revision"] == 0 and not state["grants"] and not config.exists(),
                "Existing policy or service configuration must be reviewed separately")
        policy = governance._policy(state, now, {"mode": "approved", "tools": ["session-turn"],
                    "max_dispatches": turns, "limits": {k: v * turns for k, v in ESTIMATE.items()}})
        with os.fdopen(os.open(config, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
            json.dump(settings, out)
        return policy
    return governance._mutate(root, configure)


def session_id(task):
    return "team-" + task[:54] + "-" + sha256(task.encode()).hexdigest()[:10]


def activity(root, state):
    rows = {row["id"]: row for row in sessions.handle(root, "sessions.list", {})["items"]}
    return {task: {"session": row["id"], "provider": row["provider"], "model": row["model"],
                   "runtime": row["status"],
                   "role": row.get("session_type"),
                   "turn": row["turns"][-1]["status"], "freshness": row["freshness"]}
            for task in state["tasks"] if (row := rows.get(session_id(task))) and row["managed"]
            and row["worker"] == row["id"]}


def select(state, existing, keys, capacity=None):
    active = {key for key, row in existing.items() if row["turn"] in ("queued", "dispatching", "uncertain")}
    width = max(0, team_policy.host_slots() - len(active))
    if capacity is not None:
        width = min(width, capacity)
    busy = [s for t in state["tasks"].values() if t["status"] == "assigned" for s in t["scopes"]]
    busy.extend(scope for key in active for scope in state["tasks"][key]["scopes"])
    visible = {agent.get("visible_task") for agent in state["agents"].values()}
    selected, skipped = [], {}
    for key in sorted(keys):
        task = get_task(state, key)
        sid = session_id(key)
        if key in existing:
            skipped[key] = f"Review existing session {sid}"
        elif key in visible:
            skipped[key] = "Reconcile the existing visible worker session"
        elif not ready(state, task):
            skipped[key] = "Task is claimed, settled or waiting on dependencies"
        elif any(overlap(a, b) for a in task["scopes"] for b in busy):
            skipped[key] = "Overlapping scope"
        elif len(selected) >= width:
            skipped[key] = "Next batch"
        else:
            selected.append(key)
            busy.extend(task["scopes"])
    return selected, skipped


def _route(routes, role, ordinal):
    """Apply a pinned route first, then balance same-role peers in the current ready wave."""
    for provider in ("codex", "claude"):
        key = f"{role}@{provider}"
        if key in routes:
            return provider, routes[key], f"Explicit {role} override for {provider}."
    providers = ["codex", "claude"] if role == "build" else ["claude", "codex"]
    defaults = [p for p in providers if p in routes]
    provider = defaults[ordinal % len(defaults)]
    if len(defaults) == 1:
        reason = f"Only configured plan for {role}."
    elif ordinal:
        reason = f"Balance parallel {role} tasks across both defaults."
    else:
        reason = f"Default routing preference for {role}."
    return provider, routes[provider], reason


def preview(root, request):
    require(isinstance(request, dict) and set(request) in ({"routes", "tasks"}, {"routes", "tasks", "roles"}), "Provide routes and tasks")
    routes, tasks = request["routes"], request["tasks"]
    team_policy.validate(routes)
    require(isinstance(tasks, dict) and 1 <= len(tasks) <= 64, "Supply task IDs and bounded briefs")
    roles = request.get("roles", {})
    require(isinstance(roles, dict) and roles.keys() <= tasks.keys() and
            all(isinstance(r, str) and r in SPECIALTIES for r in roles.values()), "Unknown task or role")
    for key, brief in tasks.items():
        identifier(key)
        require(isinstance(brief, str) and brief.strip() and len(brief.encode()) <= 12000 and "\0" not in brief,
                "Each task needs a non-empty brief up to 12000 bytes")
    store = Store(root)
    state, _ = store.transact()
    authority = governance._read(root)
    journal = ServiceJournal(root)
    config = journal.config()
    existing = activity(root, state)
    budget = remaining(root, authority)
    selected, skipped = select(state, existing, tasks, budget if authority["policy"]["revision"] else None)
    jobs, recommendations, counts = [], [], {}
    for key in [*selected, *sorted(skipped)]:
        task = state["tasks"][key]
        brief = tasks[key]
        sid = session_id(key)
        role = roles.get(key) or role_for(task, brief)
        ordinal = counts.get(role, 0) if key in selected else 0
        provider, model, reason = _route(routes, role, ordinal)
        recommendations.append({"task": key, "role": role, "provider": provider, "model": model,
                                "reason": reason, "selected": key in selected})
        if key not in selected:
            continue
        counts[role] = ordinal + 1
        instruction = f"Role: {role}. {SPECIALTIES[role][1]} Follow the requested output format.\n{brief}"
        require(len(instruction.encode()) <= 12000, "Shorten the brief to leave room for role instructions")
        instruction = team_handoff.briefing(journal, state, task, sid, instruction)
        jobs.append({"id": sid, "task": key, "scopes": task["scopes"], "instruction": instruction,
                     "role": role, "turn_id": "role-" + role,
                     "worker": sid, "provider": provider + "-subscription", "model": model,
                     "estimate": ESTIMATE})
    plan = {"workspace": authority["workspace"], "project": state["project"]["id"], "jobs": jobs,
            "policy_revision": authority["policy"]["revision"], "config": config}
    return {**plan, "remaining": budget, "digest": spec_digest(plan), "skipped": skipped,
            "parallel": len(jobs) > 1, "recommendations": recommendations}


def _authorized_request(root, request):
    require(isinstance(request, dict) and set(request) in ({"tasks"}, {"tasks", "roles"}),
            "Supply task briefs and optional roles only")
    permission = team_policy.status(root)
    require(permission["enabled"], "Choose automatic workers during setup before using approved routes")
    return {**request, "routes": permission["routes"]}


def recommend(root, request):
    plan = preview(root, _authorized_request(root, request))
    return {key: plan[key] for key in ("recommendations", "remaining", "digest", "skipped")}


def _assignments(plan):
    return [{k: job[k] for k in ("task", "id", "provider", "model", "role")} for job in plan["jobs"]]


def remaining(root, authority):
    usage = governance._usage(authority, items=ServiceJournal(root).replay()[1])
    policy = authority["policy"]
    return max(0, min(policy["max_dispatches"] - len(authority["runs"]),
                      *((policy["limits"][k] - usage["used"][k] - usage["reserved"][k]) // v
                        for k, v in ESTIMATE.items() if v)))


def launch(root, request, digest, automatic=False):
    journal = ServiceJournal(root)
    journal.prepare()
    with file_lock(journal.path / "team.lock"):
        if automatic:
            require(team_policy.status(root).get("routes") == request["routes"], "Automatic permission changed")
        plan = preview(root, request)
        require(plan["digest"] == digest and plan["jobs"], "Team plan changed or empty. Preview again")
        authority = governance._read(root)
        policy = authority["policy"]
        count = len(plan["jobs"])
        usage = governance._usage(authority, items=journal.replay()[1])
        require(policy["mode"] in {"approved", "unattended"} and sessions.TOOL in policy["tools"],
                "Approve session-turn in this workspace before dispatch")
        require(len(authority["runs"]) + count <= policy["max_dispatches"] and
                all(usage["used"][k] + usage["reserved"][k] + v * count <= policy["limits"][k]
                    for k, v in ESTIMATE.items()), "Insufficient workspace capacity for the batch")
        for job in plan["jobs"]:
            governance._check_execution_route(root, {"effect": "execute", "provider": job["provider"]})
        prepared = []
        for job in plan["jobs"]:
            agent = {"id": job["worker"], "provider": job["provider"].split("-")[0],
                     "scopes": ["sessions/" + job["id"]], "capabilities": ["session-worker"], "session_ref": None}
            current = journal.store.replay()[1]["agents"].get(agent["id"])
            if current is None:
                journal.store.transact(lambda _: ("agent.registered", agent))
            else:
                require(current == agent, "Worker ID already registered with different permissions")
            body = {k: v for k, v in job.items() if k not in ("task", "scopes", "role")}
            spec = sessions.handle(root, "sessions.preview", {"operation": "start", **body})
            grant = governance.handle(root, "governance.request", {"id": job["id"], "scope": spec["scope"],
                                                               "estimate": ESTIMATE})
            require(grant["status"] in {"pending", "approved"}, "Review the existing grant before retrying")
            prepared.append((body, grant))
        expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        started = []
        for body, grant in prepared:
            if grant["status"] == "pending":
                governance.handle(root, "governance.approve", {"id": body["id"], "fingerprint": grant["fingerprint"],
                                                              "expires": expires})
            result = sessions.handle(root, "sessions.start", {**body, "grant_id": body["id"]})
            started.append(result["id"])
        return {"sessions": started, "skipped": plan["skipped"], "assignments": _assignments(plan),
                "monitor": "team --watch " + " ".join(started)}


def watch(root, ids, results=False, timeout=150):
    require(ids and len(set(ids)) == len(ids), "Choose distinct session IDs")
    end = time.monotonic() + timeout
    previous = None
    while True:
        rows = [sessions.handle(root, "sessions.status", {"id": sid}) for sid in ids]
        require(all(row["managed"] for row in rows), "Watch requires managed sessions")
        status = {r["id"]: r["turns"][-1]["status"] for r in rows}
        if status != previous:
            print(json.dumps(status), file=sys.stderr, flush=True)
            previous = status
        waiting = any(status[r["id"]] in ("queued", "dispatching") and r["status"] in sessions.LIVE for r in rows)
        if not waiting or time.monotonic() >= end:
            break
        time.sleep(.5)
    response = {"sessions": rows, "completed": all(s == "completed" for s in status.values())}
    if results:
        response["candidates"] = {r["id"]: sessions.result_bytes(root, r["id"], r["turns"][-1]["run_id"]).decode()
                                  for r in rows if status[r["id"]] == "completed"}
    return response


def automatic(root, request, results=False):
    request = _authorized_request(root, request)
    batches = []
    while True:
        plan = preview(root, request)
        if not plan["jobs"]:
            if not batches and not plan["remaining"]:
                raise ValueError("Insufficient workspace capacity for another turn")
            break
        batch = launch(root, request, plan["digest"], automatic=True)
        batch["assignments"] = _assignments(plan)
        print(json.dumps(batch["assignments"]), file=sys.stderr, flush=True)
        batch["outcome"] = watch(root, batch["sessions"], results)
        batches.append(batch)
        if not batch["outcome"]["completed"]:
            break
        if "Next batch" not in plan["skipped"].values():
            break
    launched = {item["task"] for b in batches for item in b["assignments"]}
    return {"batches": batches, "deferred": {k: v for k, v in plan["skipped"].items() if k not in launched},
            "remaining": remaining(root, governance._read(root))}


def run(args):
    require(not args.follow or args.approve, "Use --follow with --approve")
    require(not args.results or args.watch or args.follow or args.auto, "Use --results with --watch or --follow")
    require(not args.claude_credits_off or args.initialize, "Use --claude-credits-off with --initialize")
    managed_dispatch = (args.approve is not None or args.auto or args.start_now
                        or args.enqueue or args.queue_resume)
    require(not args.confirm_user_approved_headless or managed_dispatch or args.steer,
            f"Use {team_host.HEADLESS_FLAG} with managed dispatch")
    if managed_dispatch:
        team_host.headless(args.root, args.confirm_user_approved_headless)
    if args.track is not None:
        if args.track == "current":
            hosts = team_host.host_ids()
            require(len(hosts) == 1, "Supply one verified --track codex=ID or --track claude=ID")
            provider, reference = hosts[0]
        else:
            provider, _, reference = args.track.partition("=")
        return sessions.track_chat(args.root, provider, reference)
    from . import team_queue
    if args.models:
        from . import model_inventory
        return model_inventory.inventory(args.root)
    if args.recommend:
        return recommend(args.root, team_queue.read_json())
    if args.visible_plan or args.visible_attach:
        from . import team_visible
        document = team_queue.read_json()
        if args.visible_plan:
            return team_visible.preview(args.root, args.visible_plan, document)
        return team_visible.attach(args.root, args.visible_attach, document)
    if team_queue.handles(args):
        return team_queue.run(args)
    require(sys.platform == "darwin", "Native team sessions require macOS")
    if args.disable:
        return team_policy.disable(args.root)
    if args.status:
        state, _ = Store(args.root).transact()
        from .team_visible import bindings
        return {"authorization": team_policy.status(args.root), "sessions": activity(args.root, state),
                "visible_workers": bindings(state),
                "remaining": remaining(args.root, governance._read(args.root))}
    if args.initialize:
        return initialize(args.root, args.claude_credits_off)
    if args.watch:
        return watch(args.root, args.watch, args.results)
    from .commands import _object, _constant
    raw = sys.stdin.buffer.read(1000001)
    require(len(raw) <= 1000000, "Team request too large")
    request = json.loads(raw, object_pairs_hook=_object, parse_constant=_constant)
    if args.auto:
        return automatic(args.root, request, args.results)
    if args.approve is None:
        return preview(args.root, request)
    launched = launch(args.root, request, args.approve)
    if args.follow:
        print(json.dumps(launched), file=sys.stderr, flush=True)
        launched["outcome"] = watch(args.root, launched["sessions"], args.results)
    return launched
