"""Exercise approved dependency execution and verification through the service."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from project_os import automation, service
from project_os.service_store import ServiceJournal, replace

ROOT = Path(__file__).resolve().parents[1]
ESTIMATE = {"cost_microusd": 0, "tokens": 50, "wall_seconds": 5, "slots": 1}


class RecordingAdapter:
    def __init__(self, journal, fail_first=False):
        self.journal = journal
        self.fail_first = fail_first
        self.invocations = []

    def probe(self, workspace, spec):
        return spec["provider"], spec["model"]

    def execute(self, workspace, spec, run_id):
        self.invocations.append(spec)
        content = (json.dumps({"outcome": "fail" if self.fail_first else "pass",
                               "summary": "observed value", "other": "unselected value"}).encode()
                   if spec["task"] == "first" else b"derived result")
        path = self.journal.path / (run_id + ".txt")
        path.write_bytes(content)
        path.chmod(0o600)
        return {"run_id": run_id, "outcome": "completed",
                "result": {"path": path.name, "sha256": sha256(content).hexdigest()},
                "actual": {**ESTIMATE, "tokens": 4, "wall_seconds": 1, "slots": 0}}


class AutomationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(dir=ROOT)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.journal = ServiceJournal(self.root)
        store = self.journal.store
        store.transact(lambda _: ("project.created", {"id": "chain", "mode": "init"}), creating=True)
        store.transact(lambda _: ("agent.registered", {"id": "worker", "capabilities": []}))
        for task, deps in (("first", []), ("next", ["first"])):
            store.transact(lambda _: ("task.added", {"id": task, "title": task, "dependencies": deps,
                                                    "capabilities": [], "scopes": []}))
        self.journal.prepare()

    def create_plan(self, budget=100):
        replace(self.journal.path / "config.json", {"schema_version": 1,
                "limits": {**ESTIMATE, "tokens": budget, "wall_seconds": 10}})
        base = {"agent": "worker", "instruction": "Check the synthetic input", "provider": "ollama",
                "model": "example:1", "timeout_seconds": 5, "estimate": ESTIMATE}
        first = {**base, "id": "start", "task": "first", "dependencies": [],
                 "acceptance": {"type": "json", "required": {"outcome": "string", "summary": "string"},
                                "outcome": {"field": "outcome", "equals": "pass"}}}
        next_job = {**base, "id": "final", "task": "next", "dependencies": ["first"],
                    "inputs": {"first": ["summary"]},
                    "expected_sha256": sha256(b"derived result").hexdigest()}
        path = self.root / "plan.json"
        path.write_text(json.dumps({"schema_version": 1, "id": "fixture", "project": "chain",
                                    "jobs": [next_job, first]}))
        row = automation.manage(self.root, SimpleNamespace(action="add", file=str(path)))
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        return automation.manage(self.root, SimpleNamespace(action="approve", id=row["id"],
                                                            digest=row["digest"], expires=expiry))

    def test_chain_transfers_only_verified_selected_input(self):
        self.create_plan()
        adapter = RecordingAdapter(self.journal)
        service.tick(self.journal, "monitor", 15, adapter)
        self.assertEqual(adapter.invocations, [])
        service.tick(self.journal, "execute", 15, adapter)
        fresh_journal = ServiceJournal(self.root)
        service.tick(fresh_journal, "execute", 15, adapter)
        service.tick(fresh_journal, "execute", 15, adapter)
        first, second = adapter.invocations
        self.assertEqual((first["task"], second["task"]), ("first", "next"))
        self.assertIn("observed value", second["instruction"])
        self.assertNotIn("unselected value", second["instruction"])
        state = self.journal.store.replay()[1]
        self.assertEqual([task["status"] for task in state["tasks"].values()], ["completed", "completed"])
        self.assertNotIn("observed value", json.dumps(self.journal.replay()[1]))
        self.assertEqual(automation.evaluation(self.journal)["plans"][0]["status"], "completed")

    def test_failure_blocks_dependents_and_retry(self):
        self.create_plan()
        adapter = RecordingAdapter(self.journal, fail_first=True)
        for _ in range(3):
            service.tick(self.journal, "execute", 15, adapter)
        self.assertEqual(len(adapter.invocations), 1)
        state = self.journal.store.replay()[1]
        self.assertEqual(state["tasks"]["first"]["status"], "assigned")
        self.assertEqual(state["tasks"]["next"]["status"], "pending")

    def test_aggregate_cost_rejects_individually_affordable_jobs(self):
        with self.assertRaisesRegex(ValueError, "resource_limit_exceeded"):
            self.create_plan(budget=51)
        adapter = RecordingAdapter(self.journal)
        service.tick(self.journal, "execute", 15, adapter)
        self.assertEqual(adapter.invocations, [])
        self.assertEqual(self.journal.replay()[1], {})
