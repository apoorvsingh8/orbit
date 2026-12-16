"""Console execution can be exercised offline without invoking a provider."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from project_os import governance, parallel, planning
from project_os.service_store import ServiceJournal


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent


class ParallelConsoleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = TemporaryDirectory(dir=HERE)
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name)
        self.cli("init", "parallel-fixture")
        self.expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        self.policy = {"mode": "approved", "limits": {
            "cost_microusd": 0, "tokens": 16000, "wall_seconds": 180, "slots": 4},
            "tools": ["fixture", "provider", "goal-planner"], "max_dispatches": 6}
        governance.handle(self.root, "governance.policy", self.policy)

    def cli(self, *args):
        completed = subprocess.run([sys.executable, "-B", "-m", "project_os", "--root", str(self.root), *args],
                                   capture_output=True, text=True, cwd=ROOT, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def cmd(self, action, payload):
        return parallel.handle(self.root, "parallel." + action, payload)

    def approve(self, plan):
        return planning.handle(self.root, "planning.approve", {"id": plan["id"], "digest": plan["digest"],
                                                               "expires": self.expires})

    def grant(self, key, scope, estimate):
        grant = governance.handle(self.root, "governance.request",
                                  {"id": key, "scope": scope, "estimate": estimate})
        governance.handle(self.root, "governance.approve",
                          {"id": key, "fingerprint": grant["fingerprint"], "expires": self.expires})
        return key

    def grants_for(self, plan, *, prefix="grant"):
        return {job["id"]: self.grant(f"{prefix}-{index}", job["scope"], job["estimate"])
                for index, job in enumerate(self.cmd("preview", {"plan_id": plan["id"]})["jobs"])}

    def plan(self, goal="Draft an isolated offline report", **kwargs):
        draft = planning.handle(self.root, "planning.draft", {"goal": goal, "id": "report", **kwargs})
        plan = self.approve(draft)
        return plan, self.grants_for(plan)

    def verify(self, plan, job):
        return self.cmd("verify", {"plan_id": plan["id"], "job_id": job["id"]})["jobs"]

    def test_fixture_path_has_separate_verification_and_idempotent_run(self):
        plan, grants = self.plan()
        execution = self.cmd("execute", {"plan_id": plan["id"], "grants": grants})
        job, = execution["jobs"]
        self.assertEqual(job["status"], "awaiting_verification")
        self.assertFalse((self.root / job["path"]).exists())
        repeated = self.cmd("execute", {"plan_id": plan["id"], "grants": grants})
        self.assertEqual(repeated["jobs"], execution["jobs"])
        verified, = self.verify(plan, job)
        self.assertEqual(verified["status"], "completed")
        self.assertEqual(verified["route"], "fixture")
        self.assertEqual(sha256((self.root / job["path"]).read_bytes()).hexdigest(),
                         verified["artifact"]["sha256"])
        day = self.cmd("summary", {})["job_transitions"]
        self.assertEqual(day["completed"], 1)
        first = self.cmd("notifications", {})
        self.assertEqual(len(first["notifications"]), 1)
        self.assertEqual(self.cmd("notifications", {"after": first["cursor"]})["notifications"], [])

    def test_cancel_staged_candidate_fences_direct_planning_verification(self):
        plan, grants = self.plan()
        with patch("project_os.parallel.git", side_effect=FileNotFoundError("git")):
            row = self.cmd("execute", {"plan_id": plan["id"], "grants": grants})
        job, = row["jobs"]
        self.assertEqual(job["worker_kind"], "empty_fixture")
        self.cmd("cancel", {"plan_id": plan["id"]})
        with self.assertRaisesRegex(ValueError, "cancelled"):
            planning.handle(self.root, "planning.verify", {
                "id": plan["id"], "job_id": job["id"], "run_id": job["run_id"]})
        self.assertFalse((self.root / job["path"]).exists())

    def test_pause_cancel_and_target_conflict(self):
        plan, grants = self.plan()
        self.cmd("execute", {"plan_id": plan["id"], "grants": grants, "wait": False})
        self.cmd("pause", {"plan_id": plan["id"]})
        journal = ServiceJournal(self.root)
        with journal.runner():
            parallel.run_pending(journal, worker=lambda *_: self.fail("paused job started"))
        self.cmd("resume", {"plan_id": plan["id"]})
        target = self.root / plan["jobs"][0]["artifact"]
        target.parent.mkdir()
        target.write_text("Existing user work", encoding="utf-8")
        view = self.cmd("execute", {"plan_id": plan["id"], "grants": grants})
        self.assertEqual(view["jobs"][0]["status"], "conflict")
        self.assertEqual(target.read_text(encoding="utf-8"), "Existing user work")

    def test_parallel_overlap_and_restart_do_not_redeliver(self):
        plan, grants = self.plan("Write a Markdown report at reports/one.md; Write a text note at reports/two.txt")
        self.assertEqual(len(plan["jobs"]), 2)
        self.cmd("execute", {"plan_id": plan["id"], "grants": grants, "wait": False})
        journal = ServiceJournal(self.root)
        barrier = Barrier(2, timeout=4)
        calls = []

        def simultaneous(root, private, job):
            barrier.wait()
            calls.append(job["id"])
            return parallel.execute_worker(root, private, job)

        with journal.runner():
            parallel.run_pending(journal, worker=simultaneous)
        self.assertEqual(set(calls), set(grants))
        view = self.cmd("status", {"plan_id": plan["id"]})["executions"][0]
        self.assertEqual([job["status"] for job in view["jobs"]], ["awaiting_verification"] * 2)
        with ServiceJournal(self.root).runner():
            parallel.run_pending(journal, worker=lambda *_: self.fail("staged job was dispatched twice"))
        self.assertEqual(self.cmd("status", {})["executions"][0]["jobs"], view["jobs"])

    def test_interrupted_intent_is_held_and_cancelled_queue_stays_stopped(self):
        plan, grants = self.plan()
        self.cmd("execute", {"plan_id": plan["id"], "grants": grants, "wait": False})
        journal = ServiceJournal(self.root)
        with journal.runner():
            started = parallel.prepare_wave(journal, plan["id"])
        self.assertEqual(len(started), 1)
        with ServiceJournal(self.root).runner():
            parallel.run_pending(journal, worker=lambda *_: self.fail("unknown outcome was retried"))
        view = self.cmd("status", {})["executions"][0]
        self.assertEqual(view["jobs"][0]["status"], "uncertain")
        self.assertEqual(view["status"], "held")

    def submit_revision_with_carried_output(self):
        original = "Write a Markdown report at reports/one.md"
        plan, grants = self.plan(original)
        first = self.cmd("execute", {"plan_id": plan["id"], "grants": grants})["jobs"][0]
        verified = self.verify(plan, first)[0]
        revised = self.approve(planning.handle(self.root, "planning.replan", {
            "id": plan["id"], "expected_digest": plan["digest"],
            "goal": original + "; Write a text note at reports/two.txt",
        }))
        self.assertEqual(revised["carried"], [first["id"]])
        new_grants = self.grants_for(revised, prefix="revision-grant")
        self.assertEqual(len(new_grants), 1)
        self.assertNotIn(first["id"], new_grants)
        execution = self.cmd("execute", {"plan_id": revised["id"], "grants": new_grants, "wait": False})
        reused = next(job for job in execution["jobs"] if job["id"] == first["id"])
        self.assertEqual(reused["artifact"], verified["artifact"])
        return revised, reused, new_grants

    def test_revised_plan_skips_verified_carried_job(self):
        revised, carried, grants = self.submit_revision_with_carried_output()
        journal = ServiceJournal(self.root)
        starts = []

        def record_start(root, private, job):
            starts.append(job["id"])
            return parallel.execute_worker(root, private, job)

        with journal.runner():
            parallel.run_pending(journal, worker=record_start)
        self.assertEqual(starts, list(grants))
        jobs = self.cmd("status", {"plan_id": revised["id"]})["executions"][0]["jobs"]
        self.assertEqual(next(job for job in jobs if job["id"] == carried["id"])["status"], "completed")

    def test_revised_plan_fences_execution_when_carried_bytes_change(self):
        revised, carried, grants = self.submit_revision_with_carried_output()
        (self.root / carried["path"]).write_bytes(b"changed outside the approved run")
        journal = ServiceJournal(self.root)
        with journal.runner():
            parallel.run_pending(journal, worker=lambda *_: self.fail("stale evidence allowed dispatch"))
        view = self.cmd("status", {"plan_id": revised["id"]})["executions"][0]
        jobs = {job["id"]: job for job in view["jobs"]}
        self.assertEqual(view["status"], "held")
        self.assertEqual(jobs[carried["id"]]["status"], "conflict")
        self.assertEqual(jobs[next(iter(grants))]["status"], "blocked")
        with self.assertRaisesRegex(ValueError, "currently approved"):
            self.cmd("execute", {"plan_id": revised["id"], "grants": grants})

    def test_recording_provider_runs_in_private_worktree(self):
        self.cli("agent", "register", "worker", "--provider", "codex", "--capability", "document-specialist",
                 "--capability", "planning-specialist")
        journal = ServiceJournal(self.root)
        journal.prepare()
        (journal.path / "config.json").write_text('{"schema_version":1,"allow_subscription":true}')
        self.assertEqual(parallel.git(self.root, "init").returncode, 0)
        empty = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        commit = parallel.git(self.root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                              "commit-tree", empty, "-m", "Fixture base")
        self.assertEqual(commit.returncode, 0, commit.stderr)
        self.assertEqual(parallel.git(self.root, "update-ref", "HEAD", commit.stdout.decode().strip()).returncode, 0)
        plan = self.approve(planning.handle(self.root, "planning.draft", {
            "id": "report", "goal": 'Draft a Python inventory function containing "def inventory_count"',
            "artifact": "code/count.py", "provider": "codex-subscription", "model": "fixture-model", "worker": "worker"}))
        planning_scope = {"plan": plan["id"], "digest": plan["digest"], "worker": "worker",
                          "tool": "goal-planner", "provider": "codex-subscription",
                          "model": "fixture-model", "target": "planning/report.json", "effect": "execute"}
        planning_grant = self.grant("planning-grant", planning_scope,
                                    {"cost_microusd": 0, "slots": 1, "wall_seconds": 20, "tokens": 100})
        calls = []

        def recording(tree, spec, *, run_id, authorized, artifact=None, runtime_dir, **_):
            self.assertTrue(authorized)
            self.assertEqual(spec["provider"], "codex-subscription")
            self.assertEqual(spec["model"], "fixture-model")
            calls.append(run_id)
            if artifact is None:
                job, = plan["jobs"]
                raw = json.dumps({"jobs": [{"id": job["id"], "requirements": [{
                    "source": "Python inventory function", "statement": "Define an inventory counter",
                    "check_ids": [job["checks"][-1]["id"]]}]}]}).encode()
            else:
                self.assertTrue(tree.is_relative_to(self.root / ".project-os"))
                self.assertTrue((tree / ".git").is_file())
                self.assertEqual(artifact, plan["jobs"][0]["artifact"])
                raw = b"def inventory_count(items):\n    return len(items)\n"
            result = runtime_dir / f"result-{run_id}.txt"
            result.write_bytes(raw)
            result.chmod(0o600)
            return {"run_id": run_id, "status": "completed", "result": {
                "path": result.name, "sha256": sha256(raw).hexdigest()},
                "usage": {"tokens": 17}, "duration_seconds": 1}

        with patch("workstreams.OS04.mission_worker.produce_candidate", side_effect=recording):
            expanded = planning.handle(self.root, "planning.expand", {
                "id": plan["id"], "digest": plan["digest"], "grant_id": planning_grant,
                "run_id": "planning-run"})
            self.assertIsNone(expanded["approval"])
            self.assertNotEqual(expanded["digest"], plan["digest"])
            plan = self.approve(expanded)
            grants = self.grants_for(plan)
            result = self.cmd("execute", {"plan_id": plan["id"], "grants": grants})
        job, = result["jobs"]
        self.assertEqual(len(calls), 2, result)
        self.assertEqual(job["worker_kind"], "git_worktree")
        self.assertEqual(job["actual"]["tokens"], 17)
        self.assertFalse((self.root / job["path"]).exists())
        self.assertEqual(self.verify(plan, job)[0]["status"], "completed")
        self.assertEqual((self.root / job["path"]).read_bytes(), b"def inventory_count(items):\n    return len(items)\n")


if __name__ == "__main__":
    unittest.main()
