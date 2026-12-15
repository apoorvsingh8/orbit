"""Verify activity projection without sending model turns or reading content."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from workstreams.OS05.thread_activity import (
    StdioActivityReader, _last_turn, _thread_activity,
)


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE_AT = 1767225600
OBSERVED_AT = "2026-12-15T20:12:00Z"
THREAD = "thread-activity-fixture"
OTHER = "thread-activity-other"
SERVER = r'''
import json, os, sys
assert "CODEX_HOME" not in os.environ
assert "OPENAI_API_KEY" not in os.environ
sequence = 0
for line in sys.stdin:
    message = json.loads(line)
    method = message["method"]
    params = message.get("params", {})
    if method == "initialize":
        sequence += 1
        result = {}
    elif method == "initialized":
        continue
    elif method == "thread/read":
        assert params == {"threadId": params["threadId"], "includeTurns": False}
        assert params["threadId"] in {"thread-activity-fixture", "thread-activity-other"}
        identifier = params["threadId"]
        if identifier.endswith("other"):
            print(json.dumps({"id": message["id"], "error": {"code": -32602}}), flush=True)
            continue
        result = {"thread": {"id": identifier, "updatedAt": 1767225600,
                             "status": {"type": "notLoaded"}, "preview": "must never leave the adapter"}}
    elif method == "thread/turns/list":
        assert params == {"threadId": "thread-activity-fixture", "limit": 1,
                          "sortDirection": "desc", "itemsView": "notLoaded"}
        result = {"data": [{"itemsView": "notLoaded", "items": [], "startedAt": 1767225500,
                            "status": "inProgress", "rootTurnId": "discard",
                            "error": {"message": "discard"}, "completedAt": None}]}
    else:
        raise AssertionError("unapproved RPC")
    print(json.dumps({"id": message["id"], "result": result}), flush=True)
'''


class HostActivityTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="activity-test-", dir=HERE)
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory / "workspace"
        self.executable = self.directory / "codex-fixture"
        self.executable.write_text(f"#!{sys.executable}\n" + SERVER, encoding="utf-8")
        self.executable.chmod(0o700)
        self.cli("init", "activity-fixture")

    def cli(self, *args):
        subprocess.run([sys.executable, "-B", "-m", "project_os", "--root", str(self.root), *args],
                       cwd=ROOT, check=True, capture_output=True)

    def register(self, second=False):
        self.cli("agent", "register", "fixture-agent", "--session-ref", THREAD)
        if second:
            self.cli("agent", "register", "other-agent", "--session-ref", OTHER)

    def test_persistent_updates_read_freshness_without_advancing_source_time(self):
        self.register(second=True)
        with StdioActivityReader(self.executable) as reader:
            first = reader.collect(self.root)
            child = reader.process
            next_read = reader.collect(self.root)
            self.assertIs(reader.process, child)
        self.assertIsNotNone(child.poll())
        self.assertEqual(first["poll_outcome"], "partial")
        self.assertEqual(first["unavailable"], 1)
        self.assertEqual([row["thread_id"] for row in first["samples"]], [THREAD])
        old, new = first["samples"][0], next_read["samples"][0]
        self.assertEqual(old["updated_at"], new["updated_at"])
        self.assertLess(old["observed_at"], new["observed_at"])
        self.assertEqual(new["last_turn"]["status"], "inProgress")
        self.assertNotIn("status", new)
        self.assertNotIn("must never", repr(next_read))
        self.assertNotIn("discard", repr(next_read))

    def test_uncertain_source_time_does_not_become_observation_time(self):
        for timestamp in (True, None, SOURCE_AT * 1000, -1, 9_999_999_999):
            reply = {"result": {"thread": {"id": THREAD, "updatedAt": timestamp}}}
            with self.subTest(timestamp=timestamp):
                self.assertIsNone(_thread_activity(reply, OBSERVED_AT, THREAD))
        reply = {"result": {"thread": {"id": OTHER, "updatedAt": SOURCE_AT}}}
        self.assertIsNone(_thread_activity(reply, OBSERVED_AT, THREAD))

    def test_turn_projection_rejects_content_or_unsupported_view(self):
        turn = {"status": "completed", "startedAt": SOURCE_AT, "completedAt": SOURCE_AT,
                "items": [], "itemsView": "notLoaded", "error": "never export"}
        reply = {"result": {"data": [turn]}}
        self.assertEqual(set(_last_turn(reply, OBSERVED_AT)),
                         {"status", "started_at", "completed_at", "observed_at"})
        turn["items"] = [{"text": "private"}]
        self.assertIsNone(_last_turn(reply, OBSERVED_AT))
        turn.update(items=[], itemsView="summary")
        self.assertIsNone(_last_turn(reply, OBSERVED_AT))

    def test_no_targets_avoids_child_and_unavailable_preserves_missing_samples(self):
        missing = self.directory / "nonexistent"
        with StdioActivityReader(missing) as reader:
            self.assertEqual(reader.collect(self.root)["poll_outcome"], "no_targets")
            self.assertIsNone(reader.process)
            self.register()
            self.assertEqual(reader.collect(self.root)["poll_outcome"], "unavailable")
            self.assertIsNone(reader.process)

    def test_disconnected_process_is_replaced_on_next_cycle(self):
        self.register()
        with StdioActivityReader(self.executable) as reader:
            self.assertEqual(reader.collect(self.root)["poll_outcome"], "current")
            prior = reader.process
            prior.kill()
            prior.wait()
            self.assertEqual(reader.collect(self.root)["poll_outcome"], "current")
            self.assertIsNot(reader.process, prior)

    def test_caller_scope_intersects_registry_before_any_request(self):
        self.register(second=True)
        with StdioActivityReader(self.executable) as reader:
            result = reader.collect(self.root, [THREAD, "unregistered-synthetic"])
            self.assertEqual(result["poll_outcome"], "current")
            self.assertEqual(result["registered"], 1)
            self.assertEqual([sample["thread_id"] for sample in result["samples"]], [THREAD])
