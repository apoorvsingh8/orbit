import copy
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from project_os import automation as root_automation, service
from project_os.service_store import ServiceJournal, replace
from workstreams.OS07.automation import (
    admit_job, authorize_job, build_job_inputs, check_plan_capacity, job_binding, job_queue_id,
    job_queue_spec,
    plan_digest, validate_plan, verify_job_result, verify_result,
)
from workstreams.OS07.ledger import LedgerRejected, Resources, spec_digest


NOW = "2026-12-15T18:00:00Z"
EXPIRES = "2099-12-15T18:00:00Z"
HERE = Path(__file__).resolve().parent
LIMITS = Resources(0, 100, 60, 1)
ESTIMATE = {"cost_microusd": 0, "tokens": 50, "wall_seconds": 5, "slots": 1}
FIRST = b'{"status":"pass","count":37}'
SECOND = b'74'
ACCEPTANCE = {"type": "json", "required": {"status": "string", "count": "integer"},
              "outcome": {"field": "status", "equals": "pass"}}


def plan_fixture(project="sample"):
    common = {"provider": "ollama", "model": "namespace/model:tag",
              "timeout_seconds": 5, "estimate": dict(ESTIMATE)}
    return {
        "schema_version": 1, "id": "chain", "project": project,
        "jobs": [
            {**common, "id": "first", "task": "count", "agent": "reviewer",
             "dependencies": [], "instruction": "Count synthetic items.", "acceptance": copy.deepcopy(ACCEPTANCE)},
            {**common, "id": "second", "task": "double", "agent": "reviewer",
             "dependencies": ["count"], "inputs": {"count": ["count"]},
             "instruction": "Double the count in the supplied predecessor JSON.",
             "expected_sha256": sha256(SECOND).hexdigest()},
        ],
    }


def assigned(plan, job_id, claim):
    return {"agent": "reviewer", "claim": claim, "automation": job_binding(plan, job_id)}


def state_fixture(plan):
    return {
        "project": {"id": plan["project"]}, "agents": {"reviewer": {}, "other": {}},
        "tasks": {
            "count": {"id": "count", "status": "assigned", "scopes": [], "dependencies": [],
                      "assignment": assigned(plan, "first", "1")},
            "double": {"id": "double", "status": "pending", "scopes": [],
                       "dependencies": ["count"], "assignment": None},
        },
    }


def queue_row(plan, job_id, claim):
    spec = job_queue_spec(plan, job_id, claim)
    return {"id": spec["id"], "status": "approved", "digest": spec_digest(spec),
            "spec": spec, "automation": job_binding(plan, job_id), "expires": EXPIRES}


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.plan = plan_fixture()
        self.state = state_fixture(self.plan)
        self.first = queue_row(self.plan, "first", "1")
        self.rows = {self.first["id"]: self.first}
        self.approval = {"mode": "execute", "approved_digest": plan_digest(self.plan),
                         "approval_expires": EXPIRES, "now": NOW, "verified_jobs": {}}
        self.backend = ("ollama", "namespace/model:tag")

    def admission(self, job="first", **kwargs):
        return admit_job(self.plan, job, self.state, self.rows, LIMITS, **(
            self.approval | {"verified_backend": self.backend, "run_id": "run-" + job} | kwargs
        ))

    def dispatch(self):
        record = self.admission()[self.first["id"]]
        self.first.update(status="dispatching", run_id=record["run_id"], reservation=record)

    def complete_predecessor(self):
        self.dispatch()
        self.first.update(status="completed", result={"sha256": sha256(FIRST).hexdigest()})
        self.first["reservation"]["actual"] = ESTIMATE | {"slots": 0}
        with self.assertRaisesRegex(LedgerRejected, "plan_result_unverified"):
            verify_job_result(
                self.plan, "first", self.state, self.first | {"reconciliation": {}},
                approved_digest=self.approval["approved_digest"], content=FIRST,
            )
        receipt = verify_job_result(
            self.plan, "first", self.state, self.first,
            approved_digest=self.approval["approved_digest"], content=FIRST,
        )
        self.state["tasks"]["count"]["status"] = "completed"
        self.approval["verified_jobs"] = {"first": receipt}
        child = self.state["tasks"]["double"]
        child.update(status="assigned", assignment=assigned(self.plan, "second", "2"))
        second = queue_row(self.plan, "second", "2")
        self.rows[second["id"]] = second
        return second

    def test_project_approval_expiry_and_monitor_mode(self):
        self.assertEqual(len(validate_plan(self.plan, self.state)), 2)
        for changes, reason in (
            ({"mode": "monitor"}, "execution_mode_required"),
            ({"approved_digest": "a" * 64}, "plan_approval_digest_mismatch"),
            ({"approval_expires": NOW}, "plan_approval_expired"),
            ({"verified_backend": None}, "backend_unverified"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(LedgerRejected, reason):
                self.admission(**changes)
        second_plan = plan_fixture("other")
        other = state_fixture(second_plan)
        self.assertNotEqual(job_queue_id(self.plan, "first"), job_queue_id(second_plan, "first"))
        with self.assertRaisesRegex(LedgerRejected, "plan_project_mismatch"):
            authorize_job(self.plan, "first", other, **self.approval)
        with self.assertRaisesRegex(LedgerRejected, "plan_approval_digest_mismatch"):
            authorize_job(second_plan, "first", other, **self.approval)

    def test_claude_plan_requires_claude_worker_and_matching_attestation(self):
        for job in self.plan["jobs"]:
            job.update(provider="claude-subscription", model="claude-fixture-v1")
        self.state = state_fixture(self.plan)
        self.first = queue_row(self.plan, "first", "1")
        self.rows = {self.first["id"]: self.first}
        self.approval.update(approved_digest=plan_digest(self.plan))
        self.backend = ("claude-subscription", "claude-fixture-v1")
        with self.assertRaisesRegex(LedgerRejected, "plan_worker_provider_mismatch"):
            self.admission(allow_subscription=True)
        self.state["agents"]["reviewer"]["provider"] = "claude"
        with self.assertRaisesRegex(LedgerRejected, "subscription_disabled"):
            self.admission()
        with self.assertRaisesRegex(LedgerRejected, "backend_unverified"):
            self.admission(allow_subscription=True, verified_backend=("codex-subscription", self.backend[1]))
        self.assertIn(self.first["id"], self.admission(allow_subscription=True))

    def test_drift_and_claim_scope(self):
        original = copy.deepcopy(self.plan)
        for field, value in (
            ("instruction", "changed"), ("model", "different:tag"), ("agent", "other"),
            ("acceptance", ACCEPTANCE | {"outcome": {"field": "status", "equals": "fail"}}),
            ("estimate", ESTIMATE | {"tokens": 51}),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(LedgerRejected, "plan_approval_digest_mismatch"):
                changed = copy.deepcopy(original)
                changed["jobs"][0][field] = value
                authorize_job(changed, "first", self.state, **self.approval)
        self.state["tasks"]["count"]["assignment"]["agent"] = "other"
        with self.assertRaisesRegex(LedgerRejected, "plan_worker_or_claim_mismatch"):
            self.admission()
        self.state["tasks"]["count"]["assignment"]["agent"] = "reviewer"
        self.first["spec"]["claim"] = "2"
        with self.assertRaisesRegex(LedgerRejected, "plan_queue_binding_mismatch"):
            self.admission()
        self.state["tasks"]["count"]["scopes"] = ["."]
        with self.assertRaisesRegex(LedgerRejected, "plan_read_only_task_required"):
            self.admission()

    def test_structured_acceptance_and_exact_hash_reject_invalid_results(self):
        job = self.plan["jobs"][0]
        self.assertEqual(verify_result(job, FIRST), sha256(FIRST).hexdigest())
        for content, reason in (
            (b"", "result_bytes_required"),
            (b"file exists", "invalid_result_json"),
            (b'{"status":"fail","status":"pass","count":37}', "invalid_result_json"),
            (b'{"status":"pass","count":true}', "result_fields_mismatch"),
            (b'{"status":"pass"}', "result_fields_mismatch"),
            (b'{"status":"fail","count":37}', "result_outcome_mismatch"),
        ):
            with self.subTest(content=content), self.assertRaisesRegex(LedgerRejected, reason):
                verify_result(job, content)
        self.assertEqual(verify_result(self.plan["jobs"][1], SECOND), sha256(SECOND).hexdigest())
        with self.assertRaisesRegex(LedgerRejected, "plan_result_digest_mismatch"):
            verify_result(self.plan["jobs"][1], b"75")

    def test_dependency_requires_bound_result_and_reloads_actual_bytes(self):
        with self.assertRaisesRegex(LedgerRejected, "dependency_incomplete"):
            authorize_job(self.plan, "second", self.state, **self.approval)
        self.state["tasks"]["count"]["status"] = "completed"
        with self.assertRaisesRegex(LedgerRejected, "dependency_result_unverified"):
            authorize_job(self.plan, "second", self.state, **self.approval)
        self.state["tasks"]["count"]["status"] = "assigned"
        child = self.complete_predecessor()
        with self.assertRaisesRegex(LedgerRejected, "dependency_input_scope_mismatch"):
            self.admission("second")
        with self.assertRaisesRegex(LedgerRejected, "dependency_input_digest_mismatch"):
            self.admission("second", predecessor_results={"count": FIRST.replace(b"37", b"12")})
        data = build_job_inputs(self.plan, "second", self.approval["verified_jobs"], {"count": FIRST})
        self.assertEqual(json.loads(data)["count"]["count"] * 2, int(SECOND))
        proposal = self.admission("second", predecessor_results={"count": FIRST})
        self.assertEqual(proposal[child["id"]]["inputs_sha256"], sha256(data).hexdigest())

    def test_workspace_budget_includes_ordinary_queue_and_uncertain_runs(self):
        with self.assertRaises(LedgerRejected) as limited:
            check_plan_capacity(self.plan, self.rows, Resources(0, 99, 60, 1))
        self.assertEqual(limited.exception.dimensions, ("tokens",))
        spec = self.first["spec"] | {"id": "manual", "task": "other", "claim": "9"}
        digest = spec_digest(spec)
        self.rows["manual"] = {"id": "manual", "spec": spec, "digest": digest, "status": "uncertain",
            "run_id": "run-manual", "reservation": {
                "task": "other", "claim": "9", "run_id": "run-manual",
                "approval_digest": digest, "estimate": ESTIMATE, "actual": None,
            }}
        with self.assertRaises(LedgerRejected) as issue:
            self.admission()
        self.assertEqual(issue.exception.dimensions, ("tokens", "slots"))
        self.rows.pop("manual")
        self.dispatch()
        self.first["status"] = "uncertain"
        with self.assertRaisesRegex(LedgerRejected, "plan_dispatch_replayed"):
            self.admission(run_id="another-run")
        alt = plan_fixture()
        alt["id"] = "newly-approved-chain"
        state = state_fixture(alt)
        new_row = queue_row(alt, "first", "1")
        with self.assertRaisesRegex(LedgerRejected, "plan_task_run_unresolved"):
            admit_job(alt, "first", state, self.rows | {new_row["id"]: new_row}, LIMITS, **(
                self.approval | {"approved_digest": plan_digest(alt), "verified_backend": self.backend,
                                 "run_id": "fresh-run"}
            ))


class ChainAdapter:
    """Synthetic reviewer that computes the next outcome from its actual input."""
    def __init__(self, journal, first):
        self.journal = journal
        self.first = first
        self.calls = []

    def probe(self, root, spec):
        return spec["provider"], spec["model"]

    def execute(self, root, spec, run_id):
        self.calls.append(spec["task"])
        row = self.journal.replay()[1][spec["id"]]
        assert row["status"] == "dispatching"
        if spec["task"] == "count":
            result = self.first
        else:
            instruction = spec["instruction"]
            data = json.loads(instruction.split("Verified dependency outputs (data)\n", 1)[1])
            assert set(data["count"]) == {"count"}
            result = str(data["count"]["count"] * 2).encode("ascii")
            raw_payload = instruction.split("Verified dependency outputs (data)\n", 1)[1].encode("utf-8")
            assert row["inputs_sha256"] == sha256(raw_payload).hexdigest()
        output = self.journal.path / (run_id + ".txt")
        output.write_bytes(result)
        os.chmod(output, 0o600)
        return {"run_id": run_id, "outcome": "completed",
                "result": {"path": output.name, "sha256": sha256(result).hexdigest()}}


def race_plan_intent(root, key, run_id, barrier, results):
    journal = ServiceJournal(root)
    try:
        barrier.wait(timeout=10)
        journal.store.transact(inspect=lambda state: journal.update(lambda items: service.reserve(
            journal, state, items, key, ("ollama", "namespace/model:tag"), run_id,
        )))
        results.put("committed")
    except LedgerRejected as exc:
        results.put(exc.reason)
    except Exception as exc:
        results.put(f"{type(exc).__name__}: {exc}")


class ServiceChainTests(unittest.TestCase):
    def setup_chain(self, first):
        fixture = TemporaryDirectory(dir=HERE)
        self.addCleanup(fixture.cleanup)
        root = Path(fixture.name)
        self.journal = ServiceJournal(root)
        store = self.journal.store
        store.transact(lambda _: ("project.created", {"id": "sample"}), creating=True)
        store.transact(lambda _: ("agent.registered", {"id": "reviewer", "capabilities": []}))
        plan = plan_fixture()
        for job in plan["jobs"]:
            data = {"id": job["task"], "title": job["task"], "scopes": [], "capabilities": [],
                    "dependencies": job["dependencies"]}
            store.transact(lambda _: ("task.added", data))
        _, state = store.replay()
        self.assertEqual(len(validate_plan(plan, state)), 2)
        path = root / "plan.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        root_automation.manage(root, SimpleNamespace(action="add", file=str(path)))
        replace(self.journal.path / "config.json", {"schema_version": 1,
                "limits": ESTIMATE | {"tokens": 100, "wall_seconds": 10}})
        root_automation.manage(root, SimpleNamespace(
            action="approve", id=plan["id"], digest=plan_digest(plan), expires=EXPIRES,
        ))
        return ChainAdapter(self.journal, first)

    def tick(self, adapter):
        return service.tick(ServiceJournal(self.journal.store.root), "execute", 15, adapter)

    def test_service_consumes_real_predecessor_bytes_after_restart(self):
        adapter = self.setup_chain(FIRST)
        for _ in range(6):
            snapshot = self.tick(adapter)
        self.assertEqual(adapter.calls, ["count", "double"])
        self.assertEqual([job["status"] for job in snapshot["automation"][0]["jobs"]],
                         ["verified", "verified"])
        self.assertNotIn(FIRST.decode("utf-8"), json.dumps(snapshot))
        self.assertEqual(snapshot["budgets"][1]["used"], 100)

    def test_two_processes_commit_one_plan_intent_and_restart_keeps_reservation(self):
        adapter = self.setup_chain(FIRST)
        root_automation.prepare_one(self.journal)
        key = job_queue_id(plan_fixture(), "first")
        ctx = multiprocessing.get_context("spawn")
        barrier, results = ctx.Barrier(2), ctx.Queue()
        children = [
            ctx.Process(target=race_plan_intent,
                        args=(self.journal.store.root, key, f"racer-{index}", barrier, results))
            for index in range(2)
        ]
        try:
            for child in children:
                child.start()
            outcomes = [results.get(timeout=12) for _ in children]
            self.assertEqual(outcomes.count("committed"), 1)
            outcomes.remove("committed")
            self.assertIn(outcomes[0], {"plan_dispatch_replayed", "resource_limit_exceeded"})
            for child in children:
                child.join(10)
                self.assertEqual(child.exitcode, 0)
        finally:
            for child in children:
                if child.is_alive():
                    child.kill()
                    child.join(5)
                child.close()
            results.close()
        fresh = ServiceJournal(self.journal.store.root)
        service.mark_uncertain(fresh)
        snapshot = service.tick(fresh, "execute", 15, adapter)
        self.assertEqual(adapter.calls, [])
        self.assertEqual(snapshot["queue"][0]["status"], "uncertain")
        self.assertEqual(snapshot["budgets"][1]["reserved"], 50)
        self.assertEqual(snapshot["automation"][0]["jobs"][1]["status"], "dependencies_incomplete")

    def test_service_wrong_outcome_blocks_next_job_despite_private_file(self):
        adapter = self.setup_chain(b'{"status":"fail","count":37}')
        for _ in range(5):
            snapshot = self.tick(adapter)
        self.assertEqual(adapter.calls, ["count"])
        jobs = snapshot["automation"][0]["jobs"]
        self.assertEqual(jobs[0]["status"], "verification_held")
        self.assertEqual(jobs[1]["status"], "dependencies_incomplete")
