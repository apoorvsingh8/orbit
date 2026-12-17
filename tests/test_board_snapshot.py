"""Dashboard task rows: optional ledger fields, team queue metadata, isolation and refresh events."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from project_os import backlog, commands, console_events, dashboard, team
from project_os.store import Store


class BoardSnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()

    def project(self, name, **tasks):
        root = self.home / name
        root.mkdir()
        store = Store(root)
        store.transact(lambda _: ("project.created", {"id": name, "mode": "init"}), creating=True)
        for key, extra in tasks.items():
            store.transact(lambda _, key=key, extra=extra: (
                "task.added", {"id": key, "title": key, "dependencies": [], "scopes": [], "capabilities": [], **extra}))
        return root, store

    def queue(self, store, queue):
        folder = store.directory / "team-queue"
        folder.mkdir(exist_ok=True)
        (folder / "queue.json").write_text(json.dumps(queue), encoding="utf-8")

    def rows(self, root):
        return {row["id"]: row for row in dashboard.status(root, federation=False)["tasks"]}

    def test_optional_fields_and_queue_metadata(self):
        root, store = self.project(
            "alpha", t1={"milestone": "m1", "role": "implementer", "acceptance": ["tests pass", "x" * 500]},
            t2={"milestone": "x" * 121, "role": 7}, t3={})
        self.queue(store, {"paused": True, "items": [
            {"id": "t1", "state": "dispatched", "session": "sess-1", "brief": "SECRET BRIEF", "note": "SECRET NOTE"},
            {"id": "t2", "state": "queued", "session": "../bad"},
            {"id": "t3", "state": "bogus"}]})
        rows = self.rows(root)
        self.assertEqual((rows["t1"]["milestone"], rows["t1"]["role"], rows["t1"]["acceptance"]),
                         ("m1", "implementer", ["tests pass"]))
        self.assertEqual((rows["t1"]["queue_state"], rows["t1"]["queue_paused"], rows["t1"]["queue_session"]),
                         ("dispatched", True, "sess-1"))
        self.assertEqual(rows["t2"]["queue_state"], "queued")
        for key in ("milestone", "role", "queue_session", "acceptance"):
            self.assertNotIn(key, rows["t2"])
        for key in ("milestone", "role", "acceptance", "queue_state", "queue_paused", "queue_session"):
            self.assertNotIn(key, rows["t3"])
        self.assertNotIn("SECRET", json.dumps(rows))

    def test_selected_route_requires_matching_native_worker_and_task(self):
        root, store = self.project("routing", build={}, other={})
        session = team.session_id("build")
        self.queue(store, {"items": [
            {"id": task, "state": "dispatched", "session": session, "model": "SECRET"}
            for task in ("build", "other")]})
        path = store.directory / "service" / "sessions" / session / "state.json"
        path.parent.mkdir(parents=True)
        record = {"id": session, "worker": session, "source": "native_worker", "provider": "codex-subscription",
                  "model": "gpt-test-1", "reference": "SECRET", "turns": [{"instruction": "SECRET"}]}
        path.write_text(json.dumps(record))
        rows = self.rows(root)
        self.assertEqual(rows["build"]["queue_provider"], "codex-subscription")
        self.assertEqual(rows["build"]["queue_model"], "gpt-test-1")
        self.assertNotIn("queue_model", rows["other"])
        self.assertNotIn("SECRET", json.dumps(rows))
        for changes in ({"source": "adopted"}, {"worker": "other"}, {"id": "other"},
                        {"provider": "other"}, {"model": "SECRET BRIEF"}, {"model": None}):
            path.write_text(json.dumps({**record, **changes}))
            row = self.rows(root)["build"]
            self.assertNotIn("queue_model", row)
            self.assertNotIn("queue_provider", row)
        path.write_text("{")
        self.assertNotIn("queue_model", self.rows(root)["build"])

    def test_planned_milestone_and_multiline_acceptance_keep_private_briefs_out(self):
        root, _ = self.project("planned")
        acceptance = "Review <sample>\n".ljust(3999, "x") + "!"
        backlog.plan(root, {"tasks": [{"id": "a", "title": "A", "brief": "PRIVATE",
                                        "milestone": "Pilot / phase 2", "acceptance": acceptance}]})
        row = self.rows(root)["a"]
        self.assertEqual(row["milestone"], "Pilot / phase 2")
        self.assertEqual(row["acceptance"], acceptance)
        self.assertNotIn("PRIVATE", json.dumps(row))

    def test_absent_or_corrupt_queue_is_graceful_and_isolated(self):
        first, _ = self.project("first", t1={})
        second, store = self.project("second", t1={})
        self.queue(store, {"paused": False, "items": [{"id": "t1", "state": "completed"}]})
        self.assertNotIn("queue_state", self.rows(first)["t1"])
        self.assertEqual(self.rows(second)["t1"]["queue_state"], "completed")
        self.queue(store, {"items": "nope"})
        self.assertNotIn("queue_state", self.rows(second)["t1"])
        (store.directory / "team-queue" / "queue.json").write_text("{not json", encoding="utf-8")
        self.assertNotIn("queue_state", self.rows(second)["t1"])

    def test_reading_creates_no_files(self):
        root, _ = self.project("quiet", t1={})
        before = sorted(root.rglob("*"))
        self.rows(root)
        self.assertEqual(sorted(root.rglob("*")), before)

    def test_task_stage_events_emit_updates_for_dashboard_refresh(self):
        root, store = self.project("stream", t1={})
        (store.directory / "commands").mkdir(exist_ok=True)
        workspace, project = commands.workspace(root)
        cursor = console_events.read_events(workspace, project)[0][1]["cursor"]
        for stage in ("queued", "dispatched", "completed"):
            console_events.notify(workspace, "task.stage", stage, 200)
        events = console_events.read_events(workspace, project, cursor)
        self.assertEqual([(name, event["action"], event["state"]) for name, event in events],
                         [("update", "task.stage", stage) for stage in ("queued", "dispatched", "completed")])
        self.assertEqual(console_events.read_events(workspace, project, events[-1][1]["cursor"]), [])


if __name__ == "__main__":
    unittest.main()
