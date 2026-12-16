"""Synthetic end-to-end check of native team selection, supervision and approvals."""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from project_os import governance, sessions, team
from project_os.store import Store
from workstreams.OS04.test_sessions import RecordedNative


class TeamTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "demo"}), creating=True)
        self.add("a", "src/a")
        self.add("b", "src/b")
        self.request = {"tasks": {"a": "Review a", "b": "Review b"},
                        "routes": {"claude": "claude-sonnet-5-5", "codex": "gpt-6.2-sol"}}
        team.initialize(self.root, True)

    def add(self, key, path, *deps):
        self.store.transact(lambda _: ("task.added", {"id": key, "title": key, "dependencies": list(deps),
                                                       "scopes": [path], "capabilities": []}))

    def preview(self):
        return team.preview(self.root, self.request)

    def test_independent_work_only(self):
        self.add("c", "src/A/child")
        self.add("d", "other", "b")
        self.request["tasks"].update(c="Conflict", d="Blocked")
        plan = self.preview()
        self.assertEqual(set(plan["skipped"]), {"c", "d"})
        self.assertTrue(plan["parallel"])
        self.assertEqual(len(self.store.replay()[1]["agents"]), 0)
        self.assertFalse(governance._read(self.root)["grants"])
        with self.assertRaises(ValueError):
            team.initialize(self.root, False)

    def test_no_unreviewed_change(self):
        plan = self.preview()
        self.request["tasks"]["a"] += " changed"
        with self.assertRaises(ValueError):
            team.launch(self.root, self.request, plan["digest"])
        self.assertFalse(self.store.replay()[1]["agents"])
        self.assertFalse(governance._read(self.root)["grants"])

    @patch("project_os.team_policy.host_slots", return_value=8)
    def test_single_provider_dynamic(self, slots):
        self.request["routes"].pop("codex")
        for k in "cde":
            self.add(k, k)
            self.request["tasks"][k] = k
        plan = self.preview()
        self.assertEqual(len(plan["jobs"]), 5)
        self.assertEqual({j["provider"] for j in plan["jobs"]}, {"claude-subscription"})
        self.assertEqual(plan["skipped"], {})

    def test_preview_respects_remaining_capacity(self):
        governance.handle(self.root, "governance.policy", {"mode": "approved", "tools": ["session-turn"],
                            "limits": team.ESTIMATE, "max_dispatches": 1})
        self.assertEqual(len(self.preview()["jobs"]), 1)
        self.assertFalse(governance._read(self.root)["grants"])

    def test_concurrent_then_reconnect(self):
        barrier = threading.Barrier(2, timeout=5)
        workers = []
        class Peer(RecordedNative):
            def turn(self, prompt, **kwargs):
                barrier.wait()
                return super().turn(prompt, **kwargs)

        @contextmanager
        def factory(root, path, row):
            yield Peer(row["provider"])

        def start(root, identity):
            worker = threading.Thread(target=sessions.supervise, args=(root, identity),
                                      kwargs={"native_factory": factory, "idle_seconds": .1})
            worker.start()
            workers.append(worker)

        digest = self.preview()["digest"]
        with patch.object(sessions, "_launch", start):
            batch = team.launch(self.root, self.request, digest)
            with self.assertRaises(ValueError):
                team.launch(self.root, self.request, digest)
            result = team.watch(self.root, batch["sessions"], True, timeout=8)
        for worker in workers:
            worker.join(3)
        self.assertTrue(result["completed"])
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual({r["task_id"] for r in sessions.handle(self.root, "sessions.list", {})["items"]}, {"a", "b"})
        self.assertEqual(len(team.activity(self.root, self.store.replay()[1])), 2)
        self.assertFalse(self.preview()["jobs"])
        self.assertNotIn("candidates", team.watch(self.root, batch["sessions"]))
        self.assertTrue(all(t["status"] == "pending" for t in self.store.replay()[1]["tasks"].values()))

    def test_permission_and_waves(self):
        from project_os import plan_settings, team_policy
        import os
        with patch.dict(os.environ, {"HOME": str(self.root)}), patch.object(team_policy, "host_slots", return_value=1):
            routes = self.request["routes"]
            plan_settings.save(self.root, plans=list(routes))
            self.assertFalse(team_policy.status(self.root)["enabled"])
            team_policy.authorize(self.root, routes, team_policy.DEFAULT_TURNS)
            self.assertTrue(team_policy.status(self.root)["enabled"])
            launched = {}

            def start(root, request, digest, automatic):
                jobs = team.preview(root, request)["jobs"]
                self.assertTrue(automatic)
                self.assertEqual(len(jobs), 1)
                launched[jobs[0]["task"]] = {"turn": "completed"}
                return {"sessions": [jobs[0]["id"]]}

            with patch.object(team, "activity", return_value=launched), patch.object(team, "launch", start), patch.object(
                    team, "watch", return_value={"completed": True}):
                result = team.automatic(self.root, {"tasks": {"a": "Research alternatives", "b": "Build an API"}})
                self.assertEqual([b["assignments"][0]["role"] for b in result["batches"]], ["research", "build"])
                self.assertFalse(result["deferred"])
            plan_settings.save(self.root, plans=["codex"])
            self.assertFalse(team_policy.status(self.root)["enabled"])
            team_policy.disable(self.root)
            plan_settings.save(self.root, plans=list(routes))
            self.assertFalse(team_policy.status(self.root)["enabled"])

    def test_chat_references_are_scoped_and_idempotent(self):
        import json
        ref = "synthetic-host-ref"
        first = sessions.track_chat(self.root, "codex", ref)
        self.assertEqual(first["id"], sessions.track_chat(self.root, "codex", ref)["id"])
        self.assertNotEqual(first["id"], sessions.track_chat(self.root, "claude", ref)["id"])
        result = sessions.handle(self.root, "sessions.list", {})
        self.assertEqual(len(result["items"]), 2)
        self.assertNotIn(ref, json.dumps(result))
        self.assertFalse(any(item["managed"] for item in result["items"]))
        with self.assertRaises(ValueError):
            sessions.track_chat(self.root, "unknown", ref)
