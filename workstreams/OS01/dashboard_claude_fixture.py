"""Serve fictional queue, mission, and host observations for browser QA."""

import argparse
from datetime import datetime, timedelta, timezone
import json
from subprocess import check_output
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from project_os import claude_events, dashboard


def fixture(show_claude=True):
    now = "2030-01-02T09:00:00Z"
    base = {
        "schema_version": 1, "observed_at": now, "project": {"id": "provider-fixture"},
        "agents": [], "tasks": [], "releases": [], "workstreams": [], "projects": [],
        "host_sync": {"project_id": "provider-fixture", "registered": 0, "threads": [],
                      "state": "unobserved", "desktop": {"state": "unobserved"}},
    }
    if not show_claude:
        return {**base, "queue": [{"id": "legacy-request", "task": "review", "status": "queued"}]}

    base["queue"] = [
        {"id": "claude-queued", "task": "review", "status": "queued",
         "provider": "claude-subscription", "model": "claude-fixture-model", "updated_at": now},
        {"id": "claude-uncertain", "task": "review", "status": "uncertain",
         "provider": "claude-subscription", "model": "claude-fixture-model", "updated_at": now,
         "run_id": "fixture-run", "host_receipt": {"execution_stage": "process_started", "reason": "worker_timeout"}},
        {"id": "codex-review", "task": "review", "status": "completed",
         "provider": "codex-subscription", "model": "codex-fixture-model", "updated_at": now,
         "host_receipt": {"tokens": 0, "duration_seconds": 1}},
        {"id": "local-review", "task": "review", "status": "queued",
         "provider": "ollama", "model": "local-fixture-model", "updated_at": now},
        {"id": "legacy-request", "task": "review", "status": "queued", "updated_at": now},
    ]
    base["missions"] = [{
        "id": "fixture-mission", "status": "held", "provider": "claude-subscription",
        "model": "claude-fixture-model", "jobs": [{
            "id": "review", "artifact": "reports/example.json", "agent": "review-worker",
            "status": "uncertain", "dependencies": [],
            "attempts": [{"id": "claude-uncertain", "status": "uncertain", "run_id": "fixture-run"}],
        }],
    }]
    return base


def seed_workspace(root):
    def command(*args):
        return json.loads(check_output([sys.executable, "-B", "-m", "project_os",
                                       "--root", str(root), *args], text=True))

    command("init", "provider-fixture")
    for state in ("recent", "historical", "unobserved"):
        command("agent", "register", f"{state}-worker", "--provider", "claude-subscription",
                "--session-ref", f"fixture-{state}-session")

    command("task", "add", "review", "Fictional Claude review")
    claim = command("assign", "review", "recent-worker")["claim"]
    spec = root / "fixture-spec.json"
    spec.write_text(json.dumps({
        "schema_version": 1, "id": "projected-claude", "task": "review", "claim": claim,
        "instruction": "Fictional review input", "provider": "claude-subscription",
        "model": "claude-fixture-model", "timeout_seconds": 30,
        "estimate": {"cost_microusd": 0, "tokens": 100, "wall_seconds": 30, "slots": 1},
    }), encoding="utf-8")
    command("queue", "add", str(spec))
    command("agent", "register", "planning-worker", "--provider", "claude")
    mission = root / "fixture-mission.json"
    mission.write_text(json.dumps({
        "schema_version": 1, "id": "projected-mission", "project": "provider-fixture",
        "instruction": "Prepare a fictional summary.", "agent": "planning-worker",
        "provider": "claude-subscription", "model": "claude-fixture-model", "timeout_seconds": 30,
        "estimate": {"cost_microusd": 0, "tokens": 100, "wall_seconds": 30, "slots": 1},
        "max_repairs": 0, "artifact": "reports/projected.json",
        "acceptance": {"type": "sha256", "expected": "a" * 64},
    }), encoding="utf-8")
    command("mission", "add", str(mission))

    now = datetime.now(timezone.utc)

    def event(agent, name, offset, **extra):
        return claude_events.record(root, {
            "session_id": f"fixture-{agent}-session", "hook_event_name": name,
            "cwd": str(root), "prompt": "PRIVATE-FIXTURE-HOOK-FIELD", **extra
        }, now=(now - timedelta(seconds=offset)).isoformat().replace("+00:00", "Z"))

    assert event("recent", "SessionStart", 20)
    started = claude_events.summary(root)
    assert next(item for item in started["sessions"] if item["agent_id"] == "recent-worker")["last_event"] == "session_start_observed"
    assert event("recent", "Notification", 12, notification_type="permission_prompt")
    assert event("historical", "Stop", 1200)
    assert not event("unregistered", "SessionStart", 10)
    summary = claude_events.summary(root)
    assert summary["source"] == "claude_code_hooks"
    assert (summary["fresh"], summary["stale"], summary["unobserved"]) == (1, 1, 1)
    assert "PRIVATE-FIXTURE" not in json.dumps(summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(dir=Path(__file__).resolve().parent, prefix=".provider-qa-") as directory:
        root = Path(directory)
        base = fixture(show_claude=not args.legacy)
        original_status = dashboard.status
        expected = seed_workspace(root) if not args.legacy else None
        if args.verify_only:
            assert expected is not None, "Production hook verification uses the regular fixture."
            result = original_status(root)
            observed = result["host_sync"].get("claude")
            assert observed, "The production dashboard must expose host_sync.claude"
            assert observed["source"] == expected["source"]
            assert observed["registered"] == expected["registered"]
            assert [(item["agent_id"], item["state"], item["last_event"]) for item in observed["sessions"]] == [
                (item["agent_id"], item["state"], item["last_event"]) for item in expected["sessions"]
            ]
            assert observed["last_observed_at"] == expected["last_observed_at"]
            assert "PRIVATE-FIXTURE" not in json.dumps(observed)
            queued = next(row for row in result["queue"] if row["id"] == "projected-claude")
            assert queued.get("provider") == "claude-subscription", "Publish the approved spec provider on the queue row"
            assert queued.get("model") == "claude-fixture-model", "Publish the requested model on the queue row"
            assert "instruction" not in queued and "claim" not in queued
            mission = next(row for row in result["missions"] if row["id"] == "projected-mission")
            assert mission["provider"] == queued["provider"] and mission["model"] == queued["model"]
            assert mission["status"] == "awaiting_approval" and "instruction" not in mission
            print("Claude hook, queue, and mission metadata verified through the production dashboard projection.")
            return

        def status(workspace, **options):
            if args.legacy:
                return base
            result = original_status(workspace, **options)
            return {**result, "queue": [*result["queue"], *base["queue"]],
                    "missions": [*result["missions"], *base["missions"]]}

        dashboard.status = status
        try:
            dashboard.serve(root, args.port)
        finally:
            dashboard.status = original_status


if __name__ == "__main__":
    main()
