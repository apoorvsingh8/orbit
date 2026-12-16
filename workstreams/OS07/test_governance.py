"""Offline authority, lifecycle, and accounting regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import commands, governance as gov
from project_os.service_store import ServiceJournal, replace
from project_os.store import Store


LIMIT = {"cost_microusd": 0, "tokens": 100, "wall_seconds": 120, "slots": 1}
ONE = {**LIMIT, "tokens": 25, "wall_seconds": 30}
ROOT = Path(__file__).resolve().parent


def expiry():
    return (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")


class GovernanceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.initialize(self.root, "fixture")
        self.scope = {"plan": "approved-plan", "digest": "a" * 64, "worker": "fixture", "tool": "synthetic-review",
                      "provider": "fixture", "model": "fixture-model", "target": "report.md", "effect": "execute"}

    @staticmethod
    def initialize(root, project):
        Store(root).transact(lambda _: ("project.created", {"id": project}), creating=True)

    def call(self, action, **payload):
        return gov.handle(self.root, "governance." + action, payload)

    def configure(self, mode="approved"):
        self.call("policy", mode=mode, limits=LIMIT, tools=["fixture", "provider", "synthetic-review"], max_dispatches=3)

    def approve(self, identity="grant", *, scope=None, max_runs=1):
        grant = self.call("request", id=identity, scope=scope or self.scope, estimate=ONE, max_runs=max_runs)
        return self.call("approve", id=identity, fingerprint=grant["fingerprint"], expires=expiry())

    def reserve(self, identity="grant", run="run", *, scope=None):
        return gov.reserve(self.root, grant_id=identity, run_id=run, scope=scope or self.scope, estimate=ONE)

    def test_command_routes_and_inbox(self):
        for action, body in (("question", {"id": "q", "question": "Which template?"}),
                             ("answer", {"id": "q", "answer": "Plain report"})):
            request = {"action": f"governance.{action}", "request_id": action, "payload": body}
            code, reply = commands.dispatch(self.root, request)
            self.assertEqual(code, 200, reply)
            self.assertEqual(commands.dispatch(self.root, request), (code, reply))
        self.assertEqual(self.call("inbox")["questions"][0]["answer"], "Plain report")
        self.assertEqual(len(self.call("audit")["events"]), 2)

    def test_scope_policy_expiry_and_authority_replay(self):
        self.approve("inactive")
        with self.assertRaisesRegex(ValueError, "policy blocks"):
            self.reserve("inactive")
        self.configure()
        self.approve()
        with self.assertRaisesRegex(ValueError, "differs"):
            self.reserve(scope=self.scope | {"model": "alternate-model"})
        self.assertTrue(self.reserve()["new"])
        self.assertFalse(self.reserve()["new"])
        with patch.object(gov, "utc_now", return_value="2099-01-01T00:00:00Z"):
            with self.assertRaisesRegex(ValueError, "expired"):
                gov.check_dispatch(self.root, "run")
        self.call("revoke", id="grant")
        with self.assertRaisesRegex(ValueError, "revoked"):
            gov.check_dispatch(self.root, "run")
        cancelled = gov.settle(self.root, "run", gov.ZERO, outcome="cancelled")
        self.assertEqual(cancelled["status"], "cancelled")

    def test_one_slot_concurrency_and_uncertain_replay(self):
        self.configure()
        self.approve("a")
        self.approve("b")
        def start(key):
            try:
                return self.reserve(key, f"run-{key}")
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(start, ("a", "b")))
        winner, = [item for item in results if item is not None]
        run = winner["id"]
        self.assertTrue(gov.check_dispatch(self.root, run)["new"])
        self.assertFalse(gov.check_dispatch(self.root, run)["new"])
        gov.mark_uncertain(self.root, run)
        self.assertEqual(self.call("status")["usage"]["reserved"]["slots"], 1)
        with self.assertRaisesRegex(ValueError, "reconciliation"):
            gov.settle(self.root, run, ONE, outcome="stopped")
        gov.settle(self.root, run, ONE, outcome="stopped", usage_basis="estimated", reconciled=True)
        self.assertEqual(self.call("status")["usage"]["settlement_basis"]["estimated"]["tokens"], 25)
        self.assertEqual(self.call("status")["usage"]["reserved"]["slots"], 0)

    def test_plan_revision_and_cross_workspace_copy_denied(self):
        self.configure()
        self.approve()
        self.reserve()
        gov.change_plan(self.root, "approved-plan", "b" * 64)
        with self.assertRaisesRegex(ValueError, "revoked"):
            gov.check_dispatch(self.root, "run")
        other = self.root / "copy"
        other.mkdir()
        self.initialize(other, "fixture")
        copy2(self.root / ".project-os/governance.json", other / ".project-os/governance.json")
        with self.assertRaisesRegex(ValueError, "different workspace"):
            gov.handle(other, "governance.status", {})

    def test_remote_projection_needs_opt_in_authentication_and_can_be_revoked(self):
        token = "offline-" + "k" * 34
        digest = sha256(token.encode()).hexdigest()
        self.call("question", id="q", question="Synthetic private question")
        with self.assertRaisesRegex(ValueError, "authorization required"):
            gov.remote_snapshot(self.root, "Bearer " + token)
        self.call("monitor", enabled=True, token_digest=digest, expires=expiry())
        with self.assertRaisesRegex(ValueError, "authorization required"):
            gov.remote_snapshot(self.root, "Bearer " + "x" * 40)
        result = gov.remote_snapshot(self.root, "Bearer " + token)
        self.assertEqual(result["counts"]["open_questions"], 1)
        self.assertNotIn("private", str(result))
        self.assertNotIn(token, (self.root / ".project-os/governance.json").read_text())
        self.call("monitor", enabled=False)
        with self.assertRaisesRegex(ValueError, "authorization required"):
            gov.remote_snapshot(self.root, "Bearer " + token)

    def test_exact_artifact_verification(self):
        content = b"synthetic result"
        digest = sha256(content).hexdigest()
        self.scope.update(artifact="report.md", acceptance={"type": "sha256", "expected": digest})
        self.configure()
        self.approve()
        self.reserve()
        self.assertTrue(gov.check_dispatch(self.root, "run")["new"])
        gov.settle(self.root, "run", ONE, outcome="completed", artifact_sha256=digest)
        (self.root / "outside").write_bytes(content)
        (self.root / "report.md").symlink_to(self.root / "outside")
        with self.assertRaises(OSError):
            self.call("verify", run_id="run")
        (self.root / "report.md").unlink()
        (self.root / "report.md").write_bytes(content)
        self.assertEqual(self.call("verify", run_id="run")["sha256"], digest)

    def test_claude_opt_in_and_route_drift_without_provider_calls(self):
        scope = self.scope | {"provider": "claude-subscription"}
        self.configure()
        self.approve(scope=scope)
        with self.assertRaisesRegex(ValueError, "Subscription execution"):
            self.reserve(scope=scope)
        journal = ServiceJournal(self.root)
        journal.prepare()
        replace(journal.path / "config.json", {"schema_version": 1, "allow_subscription": True})
        with self.assertRaisesRegex(ValueError, "usage credits"):
            self.reserve(scope=scope)
        replace(journal.path / "config.json", {"schema_version": 1, "allow_subscription": True,
                                              "claude_usage_credits_disabled": True})
        self.reserve(scope=scope)
        replace(journal.path / "config.json", {"schema_version": 1, "allow_subscription": False})
        with self.assertRaisesRegex(ValueError, "Subscription execution"):
            gov.check_dispatch(self.root, "run")

    def test_fixture_goal_to_independent_verification_via_commands(self):
        scope = {"goal": "Create a markdown summary in reports/result.md.",
                 "artifact": "reports/result.md", "provider": "fixture"}

        def command(action, **payload):
            code, reply = commands.dispatch(self.root, {"action": action,
                                            "request_id": action.replace(".", "-"), "payload": payload})
            self.assertEqual(code, 200, reply)
            return reply["result"]

        plan = command("planning.draft", **scope)
        command("planning.approve", id=plan["id"], digest=plan["digest"], expires=expiry())
        self.configure()
        preview = command("parallel.preview", plan_id=plan["id"])
        job, = preview["jobs"]
        grant = self.call("request", id="job-grant", scope=job["scope"], estimate=job["estimate"])
        self.call("approve", id=grant["id"], fingerprint=grant["fingerprint"], expires=expiry())
        execution = command("parallel.execute", plan_id=plan["id"], grants={job["id"]: grant["id"]}, workers=1)
        self.assertEqual(execution["jobs"][0]["status"], "awaiting_verification")
        self.assertFalse((self.root / scope["artifact"]).exists())
        command("parallel.verify", plan_id=plan["id"], job_id=job["id"])
        artifact = command("planning.artifact", id=plan["id"], job_id=job["id"])["artifact"]
        self.assertEqual(sha256((self.root / scope["artifact"]).read_bytes()).hexdigest(), artifact["sha256"])

    def test_real_route_uses_recording_transport_and_measured_settlement(self):
        def command(action, **payload):
            status, reply = commands.dispatch(self.root, {"action": action,
                                              "request_id": action.replace(".", "-"), "payload": payload})
            self.assertEqual(status, 200, reply)
            return reply["result"]

        Store(self.root).transact(lambda _: ("agent.registered", {"id": "reviewer", "provider": "codex",
                             "capabilities": ["document-specialist"], "scopes": ["reports"]}))
        plan = command("planning.draft", goal="Create a markdown summary in reports/result.md.",
                       artifact="reports/result.md", provider="ollama", model="local-fixture", worker="reviewer")
        command("planning.approve", id=plan["id"], digest=plan["digest"], expires=expiry())
        self.call("policy", mode="approved", limits=LIMIT | {"tokens": 8000}, tools=["provider"], max_dispatches=2)
        job, = command("parallel.preview", plan_id=plan["id"])["jobs"]
        grant = self.call("request", id="real-grant", scope=job["scope"], estimate=job["estimate"])
        self.call("approve", id=grant["id"], fingerprint=grant["fingerprint"], expires=expiry())
        content = b"# Synthetic summary\nA recording transport generated this fixture.\n"

        def recording(workspace, spec, *, run_id, authorized, artifact, runtime_dir, **kwargs):
            self.assertTrue(authorized)
            self.assertNotEqual(workspace, self.root)
            self.assertEqual((spec["provider"], spec["model"]), ("ollama", "local-fixture"))
            self.assertEqual(artifact, "reports/result.md")
            name = run_id + ".txt"
            output = runtime_dir / name
            output.write_bytes(content)
            output.chmod(0o600)
            return {"status": "completed", "run_id": run_id, "duration_seconds": 2, "usage": {"tokens": 6},
                    "result": {"path": name, "sha256": sha256(content).hexdigest()}}

        with patch("workstreams.OS04.mission_worker.produce_candidate", side_effect=recording) as transport:
            result = command("parallel.execute", plan_id=plan["id"], workers=1, grant_id=grant["id"])
        self.assertEqual(transport.call_count, 1)
        self.assertEqual(result["jobs"][0]["status"], "awaiting_verification")
        self.assertFalse((self.root / "reports/result.md").exists())
        command("parallel.verify", plan_id=plan["id"], job_id=job["id"])
        artifact = command("planning.artifact", id=plan["id"], job_id=job["id"])["artifact"]
        self.assertEqual(artifact["sha256"], sha256(content).hexdigest())
        self.assertEqual(self.call("status")["usage"]["settlement_basis"]["measured"]["tokens"], 6)

    def test_provider_goal_expansion_creates_separately_approved_revision(self):
        from project_os import planning

        Store(self.root).transact(lambda _: ("agent.registered", {
            "id": "planner", "provider": "codex", "capabilities": ["planning-specialist"], "scopes": ["planning"],
        }))
        goal = "Create a markdown summary in reports/result.md."
        plan = planning.handle(self.root, "planning.draft", {"goal": goal, "provider": "fixture",
                                                             "artifact": "reports/result.md"})
        planning.handle(self.root, "planning.approve", {"id": plan["id"], "digest": plan["digest"],
                                                       "expires": expiry()})
        self.call("policy", mode="approved", limits=LIMIT, tools=["goal-planner"], max_dispatches=1)
        self.scope = {"plan": plan["id"], "digest": plan["digest"], "worker": "planner",
                      "tool": "goal-planner", "provider": "ollama", "model": "local-fixture",
                      "target": f"planning/{plan['id']}.json", "effect": "execute"}
        self.approve()
        job, = plan["jobs"]
        content = json.dumps({"jobs": [{"id": job["id"], "requirements": [{
            "source": goal, "statement": "Provide a verified markdown summary.",
            "check_ids": [job["checks"][0]["id"]],
        }]}]}).encode()

        def recording(workspace, spec, *, run_id, authorized, runtime_dir, **kwargs):
            self.assertTrue(authorized)
            self.assertEqual(spec["provider"], "ollama")
            self.assertEqual(spec["model"], "local-fixture")
            name = run_id + ".txt"
            target = runtime_dir / name
            target.write_bytes(content)
            target.chmod(0o600)
            return {"status": "completed", "run_id": run_id, "usage": {"tokens": 7}, "duration_seconds": 2,
                    "result": {"path": name, "sha256": sha256(content).hexdigest()}}

        with patch("workstreams.OS04.mission_worker.produce_candidate", side_effect=recording) as adapter:
            revised = planning.handle(self.root, "planning.expand", {
                "id": plan["id"], "digest": plan["digest"], "grant_id": "grant", "run_id": "planned-run",
            })
        self.assertEqual(adapter.call_count, 1)
        self.assertNotEqual(revised["digest"], plan["digest"])
        self.assertIsNone(revised["approval"])
        self.assertEqual(revised["status"], "draft")
        self.assertEqual(self.call("inbox")["approvals"][0]["status"], "revoked")
        self.assertEqual(self.call("status")["usage"]["settlement_basis"]["measured"]["tokens"], 7)

    def test_operator_reconciliation_needs_exact_evidence(self):
        self.configure()
        self.approve()
        self.reserve()
        gov.check_dispatch(self.root, "run")
        gov.mark_uncertain(self.root, "run")
        path = self.root / "reconciliation.json"
        evidence = {"run_id": "another", "outcome": "stopped", "actual": ONE}
        path.write_text(json.dumps(evidence), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "does not bind"):
            self.call("reconcile", run_id="run", evidence=path.name)
        self.assertEqual(self.call("status")["usage"]["reserved"]["slots"], 1)
        path.write_text(json.dumps(evidence | {"run_id": "run"}), encoding="utf-8")
        receipt = self.call("reconcile", run_id="run", evidence=path.name)
        self.assertEqual(receipt["status"], "stopped")
        self.assertEqual(receipt, self.call("reconcile", run_id="run", evidence=path.name))
        self.assertEqual(self.call("status")["usage"]["reserved"]["slots"], 0)

    def _legacy_queue(self, *, estimate=ONE):
        from project_os import service

        journal = ServiceJournal(self.root)
        store = journal.store
        store.transact(lambda _: ("agent.registered", {"id": "legacy-agent", "capabilities": []}))
        store.transact(lambda _: ("task.added", {"id": "legacy-task", "title": "Synthetic review",
                                                "dependencies": [], "capabilities": [], "scopes": []}))
        state, _ = store.transact(lambda _: ("task.assigned", {"task": "legacy-task", "agent": "legacy-agent"}))
        claim = state["tasks"]["legacy-task"]["assignment"]["claim"]
        spec = {"schema_version": 1, "id": "legacy-item", "task": "legacy-task", "claim": claim,
                "instruction": "Read synthetic input.", "provider": "ollama", "model": "legacy-fixture",
                "timeout_seconds": 20, "estimate": estimate}
        store.transact(inspect=lambda current: service.add(journal, current, spec))
        _, rows = journal.replay()
        journal.update(lambda _: ("approved", {"id": "legacy-item", "digest": rows["legacy-item"]["digest"],
                                                "expires": expiry()}))
        replace(journal.path / "config.json", {"schema_version": 1, "limits": LIMIT})
        return journal

    def test_legacy_and_governed_runs_share_open_slots(self):
        from project_os import service

        self.configure()
        self.approve("a")
        self.approve("b")
        self.assertTrue(self.reserve("a", "governed-1")["new"])
        self.assertTrue(gov.check_dispatch(self.root, "governed-1")["new"])
        gov.mark_uncertain(self.root, "governed-1")
        journal = self._legacy_queue()

        class Worker:
            calls = 0

            def probe(self, root, spec):
                return spec["provider"], spec["model"]

            def execute(self, root, spec, run_id):
                self.calls += 1
                return {"run_id": run_id, "outcome": "uncertain"}

        worker = Worker()
        self.assertEqual(service.execute_one(journal, journal.config(), worker),
                         (False, "resource_limit_exceeded"))
        self.assertEqual(worker.calls, 0)
        self.assertEqual(journal.replay()[1]["legacy-item"]["status"], "approved")

        gov.settle(self.root, "governed-1", gov.ZERO, outcome="stopped",
                   usage_basis="operator_reported", reconciled=True)
        self.assertEqual(service.execute_one(journal, journal.config(), worker), (True, None))
        self.assertEqual(worker.calls, 1)
        self.assertEqual(journal.replay()[1]["legacy-item"]["status"], "uncertain")
        with self.assertRaisesRegex(ValueError, r"resource_limit_exceeded \(slots\)"):
            self.reserve("b", "governed-2")

    def test_legacy_admission_counts_governed_settlement_and_keeps_old_default(self):
        from project_os import service

        journal = self._legacy_queue()

        def legacy_admission(items):
            state = journal.store.replay()[1]
            return service.reserve(journal, state, items, "legacy-item", ("ollama", "legacy-fixture"), "legacy-run")

        _, items = journal.replay()
        self.assertEqual(legacy_admission(items)[0], "dispatching")
        self.call("policy", mode="approved", limits=LIMIT | {"tokens": 49},
                  tools=["synthetic-review"], max_dispatches=1)
        self.approve()
        self.assertTrue(self.reserve()["new"])
        self.assertTrue(gov.check_dispatch(self.root, "run")["new"])
        gov.settle(self.root, "run", ONE, outcome="completed")

        with self.assertRaisesRegex(ValueError, r"resource_limit_exceeded \(tokens\)"):
            journal.store.transact(inspect=lambda _: journal.update(legacy_admission))
        self.assertEqual(journal.replay()[1]["legacy-item"]["status"], "approved")

    def test_local_tool_admission_is_exact_catalog_only(self):
        from project_os import tools_runtime

        preview = tools_runtime.handle(self.root, "tools.preview", {
            "tool_id": "inventory-counts", "arguments": {"states": ["open", "closed"]},
        })
        scope, estimate = preview["scope"], preview["estimate"]
        self.call("policy", mode="approved", limits=estimate, tools=["mcp-tool"], max_dispatches=1)
        for bad_scope, bad_estimate, count in (
            (scope | {"target": "tools/unreviewed"}, estimate, 1),
            (scope | {"tool": "provider"}, estimate, 1),
            (scope | {"provider": "ollama"}, estimate, 1),
            (scope | {"model": "plugin-json-v1"}, estimate, 1),
            (scope | {"credential": {"provider": "env", "ref": "FIXTURE_KEY"}}, estimate, 1),
            (scope, estimate | {"tokens": 1}, 1),
            (scope, estimate, 2),
        ):
            with self.subTest(scope=bad_scope, count=count), self.assertRaises(ValueError):
                self.call("request", id="tool-grant", scope=bad_scope, estimate=bad_estimate, max_runs=count)
        grant = self.call("request", id="tool-grant", scope=scope, estimate=estimate)
        self.call("approve", id="tool-grant", fingerprint=grant["fingerprint"], expires=expiry())
        other = tools_runtime.handle(self.root, "tools.preview", {
            "tool_id": "inventory-counts", "arguments": {"states": ["open"]},
        })
        with self.assertRaisesRegex(ValueError, "differs"):
            gov.reserve(self.root, grant_id="tool-grant", run_id="changed-run",
                        scope=other["scope"], estimate=estimate)
        self.assertTrue(gov.reserve(self.root, grant_id="tool-grant", run_id="tool-run",
                                    scope=scope, estimate=estimate)["new"])
        self.assertTrue(gov.check_dispatch(self.root, "tool-run")["new"])
        self.assertFalse(gov.check_dispatch(self.root, "tool-run")["new"])

    def test_measured_overrun_blocks_next_governed_and_legacy_admissions(self):
        from project_os import service

        self.configure()
        self.approve("first")
        self.approve("second")
        self.reserve("first", "run-first")
        gov.check_dispatch(self.root, "run-first")
        actual = ONE | {"tokens": LIMIT["tokens"] + 1, "slots": 0}
        gov.settle(self.root, "run-first", actual, outcome="completed")
        usage = self.call("status")["usage"]
        self.assertEqual(usage["settlement_basis"]["measured"]["tokens"], actual["tokens"])
        self.assertEqual(usage["reserved"]["tokens"], 0)
        with self.assertRaisesRegex(ValueError, r"resource_limit_exceeded \(tokens\)"):
            self.reserve("second", "run-second")
        journal = self._legacy_queue()
        with self.assertRaisesRegex(ValueError, r"resource_limit_exceeded \(tokens\)"):
            journal.store.transact(inspect=lambda state: journal.update(lambda items:
                service.reserve(journal, state, items, "legacy-item", ("ollama", "legacy-fixture"), "legacy-run")))
