"""Read-only, sanitized team queue overview. No providers, services or network."""

import json
from pathlib import Path
import tempfile
import unittest

from project_os import dashboard
from project_os.store import Store


def item(task, state, **extra):
    return {"id": task, "seq": 1, "root": task, "brief": "SECRET BRIEF", "role": None, "digest": "d", "state": state,
            "attempts": 0, "session": None, "note": "", "follows": None, "steers": [], **extra}


class QueueOverviewTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.store = Store(self.root)
        self.store.prepare(creating=True)

    def write(self, queue):
        folder = self.store.directory / "team-queue"
        folder.mkdir(exist_ok=True)
        (folder / "queue.json").write_text(json.dumps(queue), encoding="utf-8")

    def test_absent_queue_is_off_and_writes_nothing(self):
        before = sorted(self.root.rglob("*"))
        self.assertEqual(dashboard.queue_status(self.root), {"state": "off"})
        self.assertEqual(sorted(self.root.rglob("*")), before)
        self.assertFalse((self.store.directory / "team-queue").exists())

    def test_counts_sessions_and_no_briefs(self):
        self.write({"paused": True, "error": None, "items": [
            item("a", "queued"),
            item("b", "queued", note="Waiting for scope", follows="a", steers=[{"status": "x"}]),
            item("c", "failed", note="SECRET NOTE"),
            item("d", "dispatched", session="session-d"),
            item("e", "dispatched", session="../bad path"),
            item("f", "completed")]})
        result = dashboard.queue_status(self.root)
        self.assertEqual((result["state"], result["paused"]), ("paused", True))
        self.assertEqual((result["pending"], result["steer"], result["blocked"], result["dispatched"]), (1, 1, 2, 2))
        self.assertEqual(result["workers"], [{"task": "d", "session": "session-d"}])
        text = json.dumps(result)
        self.assertNotIn("SECRET", text)

    def test_corrupt_queue_is_unavailable(self):
        self.write({"items": "nope"})
        self.assertEqual(dashboard.queue_status(self.root), {"state": "unavailable"})


if __name__ == "__main__":
    unittest.main()
