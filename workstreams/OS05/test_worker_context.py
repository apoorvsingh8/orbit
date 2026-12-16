"""The real queue/controller boundary with an offline recording backend."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from project_os import memory, service
from project_os.host_bridge import ProviderBridge
from project_os.service_store import ServiceJournal, replace
from workstreams.OS05 import worker_context


HERE = Path(__file__).resolve().parent
ESTIMATE = {"cost_microusd": 0, "tokens": 80, "wall_seconds": 5, "slots": 1}
MARKER = "synthetic approved research material"
INSTRUCTION = "Compare the fictional inventory."


class WorkerContextTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(prefix="worker-memory-", dir=HERE)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.journal = ServiceJournal(self.root)
        store = self.journal.store
        store.transact(lambda _: ("project.created", {"id": "worker-context", "mode": "init"}), creating=True)
        store.transact(lambda _: ("agent.registered", {"id": "agent-a", "provider": "codex", "capabilities": []}))
        store.transact(lambda _: ("agent.registered", {"id": "agent-b", "provider": "claude", "capabilities": []}))
        store.transact(lambda _: ("task.added", {"id": "inventory", "title": "Review fixture",
                                                "dependencies": [], "capabilities": [], "scopes": []}))
        assigned, _ = store.transact(lambda _: ("task.assigned", {"task": "inventory", "agent": "agent-a"}))
        self.claim = assigned["tasks"]["inventory"]["assignment"]["claim"]
        self.journal.prepare()
        replace(self.journal.path / "config.json", {"schema_version": 1, "limits": ESTIMATE})
        scope = {"workstream_id": "operations", "task_id": "inventory"}
        for key, readers, visibility, text in (
            ("approved", ["agent-a"], "project", MARKER),
            ("ungranted", ["agent-b"], "project", "different worker marker"),
            ("local", [], "local", "local-only marker"),
        ):
            memory.handle(self.root, "memory.add", {"id": key, "kind": "knowledge", "text": text,
                          "scope": scope, "readers": readers, "visibility": visibility})

    def queue(self, opt_in=True, *, approve=True, instruction=None, provider="ollama"):
        if instruction is None:
            instruction = INSTRUCTION
        if opt_in:
            selection = worker_context.preview(self.root, workstream_id="operations", task="inventory",
                                               agent_id="agent-a", claim=self.claim)
            self.assertNotIn(MARKER, json.dumps(selection))
            instruction = f'{instruction}\n\n{selection["directive"]}'
        spec = {"schema_version": 1, "id": "work", "task": "inventory", "claim": self.claim,
                "instruction": instruction, "provider": provider, "model": "inventory:1",
                "timeout_seconds": 5, "estimate": ESTIMATE}
        source = self.root / "queue.json"
        source.write_text(json.dumps(spec))
        row = service.manage(self.root, SimpleNamespace(action="add", file=str(source)))
        if approve:
            expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
            service.manage(self.root, SimpleNamespace(action="approve", id="work",
                                                     digest=row["digest"], expires=expires))
        return spec

    def record_output(self, workspace, spec, *, run_id, authorized):
        self.assertEqual(workspace, self.root)
        self.assertTrue(authorized)
        self.assertEqual((spec["provider"], spec["model"]), ("ollama", "inventory:1"))
        data = b"synthetic final evidence"
        path = self.journal.path / f"{run_id}.txt"
        path.write_bytes(data)
        path.chmod(0o600)
        return {"run_id": run_id, "status": "completed", "reason": "turn_completed",
                "duration_seconds": 1, "usage": {"tokens": 9},
                "result": {"path": path.name, "sha256": sha256(data).hexdigest()}}

    def run_tick(self):
        return service.tick(self.journal, "execute", 15, ProviderBridge())

    def revoke(self):
        memory.handle(self.root, "memory.access", {"id": "approved", "expected_revision": 1,
                      "visibility": "project", "readers": ["agent-b"]})

    @patch("project_os.host_bridge.backend_for")
    def test_approved_context_reaches_backend_without_crossing_visibility_or_journal(self, select):
        original = self.queue()
        select.return_value.probe.return_value = {"available": True}
        select.return_value.run.side_effect = self.record_output
        report = self.run_tick()
        invocation = select.return_value.run.call_args.args[1]
        self.assertIn(MARKER, invocation["instruction"])
        self.assertIn("JSON reference data", invocation["instruction"])
        self.assertNotIn("different worker marker", invocation["instruction"])
        self.assertNotIn("local-only marker", invocation["instruction"])
        self.assertNotIn(worker_context.DIRECTIVE, invocation["instruction"])
        self.assertEqual(report["queue"][0]["status"], "completed")
        self.assertEqual(self.journal.replay()[1]["work"]["spec"], original)
        self.assertNotIn(MARKER, json.dumps(report))
        for event in self.journal.events.glob("*.json"):
            self.assertNotIn(MARKER, event.read_text())

    @patch("project_os.host_bridge.backend_for")
    def test_revocation_after_approval_refuses_provider_delivery(self, select):
        self.queue()
        self.revoke()
        select.return_value.probe.return_value = {"available": True}
        report = self.run_tick()
        self.assertEqual(report["queue"][0]["status"], "approved")
        self.assertEqual(report["service"]["execution_reason"], "memory_context_rejected")
        select.return_value.run.assert_not_called()

    @patch("project_os.host_bridge.backend_for")
    def test_revocation_between_reservation_and_dispatch_settles_unused_budget(self, select):
        self.queue()
        select.return_value.probe.return_value = {"available": True}
        prepare = worker_context.prepare
        calls = 0

        def revoke_after_preflight(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.revoke()
            return prepare(*args, **kwargs)

        with patch.object(worker_context, "prepare", side_effect=revoke_after_preflight):
            report = self.run_tick()
        self.assertEqual(calls, 2)
        self.assertEqual(report["queue"][0]["status"], "stopped")
        self.assertEqual(report["queue"][0]["host_receipt"]["reason"], "memory_context_rejected")
        self.assertEqual(report["budgets"][1]["used"], 0)
        self.assertEqual(report["budgets"][1]["reserved"], 0)
        select.return_value.run.assert_not_called()

    @patch("project_os.host_bridge.backend_for")
    def test_plain_queue_does_not_get_context(self, select):
        self.queue(opt_in=False)
        select.return_value.probe.return_value = {"available": True}
        select.return_value.run.side_effect = self.record_output
        self.run_tick()
        self.assertEqual(select.return_value.run.call_args.args[1]["instruction"], INSTRUCTION)

    def test_malformed_directive_never_becomes_plain_instruction(self):
        with self.assertRaises(worker_context.MemoryContextRejected):
            worker_context.prepare(self.root, {"instruction": "Task\n\nProject-OS-Memory: forged"},
                                   agent_id="agent-a")

    @patch("project_os.host_bridge.backend_for")
    def test_unapproved_opt_in_does_not_reach_backend(self, select):
        self.queue(approve=False)
        self.assertEqual(self.run_tick()["queue"][0]["status"], "queued")
        select.assert_not_called()

    def _recording_tick(self, *, revoke):
        replace(self.journal.path / "config.json", {"schema_version": 1, "limits": ESTIMATE,
                                                  "allow_subscription": True})
        self.queue(provider="codex-subscription")
        if revoke:
            self.revoke()
        tools = self.root / "fixture-bin"
        tools.mkdir()
        home = self.root / "fixture-home"
        home.mkdir()
        record = self.root / "worker-reached"
        executable = tools / "codex"
        fixture = f"""#!{sys.executable}
import json
from pathlib import Path
import sys
args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli 0.99.0")
elif args[-2:] == ["login", "status"]:
    print("Logged in using ChatGPT")
else:
    assert args[args.index("--model") + 1] == "inventory:1"
    assert args[args.index("--sandbox") + 1] == "read-only"
    prompt = sys.stdin.read()
    assert {MARKER!r} in prompt
    assert "different worker marker" not in prompt and "local-only marker" not in prompt
    assert {worker_context.DIRECTIVE!r} not in prompt
    Path({str(record)!r}).write_text("synthetic delivery verified")
    for event in (
        {{"type": "turn.started"}},
        {{"type": "item.completed", "item": {{"type": "agent_message", "text": "fixture output"}}}},
        {{"type": "turn.completed", "usage": {{"input_tokens": 4, "output_tokens": 2}}}},
    ):
        print(json.dumps(event))
"""
        executable.write_text(fixture, encoding="utf-8")
        executable.chmod(0o700)
        report = subprocess.run(
            [sys.executable, "-B", "-m", "project_os", "--root", str(self.root),
             "service", "tick", "--mode", "execute"],
            cwd=HERE.parents[1], env={"HOME": str(home), "PATH": str(tools),
                                     "TMPDIR": str(self.root), "LANG": "C"},
            capture_output=True, text=True, check=True, timeout=20,
        )
        self.assertNotIn(MARKER, report.stdout + report.stderr)
        return json.loads(report.stdout), record

    def test_public_tick_passes_approved_context_to_a_real_recording_process(self):
        report, received = self._recording_tick(revoke=False)
        self.assertEqual(report["queue"][0]["status"], "completed")
        self.assertEqual(received.read_text(), "synthetic delivery verified")

    def test_revoked_context_never_reaches_the_public_worker_process(self):
        report, received = self._recording_tick(revoke=True)
        self.assertEqual(report["queue"][0]["status"], "approved")
        self.assertEqual(report["service"]["execution_reason"], "memory_context_rejected")
        self.assertFalse(received.exists())
