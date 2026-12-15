import copy
from hashlib import sha256
import multiprocessing
from pathlib import Path
import json
import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from project_os import missions, service
from project_os.mission_artifact import current_digest, publish
from project_os.service_store import ServiceJournal, replace
from workstreams.OS06.remediation import attempt_id
from workstreams.OS07.ledger import LedgerRejected, Resources, ledger_from_queue, settle_run, spec_digest
from workstreams.OS07.mission_policy import (
    admit_attempt, artifact_path, attempt_binding, authorize_worker, check_workspace_capacity,
    dependency_payload, mission_digest, publication_receipt, verdict_digest,
)

HERE = Path(__file__).resolve().parent
NOW = "2026-12-15T19:00:00Z"
EXPIRES = "2099-12-15T19:00:00Z"
ESTIMATE = {"cost_microusd": 0, "tokens": 50, "wall_seconds": 12, "slots": 1}
LIMITS = Resources(0, 200, 48, 1)
FIRST = b'{"summary":"ready","count":37}'
RULE = {"type": "json", "required": {"summary": "string", "count": "integer"},
        "outcome": {"field": "summary", "equals": "ready"}}
BACKEND = ("ollama", "namespace/model:tag")


def plan_fixture(*, chain=False):
    jobs = [{"id": "produce", "task": "task-produce", "agent": "reviewer", "instruction": "Generate JSON.",
             "artifact": "reports/summary.json", "acceptance": copy.deepcopy(RULE),
             "dependencies": [], "check_ids": ["utf8", "acceptance"]}]
    if chain:
        jobs.append({"id": "downstream", "task": "task-downstream", "agent": "reviewer",
                     "instruction": "Use the count from the report.", "artifact": "reports/count.txt",
                     "acceptance": {"type": "sha256", "expected": sha256(b"74").hexdigest()},
                     "dependencies": ["produce"], "check_ids": ["utf8", "acceptance"]})
    return {
        "schema_version": 1, "id": "mission-case", "project": "fixture", "jobs": jobs,
        "eligible_agents": ["reviewer", "other"], "capabilities": ["report"], "max_repairs": 1,
        "provider": BACKEND[0], "model": BACKEND[1], "timeout_seconds": 12, "estimate": dict(ESTIMATE),
    }


def approval(plan, expires=EXPIRES):
    return {"digest": mission_digest(plan), "expires": expires}


def ownership(plan, job):
    return {"id": plan["id"], "digest": mission_digest(plan), "job": job["id"]}


def state_fixture(plan):
    jobs = {}
    for job in plan["jobs"]:
        owner = ownership(plan, job)
        jobs[job["task"]] = {
            "id": job["task"], "status": "assigned", "scopes": [], "mission": owner,
            "assignment": {"agent": "reviewer", "claim": "1", "mission": owner},
        }
    agents = {
        key: {"id": key, "capabilities": ["report"], "scopes": ["reports"]}
        for key in ("reviewer", "other")
    }
    return {"project": {"id": plan["project"]}, "agents": agents, "tasks": jobs}


def queue_row(plan, job, number=1, *, cause=None, claim="1"):
    binding = attempt_binding(plan, job["id"], number, "reviewer", parent_verdict_digest=cause)
    key = binding["attempt_id"]
    prompt = job["instruction"]
    spec = {"schema_version": 1, "id": key, "task": job["task"], "claim": claim, "instruction": prompt,
            **{field: plan[field] for field in ("provider", "model", "timeout_seconds", "estimate")}}
    return {"id": key, "spec": spec, "digest": spec_digest(spec), "mission": binding,
            "status": "approved", "expires": EXPIRES}


def preflight(plan, job, state, attempts, items, **kwargs):
    options = {"approval": approval(plan), "now": NOW, "mode": "execute", "worker_id": "reviewer",
               "number": 1, "run_id": "run-1", "verified_backend": BACKEND}
    return admit_attempt(plan, job["id"], state, attempts, items, LIMITS, **(options | kwargs))


def verdict(row, result, *, passed):
    digest = sha256(result).hexdigest()
    item = {"id": "acceptance", "status": "pass"} if passed else {
        "id": "acceptance", "status": "fail", "code": "result_outcome_mismatch",
    }
    return {
        "attempt_id": row["id"], "run_id": row["run_id"], "result_sha256": digest,
        "checks": [{"id": "utf8", "status": "pass"}, item],
    }


class MissionPolicyTests(unittest.TestCase):
    def setUp(self):
        self.plan = plan_fixture()
        self.job = self.plan["jobs"][0]
        self.state = state_fixture(self.plan)
        self.row = queue_row(self.plan, self.job)
        self.rows = {self.row["id"]: self.row}

    def attempt(self, attempts=(), **kwargs):
        return preflight(self.plan, self.job, self.state, list(attempts), self.rows, **kwargs)

    def finish(self, content, *, passed, actual=Resources(0, 40, 8, 0)):
        proposal = self.attempt()
        key = self.row["id"]
        self.row.update(status="dispatching", run_id=proposal[key]["run_id"], reservation=proposal[key])
        ledger = settle_run(ledger_from_queue(self.rows), key, self.row["run_id"], actual)
        result = verdict(self.row, content, passed=passed)
        self.row.update(status="completed", result={"sha256": result["result_sha256"]}, reservation=ledger[key])
        return {"id": key, "number": 1, "run_id": self.row["run_id"], "status": "completed",
                "result_sha256": result["result_sha256"], "verification": result}

    def repair(self, prior):
        digest = verdict_digest(prior["verification"], prior, self.job["check_ids"], require_failure=True)
        row = queue_row(self.plan, self.job, 2, cause=digest)
        self.rows[row["id"]] = row
        return digest, row

    def test_exact_expiring_project_grant_and_frozen_worker(self):
        self.assertIn(self.row["id"], self.attempt())
        for options, reason in (
            ({"mode": "monitor"}, "execution_mode_required"),
            ({"approval": approval(self.plan, NOW)}, "mission_approval_expired"),
            ({"approval": {"digest": "0" * 64, "expires": EXPIRES}}, "mission_approval_digest_mismatch"),
            ({"worker_id": "other"}, "mission_worker_out_of_scope"),
            ({"verified_backend": ("ollama", "other")}, "backend_unverified"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(LedgerRejected, reason):
                self.attempt(**options)
        self.state["project"]["id"] = "different-project"
        with self.assertRaisesRegex(LedgerRejected, "mission_project_mismatch"):
            self.attempt()
        self.assertNotEqual(attempt_id(self.plan, 1, job_id=self.job["id"]),
                            attempt_id(self.plan | {"project": "different-project"}, 1, job_id=self.job["id"]))
        self.state["project"]["id"] = "fixture"
        self.state["agents"]["reviewer"]["scopes"] = ["report"]
        with self.assertRaisesRegex(LedgerRejected, "mission_worker_artifact_out_of_scope"):
            authorize_worker(self.plan, self.job["id"], self.state, "reviewer")

    def test_claude_mission_worker_scope_and_model_attestation(self):
        self.plan.update(provider="claude-subscription", model="claude-fixture-v1")
        self.state = state_fixture(self.plan)
        self.row = queue_row(self.plan, self.job)
        self.rows = {self.row["id"]: self.row}
        options = {"verified_backend": ("claude-subscription", "claude-fixture-v1")}
        with self.assertRaisesRegex(LedgerRejected, "mission_worker_unavailable"):
            self.attempt(allow_subscription=True, **options)
        self.state["agents"]["reviewer"]["provider"] = "claude"
        with self.assertRaisesRegex(LedgerRejected, "subscription_disabled"):
            self.attempt(**options)
        with self.assertRaisesRegex(LedgerRejected, "backend_unverified"):
            self.attempt(allow_subscription=True, verified_backend=("claude-subscription", "different"))
        with self.assertRaisesRegex(LedgerRejected, "backend_unverified"):
            self.attempt(allow_subscription=True, verified_backend=("codex-subscription", self.plan["model"]))
        self.assertIn(self.row["id"], self.attempt(allow_subscription=True, **options))

    def test_confirmed_failure_allows_one_new_attempt_and_checks_lineage(self):
        prior = self.finish(FIRST.replace(b"ready", b"wrong"), passed=False)
        digest, row = self.repair(prior)
        options = {"number": 2, "run_id": "run-2", "parent_verdict_digest": digest}
        proposal = self.attempt([prior], **options)
        self.assertIn(row["id"], proposal)
        self.assertIsNone(proposal[row["id"]]["actual"])
        canonical = row["spec"].copy()
        row["spec"]["instruction"] += "\nInjected repair instructions."
        row["digest"] = spec_digest(row["spec"])
        with self.assertRaisesRegex(LedgerRejected, "mission_queue_spec_mismatch"):
            self.attempt([prior], **options)
        row.update(spec=canonical, digest=spec_digest(canonical))
        with self.assertRaisesRegex(LedgerRejected, "mission_dispatch_limit"):
            self.attempt([prior], **(options | {"number": 3}))
        with self.assertRaisesRegex(LedgerRejected, "mission_attempt_not_authorized"):
            self.attempt([prior], **(options | {"parent_verdict_digest": "a" * 64}))
        with self.assertRaisesRegex(LedgerRejected, "mission_attempt_history_mismatch"):
            self.row["reconciliation"] = {"outcome": "completed"}
            self.attempt([prior], **options)

    def test_unknown_dispatch_cannot_repair_or_be_reissued(self):
        proposal = self.attempt()
        self.row.update(status="uncertain", run_id="run-1", reservation=proposal[self.row["id"]])
        prior = {"id": self.row["id"], "number": 1, "run_id": "run-1", "status": "uncertain"}
        for number in (1, 2):
            with self.subTest(number=number), self.assertRaisesRegex(LedgerRejected, "mission_attempt_not_authorized"):
                self.attempt([prior], number=number, parent_verdict_digest="a" * 64 if number > 1 else None)

    def test_cumulative_limits_count_other_queue_and_actual_overage(self):
        with self.assertRaisesRegex(LedgerRejected, r"resource_limit_exceeded \(tokens\)"):
            check_workspace_capacity(self.plan, self.rows, Resources(0, 99, 80, 1))
        prior = self.finish(FIRST.replace(b"ready", b"wrong"), passed=False, actual=Resources(0, 51, 8, 0))
        digest, _ = self.repair(prior)
        with self.assertRaisesRegex(LedgerRejected, r"mission_budget_exceeded \(tokens\)"):
            self.attempt([prior], number=2, run_id="run-2", parent_verdict_digest=digest)
        spec = self.row["spec"] | {"id": "ordinary", "task": "ordinary-task"}
        key = spec_digest(spec)
        ordinary = {"id": "ordinary", "status": "uncertain", "run_id": "unresolved", "digest": key,
                    "spec": spec, "reservation": {"estimate": ESTIMATE, "actual": None, "run_id": "unresolved",
                    "task": spec["task"], "claim": spec["claim"], "approval_digest": key}}
        with self.assertRaisesRegex(LedgerRejected, r"resource_limit_exceeded \(slots\)"):
            check_workspace_capacity(plan_fixture(), {"ordinary": ordinary}, LIMITS)

    def test_publication_binds_approved_bytes_path_and_pass(self):
        prior = self.finish(FIRST, passed=True)
        kwargs = {"approval": approval(self.plan), "project_id": "fixture", "mode": "execute",
                  "now": NOW, "target": self.job["artifact"]}
        receipt = publication_receipt(self.plan, "produce", prior, prior["verification"], FIRST, **kwargs)
        self.assertEqual(receipt["result_sha256"], sha256(FIRST).hexdigest())
        for target in ("../outside", "/outside", "A/../B", ".git/config", "reports/.PROJECT-OS/data.json"):
            with self.subTest(target=target), self.assertRaises(LedgerRejected):
                artifact_path(target)
        with self.assertRaisesRegex(LedgerRejected, "mission_publication_path_mismatch"):
            publication_receipt(self.plan, "produce", prior, prior["verification"], FIRST,
                                **(kwargs | {"target": "reports/unapproved.json"}))
        with self.assertRaisesRegex(LedgerRejected, "mission_publication_result_mismatch"):
            publication_receipt(self.plan, "produce", prior, prior["verification"], FIRST.replace(b"37", b"38"), **kwargs)
        with self.assertRaisesRegex(LedgerRejected, "invalid_result_utf8"):
            publication_receipt(self.plan, "produce", prior, prior["verification"], b"\xff", **kwargs)

    def test_chain_consumes_only_current_direct_predecessor(self):
        plan = plan_fixture(chain=True)
        job = plan["jobs"][0]
        attempt = {"id": attempt_id(plan, 1, job_id=job["id"]), "run_id": "run-first",
                   "number": 1, "status": "completed", "result_sha256": sha256(FIRST).hexdigest()}
        check = verdict(attempt, FIRST, passed=True)
        receipt = publication_receipt(
            plan, "produce", attempt, check, FIRST, approval=approval(plan),
            project_id="fixture", mode="execute", now=NOW, target=job["artifact"],
        )
        publications, contents = {"produce": receipt}, {"produce": FIRST}
        data, digest = dependency_payload(plan, "downstream", publications, contents)
        self.assertEqual(data, {"produce": FIRST.decode("utf-8")})
        self.assertEqual(digest, spec_digest(data))
        for receipt_changes in ({"project": "other"}, {"job": "downstream"}, {"path": "reports/other.json"}):
            with self.subTest(receipt_changes=receipt_changes), self.assertRaisesRegex(
                LedgerRejected, "mission_dependency_unverified",
            ):
                dependency_payload(plan, "downstream", {"produce": receipt | receipt_changes}, contents)
        with self.assertRaisesRegex(LedgerRejected, "mission_dependency_scope_mismatch"):
            dependency_payload(plan, "downstream", publications, contents | {"other": b"extra"})
        with self.assertRaisesRegex(LedgerRejected, "mission_dependency_result_mismatch"):
            dependency_payload(plan, "downstream", publications, {"produce": FIRST.replace(b"37", b"38")})


def race_intent(root, plan, key, number, barrier, results):
    journal = ServiceJournal(root)
    job = plan["jobs"][0]
    try:
        barrier.wait(timeout=10)
        def reserve(state, items):
            run_id = f"run-{number}"
            proposal = preflight(plan, job, state, [], items, run_id=run_id)
            return "dispatching", {"id": key, "run_id": run_id, "reservation": proposal[key]}
        journal.store.transact(inspect=lambda state: journal.update(lambda items: reserve(state, items)))
        results.put("committed")
    except LedgerRejected as exc:
        results.put(exc.reason)
    except Exception as exc:
        results.put(f"{type(exc).__name__}: {exc}")


class MissionFilesystemTests(unittest.TestCase):
    def test_no_clobber_no_symlink_and_exact_recovery(self):
        with TemporaryDirectory(dir=HERE) as directory:
            root = Path(directory)
            runtime = root / "stage"
            runtime.mkdir()
            artifact = "reports/summary.json"
            digest = sha256(FIRST).hexdigest()
            publish(root, runtime, "first", artifact, FIRST, digest)
            publish(root, runtime, "first", artifact, FIRST, digest)
            self.assertEqual(current_digest(root, artifact), digest)
            with self.assertRaisesRegex(ValueError, "exists"):
                publish(root, runtime, "unrelated", artifact, FIRST, digest)
            (root / "link").symlink_to(root / "reports", target_is_directory=True)
            with self.assertRaises(OSError):
                publish(root, runtime, "second", "link/new.json", FIRST, digest)
            self.assertFalse((root / "reports" / "new.json").exists())

    def test_two_process_attempt_race_replays_one_intent(self):
        with TemporaryDirectory(dir=HERE) as directory:
            plan = plan_fixture()
            job, = plan["jobs"]
            row = queue_row(plan, job, claim="4")
            root = Path(directory)
            journal = ServiceJournal(root)
            store = journal.store
            owner = ownership(plan, job)
            store.transact(lambda _: ("project.created", {"id": "fixture"}), creating=True)
            store.transact(lambda _: ("agent.registered", state_fixture(plan)["agents"]["reviewer"]))
            store.transact(lambda _: ("task.added", {"id": job["task"], "dependencies": [],
                           "capabilities": ["report"], "scopes": [], "mission": owner}))
            store.transact(lambda _: ("task.assigned", {"task": job["task"], "agent": "reviewer",
                           "mission": owner}))
            journal.update(lambda _: ("queued", {k: v for k, v in row.items() if k not in {"status", "expires"}}))
            journal.update(lambda _: ("approved", {"id": row["id"], "digest": row["digest"], "expires": EXPIRES}))
            ctx = multiprocessing.get_context("spawn")
            barrier, results = ctx.Barrier(2), ctx.Queue()
            processes = [ctx.Process(target=race_intent, args=(root, plan, row["id"], n, barrier, results))
                         for n in (1, 2)]
            try:
                for process in processes:
                    process.start()
                self.assertCountEqual([results.get(timeout=12) for _ in processes],
                                      ["committed", "mission_queue_binding_mismatch"])
                for process in processes:
                    process.join(8)
                    self.assertEqual(process.exitcode, 0)
            finally:
                for process in processes:
                    if process.is_alive():
                        process.kill()
                        process.join(5)
                    process.close()
                results.close()
            restored = ServiceJournal(root)
            sequence, rows = restored.replay()
            self.assertEqual(sequence, 3)
            saved = rows[row["id"]]
            restored.update(lambda _: ("uncertain", {"id": row["id"], "run_id": saved["run_id"]}))
            self.assertEqual(ledger_from_queue(ServiceJournal(root).replay()[1])[row["id"]]["estimate"], ESTIMATE)


class RecordingReviewer:
    def __init__(self, journal):
        self.journal = journal
        self.dispatched = []

    def probe(self, root, spec):
        return spec["provider"], spec["model"]

    def execute(self, root, spec, run_id):
        row = self.journal.replay()[1][spec["id"]]
        number = row["mission"]["number"]
        assert row["status"] == "dispatching"
        assert row["reservation"]["actual"] is None
        assert row["run_id"] == run_id
        assert spec["_mission_artifact"] == "reports/summary.json"
        if number == 1:
            content = FIRST.replace(b"ready", b"wrong")
        else:
            assert number == 2
            assert "result_outcome_mismatch" in spec["instruction"]
            assert "result_outcome_mismatch" not in row["spec"]["instruction"]
            content = FIRST
        self.dispatched.append((run_id, number))
        target = self.journal.path / (run_id + ".txt")
        target.write_bytes(content)
        os.chmod(target, 0o600)
        return {"run_id": run_id, "outcome": "completed", "result": {
            "path": target.name, "sha256": sha256(content).hexdigest(),
        }, "actual": ESTIMATE | {"tokens": 40, "wall_seconds": 4, "slots": 0}}


class MissionServiceTests(unittest.TestCase):
    def test_public_mission_uses_fresh_attempt_and_retests_before_publish(self):
        with TemporaryDirectory(dir=HERE) as directory:
            root = Path(directory)
            journal = ServiceJournal(root)
            store = journal.store
            store.transact(lambda _: ("project.created", {"id": "fixture"}), creating=True)
            store.transact(lambda _: ("agent.registered", state_fixture(plan_fixture())["agents"]["reviewer"]))
            journal.prepare()
            replace(journal.path / "config.json", {
                "schema_version": 1, "limits": ESTIMATE | {"tokens": 100, "wall_seconds": 24},
            })
            spec = {"schema_version": 1, "id": "mission-case", "project": "fixture",
                    "instruction": "Produce a structured readiness report with a count.",
                    "artifact": "reports/summary.json", "acceptance": RULE, "agent": "reviewer",
                    "provider": BACKEND[0], "model": BACKEND[1], "timeout_seconds": 12,
                    "estimate": ESTIMATE, "max_repairs": 1}
            source = root / "mission.json"
            source.write_text(json.dumps(spec), encoding="utf-8")
            proposal = missions.manage(root, SimpleNamespace(action="add", file=str(source)))
            missions.manage(root, SimpleNamespace(
                action="approve", id=spec["id"], digest=proposal["digest"], expires=EXPIRES,
            ))
            worker = RecordingReviewer(journal)
            target = root / spec["artifact"]
            service.tick(journal, "monitor", 15, worker)
            self.assertFalse(target.exists())
            self.assertEqual(worker.dispatched, [])
            first = service.tick(ServiceJournal(root), "execute", 15, worker)
            self.assertFalse(target.exists())
            self.assertEqual([number for _, number in worker.dispatched], [1])
            self.assertEqual(first["missions"][0]["jobs"][0]["status"], "repair")
            for _ in range(3):
                final = service.tick(ServiceJournal(root), "execute", 15, worker)
            self.assertEqual([number for _, number in worker.dispatched], [1, 2])
            self.assertEqual(len({run for run, _ in worker.dispatched}), 2)
            self.assertEqual(target.read_bytes(), FIRST)
            self.assertEqual(final["missions"][0]["status"], "completed")
            self.assertEqual(final["budgets"][1]["used"], 80)
            self.assertEqual(final["budgets"][1]["reserved"], 0)
            self.assertNotIn(FIRST.decode("utf-8"), json.dumps(final))
