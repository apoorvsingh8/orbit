"""Offline v3 checks using canonical root projections and synthetic output bytes."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from workstreams.OS06.automation import evaluate_automation
from workstreams.OS07.automation import build_job_inputs, job_binding, job_queue_id, job_queue_spec, verify_result
from workstreams.OS07.ledger import LedgerRejected, spec_digest


NOW = "2026-01-01T00:00:00Z"
END = "2026-01-01T00:01:00Z"
OUTPUT = b'{"outcome":"pass","summary":"novel sentinel 729"}'
SHA = sha256(OUTPUT).hexdigest()
RULE = {"type": "json", "required": {"outcome": "string", "summary": "string"},
        "outcome": {"field": "outcome", "equals": "pass"}}
ESTIMATE = {"cost_microusd": 0, "slots": 1, "wall_seconds": 10, "tokens": 10}


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.first = {"id": "z-first", "task": "first", "agent": "worker", "dependencies": [],
                      "acceptance": deepcopy(RULE), "instruction": "PRIVATE FIRST",
                      "provider": "codex-subscription", "model": "local-fixture",
                      "timeout_seconds": 10, "estimate": ESTIMATE}
        self.second = {**self.first, "id": "a-second", "task": "second", "dependencies": ["first"],
                       "inputs": {"first": ["summary"]}, "instruction": "PRIVATE SECOND"}
        self.plan = {"schema_version": 1, "id": "plan", "project": "project",
                     "jobs": [self.second, self.first]}
        self.record = {"plan": self.plan, "digest": spec_digest(self.plan), "expires": END}
        self.project = {"project": {"id": "project"}, "tasks": {
            "first": {"id": "first", "status": "pending", "assignment": None, "evidence": [],
                      "dependencies": [], "scopes": []},
            "second": {"id": "second", "status": "pending", "assignment": None, "evidence": [],
                       "dependencies": ["first"], "scopes": []},
        }, "agents": {"worker": {"id": "worker"}}}
        self.queue = {}

    def evaluate(self, now=NOW):
        return evaluate_automation([self.record], self.project, self.queue, now=now)

    def begin(self, job=None, status="queued"):
        job = self.first if job is None else job
        task = self.project["tasks"][job["task"]]
        task.update(status="assigned", assignment={"agent": "worker", "claim": "7",
                                                  "automation": job_binding(self.plan, job["id"])})
        key = job_queue_id(self.plan, job["id"])
        row = {"id": key, "spec": job_queue_spec(self.plan, job["id"], "7"), "status": status,
               "automation": job_binding(self.plan, job["id"]), "expires": END}
        row["digest"] = spec_digest(row["spec"])
        self.queue[key] = row
        return row

    def completed_output(self):
        row = self.begin(status="completed")
        row.update(run_id="run-1", result={"path": "results/run-1.txt", "sha256": SHA})
        return row

    def publish_verified(self):
        operation, = self.evaluate()["operations"]
        self.assertEqual(operation["kind"], "verify")
        proof = operation["receipt"]
        task = self.project["tasks"]["first"]
        task["status"] = "completed"
        task["evidence"] = [{"claim": proof["claim"], "automation": proof,
                             "path": f"project-os-evidence/{proof['queue_id']}.json",
                             "sha256": spec_digest({"schema_version": 1, "verification": proof})}]
        return proof

    def test_order_replay_and_durable_verified_input(self):
        initial = self.evaluate()
        self.assertEqual([op["job"] for op in initial["operations"]], ["z-first"])
        self.assertEqual(initial["operations"][0]["phase"], "claim")
        self.begin()
        self.assertEqual(self.evaluate()["operations"][0]["phase"], "approve")
        self.queue.clear()
        self.assertEqual(self.evaluate()["operations"][0]["phase"], "enqueue")
        pending = self.completed_output()
        self.assertEqual(self.evaluate()["operations"][0]["kind"], "verify")
        self.assertEqual(self.evaluate(), self.evaluate())
        self.publish_verified()
        resumed = evaluate_automation(json.loads(json.dumps([self.record])),
                                      json.loads(json.dumps(self.project)),
                                      json.loads(json.dumps(self.queue)), now=NOW)
        next_job, = resumed["operations"]
        self.assertEqual(next_job["job"], "a-second")
        receipt = next_job["dependency_results"]["first"]
        self.assertEqual(receipt["run_id"], pending["run_id"])
        inputs = json.loads(build_job_inputs(self.plan, self.second["id"], {self.first["id"]: receipt},
                                            {"first": OUTPUT}))
        self.assertEqual(inputs, {"first": {"summary": "novel sentinel 729"}})
        self.assertEqual(receipt["sha256"], SHA)
        self.assertNotIn("PRIVATE", json.dumps(resumed))
        self.assertNotIn("novel sentinel", json.dumps(resumed))

    def test_claim_and_receipt_fences(self):
        row = self.completed_output()
        task = self.project["tasks"]["first"]
        task["assignment"]["claim"] = "8"
        self.assertEqual(self.evaluate()["operations"], [])
        task["assignment"]["claim"] = "7"
        self.publish_verified()
        self.assertEqual(self.evaluate()["operations"][0]["job"], "a-second")
        row["run_id"] = "foreign-run"
        self.assertEqual(self.evaluate()["operations"], [])

    def test_unknown_stopped_and_held_do_not_retry(self):
        row = self.begin()
        for state in ("uncertain", "stopped", "failed", "held", "dispatching", "superseded"):
            with self.subTest(state=state):
                row["status"] = state
                self.assertEqual(self.evaluate()["operations"], [])
        row["status"] = "approved"
        row["run_id"] = "prior-run"
        self.assertEqual(self.evaluate()["operations"], [])
        self.queue.clear()
        self.queue["foreign"] = {"status": "uncertain", "spec": {"task": "first"}}
        self.assertEqual(self.evaluate()["operations"], [])

    def test_expiry_drift_and_held_fail_closed(self):
        self.assertEqual(self.evaluate(END)["operations"], [])
        self.record["status"] = "superseded"
        self.assertEqual(self.evaluate()["operations"], [])
        self.record.pop("status")
        self.second["instruction"] = "changed"
        self.assertEqual(self.evaluate()["operations"], [])
        self.record["digest"] = spec_digest(self.plan)
        self.project["project"]["id"] = "wrong-project"
        self.assertEqual(self.evaluate()["operations"], [])

    def test_present_artifact_bad_hash_or_bad_structure_is_rejected(self):
        self.assertEqual(verify_result(self.first, OUTPUT), SHA)
        exact = {"expected_sha256": SHA}
        self.assertEqual(verify_result(exact, OUTPUT), SHA)
        with self.assertRaisesRegex(LedgerRejected, "plan_result_digest_mismatch"):
            verify_result(exact, OUTPUT + b"!")
        wrong = b'{"outcome":"fail","summary":"existing file"}'
        with self.assertRaisesRegex(LedgerRejected, "result_outcome_mismatch"):
            verify_result(self.first, wrong)
        for raw in (b'{"outcome":"pass","summary":true}', b'{"outcome":"pass"}',
                    b'{"outcome":"fail","outcome":"pass","summary":"x"}',
                    b'{"outcome":"pass","summary":"x","number":1e400}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                verify_result(self.first, raw)

    def test_input_selection_and_tamper_rejected(self):
        self.completed_output()
        receipt = self.publish_verified()
        verified = {self.first["id"]: receipt}
        with self.assertRaisesRegex(LedgerRejected, "dependency_input_scope_mismatch"):
            build_job_inputs(self.plan, self.second["id"], verified, {"foreign": OUTPUT})
        other = b'{"outcome":"pass","summary":"changed"}'
        with self.assertRaisesRegex(LedgerRejected, "dependency_input_digest_mismatch"):
            build_job_inputs(self.plan, self.second["id"], verified, {"first": other})
        self.second["inputs"] = {}
        self.assertEqual(json.loads(build_job_inputs(self.plan, self.second["id"], {}, {})), {})


    def run_integrated_chain(self, predecessor):
        from project_os.service import tick
        from project_os.service_store import ServiceJournal

        class RecordingAdapter:
            def __init__(self):
                self.calls = []

            def probe(self, _root, spec):
                return spec["provider"], spec["model"]

            def assert_exact_input(self, data):
                if set(data) != {"summary"}:
                    raise AssertionError("adapter received unapproved predecessor fields")

            def execute(self, root, spec, run_id):
                self.calls.append(spec["instruction"])
                if spec["task"] == "first":
                    result = predecessor
                else:
                    _, _, private_data = spec["instruction"].partition("Verified dependency outputs (data)\n")
                    upstream = json.loads(private_data)["first"]
                    self.assert_exact_input(upstream)
                    result = json.dumps({"outcome": "pass", "summary": upstream["summary"].upper()}).encode()
                service = root / ".project-os" / "service"
                target = service / f"{run_id}.json"
                target.write_bytes(result)
                target.chmod(0o600)
                return {"run_id": run_id, "outcome": "completed",
                        "result": {"path": target.name, "sha256": sha256(result).hexdigest()}}

        workstream = Path(__file__).resolve().parent
        repo = workstream.parent.parent
        with TemporaryDirectory(dir=workstream) as directory:
            root = Path(directory)

            def cli(*args):
                result = subprocess.run([sys.executable, "-B", "-m", "project_os",
                                         "--root", directory, *args], cwd=repo,
                                        text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            cli("init", "project")
            cli("agent", "register", "worker")
            cli("task", "add", "first", "First")
            cli("task", "add", "second", "Second", "--depends-on", "first")
            plan_file = root / "plan.json"
            plan_file.write_text(json.dumps(self.plan), encoding="utf-8")
            journal = ServiceJournal(root)
            journal.prepare()
            config = {"schema_version": 1, "allow_subscription": True,
                      "limits": {"cost_microusd": 0, "slots": 1, "wall_seconds": 40, "tokens": 40}}
            (journal.path / "config.json").write_text(json.dumps(config), encoding="utf-8")
            added = cli("automation", "add", str(plan_file))
            expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
            cli("automation", "approve", "plan", "--digest", added["digest"], "--expires", expiry)
            adapter = RecordingAdapter()
            for _ in range(3):
                with journal.runner():
                    tick(journal, "execute", 15, adapter)
            final = cli("automation", "list")
            queue = journal.replay()[1]
            dependent = queue.get(job_queue_id(self.plan, self.second["id"]))
            private_result = None
            if dependent and dependent.get("result"):
                private_result = (journal.path / dependent["result"]["path"]).read_text(encoding="utf-8")
            return final, queue, adapter.calls, dependent, private_result, cli("service", "status")

    def test_integrated_novel_result_reaches_dependent_adapter(self):
        final, queue, calls, dependent, private_result, service = self.run_integrated_chain(OUTPUT)
        self.assertEqual(len(calls), 2, (final, service["service"]))
        self.assertIn("novel sentinel 729", calls[1])
        self.assertIn("inputs_sha256", dependent)
        self.assertEqual(json.loads(private_result)["summary"], "NOVEL SENTINEL 729")
        self.assertEqual(final[0]["status"], "completed")
        self.assertNotIn("novel sentinel 729", json.dumps(final))
        self.assertNotIn("novel sentinel 729", json.dumps(queue))

    def test_integrated_wrong_outcome_stays_held_after_repeated_ticks(self):
        output = b'{"outcome":"fail","summary":"result is present"}'
        final, queue, calls, dependent, private_result, _ = self.run_integrated_chain(output)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(dependent)
        self.assertIsNone(private_result)
        self.assertEqual(len(queue), 1)
        completed, = queue.values()
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["result"]["sha256"], sha256(output).hexdigest())
        jobs = {row["task"]: row for row in final[0]["jobs"]}
        self.assertEqual(jobs["first"]["status"], "verification_held")
        self.assertEqual(jobs["second"]["status"], "dependencies_incomplete")



if __name__ == "__main__":
    unittest.main()
