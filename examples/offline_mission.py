#!/usr/bin/env python3
"""Exercise the Orbit mission CLI with a scripted, offline provider."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch


EXAMPLES = Path(__file__).resolve().parent
REPOSITORY = EXAMPLES.parent
POLICY = EXAMPLES / "inventory-policy.json"
SOURCE = "demo-inventory-v1"
BRIEF = "# Workshop inventory\n\n2 items need repair.\n"
CLAUDE_MODEL = "claude-sonnet-4-6"
INSTRUCTION = (
    "Summarize the workshop inventory for the shift lead. "
    "Produce the repair count first and use the verified count for the written brief."
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def provider(log, backend, args):
    """Implement only the adapter calls used by this example."""
    if args == ["--version"]:
        print("2.1.216 (Claude Code)" if backend == "claude" else "codex-cli 0.99.0")
        return
    if backend == "claude" and args[-3:] == ["auth", "status", "--json"]:
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty",
                          "subscriptionType": "max"}))
        return
    if backend == "codex" and args[-2:] == ["login", "status"]:
        print("Logged in using ChatGPT")
        return
    expected_model = CLAUDE_MODEL if backend == "claude" else "offline-example"
    require(args[args.index("--model") + 1] == expected_model, "Unexpected model")
    if backend == "claude":
        require("-p" in args and args[args.index("--tools") + 1] == ""
                and "--strict-mcp-config" in args and "--no-session-persistence" in args,
                "Expected tool-free, noninteractive execution")
    else:
        require("exec" in args and args[args.index("--sandbox") + 1] == "read-only",
                "Expected read-only execution")

    prompt = sys.stdin.read()
    previous = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    step = len(previous)
    require(step < 3, "The mission exceeded its three expected fixture calls")
    has_feedback = "Failed checks:" in prompt
    has_dependency = SOURCE in prompt
    expected = [(False, False), (True, False), (False, True)][step]
    require((has_feedback, has_dependency) == expected,
            "The mission supplied unexpected repair or dependency context")
    if step < 2:
        content = json.dumps({"needs_repair": step + 1, "source": SOURCE})
    else:
        content = BRIEF
    with log.open("a", encoding="utf-8") as stream:
        print(json.dumps({"attempt": step + 1, "repair": has_feedback,
                          "verified_dependency_received": has_dependency}), file=stream)

    if backend == "claude":
        print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
                          "result": content, "modelUsage": {CLAUDE_MODEL: {}},
                          "usage": {"input_tokens": 10, "output_tokens": 5}}))
        return
    for event in (
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": content}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}},
    ):
        print(json.dumps(event))


def demo(directory, backend):
    root = directory / "workspace"
    home = directory / "home"
    binary_dir = directory / "bin"
    home.mkdir()
    binary_dir.mkdir()
    log = directory / "fixture-attempts.jsonl"
    launcher = binary_dir / backend
    invocation = shlex.join([sys.executable, "-B", str(Path(__file__).resolve()), "--fixture", str(log), backend])
    launcher.write_text(f'#!/bin/sh\nexec {invocation} "$@"\n', encoding="utf-8")
    launcher.chmod(0o700)

    # Only the scripted executable is available to the parent's adapter lookup.
    environment = {"HOME": str(home), "PATH": str(binary_dir), "LANG": "en_US.UTF-8"}
    base = [sys.executable, "-B", str(REPOSITORY / "orbit"), "--root", str(root)]
    if backend == "claude":
        base = [sys.executable, "-B", str(Path(__file__).resolve()), "--claude-fixture-cli",
                str(launcher), "--root", str(root)]

    def cli(*args, reject=False):
        print("$ " + shlex.join([*base, *args]), flush=True)
        result = subprocess.run([*base, *args], cwd=REPOSITORY, env=environment,
                                text=True, encoding="utf-8", capture_output=True, timeout=30)
        if reject:
            require(result.returncode != 0, "Expected the CLI to reject the request")
            return result.stderr
        require(result.returncode == 0, result.stderr.strip() or "Orbit command failed")
        return json.loads(result.stdout)

    def mission():
        row, = cli("mission", "list")
        return row

    cli("init", "workshop")
    cli("agent", "register", "report-worker", "--provider", backend, "--capability", "reporting", "--scope", "reports")
    (root / "reports").mkdir()
    shutil.copyfile(EXAMPLES / "inventory.csv", root / "inventory.csv")
    service = root / ".project-os" / "service"
    service.mkdir()
    write_json(service / "config.json", {
        "schema_version": 1, "allow_subscription": True, "claude_usage_credits_disabled": backend == "claude",
        "limits": {"cost_microusd": 0, "tokens": 400, "wall_seconds": 40, "slots": 1},
    })

    policy = POLICY
    if backend == "claude":
        policy = directory / "inventory-policy.json"
        data = json.loads(POLICY.read_text(encoding="utf-8"))
        write_json(policy, {**data, "provider": "claude-subscription", "model": CLAUDE_MODEL})
    cli("mission", "policy", "add", "inventory", str(policy))
    draft = cli("mission", "start", "inventory-review", "--policy", "inventory", INSTRUCTION)
    proposal = cli("mission", "show", draft["id"])
    require(proposal["digest"] == draft["digest"], "Plan digest changed before approval")
    jobs = {job["id"]: job for job in proposal["plan"]["jobs"]}
    graph = {task["id"]: task for task in proposal["plan"]["graph"]["tasks"]}
    producer, dependent = jobs["counts"], jobs["brief"]
    require(producer["verification_task"] in graph[dependent["task"]]["dependencies"],
            "The brief must depend on verified counts")
    print(f"Plan {draft['digest']}\n  counts → controller verification → brief")

    expires = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat()
    expires = expires.replace("+00:00", "Z")
    wrong_digest = "0" * 64 if draft["digest"] != "0" * 64 else "1" * 64
    refusal = cli("mission", "approve", draft["id"], "--digest", wrong_digest,
                  "--expires", expires, reject=True)
    require("Mission approval digest differs" in refusal, "Expected digest mismatch rejection")
    print("Expected rejection: approval digest differs.")
    cli("service", "tick", "--mode", "execute")
    require(not log.exists(), "An unapproved mission started")
    cli("mission", "approve", draft["id"], "--digest", draft["digest"], "--expires", expires)
    cli("service", "tick")
    require(not log.exists(), "A monitor-only tick started execution")

    counts_path = root / "reports" / "counts.json"
    brief_path = root / "reports" / "brief.md"
    saw_failure = False
    for _ in range(10):
        cli("service", "tick", "--mode", "execute")
        state = mission()
        counts, brief = state["jobs"]
        attempts = counts["attempts"]
        if len(attempts) == 1 and attempts[0]["verification"]:
            checks = attempts[0]["verification"]["checks"]
            if any(check["status"] == "fail" for check in checks):
                require(not counts_path.exists() and not brief_path.exists(),
                        "A rejected candidate produced a published artifact")
                require(brief["status"] == "waiting_dependencies", "The brief advanced before verification")
                saw_failure = True
                print("Candidate rejected. Both artifact paths are still empty.")
        if state["status"] == "completed":
            break
    else:
        raise RuntimeError("Mission did not complete within ten execute ticks")

    require(saw_failure, "The example must observe failure before the repair")
    require(len(counts["attempts"]) == 2 and len(brief["attempts"]) == 1,
            "Unexpected attempt counts")
    first, repair = counts["attempts"]
    require(first["run_id"] != repair["run_id"], "A repair must have a fresh run ID")
    before = {check["id"]: check["status"] for check in first["verification"]["checks"]}
    after = {check["id"]: check["status"] for check in repair["verification"]["checks"]}
    require(before.keys() == after.keys() and "fail" in before.values() and set(after.values()) == {"pass"},
            "The repair did not pass the same approved checks")
    for job, path in ((counts, counts_path), (brief, brief_path)):
        require(sha256(path.read_bytes()).hexdigest() == job["publication"]["result_sha256"],
                f"Publication evidence does not match {path.name}")
    with (root / "inventory.csv").open(encoding="utf-8", newline="") as stream:
        count = sum(row["state"] == "repair" for row in csv.DictReader(stream))
    result = json.loads(counts_path.read_text(encoding="utf-8"))
    require(result == {"needs_repair": count, "source": SOURCE}, "Counts differ from the sample inventory")
    require(brief_path.read_bytes() == BRIEF.encode(), "The published brief differs from the expected text")
    print("\nMission completed. Counts: 2 attempts (fail, pass). Brief: 1 attempt (pass).")
    print(f"reports/counts.json: {json.dumps(result, sort_keys=True)}")
    print("reports/brief.md:\n" + BRIEF.rstrip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="Keep the temporary example workspace for inspection")
    parser.add_argument("--provider", choices=("codex", "claude"), default="codex",
                        help="Select the offline CLI fixture")
    args = parser.parse_args()
    if args.keep:
        directory = Path(tempfile.mkdtemp(prefix="project-os-mission-")).resolve()
        try:
            demo(directory, args.provider)
        finally:
            print(f"Example files retained at {directory}")
    else:
        with tempfile.TemporaryDirectory(prefix="project-os-mission-") as temporary:
            demo(Path(temporary).resolve(), args.provider)


def claude_fixture_cli(launcher, args):
    sys.path.insert(0, str(REPOSITORY))
    from project_os.__main__ import main as project_os_main
    from workstreams.OS04 import claude_adapter

    # Only use the fixture created by demo(), even if the host also has Claude.
    required = shlex.join([sys.executable, "-B", str(Path(__file__).resolve()), "--fixture",
                           str(launcher.parent.parent / "fixture-attempts.jsonl"), "claude"])
    require(launcher.read_text(encoding="utf-8") == f'#!/bin/sh\nexec {required} "$@"\n',
            "Fixture CLI launcher differs")
    sys.argv = [sys.argv[0], *args]
    with patch.object(claude_adapter, "_binary", return_value=str(launcher)), \
            patch.object(claude_adapter, "_isolated_runtime", return_value=[]), \
            patch.object(claude_adapter, "_managed_configuration_present", return_value=False):
        raise SystemExit(project_os_main())


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--fixture":
        provider(Path(sys.argv[2]), sys.argv[3], sys.argv[4:])
    elif len(sys.argv) >= 4 and sys.argv[1] == "--claude-fixture-cli":
        claude_fixture_cli(Path(sys.argv[2]), sys.argv[3:])
    else:
        main()
