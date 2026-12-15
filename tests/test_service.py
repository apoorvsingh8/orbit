"""Integration regressions for the durable queue and monitor."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from project_os import service
from project_os.service_store import ServiceJournal, replace

ROOT = Path(__file__).resolve().parents[1]
ESTIMATE = {"cost_microusd": 0, "tokens": 50, "wall_seconds": 5, "slots": 1}


def expires():
    return (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")


class FixtureAdapter:
    def __init__(self, journal, outcome):
        self.journal = journal
        self.outcome = outcome
        self.calls = 0

    def probe(self, root, spec):
        return spec["provider"], spec["model"]

    def execute(self, root, spec, run_id):
        self.calls += 1
        row = self.journal.replay()[1][spec["id"]]
        assert row["status"] == "dispatching" and row["run_id"] == run_id
        assert row["reservation"]["actual"] is None
        receipt = {"run_id": run_id, "outcome": self.outcome}
        if self.outcome == "completed":
            message = b"Fixture answer"
            target = self.journal.path / (run_id + ".txt")
            target.write_bytes(message)
            os.chmod(target, 0o600)
            receipt["result"] = {"path": target.name, "sha256": sha256(message).hexdigest()}
            receipt["actual"] = {**ESTIMATE, "tokens": 9, "wall_seconds": 1, "slots": 0}
        return receipt


class ServiceTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(dir=ROOT)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.journal = ServiceJournal(self.root)
        store = self.journal.store
        store.transact(lambda _: ("project.created", {"id": "sample", "mode": "init"}), creating=True)
        store.transact(lambda _: ("agent.registered", {"id": "worker", "capabilities": []}))
        store.transact(lambda _: ("task.added", {"id": "review", "title": "Review fixture",
                                                "dependencies": [], "capabilities": [], "scopes": []}))
        assignment = store.transact(lambda _: ("task.assigned", {"task": "review", "agent": "worker"}))[0]
        self.claim = assignment["tasks"]["review"]["assignment"]["claim"]

    def queue(self, provider="ollama"):
        spec = {"schema_version": 1, "id": "queued", "task": "review", "claim": self.claim,
                "instruction": "Read the fictional fixture.", "provider": provider,
                "model": "example:1", "timeout_seconds": 5, "estimate": ESTIMATE}
        path = self.root / "spec.json"
        path.write_text(json.dumps(spec))
        row = service.manage(self.root, SimpleNamespace(action="add", file=str(path)))
        return service.manage(self.root, SimpleNamespace(
            action="approve", id="queued", digest=row["digest"], expires=expires(),
        ))

    def config(self, tokens, subscription=False):
        replace(self.journal.path / "config.json", {"schema_version": 1,
                "limits": {**ESTIMATE, "tokens": tokens}, "allow_subscription": subscription})

    def tick(self, mode, adapter):
        return service.tick(self.journal, mode, 15, adapter)

    def test_monitor_zero_default_and_settled_result(self):
        self.queue("codex-subscription")
        adapter = FixtureAdapter(self.journal, "completed")
        self.assertEqual(self.tick("execute", adapter)["service"]["execution_reason"], "execution_budget_disabled")
        self.config(50)
        self.assertEqual(self.tick("execute", adapter)["service"]["execution_reason"], "subscription_disabled")
        self.config(49, subscription=True)
        self.assertEqual(self.tick("execute", adapter)["service"]["execution_reason"], "resource_limit_exceeded")
        self.config(50, subscription=True)
        self.assertEqual(self.tick("monitor", adapter)["queue"][0]["status"], "approved")
        self.assertEqual(adapter.calls, 0)
        completed = self.tick("execute", adapter)
        self.assertEqual(completed["queue"][0]["status"], "completed")
        self.assertNotIn("Fixture answer", json.dumps(completed))
        self.assertNotIn("result", completed["queue"][0])
        self.assertEqual(completed["budgets"][1]["used"], 9)
        self.assertEqual(completed["budgets"][1]["reserved"], 0)
        result = service.manage(self.root, SimpleNamespace(action="result", id="queued"))
        self.assertEqual(result["review"], "Fixture answer")
        (self.journal.path / (result["run_id"] + ".txt")).write_text("Changed")
        with self.assertRaisesRegex(ValueError, "hash differs"):
            service.manage(self.root, SimpleNamespace(action="result", id="queued"))
        self.tick("execute", adapter)
        self.assertEqual(adapter.calls, 1)

    def test_interrupted_intent_and_manual_reconciliation(self):
        self.queue()
        self.config(50)
        _, state = self.journal.store.replay()
        self.journal.update(lambda items: service.reserve(
            self.journal, state, items, "queued", ("ollama", "example:1"), "lost",
        ))
        replacement = ServiceJournal(self.root)
        with replacement.runner():
            with self.assertRaisesRegex(ValueError, "already active"):
                with self.journal.runner():
                    self.fail("Second runner acquired the lock")
            service.mark_uncertain(replacement)
        adapter = FixtureAdapter(replacement, "completed")
        snapshot = service.tick(replacement, "execute", 15, adapter)
        self.assertEqual(snapshot["queue"][0]["status"], "uncertain")
        self.assertEqual(snapshot["budgets"][1]["reserved"], 50)
        self.assertEqual(adapter.calls, 0)
        evidence = self.root / "recovery.json"
        evidence.write_text(json.dumps({"run_id": "lost", "outcome": "stopped"}))
        result = service.manage(self.root, SimpleNamespace(action="reconcile", id="queued",
                                outcome="stopped", evidence=evidence.name))
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["usage_basis"], "reserved_estimate")
        settled = service.snapshot(self.root)
        self.assertEqual(settled["budgets"][1]["reserved"], 0)
        self.assertEqual(settled["budgets"][1]["used"], 50)


    def test_bridge_keeps_numeric_exit_without_raw_output(self):
        from project_os.host_bridge import CodexBridge

        self.queue("codex-subscription")
        self.config(50, subscription=True)

        def run(workspace, request, *, run_id, authorized):
            self.assertTrue(authorized)
            return {"run_id": run_id, "status": "uncertain", "reason": "worker_nonzero_exit",
                    "duration_seconds": 1, "exit_code": 42, "stderr": "private fixture diagnostic"}

        with patch("project_os.host_bridge.cli_adapter.probe", return_value={"available": True}), \
                patch("project_os.host_bridge.cli_adapter.run", side_effect=run):
            result = self.tick("execute", CodexBridge())
        row = result["queue"][0]
        self.assertEqual(row["status"], "uncertain")
        self.assertEqual(row["host_receipt"]["reason"], "worker_nonzero_exit")
        self.assertEqual(row["host_receipt"]["exit_code"], 42)
        self.assertNotIn("private fixture diagnostic", json.dumps(result))
        self.assertNotIn("private fixture diagnostic", json.dumps(self.journal.replay()[1]))
