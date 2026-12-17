"""Synthetic session labels follow recorded links only, with no worker or host calls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import dashboard, sessions, team, workspace
from project_os.model import utc_now
from project_os.store import Store


class SessionTypes(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "sample"}), creating=True)
        self.store.transact(lambda _: ("task.added", {"id": "t", "role": "build", "title": "Research",
                                                       "dependencies": [], "scopes": [], "capabilities": []}))
        observations = patch.object(sessions, "_observations", return_value={})
        observations.start()
        self.addCleanup(observations.stop)

    def workspace_rows(self):
        return {r["source_id"]: r for r in workspace.handle(self.root, "workspace.list", {"kind": "session"})["items"]}

    def test_tracked_chats_distinct_from_adopted_references(self):
        adopted = sessions.handle(self.root, "sessions.adopt",
                                  {"id": "chat-codex-abc", "provider": "codex-subscription", "reference": "PRIVATE"})
        self.assertNotIn("session_type", adopted)
        self.assertNotIn("session_type", self.workspace_rows()[adopted["id"]])
        reused = sessions.track_chat(self.root, "codex", "PRIVATE")
        self.assertEqual(reused["id"], adopted["id"])
        self.assertEqual(reused["session_type"], "orchestrator")
        tracked = sessions.track_chat(self.root, "claude", "PRIVATE2")
        rows = self.workspace_rows()
        self.assertEqual(set(rows), {reused["id"], tracked["id"]})
        self.assertTrue(all(r["session_type"] == "orchestrator" for r in rows.values()))
        self.assertNotIn("PRIVATE", json.dumps(rows))
        self.assertNotIn("PRIVATE", json.dumps(sessions.handle(self.root, "sessions.list", {})))

    def test_actual_first_role_on_linked_session_and_task(self):
        sid = team.session_id("t")
        path = self.store.directory / "service" / "sessions" / sid / "state.json"
        path.parent.mkdir(parents=True)
        record = {"id": sid, "worker": sid, "source": "native_worker", "provider": "codex-subscription",
                  "model": "gpt-test-1", "status": "running", "updated_at": utc_now(), "heartbeat": utc_now(),
                  "turns": [{"id": "role-test", "status": "completed", "instruction": "PRIVATE"},
                            {"id": "role-build", "status": "dispatching"}]}
        path.write_text(json.dumps(record))
        self.store.transact(lambda _: ("agent.registered", {"id": sid, "provider": "codex",
                            "scopes": ["sessions/" + sid], "capabilities": ["session-worker"], "session_ref": None}))
        direct = dashboard.status(self.root, federation=False)["tasks"][0]
        self.assertEqual((direct["session_type"], direct["queue_session"]), ("test", sid))
        self.assertNotIn("queue_state", direct)
        queue = self.store.directory / "team-queue" / "queue.json"
        queue.parent.mkdir()
        queue.write_text(json.dumps({"items": [{"id": "t", "session": sid, "state": "dispatched",
                                                "role": "design", "brief": "PRIVATE"}]}))
        for action in ("sessions.show", "sessions.status"):
            row = sessions.handle(self.root, action, {"id": sid})
            self.assertEqual((row["session_type"], row["task_id"]), ("test", "t"))
            self.assertNotIn("PRIVATE", json.dumps(row))
        self.assertEqual(self.workspace_rows()[sid]["session_type"], "test")
        board = dashboard.status(self.root, federation=False)
        self.assertEqual(board["tasks"][0]["role"], "build")
        self.assertEqual(board["tasks"][0]["session_type"], "test")
        self.assertEqual(board["team_queue"]["workers"][0]["session_type"], "test")
        self.assertNotIn("PRIVATE", json.dumps(board["tasks"]))
        for change in ({"worker": "other"}, {"turns": [{"id": "role-unknown", "status": "completed"}]},
                       {"turns": [{"id": "test", "status": "completed"}]}):
            path.write_text(json.dumps({**record, **change}))
            self.assertNotIn("session_type", sessions.handle(self.root, "sessions.list", {})["items"][0])
            self.assertNotIn("session_type", dashboard.status(self.root, federation=False)["tasks"][0])
