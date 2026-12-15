#!/usr/bin/env python3
"""Exercise the real mission CLI with a scripted, offline provider."""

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


EXAMPLES = Path(__file__).resolve().parent
REPOSITORY = EXAMPLES.parent
POLICY = EXAMPLES / "inventory-policy.json"
SOURCE = "demo-inventory-v1"
BRIEF = "# Workshop inventory\n\n2 items need repair.\n"
INSTRUCTION = (
    "Summarize the workshop inventory for the shift lead. "
    "Produce the repair count first and use the verified count for the written brief."
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def provider(log, args):
    """Implement only the adapter calls used by this example."""
    if args == ["--version"]:
        print("codex-cli 0.99.0")
        return
    if args[-2:] == ["login", "status"]:
        print("Logged in using ChatGPT")
        return
    require("exec" in args and args[args.index("--model") + 1] == "offline-example",
            "Offline provider received an unexpected command")
    require(args[args.index("--sandbox") + 1] == "read-only", "Expected read-only execution")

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

    for event in (
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": content}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}},
    ):
        print(json.dumps(event))


def demo(directory):
    root = directory / "workspace"
    home = directory / "home"
    binary_dir = directory / "bin"
    home.mkdir()
    binary_dir.mkdir()
    log = directory / "fixture-attempts.jsonl"
    launcher = binary_dir / "codex"
    invocation = shlex.join([sys.executable, "-B", str(Path(__file__).resolve()), "--fixture", str(log)])
    launcher.write_text(f'#!/bin/sh\nexec {invocation} "$@"\n', encoding="utf-8")
    launcher.chmod(0o700)

    # Only the scripted executable is available to the parent's adapter lookup.
    environment = {"HOME": str(home), "PATH": str(binary_dir), "LANG": "en_US.UTF-8"}
    base = [sys.executable, "-B", "-m", "project_os", "--root", str(root)]

    def cli(*args, reject=False):
        print("$ " + shlex.join([*base, *args]), flush=True)
        result = subprocess.run([*base, *args], cwd=REPOSITORY, env=environment,
                                text=True, encoding="utf-8", capture_output=True, timeout=30)
        if reject:
            require(result.returncode != 0, "Expected the CLI to reject the request")
            return result.stderr
        require(result.returncode == 0, result.stderr.strip() or "Project OS command failed")
        return json.loads(result.stdout)

    def mission():
        row, = cli("mission", "list")
        return row

    cli("init", "workshop")
    cli("agent", "register", "report-worker", "--capability", "reporting", "--scope", "reports")
    (root / "reports").mkdir()
    shutil.copyfile(EXAMPLES / "inventory.csv", root / "inventory.csv")
    service = root / ".project-os" / "service"
    service.mkdir()
    write_json(service / "config.json", {
        "schema_version": 1, "allow_subscription": True,
        "limits": {"cost_microusd": 0, "tokens": 400, "wall_seconds": 40, "slots": 1},
    })

    cli("mission", "policy", "add", "inventory", str(POLICY))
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
    args = parser.parse_args()
    if args.keep:
        directory = Path(tempfile.mkdtemp(prefix="project-os-mission-")).resolve()
        try:
            demo(directory)
        finally:
            print(f"Example files retained at {directory}")
    else:
        with tempfile.TemporaryDirectory(prefix="project-os-mission-") as temporary:
            demo(Path(temporary).resolve())


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--fixture":
        provider(Path(sys.argv[2]), sys.argv[3:])
    else:
        main()
