"""Verify Codex observations can update an already initialized dashboard model."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from project_os.coordination import observe
from project_os.dashboard import registry, status


class DashboardTests(unittest.TestCase):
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
