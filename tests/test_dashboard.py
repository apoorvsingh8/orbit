"""Verify independent Codex and Claude observations in the dashboard model."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from project_os.coordination import observe
from project_os.claude_events import CACHE, record
from project_os.dashboard import registry, status
from project_os.store import Store


class DashboardTests(unittest.TestCase):
    def test_claude_hook_projection_keeps_codex_status_independent(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            root = Path(directory)
            store = Store(root)
            store.transact(lambda _: ("project.created", {"id": "demo", "mode": "init"}), creating=True)
            store.transact(lambda _: ("agent.registered", {"id": "worker", "capabilities": [],
                                                           "provider": "claude", "session_ref": "fixture-session"}))
            self.assertTrue(record(root, {"session_id": "fixture-session", "cwd": str(root),
                                          "hook_event_name": "Stop", "transcript_path": "private fixture"}))
            host = status(root)["host_sync"]
            self.assertEqual(host["claude"]["fresh"], 1)
            self.assertEqual(host["claude"]["sessions"][0]["last_event"], "stop_observed")
            self.assertEqual(host["desktop"]["fresh"], 0)
            self.assertNotIn("private fixture", json.dumps(host))
            (root / ".project-os" / "service" / CACHE).write_text("broken JSON", encoding="utf-8")
            after = status(root)["host_sync"]
            self.assertEqual(after["claude"]["state"], "unavailable")
            self.assertEqual(after["desktop"], host["desktop"])

    def test_host_flags_are_visible_and_independent_of_task_state(self):
        with TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            root = Path(directory)
            (root / "registry").mkdir()
            (root / "registry/workstreams.yaml").write_text(json.dumps({"workstreams": [
                {"id": "OS08", "status": "active", "thread_ref": "known", "questions": []},
            ]}))
            self.assertIsNone(status(root)["workstreams"][0]["thread_status"])
            flags = ["waitingOnUserInput", "waitingOnApproval", "futureFlag"]
            observe(root, {"polls": [{"thread": {"id": "known", "status": {
                "type": "active", "activeFlags": flags,
            }}}]}, registry(root))
            snapshot = status(root)
            row = snapshot["workstreams"][0]
            self.assertEqual(row["thread_status"], "active")
            self.assertEqual(row["thread_flags"], flags)
            self.assertTrue(row["thread_needs_attention"])
            self.assertTrue(any("futureFlag" in question for question in row["questions"]))
            self.assertEqual(snapshot["tasks"], [])
            observe(root, {"threads": [{"id": "known", "status": "idle"}]}, registry(root))
            row = status(root)["workstreams"][0]
            self.assertEqual(row["thread_status"], "idle")
            self.assertFalse(row["thread_needs_attention"])
            self.assertEqual(row["questions"], [])
