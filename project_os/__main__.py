"""Command line interface for Orbit by Keel Labs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from . import __version__
from .model import ProjectError, get_task, identifier, monitor, relative_path, require, utc_now
from .coordination import observe
from .dashboard import registry, serve, status
from .store import Store, encode, file_hash


def git(root, *args):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    process = subprocess.run(["git", "-C", str(root), *args], capture_output=True, env=environment)
    require(process.returncode == 0, process.stderr.decode("utf-8", errors="replace").strip()
            or "Git command failed")
    return process.stdout


def parser():
    root = argparse.ArgumentParser(prog="orbit", description="Orbit by Keel Labs")
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument("--root", default=".")
    command = root.add_subparsers(dest="command", required=True)
    from . import team
    team.arguments(command)
    from . import chat_wake
    chat_wake.arguments(command)
    from . import pathways
    pathways.arguments(command)
    guard = command.add_parser("coordinator-guard", help="Configure project-level host hooks")
    guard_setup = guard.add_subparsers(dest="guard_action", required=True).add_parser(
        "setup", help="Preview or apply the project hook configuration")
    guard_setup.add_argument("--provider", required=True, choices=("codex", "claude"))
    guard_setup.add_argument("--apply", action="store_true", help="Merge the reviewed hooks into project settings")
    command.add_parser("command", help="Read one versioned command as JSON on stdin")
    console = command.add_parser("console", help="Read the versioned project console")
    console.add_argument("--project", help="Select an enrolled project by ID")
    from .deep_links import KINDS

    link = command.add_parser("link", help="Get a verified local dashboard link for a project item")
    link.add_argument("kind", choices=tuple(KINDS))
    link.add_argument("id", nargs="?", help="Item ID. Omit for onboarding.")
    link.add_argument("--parent", help="Plan or workflow ID for a scoped item")
    link.add_argument("--project", help="Select an enrolled project by ID")
    link.add_argument("--install-dir", help="Use an existing custom Orbit installation")
    link.add_argument("--port", type=int, default=8765, help="Preferred port when starting a dashboard")
    link.add_argument("--no-start", action="store_true", help="Require an already running dashboard")
    link.add_argument("--json", action="store_true", help="Print machine-readable link metadata")

    command.add_parser("remote-monitor", add_help=False, help="Serve a dedicated read-only HTTPS monitor")

    for name in ("init", "adopt"):
        sub = command.add_parser(name)
        sub.add_argument("id")
        sub.add_argument("--scaffold", action="store_true")

    task = command.add_parser("task").add_subparsers(dest="action", required=True)
    add = task.add_parser("add")
    add.add_argument("id")
    add.add_argument("title")
    add.add_argument("--depends-on", action="append", default=[])
    add.add_argument("--capability", action="append", default=[])
    add.add_argument("--scope", action="append", default=[])

    agent = command.add_parser("agent").add_subparsers(dest="action", required=True)
    register = agent.add_parser("register")
    register.add_argument("id")
    register.add_argument("--capability", action="append", default=[])
    register.add_argument("--session-ref")
    register.add_argument("--provider", default="codex")
    register.add_argument("--scope", action="append")

    assign = command.add_parser("assign")
    assign.add_argument("task")
    assign.add_argument("agent")
    for name in ("heartbeat", "requeue", "evidence", "complete"):
        sub = command.add_parser(name)
        sub.add_argument("task")
        sub.add_argument("--claim", required=True)
        if name == "evidence":
            sub.add_argument("path")
        if name == "requeue":
            sub.add_argument("--reason", required=True)
            sub.add_argument("--expected-heartbeat", help="Heartbeat value in the recovery proposal")

    watch = command.add_parser("monitor")
    watch.add_argument("--stale-after", type=int, default=900)
    command.add_parser("resume")
    mission = command.add_parser("mission").add_subparsers(dest="action", required=True)
    mission.add_parser("list")
    mission.add_parser("show").add_argument("id")
    mission.add_parser("add").add_argument("file")
    start = mission.add_parser("start")
    start.add_argument("id")
    start.add_argument("--policy", required=True)
    start.add_argument("--instruction-file")
    start.add_argument("instruction", nargs="?")
    policy = mission.add_parser("policy").add_subparsers(dest="policy_action", required=True)
    add_policy = policy.add_parser("add")
    add_policy.add_argument("name")
    add_policy.add_argument("file")
    approve_mission = mission.add_parser("approve")
    approve_mission.add_argument("id")
    approve_mission.add_argument("--digest", required=True)
    approve_mission.add_argument("--expires", required=True)
    projects = command.add_parser("projects").add_subparsers(dest="action", required=True)
    projects.add_parser("list")
    projects.add_parser("overview")
    enroll = projects.add_parser("add")
    enroll.add_argument("id")
    enroll.add_argument("path")
    for name in ("select", "remove", "tick"):
        projects.add_parser(name).add_argument("id")
    host = command.add_parser("host-sync").add_subparsers(dest="action", required=True)
    activity = host.add_parser("activity")
    activity.add_argument("--cached", action="store_true", help="Read the persisted activity projection")
    host.add_parser("claude", help="Read project-local Claude Code hook observations")
    for name in ("targets", "status", "poll", "watch"):
        sub = host.add_parser(name)
        if name in {"poll", "watch"}:
            sub.add_argument("--socket", type=Path)
            sub.add_argument("--timeout", type=int, default=8)
        if name == "watch":
            sub.add_argument("--interval", type=int, default=60)
    automation = command.add_parser("automation").add_subparsers(dest="action", required=True)
    automation.add_parser("list")
    automation.add_parser("add").add_argument("file")
    authorize = automation.add_parser("approve")
    authorize.add_argument("id")
    authorize.add_argument("--digest", required=True)
    authorize.add_argument("--expires", required=True)
    service = command.add_parser("service").add_subparsers(dest="action", required=True)
    service.add_parser("status")
    for name in ("tick", "run"):
        sub = service.add_parser(name)
        sub.add_argument("--mode", choices=("monitor", "execute"), default="monitor")
        sub.add_argument("--interval", type=int, default=15)
        sub.add_argument("--fleet", action="store_true", help="Also monitor explicitly enrolled projects")
    wake = command.add_parser("goal-wake", help="Durable periodic continuation of authorized goal runs")
    wake_actions = wake.add_subparsers(dest="goal_action", required=True)
    for name in ("status", "stop", "pause", "resume", "tick", "run"):
        wake_actions.add_parser(name)
    wake_start = wake_actions.add_parser("start")
    wake_start.add_argument("--confirm-user-enabled", action="store_true",
                            help="Required: the user explicitly asked for background continuation")
    wake_start.add_argument("--interval", type=int, default=60)
    wake_start.add_argument("--background", action="store_true",
                            help="Keep a detached single-instance runner waking until stopped (POSIX)")
    wake_start.add_argument("--max-runs", type=int, default=None,
                            help="Optional lower cap on runs per wake (default: all eligible runs)")
    wake_start.add_argument("--max-wakes", type=int, default=1000)
    wake_start.add_argument("--hours", type=int, default=12)
    wake_start.add_argument("--run", action="append", default=[], help="Limit to this run ID (repeatable)")
    wake_start.add_argument("--after", action="append", default=[], help="RUN:DEPENDENCY must complete first")
    queue = command.add_parser("queue").add_subparsers(dest="action", required=True)
    queue.add_parser("list")
    queue.add_parser("add").add_argument("file")
    queue.add_parser("result").add_argument("id")
    approve = queue.add_parser("approve")
    approve.add_argument("id")
    approve.add_argument("--digest", required=True)
    approve.add_argument("--expires", required=True)
    reconcile = queue.add_parser("reconcile")
    reconcile.add_argument("id")
    reconcile.add_argument("--outcome", choices=("stopped", "completed"), required=True)
    reconcile.add_argument("--evidence", required=True)
    backlog = command.add_parser("backlog", help="Plan, start, pause and resume a long task backlog"
                                 ).add_subparsers(dest="action", required=True)
    backlog.add_parser("plan", help='Read {"tasks": [...]} (up to 64 per batch) on stdin')
    from .team_host import HEADLESS_FLAG
    backlog.add_parser("status").add_argument("--milestone", help="Limit to one milestone")
    start_backlog = backlog.add_parser("start")
    start_backlog.add_argument("--milestone", help="Limit to one milestone")
    resume_backlog = backlog.add_parser("resume")
    for action in (start_backlog, resume_backlog):
        action.add_argument(HEADLESS_FLAG, action="store_true",
                            help="Attest explicit user authorization for this managed headless invocation")
    backlog.add_parser("pause")
    command.add_parser("observe-threads", help="Read Codex list/wait tool payload from stdin")

    release = command.add_parser("release")
    release.add_argument("id")
    release.add_argument("--task", action="append", required=True)
    release.add_argument("--approval", required=True)
    dashboard = command.add_parser("dashboard")
    dashboard.add_argument("--port", type=int, default=8765)
    dashboard.add_argument("--json", action="store_true")
    command.add_parser("dispatch-plan")
    payload = command.add_parser("dispatch-request")
    payload.add_argument("task")
    payload.add_argument("--claim", required=True)
    policy = command.add_parser("policy")
    policy.add_argument("file")
    for workflow in ("workspace", "graph", "knowledge", "recovery"):
        command.add_parser(workflow, add_help=False)
    return root


def release_record(store, state, args):
    require(Path(git(store.root, "rev-parse", "--show-toplevel").decode().rstrip("\n")).resolve()
            == store.root, "Release requires the workspace to be the Git repository root")
    candidate = git(store.root, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    tree = git(store.root, "rev-parse", f"{candidate}^{{tree}}").decode().strip()
    approval_path = relative_path(args.approval)
    approval_bytes = store.workspace_path(approval_path).read_bytes()
    approval = json.loads(approval_bytes)
    require(approval.get("schema_version") == 1 and approval.get("verdict") == "pass"
            and approval.get("candidate") == candidate, "A passing approval for this commit is required")
    reviewer = approval.get("reviewer")
    identifier(reviewer)
    task_ids = sorted(set(args.task))
    require(approval.get("tasks") == task_ids, "Approval does not cover the exact release task set")
    proof = []
    for task_id in task_ids:
        task = get_task(state, task_id)
        require(task["status"] == "completed", f"Task {task_id!r} is not completed")
        require(task["assignment"]["agent"].casefold() != reviewer.casefold(),
                f"Reviewer also completed task {task_id!r}")
        for item in task["evidence"]:
            committed = git(store.root, "cat-file", "blob", f"{candidate}:{item['path']}")
            require(hashlib.sha256(committed).hexdigest() == item["sha256"],
                    f"Candidate evidence differs from recorded artifact {item['path']!r}")
            proof.append({"task": task_id, "path": item["path"], "sha256": item["sha256"]})
    return {"id": args.id, "commit": candidate, "tree": tree, "tasks": task_ids, "reviewer": reviewer,
            "approval": {"path": approval_path, "sha256": hashlib.sha256(approval_bytes).hexdigest()},
            "evidence": proof}


def mutation(store, state, args):
    command = args.command
    if command in {"init", "adopt"}:
        identifier(args.id)
        require(state["project"] is None, "Project already exists")
        if args.scaffold:
            from .workflows import scaffold
            report = scaffold(store.root, command)
            require(report["ok"], encode(report).strip())
            return "project.created", {"id": args.id, "mode": command, "scaffold": report}
        return "project.created", {"id": args.id, "mode": command}
    if command == "task":
        require(args.title.strip(), "Task title is required")
        scopes = {store.workspace_path(scope).relative_to(store.root).as_posix() for scope in args.scope}
        return "task.added", {"id": args.id, "title": args.title,
                              "dependencies": sorted(set(args.depends_on)), "scopes": sorted(scopes),
                              "capabilities": sorted(set(args.capability))}
    if command == "agent":
        identifier(args.provider)
        if args.session_ref is not None:
            identifier(args.session_ref)
        return "agent.registered", {"id": args.id, "capabilities": sorted(set(args.capability)),
                                    "session_ref": args.session_ref, "provider": args.provider,
                                    "scopes": sorted({relative_path(scope) for scope in args.scope or ["."]})}
    if command == "assign":
        return "task.assigned", {"task": args.task, "agent": args.agent}
    if command == "release":
        return "release.recorded", release_record(store, state, args)
    fields = {"task": args.task, "claim": args.claim}
    if command == "evidence":
        path = relative_path(args.path)
        fields.update(path=path, sha256=file_hash(store.workspace_path(path)))
    elif command == "complete":
        for item in get_task(state, args.task)["evidence"]:
            require(file_hash(store.workspace_path(item["path"])) == item["sha256"],
                    f"Artifact changed since evidence was captured {item['path']!r}")
    elif command == "requeue":
        require(args.reason.strip(), "Recovery reason is required")
        fields.update(reason=args.reason)
        if args.expected_heartbeat is not None:
            assignment = get_task(state, args.task)["assignment"] or {}
            require(assignment.get("heartbeat_at") == args.expected_heartbeat,
                    "Recovery proposal heartbeat changed")
            fields["expected_heartbeat"] = args.expected_heartbeat
    kind = "completed" if command == "complete" else "requeued" if command == "requeue" else command
    return f"task.{kind}", fields


def run(args):
    if args.command == "coordinator-guard":
        from .coordinator_hook import setup

        return setup(args.root, args.provider, apply=args.apply)
    if args.command == "pathway":
        from .pathways import manage
        return manage(args.root, args)
    if args.command == "team":
        from . import team
        return team.run(args)
    if args.command == "console":
        from .commands import console

        return console(args.root, args.project)
    if args.command == "mission":
        from .missions import manage
        return manage(args.root, args)
    if args.command == "projects":
        from .projects import manage
        return manage(args.root, args)
    if args.command == "host-sync":
        from .host_runtime import manage
        return manage(args.root, args)
    if args.command == "automation":
        from .automation import manage
        return manage(args.root, args)
    if args.command == "service":
        require(os.name == "posix" or args.action == "status",
                "Service execution and background monitoring require a POSIX host")
        from .service import supervise
        return supervise(args.root, args)
    if args.command == "chat-wake":
        from .chat_wake import manage
        return manage(args.root, args)
    if args.command == "goal-wake":
        require(os.name == "posix" or args.goal_action != "run", "The wake runner requires a POSIX host")
        if args.goal_action == "start" and args.background:
            require(os.name == "posix", "Background goal wake requires a POSIX host")
            from .goal_runner import start_background
            return start_background(args.root, args)
        from .goal_wake import manage
        return manage(args.root, args)
    if args.command == "backlog":
        args.milestone = getattr(args, "milestone", None)
        from .backlog import manage
        if args.action in {"start", "resume"}:
            from . import team_host
            team_host.headless(args.root, args.confirm_user_approved_headless)
        return manage(args.root, args)
    if args.command == "queue":
        from .service import manage
        return manage(args.root, args)
    if args.command == "observe-threads":
        root = Path(args.root).resolve(strict=True)
        payload = json.load(sys.stdin)
        if "samples" in payload:
            from workstreams.OS05.host_sync import ingest
            return ingest(root, payload)
        return observe(root, payload, registry(root))
    if args.command == "dashboard":
        return status(Path(args.root).resolve(strict=True))
    if args.command == "policy":
        from .workflows import assess, load_object
        path = Path(args.file)
        return assess(load_object(path), path.parent)
    if args.command in {"dispatch-plan", "dispatch-request"}:
        from .workflows import dispatch_plan, dispatch_request
        state, _ = Store(args.root).transact()
        if args.command == "dispatch-plan":
            return dispatch_plan(state)
        return dispatch_request(state, args.task, args.claim)
    if args.command == "init":
        Path(args.root).mkdir(parents=True, exist_ok=True)
    store = Store(args.root)
    if args.command in {"resume", "monitor"}:
        if args.command == "monitor":
            require(args.stale_after > 0, "Stale threshold must be positive")
        state, _ = store.transact()
        if args.command == "resume":
            return state
        from workstreams.OS06.monitor import recovery_proposals
        report = monitor(state, utc_now(), args.stale_after)
        report["recovery_proposals"] = recovery_proposals(report)
        from .team import activity, role_for, select
        workers = activity(args.root, state)
        if workers:
            report["team"] = workers
        available, _ = select(state, workers, state["tasks"])
        from . import team_host
        if available and team_host.interactive():
            report["parallel_suggestion"] = {
                "tasks": available, "suggested_roles": {k: role_for(state["tasks"][k], "") for k in available},
                "next": "Preview scoped briefs with team --visible-plan and attach verified host sessions"}
        elif available and sys.platform == "darwin":
            from . import team_policy
            auto = team_policy.status(args.root)["enabled"]
            if not auto and len(available) == 1:
                return report
            report["parallel_suggestion"] = {
                "tasks": available, "suggested_roles": {k: role_for(state["tasks"][k], "") for k in available},
                "next": "Submit scoped briefs to team --start-now" if auto else "Preview scoped briefs with team before assignment"}
        return report
    state, event = store.transact(lambda current: mutation(store, current, args),
                                  creating=args.command in {"init", "adopt"})
    if args.command == "assign":
        return state["tasks"][args.task]["assignment"]
    if args.command == "complete":
        try:  # best effort: only re-wakes a consumer that was explicitly started earlier
            from . import team_queue
            team_queue.notify_completed(args.root)
        except Exception:
            pass
    return event


def main():
    from .workflows import ENTRY_POINTS, delegate
    command_line = sys.argv[1:]
    if command_line and command_line[0] == "remote-monitor":
        from .remote_monitor import main as remote_monitor_main

        return remote_monitor_main(command_line[1:])
    if command_line and command_line[0] in ENTRY_POINTS:
        return delegate(command_line[0], command_line[1:])
    arguments = parser()
    args, tail = arguments.parse_known_args()
    if args.command == "remote-monitor":
        arguments.error("Use orbit remote-monitor serve --root WORKSPACE ...")
    if tail:
        if args.command == "mission" and args.action == "start" and args.instruction is None and len(tail) == 1:
            args.instruction = tail[0]
        else:
            arguments.error("unexpected arguments: " + " ".join(tail))
    try:
        if args.command == "command":
            from .commands import CommandError, MAX_BODY, decode, dispatch, failure

            try:
                code, reply = dispatch(args.root, decode(sys.stdin.buffer.read(MAX_BODY + 1)))
            except CommandError as error:
                code, reply = error.status, failure(error)
            print(encode(reply), end="")
            return int(code >= 400)
        if args.command == "link":
            from .deep_links import LinkError, create

            try:
                link = create(args.root, args.kind, args.id, parent=args.parent, project=args.project,
                              install_dir=args.install_dir, port=args.port, start=not args.no_start)
            except LinkError as error:
                if args.json:
                    print(encode({"schema_version": 1, "error": {"code": error.code, "message": str(error)}}),
                          end="")
                else:
                    print(f"orbit: {error}", file=sys.stderr)
                return 1
            if args.json:
                print(encode(link), end="")
            else:
                print(link["markdown"])
            return 0
        if args.command == "dashboard" and not args.json:
            serve(Path(args.root).resolve(strict=True), args.port)
            return 0
        print(encode(run(args)), end="")
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
        print(f"orbit: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
