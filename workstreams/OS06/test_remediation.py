"""Offline checks for mission attempt lineage and independent re-verification."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from workstreams.OS06.remediation import attempt_id, evaluate_remediation
from workstreams.OS07.automation import verify_result
from workstreams.OS07.ledger import LedgerRejected, spec_digest
from workstreams.OS07.mission_policy import authorize_attempt, publication_receipt


NOW = "2026-01-01T00:00:00Z"
END = "2026-01-01T00:01:00Z"
ARTIFACT = "reports/verified.json"
MODEL_COPY = b'{"outcome":"fail","summary":"synthetic result"}'
REPAIRED = b'{"outcome":"pass","summary":"synthetic repaired result"}'
RULE = {"type": "json", "required": {"outcome": "string", "summary": "string"},
        "outcome": {"field": "outcome", "equals": "pass"}}


class RemediationTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"project": "demo", "id": "mission", "artifact": ARTIFACT,
                     "max_repairs": 1, "acceptance": RULE}
        self.approval = {"digest": spec_digest(self.plan), "expires": END}
        self.attempts = []

    def evaluate(self, *, now=NOW, budget=True, checks=("criteria",), **kwargs):
        return evaluate_remediation(self.plan, self.attempts, approval=self.approval,
                                    required_check_ids=checks, now=now, budget_available=budget, **kwargs)

    def append_completed(self, content, parent=None):
        number = len(self.attempts) + 1
        attempt = {"number": number, "id": attempt_id(self.plan, number),
                   "status": "completed", "run_id": f"run-{number}",
                   "result_sha256": sha256(content).hexdigest()}
        if parent:
            attempt["parent_verdict_digest"] = parent
        self.attempts.append(attempt)
        return attempt

    def evaluate_bytes(self, attempt, content):
        check = {"id": "criteria", "status": "pass"}
        try:
            self.assertEqual(verify_result({"acceptance": RULE}, content), attempt["result_sha256"])
        except LedgerRejected as error:
            check.update(status="fail", code=error.reason)
        attempt["verification"] = {"attempt_id": attempt["id"], "run_id": attempt["run_id"],
                                   "result_sha256": attempt["result_sha256"], "checks": [check]}

    def test_repair_restart_and_fresh_retest_before_publish(self):
        self.assertEqual(self.evaluate()["operation"]["kind"], "start")
        first = self.append_completed(MODEL_COPY)
        self.assertEqual(self.evaluate()["operation"]["kind"], "verify")
        self.evaluate_bytes(first, MODEL_COPY)
        repair = self.evaluate()["operation"]
        self.assertEqual(repair["kind"], "repair")
        self.assertEqual(repair["failed_checks"], [
            {"id": "criteria", "status": "fail", "code": "result_outcome_mismatch"}
        ])
        self.attempts = json.loads(json.dumps(self.attempts))
        self.assertEqual(self.evaluate()["operation"], repair)
        self.attempts.append({"number": 2, "id": repair["attempt_id"], "status": "queued",
                              "parent_verdict_digest": repair["parent_verdict_digest"]})
        resumed = self.evaluate()["operation"]
        self.assertEqual(resumed["kind"], "resume_dispatch")
        self.assertEqual(resumed["attempt_id"], repair["attempt_id"])
        self.attempts.pop()
        second = self.append_completed(REPAIRED, parent=repair["parent_verdict_digest"])
        self.assertEqual(self.evaluate()["operation"]["kind"], "verify")
        self.evaluate_bytes(second, REPAIRED)
        publish = self.evaluate(budget=False)["operation"]
        self.assertEqual(publish["kind"], "publish")
        self.assertEqual(publish["result_sha256"], sha256(REPAIRED).hexdigest())
        second["publication"] = {key: publish[key] for key in
                                 ("attempt_id", "run_id", "result_sha256", "verdict_digest")}
        second["publication"]["path"] = ARTIFACT
        self.assertEqual(self.evaluate(now=END)["status"], "completed")
        self.assertIsNone(self.evaluate()["operation"])

    def test_only_confirmed_failure_can_remediate(self):
        attempt = self.append_completed(MODEL_COPY)
        attempt.pop("result_sha256")
        for status in ("dispatching", "uncertain", "stopped", "failed"):
            with self.subTest(status=status):
                attempt["status"] = status
                self.assertEqual(self.evaluate()["status"], "held")
                self.assertIsNone(self.evaluate()["operation"])
        attempt["status"] = "completed"
        with self.assertRaisesRegex(ValueError, "no result digest"):
            self.evaluate()
        attempt["reconciliation"] = {"outcome": "completed"}
        self.assertEqual(self.evaluate()["reason"], "dispatch_reconciled_without_observed_result")
        self.assertIsNone(self.evaluate()["operation"])

    def test_approval_and_budget_drift_hold_dispatch(self):
        self.assertEqual(self.evaluate(now=END)["reason"], "approval_expired")
        self.assertEqual(self.evaluate(budget=False)["reason"], "budget_unavailable")
        first = self.append_completed(MODEL_COPY)
        self.evaluate_bytes(first, MODEL_COPY)
        self.assertEqual(self.evaluate(budget=False)["reason"], "budget_unavailable")
        self.assertEqual(self.evaluate(now=END)["reason"], "approval_expired")
        self.plan["artifact"] = "different.json"
        self.assertEqual(self.evaluate()["reason"], "approval_digest_mismatch")

    def test_claude_repair_replay_cannot_change_provider_or_model(self):
        self.plan.update(provider="claude-subscription", model="claude-fixture-v1")
        self.approval["digest"] = spec_digest(self.plan)
        first = self.append_completed(MODEL_COPY)
        self.evaluate_bytes(first, MODEL_COPY)
        repair = self.evaluate()["operation"]
        self.attempts = json.loads(json.dumps(self.attempts))
        self.assertEqual(self.evaluate()["operation"], repair)
        for changed in ({"provider": "codex-subscription"}, {"model": "claude-fixture-v2"}):
            plan = self.plan | changed
            self.assertNotEqual(attempt_id(plan, 2), repair["attempt_id"])
            decision = evaluate_remediation(plan, self.attempts, approval=self.approval,
                                            required_check_ids=["criteria"], now=NOW, budget_available=True)
            self.assertEqual(decision["reason"], "approval_digest_mismatch")
            self.assertIsNone(decision["operation"])

    def test_repair_ceiling_terminates_without_further_operation(self):
        first = self.append_completed(MODEL_COPY)
        self.evaluate_bytes(first, MODEL_COPY)
        repair = self.evaluate()["operation"]
        second = self.append_completed(MODEL_COPY, parent=repair["parent_verdict_digest"])
        self.evaluate_bytes(second, MODEL_COPY)
        self.assertEqual(self.evaluate(), {"status": "exhausted", "reason": "repair_limit_reached",
                                           "operation": None})

    def test_held_verdict_never_promotes_incomplete_or_mismatched_proof(self):
        attempt = self.append_completed(REPAIRED)
        self.evaluate_bytes(attempt, REPAIRED)
        valid = deepcopy(attempt)
        attempt["verification"]["checks"].clear()
        with self.assertRaisesRegex(ValueError, "check coverage"):
            self.evaluate()
        attempt.update(deepcopy(valid))
        attempt["verification"]["run_id"] = "other-run"
        with self.assertRaisesRegex(ValueError, "binding changed"):
            self.evaluate()
        attempt.update(deepcopy(valid))
        op = self.evaluate()["operation"]
        attempt["publication"] = {key: op[key] for key in
                                  ("attempt_id", "run_id", "result_sha256", "verdict_digest")}
        attempt["publication"]["path"] = "other.json"
        with self.assertRaisesRegex(ValueError, "target changed"):
            self.evaluate()

    def test_repair_cannot_follow_missing_or_changed_cause(self):
        first = self.append_completed(MODEL_COPY)
        self.evaluate_bytes(first, MODEL_COPY)
        repair = self.evaluate()["operation"]
        second = self.append_completed(REPAIRED, parent=repair["parent_verdict_digest"])
        first["verification"]["checks"][0]["code"] = "changed_reason"
        with self.assertRaisesRegex(ValueError, "cause changed"):
            self.evaluate()
        self.attempts.pop()
        first.pop("verification")
        self.attempts.append(second)
        with self.assertRaisesRegex(ValueError, "confirmed failed check"):
            self.evaluate()

    def test_repair_ids_are_scoped_by_job_and_previous_runs_cannot_repeat(self):
        first_job = self.evaluate(job_id="one")["operation"]
        second_job = self.evaluate(job_id="two")["operation"]
        self.assertNotEqual(first_job["attempt_id"], second_job["attempt_id"])
        first = self.append_completed(MODEL_COPY)
        self.evaluate_bytes(first, MODEL_COPY)
        repair = self.evaluate()["operation"]
        second = self.append_completed(REPAIRED, parent=repair["parent_verdict_digest"])
        second["run_id"] = first["run_id"]
        with self.assertRaisesRegex(ValueError, "run ID was reused"):
            self.evaluate()


    def test_policy_rechecks_each_repair_and_exact_publication(self):
        job = {"id": "mission", "artifact": ARTIFACT, "acceptance": RULE,
               "check_ids": ["criteria"], "agent": "worker"}
        self.plan.update(jobs=[job], agent="worker", provider="codex-subscription", model="fixture")
        self.approval["digest"] = spec_digest(self.plan)
        state = {"project": {"id": "demo"}, "agents": {"worker": {
            "id": "worker", "scopes": ["reports"], "capabilities": []}}}
        first = self.append_completed(MODEL_COPY)
        self.evaluate_bytes(first, MODEL_COPY)
        repair = self.evaluate()["operation"]
        allowed = authorize_attempt(
            self.plan, job["id"], state, self.attempts, approval=self.approval, now=NOW,
            mode="execute", worker_id="worker", number=2,
            parent_verdict_digest=repair["parent_verdict_digest"],
        )
        self.assertEqual(allowed["attempt_id"], repair["attempt_id"])
        second = self.append_completed(REPAIRED, parent=repair["parent_verdict_digest"])
        self.evaluate_bytes(second, REPAIRED)
        promotion = self.evaluate()["operation"]

        def publish(content):
            return publication_receipt(
                self.plan, job["id"], second, second["verification"], content,
                approval=self.approval, project_id="demo", mode="execute", now=NOW, target=ARTIFACT,
            )

        proof = publish(REPAIRED)
        self.assertEqual(proof["verdict_digest"], promotion["verdict_digest"])
        with self.assertRaisesRegex(LedgerRejected, "mission_publication_result_mismatch"):
            publish(REPAIRED + b" ")

        from project_os.mission_artifact import current_digest, publish as write_artifact

        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            root = Path(directory)
            runtime = root / "runtime"
            runtime.mkdir()
            expected = proof["result_sha256"]
            self.assertFalse((root / ARTIFACT).exists())
            write_artifact(root, runtime, proof["attempt_id"], ARTIFACT, REPAIRED, expected)
            # Simulate restart after the file linked and before the receipt committed.
            self.assertEqual(self.evaluate()["operation"], promotion)
            write_artifact(root, runtime, proof["attempt_id"], ARTIFACT, REPAIRED, expected)
            self.assertEqual(current_digest(root, ARTIFACT), expected)
            self.assertEqual((root / ARTIFACT).read_bytes(), REPAIRED)
            with self.assertRaisesRegex(ValueError, "cannot be replaced"):
                write_artifact(root, runtime, "different-attempt", ARTIFACT, REPAIRED, expected)
            second["publication"] = proof
            self.assertEqual(self.evaluate()["status"], "completed")


    def test_root_mission_repairs_once_or_holds_after_restart(self):
        from project_os.service import tick
        from project_os.service_store import ServiceJournal

        class OfflineAdapter:
            def __init__(self, outcomes):
                self.outcomes = iter(outcomes)
                self.invocations = []

            def probe(self, _root, spec):
                return spec["provider"], spec["model"]

            def execute(self, root, spec, run_id):
                self.invocations.append((spec["id"], run_id, spec["instruction"]))
                outcome = next(self.outcomes)
                if outcome is None:
                    return {"run_id": run_id, "outcome": "uncertain"}
                target = root / ".project-os" / "service" / f"{run_id}.txt"
                target.write_bytes(outcome)
                target.chmod(0o600)
                return {"run_id": run_id, "outcome": "completed",
                        "result": {"path": target.name, "sha256": sha256(outcome).hexdigest()}}

        workstream = Path(__file__).resolve().parent
        cases = {"repair": ([MODEL_COPY, REPAIRED], True), "uncertain": ([None], False),
                 "exhausted": ([MODEL_COPY, MODEL_COPY], False)}
        for label, (outcomes, published) in cases.items():
            with self.subTest(label=label), TemporaryDirectory(dir=workstream) as directory:
                root = Path(directory)

                def cli(*args):
                    result = subprocess.run([sys.executable, "-B", "-m", "project_os", "--root", directory,
                                             *args], cwd=workstream.parent.parent, capture_output=True,
                                            text=True, timeout=8)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    return json.loads(result.stdout)

                cli("init", self.plan["project"])
                cli("agent", "register", "worker", "--scope", "reports")
                journal = ServiceJournal(root)
                journal.prepare()
                limits = {"cost_microusd": 0, "slots": 1, "wall_seconds": 80, "tokens": 100}
                config = {"schema_version": 1, "limits": limits, "allow_subscription": True}
                (journal.path / "config.json").write_text(json.dumps(config), encoding="utf-8")
                plan = {**self.plan, "schema_version": 1, "agent": "worker",
                        "instruction": "Produce an approved synthetic report with a summary and outcome.",
                        "provider": "codex-subscription", "model": "fixture", "timeout_seconds": 10,
                        "estimate": {**limits, "wall_seconds": 10, "tokens": 10}}
                path = root / "mission.json"
                path.write_text(json.dumps(plan), encoding="utf-8")
                added = cli("mission", "add", str(path))
                expires = datetime.now(timezone.utc) + timedelta(minutes=5)
                cli("mission", "approve", plan["id"], "--digest", added["digest"],
                    "--expires", expires.isoformat().replace("+00:00", "Z"))
                adapter = OfflineAdapter(outcomes)
                for _ in range(4):
                    restarted = ServiceJournal(root)
                    with restarted.runner():
                        tick(restarted, "execute", 15, adapter)
                    if len(adapter.invocations) < 2:
                        self.assertFalse((root / ARTIFACT).exists())
                frozen = cli("mission", "show", plan["id"])["plan"]
                frozen_job, = frozen["jobs"]
                expected_ids = {attempt_id(frozen, index, job_id=frozen_job["id"])
                                for index in range(1, len(outcomes) + 1)}
                ids = {invocation[0] for invocation in adapter.invocations}
                runs = {invocation[1] for invocation in adapter.invocations}
                mission, = cli("mission", "list")
                job, = mission["jobs"]
                self.assertEqual(ids, expected_ids, (job, cli("service", "status")["service"]))
                self.assertIn('"equals":"pass"', adapter.invocations[0][2])
                self.assertEqual(len(adapter.invocations), len(outcomes))
                self.assertEqual(len(runs), len(outcomes))
                self.assertEqual(len(job["attempts"]), len(outcomes))
                self.assertEqual(bool(job["publication"]), published)
                self.assertEqual((root / ARTIFACT).exists(), published)
                if published:
                    self.assertEqual((root / ARTIFACT).read_bytes(), REPAIRED)
                    self.assertIn("result_outcome_mismatch", adapter.invocations[1][2])
                if label == "uncertain":
                    self.assertEqual(job["attempts"][0]["status"], "uncertain")


if __name__ == "__main__":
    unittest.main()
