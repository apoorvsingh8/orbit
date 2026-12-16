"""Exercise v1.8 routing through the existing project-scoped command router."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import commands, console_events
from project_os.projects import ProjectRegistry
from project_os.store import Store


class WorkspaceRoutingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "original"
        self.neighbor = self.root.parent / "enrolled"
        for path in (self.root, self.neighbor):
            path.mkdir()
            Store(path).transact(
                lambda _: ("project.created", {"id": path.name, "mode": "init"}), creating=True,
            )
        ProjectRegistry(self.root).enroll(self.neighbor.name, self.neighbor)

    def test_console_and_command_lists_are_current_scoped_reads(self):
        cursors = {}
        for root in (self.root, self.neighbor):
            store, project = commands.workspace(root)
            cursors[root] = console_events.read_events(store, project)[0][1]["cursor"]

        with patch("project_os.provider_usage.probe_subscriptions",
                   side_effect=AssertionError("A read attempted to probe an account")):
            for selected, expected in ((None, self.root), (self.neighbor.name, self.neighbor)):
                with self.subTest(project=expected.name):
                    snapshot = commands.console(self.root, selected)
                    payload = {"_project": selected} if selected is not None else {}
                    self.assertEqual(snapshot["project_id"], expected.name)
                    self.assertIn("orchestrator", snapshot)
                    for namespace in ("workspace", "subscriptions"):
                        status, reply = commands.dispatch(self.root, {
                            "action": f"{namespace}.list", "request_id": "same-live-read", "payload": payload,
                        })
                        self.assertEqual(status, 200, reply)
                        self.assertEqual(reply["project_id"], expected.name)
                        self.assertIn("items", snapshot[namespace])
                        self.assertEqual(snapshot[namespace]["items"], reply["result"]["items"])

        for root, cursor in cursors.items():
            store, project = commands.workspace(root)
            self.assertFalse((store.directory / "commands").exists())
            self.assertEqual(console_events.read_events(store, project, cursor), [])

    def test_live_detailed_reads_validate_scope_without_opening_a_journal(self):
        actions = {
            "workspace.show": {"id": "missing-thread"},
            "subscriptions.history": {"provider": "unknown-provider", "account": "missing-account"},
            "subscriptions.route": {"candidates": []},
        }
        for action, payload in actions.items():
            with self.subTest(action=action):
                status, reply = commands.dispatch(self.root, {
                    "action": action, "request_id": "unknown-read", "payload": payload,
                })
                self.assertIn(status, {404, 422}, reply)
        self.assertFalse((Store(self.root).directory / "commands").exists())
