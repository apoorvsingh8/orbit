import contextlib
import unittest
from unittest import mock

from project_os import team_queue as tq


def make_queue(*items):
    queue = tq._empty()
    for task, brief, kwargs in items:
        tq._item(queue, task, brief, None, kwargs.get("root", task), kwargs.get("follows"))
    return queue


class Harness:
    def __init__(self, queue):
        self.queue = queue

    @contextlib.contextmanager
    def locked(self, _root):
        yield self.queue


def task_state(*ids):
    return {"tasks": {i: {"status": "pending"} for i in ids}}


def plan_for(*ids):
    return {"jobs": [{"task": i, "id": "s-" + i} for i in ids], "skipped": {}, "digest": "d"}


class SteerRaceTests(unittest.TestCase):
    def run_launch(self, queue, pending, held=None, preview=None, between=None):
        harness = Harness(queue)
        launch = mock.Mock()

        def fake_preview(root, request):
            result = preview(request)
            if between:
                between()
            return result

        with mock.patch.object(tq, "locked", harness.locked), \
                mock.patch.object(tq.team_policy, "status", return_value={"enabled": True, "routes": {"codex": "m"}}), \
                mock.patch.object(tq.team, "preview", side_effect=fake_preview), \
                mock.patch.object(tq.team, "launch", launch):
            count = tq._launch("root", task_state(*[i["id"] for i in pending]), pending, held)
        return count, launch

    def test_steer_after_preview_prevents_stale_dispatch(self):
        queue = make_queue(("a", "old", {}))
        pending = [dict(queue["items"][0])]

        def steer():
            item = queue["items"][0]
            item.update(brief="new", digest=tq.digest("new", None))

        count, launch = self.run_launch(queue, pending, preview=lambda r: plan_for("a"), between=steer)
        self.assertEqual(count, 0)
        launch.assert_not_called()
        self.assertEqual(queue["items"][0]["state"], "queued")

    def test_pause_after_preview_prevents_dispatch(self):
        queue = make_queue(("a", "x", {}))
        pending = [dict(queue["items"][0])]
        count, launch = self.run_launch(queue, pending, preview=lambda r: plan_for("a"),
                                        between=lambda: queue.update(paused=True))
        self.assertEqual(count, 0)
        launch.assert_not_called()

    def test_unchanged_claim_launches(self):
        queue = make_queue(("a", "x", {}))
        pending = [dict(queue["items"][0])]
        count, launch = self.run_launch(queue, pending, preview=lambda r: plan_for("a"))
        self.assertEqual(count, 1)
        launch.assert_called_once()
        self.assertEqual(queue["items"][0]["state"], "dispatched")

    def test_held_followup_is_not_previewed(self):
        queue = make_queue(("a", "x", {}), ("a-s1", "y", {"root": "a", "follows": "a"}))
        pending = [dict(queue["items"][1])]
        seen = []
        count, launch = self.run_launch(queue, pending, held={"a-s1": "Waiting for a to finish"},
                                        preview=lambda r: seen.append(r))
        self.assertEqual(count, 0)
        self.assertEqual(seen, [])
        launch.assert_not_called()

    def test_blocked_head_does_not_starve_later_windows(self):
        ids = [f"t{i:03d}" for i in range(70)]
        queue = make_queue(*[(i, "x", {}) for i in ids])
        pending = [dict(i) for i in queue["items"]]

        def preview(request):
            if "t000" in request["tasks"]:
                return {"jobs": [], "skipped": {k: "Overlapping scope" for k in request["tasks"]}, "digest": "d"}
            return plan_for("t064")

        count, launch = self.run_launch(queue, pending, preview=preview)
        self.assertEqual(count, 1)
        self.assertEqual(find(queue, "t064")["state"], "dispatched")
        self.assertEqual(find(queue, "t000")["note"], "Overlapping scope")


def find(queue, task):
    return tq.find(queue, task)


if __name__ == "__main__":
    unittest.main()
