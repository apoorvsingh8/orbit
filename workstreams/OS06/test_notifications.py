"""Notification tests use recording transport and an opt-in loopback receiver."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from project_os import memory, notifications, parallel
from project_os.service import tick
from project_os.service_store import ServiceJournal
from project_os.store import Store


HERE = Path(__file__).resolve().parent
NOW = "2026-01-02T00:00:00Z"
LATER = "2026-01-02T00:00:31Z"


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = TemporaryDirectory(dir=HERE)
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name)
        Store(self.root).transact(lambda _: ("project.created", {"id": "synthetic"}), creating=True)
        self.journal = ServiceJournal(self.root)
        self.journal.prepare()
        self.config_file = self.journal.path / "config.json"

    def configure(self, **extra):
        config = {"enabled": True, "endpoint": "http://127.0.0.1:1/receiver",
                  "start_at": "2026-01-01T00:00:00Z", "kinds": ["execution"], **extra}
        self.config_file.write_text(json.dumps({"schema_version": 1, "notification_delivery": config}),
                                    encoding="utf-8")

    def event(self, at=NOW):
        def save(_):
            return {"schema_version": 1, "project": "synthetic", "id": "example", "digest": "a" * 64,
                    "status": "completed", "workers": 1, "updated_at": at, "jobs": {}, "events": [
                {"status": "completed", "sequence": 1, "at": at, "body": "private result marker"}]}
        parallel.change(self.journal, "example", save)

    def step(self, send, now=NOW):
        return notifications.flush_one(ServiceJournal(self.root), now=now, send=send)

    def test_configure_command_preserves_settings_and_redacts_durable_reply(self):
        from project_os.commands import dispatch

        existing = {"schema_version": 1, "allow_subscription": False,
                    "host_sync": {"interval_seconds": 60}, "future_extension": {"example": 7}}
        self.config_file.write_text(json.dumps(existing), encoding="utf-8")
        url = "https://receiver.example/private-endpoint"
        env = "TEST_WORKSPACE_WEBHOOK"
        enable = {"schema_version": 1, "action": notifications.CONFIGURE, "request_id": "enable",
                  "payload": {"enabled": True, "endpoint": url, "bearer_env": env,
                              "start_at": NOW, "kinds": ["execution"], "timezone": "UTC"}}
        with patch("project_os.notifications.HTTPSConnection", side_effect=AssertionError("configuration sent a webhook")),                 patch("project_os.notifications.ZoneInfo", side_effect=AssertionError("UTC needed IANA data")):
            code, receipt = dispatch(self.root, enable)
            self.assertEqual(code, 200, receipt)
            self.assertEqual(dispatch(self.root, enable), (code, receipt))
            status = notifications.snapshot(self.journal)
            self.assertTrue(status["configurable"])
            self.assertEqual(status["state"], "enabled")
        self.assertNotIn(url, json.dumps(receipt))
        self.assertNotIn(env, json.dumps(receipt))
        command_receipt = (self.root / ".project-os" / "commands" / "enable.json").read_text()
        self.assertNotIn(url, command_receipt)
        self.assertNotIn(env, command_receipt)
        saved = json.loads(self.config_file.read_text())
        self.assertEqual(saved.pop("notification_delivery"), enable["payload"])
        self.assertEqual(saved, existing)

        disable = {**enable, "request_id": "disable", "payload": {"enabled": False}}
        code, receipt = dispatch(self.root, disable)
        self.assertEqual(code, 200, receipt)
        self.assertEqual(receipt["result"]["state"], "disabled")
        self.assertTrue(receipt["result"]["configurable"])
        self.assertEqual(json.loads(self.config_file.read_text()),
                         {**existing, "notification_delivery": {"enabled": False}})

    def test_rejected_configurations_leave_original_bytes_untouched(self):
        from project_os.commands import dispatch

        self.configure()
        original = self.config_file.read_bytes()
        payloads = [
            {"enabled": False, "endpoint": "https://receiver.example/ignored"},
            {"enabled": True, "endpoint": "http://receiver.example/unsafe",
             "start_at": NOW, "kinds": ["execution"]},
            {"enabled": True, "endpoint": "https://receiver.example/unsupported",
             "start_at": NOW, "kinds": ["execution"], "timezone": "No/Zone"},
            {"enabled": True, "endpoint": "https://receiver.example/unsupported",
             "start_at": NOW, "kinds": ["execution"], "bearer_env": "literal secret"},
        ]
        for index, payload in enumerate(payloads):
            with self.subTest(index=index):
                code, receipt = dispatch(self.root, {"action": notifications.CONFIGURE,
                                         "request_id": f"reject-{index}", "payload": payload})
                self.assertEqual(code, 422, receipt)
                self.assertEqual(self.config_file.read_bytes(), original)
                self.assertNotIn(payload["endpoint"], json.dumps(receipt))

    def test_configurability_requires_the_installed_action(self):
        without_action = {key: value for key, value in parallel.ACTIONS.items() if key != notifications.CONFIGURE}
        with patch.object(parallel, "ACTIONS", without_action):
            self.assertFalse(notifications.snapshot(self.journal)["configurable"])

    def test_daily_summary_utc_needs_no_tzdata(self):
        with patch("project_os.parallel.ZoneInfo", side_effect=AssertionError("UTC needed IANA data")):
            output = parallel.summary(self.journal, {"date": "2026-01-02", "timezone": "UTC"})
        self.assertEqual(output["timezone"], "UTC")
        self.assertEqual(output["date"], "2026-01-02")

    def test_disabled_redirect_validation_and_explicit_activation(self):
        self.event()
        def forbidden(*_):
            self.fail("disabled or invalid notification sent")
        self.assertEqual(self.step(forbidden)["state"], "disabled")
        for endpoint in ("http://example.invalid/receiver", "https://secret@example.invalid/receiver",
                         "https://example.invalid/receiver?token=secret", "ftp://example.invalid/receiver"):
            self.configure(endpoint=endpoint)
            self.assertEqual(self.step(forbidden)["state"], "configuration_unavailable")
        self.configure(start_at=LATER)
        self.assertEqual(self.step(forbidden)["state"], "enabled")
        self.assertFalse((self.journal.path / notifications.STATE_FILE).exists())

    def test_restart_reuses_exact_delivery_and_acknowledgement_deduplicates(self):
        self.configure()
        self.event()
        calls = []
        def send(_config, key, document):
            calls.append((key, document))
            self.assertNotIn("private result marker", json.dumps(document))
            return len(calls) > 1

        first = self.step(send)
        self.assertEqual((first["pending"], first["delivered"]), (1, 0))
        self.assertEqual(self.step(send)["pending"], 1)
        final = self.step(send, now=LATER)
        self.assertEqual((final["pending"], final["delivered"]), (0, 1))
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(self.step(send, now=LATER)["delivered"], 1)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("receiver", json.dumps(final))

    def test_retries_stop_at_configured_ceiling(self):
        self.configure(max_attempts=1)
        self.event()
        calls = []
        def reject(_config, key, _document):
            calls.append(key)
            return False
        result = self.step(reject)
        self.assertEqual((result["pending"], result["exhausted"]), (0, 1))
        self.assertEqual(self.step(reject, now=LATER)["exhausted"], 1)
        self.assertEqual(len(calls), 1)

    def test_daily_execution_and_decision_snapshot_is_one_per_completed_day(self):
        self.configure(kinds=["daily_summary"])
        at = "2026-01-01T23:30:00Z"
        self.event(at)
        evidence = self.root / "evidence.txt"
        evidence.write_text("Synthetic approval evidence", encoding="utf-8")
        memory.handle(self.root, "memory.add", {
            "id": "decision", "kind": "decision", "text": "private decision text",
            "evidence": ["evidence.txt"]})
        memory.handle(self.root, "memory.approve", {"id": "decision", "expected_revision": 1})
        sent = []
        def append(_configuration, _key, document):
            sent.append(document)
            return True
        result = self.step(append)
        self.assertEqual(result["delivered"], 1)
        body, = sent
        self.assertEqual(body["kind"], "daily_summary")
        self.assertEqual(body["data"]["date"], "2026-01-01")
        self.assertEqual(body["data"]["current_decisions"]["active"], 1)
        self.assertNotIn("private decision text", json.dumps(body))
        self.step(append, now=LATER)
        self.assertEqual(len(sent), 1)

    def test_daily_reports_skip_a_partial_activation_day(self):
        self.configure(kinds=["daily_summary"], start_at="2026-01-01T00:00:01Z")
        sent = []
        def append(_config, _key, document):
            sent.append(document["data"]["date"])
            return True

        self.assertEqual(self.step(append)["delivered"], 0)
        self.assertEqual(self.step(append, now="2026-01-03T00:00:00Z")["delivered"], 1)
        self.assertEqual(sent, ["2026-01-02"])

    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_NOTIFICATION_LOOPBACK") == "1",
                         "opt in to an isolated loopback receiver")
    def test_monitor_tick_sends_only_to_controlled_local_receiver(self):
        received = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, self.headers["Idempotency-Key"], body))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.configure(endpoint=f"http://127.0.0.1:{server.server_port}/controlled")
                self.event()
                with self.journal.runner():
                    report = tick(self.journal, "monitor", 1)
                self.assertEqual(report["notifications"]["delivered"], 1)
                with ServiceJournal(self.root).runner():
                    tick(self.journal, "monitor", 1)
                path, key, document = received[0]
                self.assertEqual(len(received), 1)
                self.assertEqual(path, "/controlled")
                self.assertEqual(key, document["id"])
                self.assertEqual(document["kind"], "execution")
            finally:
                server.shutdown()
                thread.join(timeout=4)


    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_NOTIFICATION_LOOPBACK") == "1",
                         "opt in to an isolated loopback receiver")
    def test_supervised_monitor_delivers_once_while_multiple_ticks_continue(self):
        arrived = Event()
        received = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["Content-Length"])
                received.append(json.loads(self.rfile.read(length))["id"])
                self.send_response(204)
                self.end_headers()
                arrived.set()

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.configure(endpoint=f"http://127.0.0.1:{server.server_port}/unattended")
            self.event()
            command = [sys.executable, "-B", "-m", "project_os", "--root", str(self.root),
                       "service", "run", "--mode", "monitor", "--interval", "1"]
            process = subprocess.Popen(command, cwd=HERE.parent.parent, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(arrived.wait(timeout=8), "background monitor did not deliver")
                from project_os.service import snapshot
                deadline = monotonic() + 5
                ticks = set()
                while len(ticks) < 2 and monotonic() < deadline:
                    status = snapshot(self.root)
                    stamp = status["service"]["last_tick_at"]
                    if stamp and status["notifications"]["delivered"] == 1:
                        ticks.add(stamp)
                    sleep(0.05)
                self.assertEqual(len(ticks), 2)
                self.assertEqual(len(received), 1)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
                server.shutdown()
                thread.join(timeout=4)


if __name__ == "__main__":
    unittest.main()
