import json
import os
import sys
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from project_os import claude_wake as wake


class ClaudeWake(unittest.TestCase):
    def stub(self, owner, key, value):
        patcher = patch.object(owner, key, return_value=value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.stub(Path, "home", self.root)
        self.ref = str(uuid4())
        self.session = wake._session(self.root, self.ref)
        self.session.parent.mkdir(parents=True)
        self.event = {"type": "user", "cwd": str(self.root), "sessionId": self.ref}
        self.session.write_text(json.dumps(self.event) + "\n")
        self.model = "claude-sonnet-5-5"
        self.policy = self.stub(wake.team_policy, "status", {"enabled": True, "routes": {"claude": self.model}})
        self.stub(wake.adapter, "_binary", "/bin/claude")
        self.stub(wake.adapter, "_child_env", {})
        self.stub(wake.adapter, "_isolated_runtime", ["guard", "-p", "profile"])
        self.quota = self.stub(wake.provider_usage, "probe_subscriptions",
                               {"status": "observed", "plan": "pro", "paid_usage_enabled": False,
                                "windows": [{"id": key, "used_percent": 10}
                                            for key in ("current_session", "current_week")]})
        self.inventory = self.stub(wake.adapter, "_metadata", subprocess.CompletedProcess([], 0, stdout=b"[]"))
        self.output = {"type": "result", "subtype": "success", "is_error": False,
                       "modelUsage": {self.model: {}}, "session_id": self.ref, "result": "ADVANCE_GOAL"}
        self.popen = patch("project_os.claude_wake.subprocess.Popen")
        self.addCleanup(self.popen.stop)
        self.spawn = self.popen.start()
        self.process = self.spawn.return_value.__enter__.return_value
        self.process.returncode = 0
        self.process.communicate.side_effect = self.respond

    def respond(self, **kwargs):
        with self.session.open("a") as stream:
            for kind, text in (("user", kwargs["input"].decode()), ("assistant", self.output["result"])):
                event = {"type": kind, "sessionId": self.ref, "message": {"content": [{"type": "text", "text": text}]}}
                stream.write(json.dumps(event) + "\n")
        return json.dumps(self.output).encode(), None

    def send(self):
        return wake.deliver(self.root, self.ref, "private status")

    def test_resume_only_approved_route(self):
        self.assertEqual(self.send(), {"status": "delivered", "action": "advance_goal"})
        args = self.spawn.call_args.args[0]
        for flag, value in [("--resume", self.ref), ("--model", self.model), ("--tools", "")]:
            self.assertEqual(args[args.index(flag) + 1], value)
        for flag in ("--fork-session", "--bg", "--continue", "--no-session-persistence", "private status"):
            self.assertNotIn(flag, args)
        self.assertEqual(self.process.communicate.call_args.kwargs["input"], b"private status")
        self.output["result"] = "Please ADVANCE_GOAL"
        self.assertEqual(self.send(), {"status": "delivered"})

    def test_wrong_target_and_invalid_identifier(self):
        self.assertEqual(wake.deliver(self.root, "../x", "x")["status"], "blocked")
        self.session.write_text(json.dumps(self.event | {"cwd": "/other"}))
        self.assertEqual(self.send()["status"], "blocked")
        self.spawn.assert_not_called()

    def test_live_writer_or_unknown_inventory(self):
        for row in ({"sessionId": self.ref, "status": "idle"}, {"status": "waiting"}):
            self.inventory.return_value.stdout = json.dumps([row]).encode()
            self.assertEqual(self.send()["status"], "busy")
        self.inventory.return_value.stdout = b"malformed"
        self.assertEqual(self.send()["status"], "blocked")
        self.spawn.assert_not_called()

    def test_authorization_and_quota(self):
        for paid in (True, None):
            self.quota.return_value["paid_usage_enabled"] = paid
            self.assertEqual(self.send()["status"], "blocked")
        self.quota.return_value["paid_usage_enabled"] = False
        self.quota.return_value["windows"][0]["used_percent"] = 100
        self.assertEqual(self.send()["status"], "blocked")
        self.policy.return_value = {"enabled": False}
        self.assertEqual(self.send()["status"], "blocked")
        self.spawn.assert_not_called()

    def test_stdout_alone_does_not_count_as_persistence(self):
        self.process.communicate.side_effect = None
        self.process.communicate.return_value = (json.dumps(self.output).encode(), None)
        self.assertEqual(self.send()["status"], "uncertain")
        self.assertIn("history.jsonl", self.spawn.call_args.args[0][2])

    def test_ambiguous_result_never_advances(self):
        for override in ({"session_id": str(uuid4())}, {"modelUsage": {}}, {"is_error": True}):
            with patch.dict(self.output, override):
                self.assertEqual(self.send()["status"], "uncertain")
        self.process.communicate.side_effect = subprocess.TimeoutExpired("redacted", 1)
        with patch.object(wake.adapter, "_stop") as stop:
            self.assertEqual(self.send()["status"], "uncertain")
            stop.assert_called_once()

@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("ORBIT_TEST_WAKE_SANDBOX") == "1",
                     "Explicit macOS sandbox test")
class ClaudeSandbox(unittest.TestCase):
    def test_only_selected_session_may_persist(self):
        with TemporaryDirectory(dir="/private/tmp") as base:
            home = Path(base) / "home"
            scratch = Path(base) / "scratch"
            scratch.mkdir()
            session = home / ".claude/projects/test/test.jsonl"
            session.parent.mkdir(parents=True)
            history = home / ".claude/history.jsonl"
            other = session.with_name("other.jsonl")
            for path in (session, history, other):
                path.write_text("seed")
            code = """
from pathlib import Path
import sys
allowed, history, other = map(Path, sys.argv[1:])
with allowed.open("a") as out:
    out.write("saved")
for path in [history, other]:
    for mode in ["r", "a"]:
        try:
            path.open(mode)
        except PermissionError:
            pass
        else:
            raise AssertionError("unexpected access")
"""
            command = [*wake._runtime(scratch, session), sys.executable, "-IB", "-c", code,
                       str(session), str(history), str(other)]
            subprocess.run(command, cwd=scratch, env={"HOME": str(home)}, check=True, timeout=10)
            self.assertEqual(session.read_text(), "seedsaved")
