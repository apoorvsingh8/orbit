"""Synthetic check that dashboard task snapshots expose per-task completed_at only."""

import unittest

from project_os import dashboard
from project_os.model import apply_event, monitor


def task(identifier):
    return {"id": identifier, "title": identifier, "dependencies": [], "scopes": [identifier],
            "capabilities": []}


class CompletionMetadataTests(unittest.TestCase):
    def test_completed_at_is_isolated_per_task(self):
        state = {"project": None, "tasks": {}, "agents": {}, "releases": {}}
        events = [("project.created", {"id": "p"}, "2026-01-01T00:00:00Z"),
                  ("task.added", task("a"), "2026-01-01T00:00:01Z"),
                  ("task.added", task("b"), "2026-01-01T00:00:02Z"),
                  ("task.added", task("c"), "2026-01-01T00:00:03Z"),
                  ("agent.registered", {"id": "w1", "capabilities": [], "scopes": ["."]}, "2026-01-01T00:00:04Z"),
                  ("agent.registered", {"id": "w2", "capabilities": [], "scopes": ["."]}, "2026-01-01T00:00:04Z"),
                  ("task.assigned", {"task": "a", "agent": "w1"}, "2026-01-01T00:00:05Z"),
                  ("task.assigned", {"task": "b", "agent": "w2"}, "2026-01-01T00:00:06Z")]
        for sequence, (kind, data, at) in enumerate(events, 1):
            apply_event(state, {"kind": kind, "data": data, "at": at, "sequence": sequence})
        for name, path, at in (("a", "a/out.txt", "2026-01-01T01:00:00Z"), ("b", "b/out.txt", "2026-01-01T02:00:00Z")):
            claim = state["tasks"][name]["assignment"]["claim"]
            apply_event(state, {"kind": "task.evidence", "data": {"task": name, "claim": claim, "path": path},
                                "at": at, "sequence": 20})
            if name == "a":  # b stays assigned with evidence: not completed
                apply_event(state, {"kind": "task.completed", "data": {"task": name, "claim": claim},
                                    "at": "2026-01-01T01:30:00Z", "sequence": 21})
        rows = {row["id"]: row for row in
                dashboard.task_snapshots(state, monitor(state, "2026-01-02T00:00:00Z", 900))}
        self.assertEqual(rows["a"]["completed_at"], "2026-01-01T01:30:00Z")
        self.assertNotIn("completed_at", rows["b"])
        self.assertNotIn("completed_at", rows["c"])
        self.assertEqual(rows["a"]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
