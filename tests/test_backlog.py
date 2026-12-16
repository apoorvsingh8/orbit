"""Fixture-only tests: no consumer process is spawned and no worker is launched."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from project_os import backlog, team_queue as tq
from project_os.__main__ import parser
from project_os.model import ProjectError
from project_os.store import Store

SECRET = "PRIVATE-BRIEF-TEXT"


def task(key, deps=(), **extra):
    return {"id": key, "title": "Title " + key, "brief": f"{SECRET} {key}", "dependencies": list(deps),
            "scopes": [f"src/{key}"], "milestone": "m1", "acceptance": "tests pass", **extra}


class BacklogTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "b", "mode": "init"}), creating=True)
        self.rows, self.launched = {}, []
        patches = [
            mock.patch.object(tq, "spawn", side_effect=AssertionError("no process in tests")),
            mock.patch.object(tq, "wake", return_value="started"),
            mock.patch.object(backlog, "_require_host"),
            mock.patch.object(tq.team, "activity", side_effect=lambda root, state: dict(self.rows)),
            mock.patch.object(tq.team, "preview", side_effect=self.preview),
            mock.patch.object(tq.team, "launch", side_effect=self.launch),
            mock.patch.object(tq.team_policy, "status", return_value={"enabled": True, "routes": {"codex": "m"}}),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def preview(self, root, request):
        state, _ = self.store.transact()
        jobs, skipped = [], {}
        for key in request["tasks"]:
            if any(state["tasks"][d]["status"] != "completed" for d in state["tasks"][key]["dependencies"]):
                skipped[key] = "Task is claimed, settled or waiting on dependencies"
            elif key not in self.rows:
                jobs.append({"task": key, "id": "sess-" + key})
        self.jobs = jobs
        return {"jobs": jobs, "skipped": skipped, "digest": "d"}

    def launch(self, root, request, digest, automatic=False):
        self.assertTrue(automatic)
        for job in self.jobs:
            self.launched.append(job["task"])
            self.rows[job["task"]] = {"session": job["id"], "turn": "queued"}

    def events(self):
        return sorted(self.store.events.glob("*.json"))

    def test_plan_unordered_batch_creates_ledger_tasks_and_hides_briefs(self):
        out = backlog.plan(self.root, {"tasks": [task("b", ["a"]), task("a", role="design")]})
        self.assertEqual(out["added"], ["b", "a"])
        self.assertEqual(out["ledger_written"], ["a", "b"])
        state, _ = self.store.transact()
        self.assertEqual((state["tasks"]["a"]["milestone"], state["tasks"]["a"]["role"],
                          state["tasks"]["a"]["acceptance"]), ("m1", "design", "tests pass"))
        self.assertEqual(state["tasks"]["b"]["dependencies"], ["a"])
        self.assertEqual(state["tasks"]["b"]["status"], "pending")
        every = json.dumps(out) + json.dumps(backlog.status(self.root)) + json.dumps(state)
        every += "".join(p.read_text() for p in self.events())
        self.assertNotIn(SECRET, every)

    def test_retry_is_safe_and_conflicts_reject_whole_batch(self):
        backlog.plan(self.root, {"tasks": [task("a")]})
        again = backlog.plan(self.root, {"tasks": [task("a"), task("b", ["a"])]})
        self.assertEqual((again["duplicate"], again["added"]), (["a"], ["b"]))
        before = len(self.events())
        with self.assertRaises(ProjectError):
            backlog.plan(self.root, {"tasks": [task("c"), task("a", title="changed")]})
        self.assertEqual(len(self.events()), before)
        self.assertNotIn("c", [r["id"] for r in backlog.status(self.root)["tasks"]])

    def test_validation_happens_before_any_write(self):
        bad = [
            [task("a", ["missing"])],
            [task("a", ["b"]), task("b", ["a"])],
            [task("a"), task("a")],
            [task("a", role="nonsense")],
            [{**task("a"), "surprise": 1}],
            [task("ok"), task("a", scopes=["../escape"])],
            [task("ok"), {"id": "x", "title": "t"}],
        ]
        for tasks in bad:
            with self.assertRaises(ProjectError, msg=str(tasks)):
                backlog.plan(self.root, {"tasks": tasks})
        self.assertEqual(len(self.events()), 1)  # only project.created
        self.assertEqual(backlog.status(self.root)["tasks"], [])

    def test_long_plan_via_batches(self):
        with self.assertRaises(ProjectError):
            backlog.plan(self.root, {"tasks": [task(f"t{i}") for i in range(65)]})
        backlog.plan(self.root, {"tasks": [task(f"t{i}") for i in range(64)]})
        out = backlog.plan(self.root, {"tasks": [task(f"t{i}", [f"t{i - 64}"]) for i in range(64, 70)]})
        self.assertEqual(out["total"], 70)

    def test_start_queues_dependents_up_front_without_auto_completing(self):
        backlog.plan(self.root, {"tasks": [task("b", ["a"]), task("a")]})
        self.assertEqual(tq.snapshot(self.root)["items"], [])  # plan alone never queues
        out = backlog.start(self.root)
        self.assertEqual(out["queued"], ["a", "b"])
        self.assertEqual(out["consumer"], "started")
        self.assertTrue(tq.snapshot(self.root)["armed"])
        self.assertEqual(backlog.start(self.root)["queued"], [])  # retry does not duplicate
        tq.tick(self.root)
        self.assertEqual(self.launched, ["a"])
        self.rows["a"]["turn"] = "completed"  # candidate finished, ledger still pending
        tq.tick(self.root)
        self.assertEqual(self.launched, ["a"])
        self.assertEqual(self.store.transact()[0]["tasks"]["a"]["status"], "pending")
        self.assertNotIn(SECRET, json.dumps(backlog.status(self.root)))

    def test_start_requires_authorization_and_pause_resume_use_queue(self):
        backlog.plan(self.root, {"tasks": [task("a")]})
        with mock.patch.object(tq.team_policy, "status", return_value={"enabled": False, "routes": {}}):
            with self.assertRaises(ProjectError):
                backlog.start(self.root)
        backlog.start(self.root)
        out = backlog.pause(self.root)
        queue = tq.snapshot(self.root)
        self.assertEqual((out["paused"], queue["paused"], queue["armed"]), (True, True, False))
        self.assertEqual(backlog.start(self.root)["consumer"], "paused")
        self.assertFalse(tq.snapshot(self.root)["armed"])
        out = backlog.resume(self.root)
        self.assertEqual((out["paused"], out["armed"], out["consumer"]), (False, True, "started"))

    def test_start_defers_beyond_queue_capacity(self):
        with mock.patch.object(tq, "MAX_ITEMS", 3), mock.patch.object(backlog, "MAX_TASKS", 10):
            backlog.plan(self.root, {"tasks": [task(f"t{i}") for i in range(5)]})
            out = backlog.start(self.root)
        self.assertEqual((len(out["queued"]), len(out["deferred"])), (3, 2))

    def test_milestone_keeps_order_and_does_not_approve_external_dependencies(self):
        backlog.plan(self.root, {"tasks": [task("z"), task("b", ["a"]), task("a", milestone="external")]})
        backlog.plan(self.root, {"tasks": [task("c")]})
        out = backlog.start(self.root, "m1")
        self.assertEqual(out["queued"], ["z", "b", "c"])
        self.assertEqual(out["waiting_outside_selection"], ["a"])
        rows = backlog.status(self.root, "m1")["tasks"]
        self.assertEqual([r["id"] for r in rows], ["z", "c", "b"])
        self.assertEqual(rows[-1]["phase"], "blocked")
        tq.tick(self.root)
        self.assertEqual(self.launched, ["z", "c"])

    def test_scope_conflicts_candidate_review_and_session(self):
        backlog.plan(self.root, {"tasks": [task("a"), task("b", scopes=["src/A/test"])]})
        self.rows["a"] = {"turn": "dispatching", "session": "existing"}
        a, b = backlog.status(self.root)["tasks"]
        self.assertEqual((a["session"], a["phase"]), ("existing", "dispatching"))
        self.assertEqual((b["phase"], b["scope_conflicts"]), ("blocked", ["a"]))
        self.rows["a"]["runtime"] = "running"
        self.assertEqual(backlog.status(self.root)["tasks"][0]["phase"], "running")
        self.rows["a"]["turn"] = "completed"
        report = backlog.status(self.root)
        self.assertEqual(report["phases"], {"review": 1, "ready": 1})
        self.assertEqual(report["counts"], {"pending": 2})
        self.assertIn("evidence", report["tasks"][0]["next"])

    def test_changed_brief_and_ledger_reject_entire_start(self):
        backlog.plan(self.root, {"tasks": [task("a"), task("b")]})
        path = self.store.directory / "backlog" / "plan.json"
        plan = json.loads(path.read_text())
        record = plan["tasks"]["b"]
        record["brief"] += " edit"
        for reason in ("brief_changed", "ledger_mismatch"):
            path.write_text(json.dumps(plan))
            self.assertEqual(backlog.status(self.root)["tasks"][1]["integrity"], reason)
            with self.assertRaisesRegex(ProjectError, reason):
                backlog.start(self.root)
            self.assertFalse(tq.snapshot(self.root)["items"])
            record["scopes"] = ["elsewhere"]
            record["digest"] = backlog._digest({k: record[k] for k in backlog.FIELDS})
        tq.wake.assert_not_called()

    def test_no_implicit_start_of_staged_queue_and_no_unauthorized_resume(self):
        backlog.plan(self.root, {"tasks": [task("a"), task("b", milestone="other")]})
        tq.enqueue(self.root, {"tasks": {"b": "separate staged work"}})
        with self.assertRaisesRegex(ProjectError, "Separate staged work"):
            backlog.start(self.root, "m1")
        backlog.pause(self.root)
        with mock.patch.object(tq.team_policy, "status", return_value={"enabled": False}):
            with self.assertRaises(ProjectError):
                backlog.resume(self.root)
        self.assertTrue(tq.snapshot(self.root)["paused"])
        self.assertFalse(tq.snapshot(self.root)["armed"])
        tq.wake.assert_not_called()

    def test_steering_is_preserved_and_resume_rechecks_plan(self):
        backlog.plan(self.root, {"tasks": [task("a")]})
        backlog.pause(self.root)
        backlog.start(self.root)
        tq.steer(self.root, "a", "revised")
        self.assertEqual(backlog.status(self.root)["tasks"][0]["phase"], "paused")
        backlog.resume(self.root)
        self.assertEqual(tq.snapshot(self.root)["items"][0]["brief"], "revised")
        backlog.pause(self.root)
        path = self.store.directory / "backlog" / "plan.json"
        path.write_text(path.read_text().replace(SECRET, "edit"))
        with self.assertRaisesRegex(ProjectError, "brief_changed"):
            backlog.resume(self.root)
        self.assertTrue(tq.snapshot(self.root)["paused"])

    def test_failed_retry_checks_private_queue_even_at_capacity(self):
        backlog.plan(self.root, {"tasks": [task("a")]})
        backlog.start(self.root)
        with tq.locked(self.root) as queue:
            queue["items"][0].update(state="failed", brief="unexpected override")
        with self.assertRaisesRegex(ProjectError, "conflicts"):
            backlog.start(self.root)
        with tq.locked(self.root) as queue:
            queue["items"][0]["brief"] = task("a")["brief"]
        with mock.patch.object(tq, "MAX_ITEMS", 1):
            self.assertEqual(backlog.start(self.root)["requeued"], ["a"])

    def test_cli_parser(self):
        args = parser().parse_args(["--root", "x", "backlog", "start", "--milestone", "m1"])
        self.assertEqual((args.command, args.action, args.milestone), ("backlog", "start", "m1"))
        for name in ("plan", "status", "pause", "resume"):
            self.assertEqual(parser().parse_args(["backlog", name]).action, name)


if __name__ == "__main__":
    unittest.main()
