"""Test resumable project-local console events with disposable workspaces."""

from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from project_os import commands, console_events, service
from project_os.dashboard import create_server
from project_os.projects import ProjectRegistry
from project_os.service_store import ServiceJournal
from project_os.store import Store


class ConsoleEventTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        self.root, self.other = home / "original", home / "enrolled"
        for path in (self.root, self.other):
            path.mkdir()
            Store(path).transact(
                lambda _: ("project.created", {"id": path.name, "mode": "init"}), creating=True,
            )
        ProjectRegistry(self.root).enroll(self.other.name, self.other)

    def read(self, path, cursor=None):
        store, project = commands.workspace(path)
        return console_events.read_events(store, project, cursor)

    def request(self, serial, project=None):
        payload = {"template": "software"}
        if project:
            payload["_project"] = project
        return {"action": "lifecycle.templates.apply", "request_id": f"template-{serial}", "payload": payload}

    def test_cursors_follow_exact_workspace_and_replay_is_once(self):
        primary = self.read(self.root)[0][1]["cursor"]
        enrolled = self.read(self.other)[0][1]["cursor"]
        self.assertFalse((self.other / ".project-os/commands").exists())
        request = self.request(1, self.other.name)
        result = commands.dispatch(self.root, request)
        self.assertEqual(result[0], 200, result)
        self.assertEqual(commands.dispatch(self.root, request), result)
        self.assertEqual(self.read(self.root, primary), [])
        (name, event), = self.read(self.other, enrolled)
        self.assertEqual((name, event["action"], event["state"], event["status"]),
                         ("update", "lifecycle.templates.apply", "completed", 200))
        self.assertEqual(set(event), {"schema_version", "project_id", "cursor", "action", "state", "status"})
        self.assertEqual(self.read(self.other, event["cursor"]), [])
        self.assertEqual(self.read(self.root, event["cursor"])[0][0], "reset")

    def test_history_window_resets_an_old_cursor(self):
        cursor = self.read(self.root)[0][1]["cursor"]
        with patch.object(console_events, "RETENTION", 2):
            for serial in range(4):
                result = commands.dispatch(self.root, self.request(serial))
                self.assertEqual(result[0], 200, result)
        (name, event), = self.read(self.root, cursor)
        self.assertEqual(name, "reset")
        self.assertEqual(self.read(self.root, event["cursor"]), [])

    def test_service_schedules_orchestration_only_in_execute_mode(self):
        journal = ServiceJournal(self.root)
        journal.prepare()
        with patch("project_os.orchestrator.tick_due", return_value=1) as scheduled:
            service.tick(journal, "monitor", 15)
            scheduled.assert_not_called()
            service.tick(journal, "execute", 15)
            scheduled.assert_called_once_with(self.root)

    def test_loopback_stream_reconnects_and_denies_cross_origin(self):
        with create_server(self.root, 0) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            try:
                path = "/api/events?project=enrolled"
                with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=4)) as client:
                    client.request("GET", path, headers={"Origin": "http://untrusted.example"})
                    with closing(client.getresponse()) as response:
                        self.assertEqual(response.status, 403)
                event = self.stream_event(server.server_port, path)
                self.assertEqual(event["event"], "ready")
                self.assertEqual(json.loads(event["data"])["project_id"], "enrolled")
                status, _ = commands.dispatch(self.root, self.request(2, self.other.name))
                self.assertEqual(status, 200)
                update = self.stream_event(server.server_port, path, {"Last-Event-ID": event["id"]})
                self.assertEqual(update["event"], "update")
                self.assertEqual(json.loads(update["data"])["cursor"], update["id"])
                reset = self.stream_event(server.server_port, "/api/events", {"Last-Event-ID": update["id"]})
                self.assertEqual(reset["event"], "reset")
                self.assertEqual(json.loads(reset["data"])["project_id"], "original")
            finally:
                server.shutdown()
                thread.join(5)

    def stream_event(self, port, path, headers=None):
        with closing(HTTPConnection("127.0.0.1", port, timeout=4)) as client:
            client.request("GET", path, headers=headers or {})
            with closing(client.getresponse()) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Content-Type"), "text/event-stream; charset=utf-8")
                event = {}
                while True:
                    line = response.readline()
                    self.assertTrue(line, "Stream ended before the first event")
                    if line == b"\n" and event:
                        return event
                    if line and not line.startswith(b":") and line != b"\n":
                        name, value = line.decode("utf-8").rstrip("\n").split(": ", 1)
                        event[name] = value
