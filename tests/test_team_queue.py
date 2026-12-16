"""Fixture-only tests: no consumer process is ever spawned and no worker is launched."""
from argparse import Namespace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from project_os import team_queue as tq
from project_os.model import ProjectError
from project_os.store import Store


def add(store, key, scopes=(), deps=()):
    store.transact(lambda _: ("task.added", {"id": key, "title": key, "dependencies": list(deps),
                                             "capabilities": [], "scopes": list(scopes)}))


class TeamQueueTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "q", "mode": "init"}), creating=True)
        add(self.store, "a", ["src/a"])
        add(self.store, "b", ["src/b"])
        add(self.store, "c", ["src/c"], deps=["a"])
        self.rows = {}
        self.launches = []
        patches = [
            mock.patch.object(tq, "spawn", side_effect=AssertionError("no process in tests")),
            mock.patch.object(tq.team, "activity", side_effect=lambda root, state: dict(self.rows)),
            mock.patch.object(tq.team, "preview", side_effect=self.preview),
            mock.patch.object(tq.team, "launch", side_effect=self.launch),
            mock.patch.object(tq.team_policy, "status", return_value={"enabled": True, "routes": {"codex": "m"}}),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.fail_launch = 0

    def preview(self, root, request):
        state, _ = self.store.transact()
        jobs, skipped = [], {}
        for key in request["tasks"]:
            if key in self.rows:
                skipped[key] = "Review existing session"
            elif any(state["tasks"][d]["status"] != "completed" for d in state["tasks"][key]["dependencies"]):
                skipped[key] = "Task is claimed, settled or waiting on dependencies"
            else:
                jobs.append({"task": key, "id": "sess-" + key})
        self.jobs = jobs
        return {"jobs": jobs, "skipped": skipped, "digest": "d"}

    def launch(self, root, request, digest, automatic=False):
        self.assertTrue(automatic)
        if self.fail_launch:
            self.fail_launch -= 1
            raise RuntimeError("boom with secret brief text")
        self.launches.append(sorted(job["task"] for job in self.jobs))
        for job in self.jobs:
            self.rows[job["task"]] = {"session": job["id"], "turn": "queued"}

    def items(self):
        return {i["id"]: i for i in tq.snapshot(self.root)["items"]}

    def test_enqueue_dedupes_and_status_hides_briefs(self):
        first = tq.enqueue(self.root, {"tasks": {"a": "SECRET one", "b": "SECRET two"}})
        self.assertEqual(first["queued"], ["a", "b"])
        again = tq.enqueue(self.root, {"tasks": {"a": "SECRET one", "b": "different"}})
        self.assertEqual((again["duplicate"], again["conflict"], again["queued"]), (["a"], ["b"], []))
        self.assertNotIn("SECRET", json.dumps(tq.status(self.root)))
        with self.assertRaises(ProjectError):
            tq.enqueue(self.root, {"tasks": {"missing": "x"}})
        with self.assertRaises(ProjectError):
            tq.enqueue(self.root, {"tasks": {"a": "x"}, "roles": {"a": "bogus"}})

    def test_fifo_dispatch_independent_work_and_completion(self):
        tq.enqueue(self.root, {"tasks": {"a": "one", "b": "two", "c": "three"}})
        result = tq.tick(self.root)
        self.assertEqual(self.launches, [["a", "b"]])  # preview decides what is safe; c waits on a
        self.assertEqual(result["launched"], 2)
        items = self.items()
        self.assertEqual([items[k]["state"] for k in "abc"], ["dispatched", "dispatched", "queued"])
        self.assertTrue(items["c"]["note"])
        self.rows["a"]["turn"] = "completed"
        self.rows["b"]["turn"] = "failed"
        tq.tick(self.root)
        items = self.items()
        self.assertEqual([items[k]["state"] for k in "ab"], ["completed", "failed"])
        self.assertEqual(len(self.launches), 1)  # nothing is launched twice

    def test_dependent_waits_then_retries_after_dependency_completes(self):
        tq.enqueue(self.root, {"tasks": {"c": "dependent"}})
        tq.tick(self.root)
        self.assertEqual((self.launches, self.items()["c"]["state"]), ([], "queued"))
        self.store.transact(lambda _: ("agent.registered", {"id": "w", "capabilities": []}))
        self.store.transact(lambda _: ("task.assigned", {"task": "a", "agent": "w"}))
        claim = self.store.transact()[0]["tasks"]["a"]["assignment"]["claim"]
        self.store.transact(lambda _: ("task.evidence", {"task": "a", "claim": claim, "path": "src/a"}))
        self.store.transact(lambda _: ("task.completed", {"task": "a", "claim": claim}))
        tq.tick(self.root)
        self.assertEqual(self.items()["c"]["state"], "dispatched")

    def test_restart_does_not_double_dispatch(self):
        tq.enqueue(self.root, {"tasks": {"a": "one", "b": "two"}})
        with tq.locked(self.root) as queue:  # crash after write-ahead mark, session exists for a only
            for item in queue["items"]:
                item["state"] = "dispatching"
        self.rows["a"] = {"session": "sess-a", "turn": "dispatching"}
        tq.tick(self.root)
        items = self.items()
        self.assertEqual(items["a"]["state"], "dispatched")
        self.assertEqual(self.launches, [["b"]])
        self.assertEqual(items["b"]["state"], "dispatched")

    def test_pause_blocks_dispatch_and_failures_retry_then_fail(self):
        tq.enqueue(self.root, {"tasks": {"a": "one"}})
        tq.pause(self.root, True)
        self.assertEqual(tq.tick(self.root)["launched"], 0)
        self.assertEqual(self.launches, [])
        tq.pause(self.root, False)
        self.fail_launch = 9
        for _ in range(tq.MAX_ATTEMPTS):
            tq.tick(self.root)
        item = self.items()["a"]
        self.assertEqual(item["state"], "failed")
        self.assertNotIn("secret", json.dumps(tq.status(self.root)))
        tq.enqueue(self.root, {"tasks": {"a": "one"}})  # same digest requeues a failed item
        self.assertEqual(self.items()["a"]["state"], "queued")

    def test_unauthorized_never_launches(self):
        tq.team_policy.status.return_value = {"enabled": False}
        tq.enqueue(self.root, {"tasks": {"a": "one"}})
        tq.tick(self.root)
        self.assertEqual(self.launches, [])
        self.assertEqual(tq.snapshot(self.root)["error"], "unauthorized")

    def test_steer_queued_replaces_in_place(self):
        tq.enqueue(self.root, {"tasks": {"a": "old", "b": "other"}})
        result = tq.steer(self.root, "a", "new")
        self.assertEqual((result["action"], result["delivered"]), ("replaced_queued", False))
        items = self.items()
        self.assertEqual((items["a"]["brief"], items["a"]["seq"]), ("new", 1))
        self.assertEqual(tq.steer(self.root, "a", "new")["action"], "unchanged")

    def test_steer_dispatched_queues_scoped_followup_and_coalesces(self):
        tq.enqueue(self.root, {"tasks": {"a": "old"}})
        tq.tick(self.root)
        result = tq.steer(self.root, "a", "more")
        self.assertEqual((result["action"], result["delivered"], result["followup"]), ("followup_queued", False, "a-s1"))
        state, _ = self.store.transact()
        self.assertEqual(state["tasks"]["a-s1"]["scopes"], ["src/a"])
        self.assertEqual(state["tasks"]["a"]["status"], "pending")  # original untouched
        items = self.items()
        self.assertEqual((items["a"]["state"], items["a-s1"]["state"], items["a-s1"]["follows"]),
                         ("dispatched", "queued", "a"))
        self.assertEqual(items["a"]["steers"][0]["status"], "followup_queued")
        again = tq.steer(self.root, "a", "even more")  # coalesces into the still-queued follow-up
        self.assertEqual((again["action"], again["task"]), ("replaced_queued", "a-s1"))
        self.rows["a"]["turn"] = "completed"
        done = tq.steer(self.root, "a-s1", "late")  # follow-up still queued -> replaced
        self.assertEqual(done["task"], "a-s1")
        self.assertEqual(self.items()["a"]["brief"], "old")
        with self.assertRaises(ProjectError):
            tq.steer(self.root, "b", "not queued")

    def test_drain_exits_when_empty_and_idle(self):
        tq.enqueue(self.root, {"tasks": {"c": "waits"}})
        clock = iter(range(0, 10000, 400)).__next__
        self.assertEqual(tq.drain(self.root, sleep=lambda _: None, clock=clock), "idle")
        tq.enqueue(self.root, {"tasks": {"b": "x"}})
        self.rows["b"] = {"session": "sess-b", "turn": "completed"}
        tq.pause(self.root, True)
        self.assertEqual(tq.drain(self.root, sleep=lambda _: None), "paused")

    def test_cli_start_now_wakes_without_spawning(self):
        args = Namespace(root=self.root, queue_status=False, queue_pause=False, queue_resume=False,
                         steer=None, start_now=True, enqueue=False)
        with mock.patch.object(tq, "read_json", return_value={"tasks": {"a": "one"}}), \
                mock.patch.object(tq, "ensure_consumer", return_value="started") as ensure, \
                mock.patch.object(sys, "platform", "darwin"):
            result = tq.run(args)
        self.assertEqual((result["queued"], result["consumer"]), (["a"], "started"))
        ensure.assert_called_once()
        enqueue_only = Namespace(**{**vars(args), "start_now": False, "enqueue": True})
        with mock.patch.object(tq, "read_json", return_value={"tasks": {"b": "two"}}):
            self.assertNotIn("consumer", tq.run(enqueue_only))  # feeds a running consumer; never spawns

    def test_child_main_exits_after_idle_even_while_work_is_queued(self):
        tq.enqueue(self.root, {"tasks": {"c": "waits"}})
        calls = []
        with mock.patch.object(tq, "drain", side_effect=lambda *a, **k: calls.append(1) or "idle"):
            self.assertEqual(tq.child_main(self.root), 0)
        self.assertEqual(len(calls), 1)  # no restart loop although c is still actionable

    def test_completion_wakes_only_explicitly_started_work(self):
        tq.enqueue(self.root, {"tasks": {"c": "waits"}})  # staged
        with mock.patch.object(tq, "ensure_consumer", return_value="started") as ensure:
            self.assertEqual(tq.notify_completed(self.root), "skipped")
            ensure.assert_not_called()
            tq.set_armed(self.root, True)
            tq.pause(self.root, True)
            self.assertEqual(tq.notify_completed(self.root), "skipped")  # paused stays dormant
            tq.pause(self.root, False)
            self.assertEqual(tq.notify_completed(self.root), "started")
            ensure.assert_called_once()

    def test_cli_arming_rules(self):
        base = dict(root=self.root, queue_status=False, queue_pause=False, queue_resume=False,
                    steer=None, start_now=False, enqueue=True)
        with mock.patch.object(tq, "read_json", return_value={"tasks": {"c": "x"}}):
            tq.run(Namespace(**base))
        self.assertFalse(tq.snapshot(self.root)["armed"])
        with mock.patch.object(tq, "read_json", return_value={"tasks": {"b": "x"}}), \
                mock.patch.object(tq, "ensure_consumer", return_value="started"), \
                mock.patch.object(sys, "platform", "darwin"):
            tq.run(Namespace(**{**base, "start_now": True}))
        self.assertTrue(tq.snapshot(self.root)["armed"])
        with mock.patch.object(tq, "read_json", return_value={"tasks": {"a": "y"}}):
            tq.run(Namespace(**base))  # staged while no consumer runs: disarmed again
        self.assertFalse(tq.snapshot(self.root)["armed"])
        tq.run(Namespace(**{**base, "queue_pause": True, "enqueue": False}))
        with mock.patch.object(tq, "ensure_consumer", return_value="started"):
            tq.run(Namespace(**{**base, "queue_resume": True, "enqueue": False}))
        self.assertTrue(tq.snapshot(self.root)["armed"])

    def test_ensure_consumer_respects_running_lock(self):
        with mock.patch.object(tq, "running", return_value=True):
            self.assertEqual(tq.ensure_consumer(self.root), "already_active")


if __name__ == "__main__":
    unittest.main()
