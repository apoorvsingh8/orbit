"""Production mission and parallel gates with synthetic provider responses."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from project_os import commands, governance, memory, missions, parallel, planning, service
from project_os.host_bridge import ProviderBridge
from project_os.service_store import ServiceJournal, replace
from workstreams.OS05 import worker_context

HERE = Path(__file__).resolve().parent
BODY = "fictional memory intended for this worker only"
OTHER = "fictional material for a different reader"
LOCAL = "fictional local-only material"
ARTIFACT = "reports/inventory.md"
OUTPUT = b"# Inventory\n\nTwo fictional items.\n"
def expires():
    return (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")


COST = {"cost_microusd": 0, "tokens": 8000, "wall_seconds": 60, "slots": 2}


class WorkflowMemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="workflow-memory-", dir=HERE)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.journal = ServiceJournal(self.root)
        store = self.journal.store
        store.transact(lambda _: ("project.created", {"id": "scope-test", "mode": "init"}), creating=True)
        store.transact(lambda _: ("agent.registered", {"id": "codex-worker", "provider": "codex",
            "capabilities": ["document-specialist"], "scopes": ["reports"]}))
        store.transact(lambda _: ("agent.registered", {"id": "claude-worker", "provider": "claude",
            "capabilities": ["document-specialist"], "scopes": ["reports"]}))
        store.transact(lambda _: ("agent.registered", {"id": "other-worker", "provider": "codex",
            "capabilities": ["document-specialist"], "scopes": ["reports"]}))
        self.journal.prepare()
        replace(self.journal.path / "config.json", {"schema_version": 1, "allow_subscription": True,
            "claude_usage_credits_disabled": True, "limits": COST})
        self.scope = {"workstream_id": "inventory"}
        self.calls = []

    def add_context(self, workflow, plan_id, agent_id):
        (self.root / "synthetic-evidence.md").write_text("A synthetic observation.\n", encoding="utf-8")
        for key, text, readers, visibility in (
            ("safe", BODY, [agent_id], "project"),
            ("other", OTHER, ["other-worker"], "project"),
            ("local", LOCAL, [], "local"),
        ):
            memory.handle(self.root, "memory.add", {
                "id": key, "kind": "knowledge", "text": text, "scope": self.scope,
                "readers": readers, "visibility": visibility, "evidence": ["synthetic-evidence.md"]})
        checkpoint = memory.handle(self.root, "memory.checkpoint", {"id": "checkpoint",
            "scope": self.scope, "reader": agent_id, "next_steps": ["safe"]})
        self.assertEqual(checkpoint["status"], "ready")
        descriptor = worker_context.workflow_preview(self.root, workflow=workflow, plan_id=plan_id,
            artifact=ARTIFACT, agent_id=agent_id, checkpoint_id="checkpoint")
        self.assertNotIn(BODY, json.dumps(descriptor))
        return {ARTIFACT: descriptor}

    def revoke(self):
        memory.handle(self.root, "memory.access", {"id": "safe", "expected_revision": 1,
                      "visibility": "project", "readers": ["other-worker"]})

    def check_prompt(self, spec):
        prompt = spec["instruction"]
        self.assertIn(BODY, prompt)
        self.assertIn("JSON reference data", prompt)
        self.assertNotIn(OTHER, prompt)
        self.assertNotIn(LOCAL, prompt)
        self.calls.append(spec["provider"])

    def write_result(self, runtime, run_id):
        path = runtime / f"worker-result-{run_id}.txt"
        path.write_bytes(OUTPUT)
        path.chmod(0o600)
        return {"run_id": run_id, "status": "completed", "reason": "turn_completed", "duration_seconds": 1,
                "result": {"path": path.name, "sha256": sha256(OUTPUT).hexdigest()}, "usage": {"tokens": 12}}

    def assert_no_context_in_durable_dispatch_records(self):
        for item in self.journal.path.rglob("*.json"):
            if item == self.journal.path / memory.MEMORY_FILE:
                continue
            body = item.read_text()
            self.assertNotIn(BODY, body, str(item))
            self.assertNotIn(OTHER, body, str(item))
            self.assertNotIn(LOCAL, body, str(item))

    def prepare_mission(self):
        descriptor = self.add_context("mission", "mission-plan", "codex-worker")
        spec = {"schema_version": 1, "id": "mission-plan", "project": "scope-test",
                "instruction": "Write the fictional inventory report.", "artifact": ARTIFACT,
                "provider": "codex-subscription", "model": "fixture-model", "agent": "codex-worker",
                "timeout_seconds": 5, "max_repairs": 0, "memory_context": descriptor,
                "estimate": {**COST, "tokens": 50, "slots": 1, "wall_seconds": 5},
                "acceptance": {"type": "sha256", "expected": sha256(OUTPUT).hexdigest()}}
        file = self.root / "mission.json"
        file.write_text(json.dumps(spec))
        draft = missions.manage(self.root, SimpleNamespace(action="add", file=str(file)))
        missions.manage(self.root, SimpleNamespace(action="approve", id=draft["id"],
                                                   digest=draft["digest"], expires=expires()))
        return draft

    def mission_tick(self):
        def recording(workspace, spec, *, run_id, authorized, artifact, **kwargs):
            self.assertEqual((workspace, artifact), (self.root, ARTIFACT))
            self.assertTrue(authorized)
            self.check_prompt(spec)
            return self.write_result(self.journal.path, run_id)

        with patch("project_os.host_bridge.backend_for") as backend:
            backend.return_value.probe.return_value = {"available": True}
            with patch("workstreams.OS04.mission_worker.execute", side_effect=recording):
                return service.tick(self.journal, "execute", 15, ProviderBridge())

    def test_mission_provider_gets_approved_checkpoint_under_real_task_claim(self):
        self.prepare_mission()
        result = self.mission_tick()
        self.assertEqual(self.calls, ["codex-subscription"], result)
        self.assertEqual((self.root / ARTIFACT).read_bytes(), OUTPUT)
        self.assert_no_context_in_durable_dispatch_records()

    def test_mission_access_revocation_blocks_the_worker(self):
        self.prepare_mission()
        self.revoke()
        result = self.mission_tick()
        self.assertEqual(result["service"]["execution_reason"], "memory_context_rejected")
        self.assertFalse(self.calls)
        self.assertFalse((self.root / ARTIFACT).exists())
        self.assert_no_context_in_durable_dispatch_records()

    def prepare_parallel(self):
        descriptor = self.add_context("parallel", "parallel-plan", "claude-worker")
        draft = planning.handle(self.root, "planning.draft", {"id": "parallel-plan",
            "goal": "Write a Markdown inventory report.", "artifact": ARTIFACT,
            "provider": "claude-subscription", "model": "claude-sonnet-4-6",
            "worker": "claude-worker", "memory_context": descriptor})
        plan = planning.handle(self.root, "planning.approve", {"id": draft["id"],
                                "digest": draft["digest"], "expires": expires()})
        governance.handle(self.root, "governance.policy", {"mode": "approved",
                            "limits": COST, "tools": ["provider"], "max_dispatches": 1})
        job, = parallel.handle(self.root, "parallel.preview", {"plan_id": plan["id"]})["jobs"]
        request = governance.handle(self.root, "governance.request", {"id": "grant",
                                    "scope": job["scope"], "estimate": job["estimate"]})
        governance.handle(self.root, "governance.approve", {"id": "grant",
                          "fingerprint": request["fingerprint"], "expires": expires()})
        return plan, job

    def run_parallel(self, plan, job):
        def recording(tree, spec, *, run_id, authorized, artifact, runtime_dir, **kwargs):
            self.assertTrue(tree.is_relative_to(self.journal.path))
            self.assertTrue(authorized)
            self.assertEqual(artifact, ARTIFACT)
            self.check_prompt(spec)
            return self.write_result(runtime_dir, run_id)

        with patch("project_os.parallel.base_revision", return_value=None):
            with patch("workstreams.OS04.mission_worker.produce_candidate", side_effect=recording):
                return parallel.handle(self.root, "parallel.execute", {"plan_id": plan["id"],
                                       "grants": {job["id"]: "grant"}, "wait": True})

    def test_parallel_provider_gets_approved_checkpoint_under_governed_claim(self):
        plan, job = self.prepare_parallel()
        result = self.run_parallel(plan, job)
        self.assertEqual(self.calls, ["claude-subscription"], result)
        candidate, = result["jobs"]
        self.assertEqual(candidate["status"], "awaiting_verification")
        target = self.root / ARTIFACT
        self.assertFalse(target.exists())
        verified = parallel.handle(self.root, "parallel.verify", {"plan_id": plan["id"], "job_id": job["id"]})
        self.assertEqual(verified["jobs"][0]["status"], "completed")
        self.assertEqual(target.read_bytes(), OUTPUT)
        self.assert_no_context_in_durable_dispatch_records()

    def test_parallel_changed_checkpoint_evidence_blocks_worker_and_releases_budget(self):
        plan, job = self.prepare_parallel()
        (self.root / "synthetic-evidence.md").write_text("Changed after approval.", encoding="utf-8")
        result = self.run_parallel(plan, job)
        self.assertFalse(self.calls, result)
        blocked, = result["jobs"]
        self.assertEqual(blocked["status"], "blocked")
        run, = governance._read(self.root)["runs"].values()
        self.assertEqual(run["status"], "stopped")
        self.assertFalse(any(run["actual"].values()))
        self.assert_no_context_in_durable_dispatch_records()

    def test_checkpoint_binding_cannot_transfer_to_a_different_plan(self):
        descriptor = self.add_context("parallel", "original", "claude-worker")[ARTIFACT]
        with self.assertRaises(worker_context.MemoryContextRejected):
            worker_context.prepare_workflow(self.root, "Fixture instruction", descriptor,
                workflow="parallel", plan_id="different", artifact=ARTIFACT, agent_id="claude-worker")

    def test_mission_revoked_after_reservation_settles_without_invocation(self):
        self.prepare_mission()
        prepare = missions.with_worker_memory
        calls = 0

        def revoke_between_checks(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.revoke()
            return prepare(*args, **kwargs)

        with patch.object(missions, "with_worker_memory", side_effect=revoke_between_checks):
            report = self.mission_tick()
        self.assertEqual(calls, 2)
        self.assertFalse(self.calls)
        item, = report["queue"]
        self.assertEqual(item["status"], "stopped")
        self.assertEqual(item["host_receipt"]["reason"], "memory_context_rejected")
        self.assertEqual(report["budgets"][1]["used"], 0)
        self.assertEqual(report["budgets"][1]["reserved"], 0)
        self.assert_no_context_in_durable_dispatch_records()

    def test_parallel_access_revocation_prevents_delivery(self):
        plan, job = self.prepare_parallel()
        self.revoke()
        result = self.run_parallel(plan, job)
        self.assertFalse(self.calls)
        blocked, = result["jobs"]
        self.assertEqual(blocked["reason"], "memory_context_rejected")
        self.assertEqual(planning._record(self.journal, plan["id"])["claims"], {})
        revised = planning.handle(self.root, "planning.replan", {"id": plan["id"],
            "expected_digest": plan["digest"], "goal": plan["goal"], "artifact": ARTIFACT})
        self.assertIsNone(revised["approval"])
        self.assertNotIn("memory_context", revised["jobs"][0])
        self.assert_no_context_in_durable_dispatch_records()

    def test_checkpoint_deletion_and_alternate_worker_refuse_stale_descriptors(self):
        descriptor = self.add_context("mission", "bound-mission", "claude-worker")[ARTIFACT]
        with self.assertRaises(worker_context.MemoryContextRejected):
            worker_context.prepare_workflow(self.root, "Fixture instruction", descriptor,
                workflow="mission", plan_id="bound-mission", artifact=ARTIFACT, agent_id="codex-worker")
        memory.handle(self.root, "memory.delete-checkpoint", {"id": "checkpoint"})
        with self.assertRaises(worker_context.MemoryContextRejected):
            worker_context.prepare_workflow(self.root, "Fixture instruction", descriptor,
                workflow="mission", plan_id="bound-mission", artifact=ARTIFACT, agent_id="claude-worker")


    def test_console_workflow_preview_is_advertised_live_and_revocation_safe(self):
        expected = self.add_context("parallel", "preview-plan", "claude-worker")[ARTIFACT]
        status = commands.console(self.root)["memory"]
        self.assertIs(status["workflow_preview"], True)
        request = {"action": "memory.workflow-preview", "request_id": "memory-preview", "payload": {
            "checkpoint_id": "checkpoint", "workflow": "parallel", "plan_id": "preview-plan",
            "artifact": ARTIFACT, "agent_id": "claude-worker",
        }}
        state_path = self.journal.path / memory.MEMORY_FILE
        original = state_path.read_bytes()
        code, reply = commands.dispatch(self.root, request)
        self.assertEqual(code, 200)
        self.assertEqual(reply["result"], expected)
        self.assertEqual(set(reply["result"]), {"checkpoint_id", "sha256"})
        self.assertNotIn(BODY, json.dumps(reply))
        self.assertEqual(state_path.read_bytes(), original)
        self.assertFalse((self.root / ".project-os" / "commands" / "memory-preview.json").exists())

        for payload in ({**request["payload"], "root": str(self.root)}, {**request["payload"], "task": "unbound"},
                        {**request["payload"], "agent_id": "other-worker"}):
            with self.subTest(payload=payload):
                code, rejected = commands.dispatch(self.root, {**request, "payload": payload})
                self.assertEqual(code, 422)
                self.assertNotIn("result", rejected)
        self.revoke()
        code, rejected = commands.dispatch(self.root, request)
        self.assertEqual(code, 422)
        self.assertNotIn("sha256", json.dumps(rejected))
