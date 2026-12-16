"""Select independent project tasks and supervise their approved native turns."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import sys
import time

from workstreams.OS04 import claude_adapter, cli_adapter
from workstreams.OS07.ledger import spec_digest
from . import governance, sessions
from .model import get_task, identifier, overlap, ready, require
from .portability import file_lock
from .service_store import ServiceJournal, safe_path
from .store import Store

ESTIMATE = {"cost_microusd": 0, "slots": 1, "tokens": 20000, "wall_seconds": 120}
MAX_PARALLEL = 4


def arguments(commands):
    parser = commands.add_parser("team", help="Preview or run independent tasks as native worker sessions")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--approve", metavar="DIGEST", help="Authorize the exact preview supplied on stdin")
    group.add_argument("--watch", nargs="+", metavar="SESSION", help="Monitor selected sessions to settlement")
    group.add_argument("--initialize", action="store_true", help="Opt a new workspace into approved subscription turns")
    parser.add_argument("--claude-credits-off", action="store_true", help="Attest Claude usage credits are disabled")
    parser.add_argument("--follow", action="store_true", help="Monitor automatically after an approved launch")
    parser.add_argument("--results", action="store_true", help="Include verified candidate text when watching")


def initialize(root, claude):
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
                    "max_dispatches": 4, "limits": {k: v * 4 for k, v in ESTIMATE.items()}})
        with os.fdopen(os.open(config, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
            json.dump(settings, out)
        return policy
    return governance._mutate(root, configure)


def session_id(task):
    return "team-" + task[:54] + "-" + sha256(task.encode()).hexdigest()[:10]


def activity(root, state):
    rows = {row["id"]: row for row in sessions.handle(root, "sessions.list", {})["items"]}
    return {task: {"session": row["id"], "provider": row["provider"], "runtime": row["status"],
                   "turn": row["turns"][-1]["status"], "freshness": row["freshness"]}
            for task in state["tasks"] if (row := rows.get(session_id(task))) and row["managed"]
            and row["worker"] == row["id"]}


def select(state, existing, keys):
    active = {key for key, row in existing.items() if row["turn"] in ("queued", "dispatching", "uncertain")}
    busy = [s for t in state["tasks"].values() if t["status"] == "assigned" for s in t["scopes"]]
    busy.extend(scope for key in active for scope in state["tasks"][key]["scopes"])
    selected, skipped = [], {}
    for key in sorted(keys):
        task = get_task(state, key)
        sid = session_id(key)
        if key in existing:
            skipped[key] = f"Review existing session {sid}"
        elif not ready(state, task):
            skipped[key] = "Task is claimed, settled or waiting on dependencies"
        elif any(overlap(a, b) for a in task["scopes"] for b in busy):
            skipped[key] = "Overlapping scope"
        elif len(selected) + len(active) >= MAX_PARALLEL:
            skipped[key] = "Next batch"
        else:
            selected.append(key)
            busy.extend(task["scopes"])
    return selected, skipped


def preview(root, request):
    require(isinstance(request, dict) and set(request) == {"routes", "tasks"}, "Provide routes and tasks")
    routes, tasks = request["routes"], request["tasks"]
    require(isinstance(routes, dict) and routes and set(routes) <= {"codex", "claude"}, "Choose codex or claude")
    require(isinstance(tasks, dict) and 1 <= len(tasks) <= 64, "Supply task IDs and bounded briefs")
    for key, brief in tasks.items():
        identifier(key)
        require(isinstance(brief, str) and brief.strip() and len(brief.encode()) <= 12000 and "\0" not in brief,
                "Each task needs a non-empty brief up to 12000 bytes")
    providers = sorted(routes)
    for provider, model in routes.items():
        check = claude_adapter._valid_route if provider == "claude" else cli_adapter._configuration
        require(isinstance(model, str) and check(provider + "-subscription", model), "Specify an exact model")
    store = Store(root)
    state, _ = store.transact()
    authority = governance._read(root)
    config = ServiceJournal(root).config()
    existing = activity(root, state)
    selected, skipped = select(state, existing, tasks)
    jobs = []
    for key in selected:
        task = state["tasks"][key]
        brief = tasks[key]
        sid = session_id(key)
        provider = providers[len(jobs) % len(providers)]
        jobs.append({"id": sid, "task": key, "scopes": task["scopes"], "instruction": brief,
                         "worker": sid, "provider": provider + "-subscription", "model": routes[provider],
                         "estimate": ESTIMATE})
    plan = {"workspace": authority["workspace"], "project": state["project"]["id"], "jobs": jobs,
            "policy_revision": authority["policy"]["revision"], "config": config}
    return {**plan, "digest": spec_digest(plan), "skipped": skipped, "parallel": len(jobs) > 1}


def launch(root, request, digest):
    journal = ServiceJournal(root)
    journal.prepare()
    with file_lock(journal.path / "team.lock"):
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
            body = {k: v for k, v in job.items() if k not in ("task", "scopes")}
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
        return {"sessions": started, "skipped": plan["skipped"], "monitor": "team --watch " + " ".join(started)}


def watch(root, ids, results=False, timeout=150):
    require(1 <= len(ids) <= MAX_PARALLEL, "Watch one batch at a time")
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


def run(args):
    require(not args.follow or args.approve, "Use --follow with --approve")
    require(not args.results or args.watch or args.follow, "Use --results with --watch or --follow")
    require(not args.claude_credits_off or args.initialize, "Use --claude-credits-off with --initialize")
    require(sys.platform == "darwin", "Native team sessions require macOS")
    if args.initialize:
        return initialize(args.root, args.claude_credits_off)
    if args.watch:
        return watch(args.root, args.watch, args.results)
    from .commands import _object, _constant
    raw = sys.stdin.buffer.read(1000001)
    require(len(raw) <= 1000000, "Team request too large")
    request = json.loads(raw, object_pairs_hook=_object, parse_constant=_constant)
    if args.approve is None:
        return preview(args.root, request)
    launched = launch(args.root, request, args.approve)
    if args.follow:
        print(json.dumps(launched), file=sys.stderr, flush=True)
        launched["outcome"] = watch(args.root, launched["sessions"], args.results)
    return launched
