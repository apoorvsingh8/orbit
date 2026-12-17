#!/usr/bin/env python3
"""Manual, opt-in live smoke test for the Orbit backlog. NOT part of unittest discovery.

Uses two included-subscription turns (no API keys or credits) inside a disposable temp workspace and a fresh temp toolkit install.

    ORBIT_BACKLOG_SMOKE=verified python3 -B tests/live_backlog_smoke.py --provider codex [--codex-test-model EXACT_ID]

Sequence: fresh setup -> installed provider skill mentions backlog -> backlog plan (t1; t2 depends on t1)
-> status (nothing started) -> ONE backlog start -> t1 dispatches, t2 must not -> t1 candidate verified
-> backlog pause -> coordinator (`agent register`, `assign`) takes the claim from the assign reply, writes
real evidence and runs `complete` for t1 -> t2 still held while paused
-> backlog resume -> t2 dispatches automatically (no second start) -> t2 candidate verified -> the same
coordinator flow completes t2 -> ledger shows both completed -> cleanup.
A worker result is only a candidate: nothing is assigned or completed until the answer is checked here.
Output is one sanitized JSON report: ids, states and timings only (no briefs or candidate text).

Side effect outside the temp dir: setup writes a receipt ~/.orbit-team/<workspace-id>.json, revoked
with `team --disable` during cleanup.

Engine contracts relied on (project_os/backlog.py, model.py, __main__.py, team_queue.py):
`backlog status` -> {"tasks": [{"id", "ledger", "queue", ...}]} with no claim; `agent register ID
--provider --capability --session-ref --scope`; `assign TASK AGENT` prints the assignment, whose "claim"
is required by `evidence TASK --claim C PATH` and `complete TASK --claim C`; `team --queue-status` ->
{"items": [{"id", "state", "session"}]}.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

MODELS = {"claude": "claude-sonnet-5-5", "codex": "gpt-6.2-sol"}
SOURCE = Path(__file__).resolve().parents[1]
FORMAT = " Reply with only the final integer and nothing else."
TASKS = [  # (id, brief, expected answer, dependencies)
    ("t1", "What is 17 + 25?" + FORMAT, "42", []),
    ("t2", "What is 9 * 8?" + FORMAT, "72", ["t1"]),
]
ANSWERS = {t[0]: t[2] for t in TASKS}


class Failure(Exception):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def find_task(status, task_id):
    """The row for task_id in `backlog status` output, or None."""
    return next((row for row in status.get("tasks", []) if row.get("id") == task_id), None)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--timeout", type=float, default=300, help="Seconds to wait for each worker")
    parser.add_argument("--provider", choices=MODELS, default="claude")
    parser.add_argument("--codex-test-model", help="Opt into a distinct listed Codex model for t2's test role")
    args = parser.parse_args()
    provider = args.provider
    model = MODELS[provider]
    routes = {provider: model}
    roles = {"t1": "build", "t2": "build"}
    if args.codex_test_model is not None:
        if (provider != "codex" or args.codex_test_model == model
                or not re.fullmatch(r"gpt-[a-z0-9.-]{1,145}", args.codex_test_model)):
            parser.error("Use --provider codex and a distinct exact GPT model ID")
        routes["test@codex"] = args.codex_test_model
        roles["t2"] = "test"
    if sys.platform != "darwin" or os.getenv("ORBIT_BACKLOG_SMOKE") != "verified":
        sys.exit("Refusing to run. macOS only; set ORBIT_BACKLOG_SMOKE=verified to confirm included quota "
                 "and no available credits for the selected provider.")
    if not shutil.which(provider):
        sys.exit(f"The {provider} CLI is not on PATH.")

    started = time.monotonic()
    timings, report = {}, {"provider": provider, "model": model, "checks": {}}

    def mark(name):
        timings[name] = round(time.monotonic() - started, 2)

    with tempfile.TemporaryDirectory(prefix="orbit-backlog-smoke-") as directory:
        base = Path(directory).resolve()
        workspace, install = base / "workspace", base / "toolkit"
        workspace.mkdir()

        def run(*argv, body=None):
            done = subprocess.run([sys.executable, "-B", *map(str, argv)],
                                  input=json.dumps(body) if body is not None else "",
                                  text=True, capture_output=True, timeout=240, cwd=base)
            if done.returncode:
                raise Failure(f"{Path(str(argv[0])).name} {' '.join(map(str, argv[1:4]))} exited {done.returncode}: "
                              + done.stderr.strip()[-300:])
            return json.loads(done.stdout) if done.stdout.strip() else {}

        def cli(*argv, body=None):
            return run(install / "orbit", "--root", workspace, *argv, body=body)

        def queue():
            return {i["id"]: i for i in cli("team", "--queue-status")["items"]}

        def dispatched(task_id):
            item = queue().get(task_id)
            return bool(item and item.get("session"))

        def wait_for(predicate, what):
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                items = queue()
                check(not any(i["state"] == "failed" for i in items.values()),
                      "a worker failed: " + json.dumps({k: i.get("note") for k, i in items.items()
                                                        if i["state"] == "failed"}))
                if predicate(items):
                    return items
                time.sleep(2)
            raise Failure("timed out waiting for " + what + "; states: "
                          + json.dumps({k: i["state"] for k, i in queue().items()}))

        def candidate(task_id):
            sid = queue()[task_id]["session"]
            watched = cli("team", "--watch", sid, "--results")
            check(watched["completed"], task_id + " session is unfinished")
            check([(r["id"], r["provider"]) for r in watched["sessions"]] == [(sid, provider + "-subscription")],
                  "unexpected provider for " + task_id)
            session = watched["sessions"][0]
            role = roles[task_id]
            expected = routes.get(f"{role}@{provider}", model)
            check(session["model"] == expected and [t["id"] for t in session["turns"]] == ["role-" + role],
                  "unexpected session model or role for " + task_id)
            observed = session["turns"][0].get("observed_model")
            check(observed in (None, expected), "unexpected observed model for " + task_id)
            report.setdefault("session_routes", {})[task_id] = {"role": role, "configured": expected,
                                                              "observed_model": observed}
            text = watched["candidates"][sid].strip().strip("`").strip().rstrip(".")
            check(text == ANSWERS[task_id], f"wrong or malformed candidate for {task_id} ({len(text)} chars)")
            return sid

        def settle(task_id):
            """Coordinator acceptance of an independently verified candidate: assign, evidence, complete."""
            assignment = cli("assign", task_id, "coordinator")
            claim = assignment.get("claim") if isinstance(assignment, dict) else None
            check(claim and assignment.get("agent") == "coordinator", "assign returned no coordinator claim for " + task_id)
            (workspace / (task_id + ".txt")).write_text(ANSWERS[task_id] + "\n")
            cli("evidence", task_id, "--claim", claim, task_id + ".txt")
            cli("complete", task_id, "--claim", claim)
            row = find_task(cli("backlog", "status"), task_id)
            check(row and row["ledger"] == "completed", task_id + " is not completed in the ledger")

        enabled = False
        try:
            run(SOURCE / "setup.py", "--workspace", workspace, "--install-dir", install, "--standalone",
                "--plans", provider, "--team-turns", "2",
                *(part for key, value in routes.items() for part in ("--team-route", key + "=" + value)),
                *(["--claude-credits-off"] if provider == "claude" else []), "--no-browser", "--no-launch")
            enabled = True
            mark("setup")
            auth = cli("team", "--status")["authorization"]
            check(auth.get("enabled") and auth["routes"] == routes, "unexpected authorized routes")
            if args.codex_test_model:
                catalog = cli("team", "--models")
                check(catalog["authorized"] and catalog["routes"] == routes and
                      set(routes.values()) <= set(catalog["providers"]["codex"]["observed"]),
                      "both exact Codex IDs must be listed and authorized before starting")
                report["checks"]["both_codex_models_listed_and_authorized"] = True

            skill = workspace / (".agents" if provider == "codex" else ".claude") / "skills/project-orchestrator/SKILL.md"
            check(skill.is_file() and not skill.is_symlink()
                  and "backlog" in skill.read_text(errors="replace").lower(),
                  "workspace project-orchestrator skill is missing or does not mention backlog")
            report["checks"][f"installed_{provider}_skill_has_backlog"] = True

            cli("agent", "register", "coordinator", "--provider", provider, "--capability", "general",
                "--session-ref", "smoke-coordinator", "--scope", ".")
            plan = {"tasks": [{"id": tid, "title": "Arithmetic " + tid, "brief": brief, "role": roles[tid],
                               "scopes": [tid + ".txt"], "dependencies": deps, "milestone": "m1",
                               "acceptance": "Candidate equals " + ("the integer answer")}
                              for tid, brief, _, deps in TASKS]}
            cli("backlog", "plan", body=plan)
            check(not any(dispatched(t[0]) for t in TASKS), "plan alone must start nothing")
            status = cli("backlog", "status")
            check(all(find_task(status, t[0]) for t in TASKS), "backlog status does not list both tasks")
            report["checks"]["plan_stages_without_starting"] = True
            mark("planned")

            cli("backlog", "start")  # the ONLY start in this run
            mark("started")
            wait_for(lambda items: items.get("t1", {}).get("session"), "t1 dispatch")
            check(not dispatched("t2"), "t2 dispatched before t1 was verified/completed")
            wait_for(lambda items: items["t1"]["state"] == "completed", "t1 worker to finish")
            check(not dispatched("t2"), "t2 dispatched before t1 candidate was verified")
            sid1 = candidate("t1")
            check(not dispatched("t2"), "t2 dispatched before orbit complete on t1")
            report["checks"]["no_dependent_dispatch_before_verified_candidate"] = True
            mark("t1_verified")

            cli("backlog", "pause")
            check(cli("backlog", "status")["paused"], "backlog pause did not pause the queue")
            settle("t1")  # candidate already verified above; only now is t1 assigned and completed
            mark("t1_completed_paused")
            time.sleep(6)  # a paused backlog must not release t2 even though t1 is complete
            check(not dispatched("t2"), "paused backlog dispatched t2")
            report["checks"]["pause_blocks_dependent_dispatch"] = True

            cli("backlog", "resume")  # no second `backlog start`
            mark("resumed")
            wait_for(lambda items: items.get("t2", {}).get("session"), "automatic t2 dispatch after resume")
            report["checks"]["second_task_auto_dispatched_without_second_start"] = True
            mark("t2_dispatched")
            wait_for(lambda items: items["t2"]["state"] == "completed", "t2 worker to finish")
            sid2 = candidate("t2")
            check(sid1 != sid2, "each task needs its own session")
            settle("t2")
            final = cli("backlog", "status")
            check(final["counts"].get("completed") == 2, "both tasks must be completed in the ledger")
            report["checks"]["both_tasks_completed_by_coordinator"] = True
            report["sessions"] = {"t1": sid1, "t2": sid2}
            report["checks"]["both_candidates_verified"] = True
            report["final_counts"] = cli("team", "--queue-status").get("counts")
            for sid in (sid1, sid2):
                reply = cli("command", body={"action": "sessions.cancel", "request_id": "close-" + sid,
                                             "payload": {"id": sid}})
                check(reply.get("ok"), "session cleanup failed")
            mark("t2_verified")
            report["result"] = "PASS"
        except Failure as exc:
            report["result"] = "FAIL"
            report["reason"] = str(exc)
        finally:
            if enabled:
                try:
                    cli("backlog", "pause")
                except Exception as exc:
                    report["pause_error"] = type(exc).__name__
                    report["result"] = "FAIL"
                try:
                    cli("team", "--disable")
                    check(not cli("team", "--status")["authorization"]["enabled"], "authorization remains active")
                    report["cleanup"] = "authorization revoked"
                except Exception as exc:
                    report["cleanup"] = "revoke unverified: " + type(exc).__name__
                    report["result"] = "FAIL"
            time.sleep(1)
            mark("total")
            report["timings_seconds"] = timings
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
