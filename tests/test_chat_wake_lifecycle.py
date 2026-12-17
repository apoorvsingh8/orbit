"""Host-scheduled CLI checks with real Orbit goals, local QA and disposable Git."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from project_os import chat_wake, orchestrator, sessions
from project_os.__main__ import parser, run
from workstreams.OS06 import test_orchestrator as fixtures


@unittest.skipUnless(os.name == "posix", "Host schedule integration requires POSIX")
class HostLifecycle(unittest.TestCase):
    def test_codex_host(self):
        self.exercise("codex", "CODEX_THREAD_ID")

    def test_claude_host(self):
        self.exercise("claude", "CLAUDE_CODE_SESSION_ID")

    def exercise(self, provider, host_key):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        reference = str(uuid4())
        env = {"HOME": home.name, "USERPROFILE": home.name, "CODEX_THREAD_ID": "",
               "CLAUDE_CODE_SESSION_ID": "", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        env[host_key] = reference
        host = patch.dict(os.environ, env)
        host.start()
        self.addCleanup(host.stop)
        goal = fixtures.OrchestratorTests()
        self.addCleanup(goal.doCleanups)
        goal.setUp()
        goal.prepared()
        chat = sessions.track_chat(goal.root, provider, reference)["id"]
        now = datetime.now(timezone.utc)
        calls = []

        def cli(*args):
            return run(parser().parse_args(["--root", str(goal.root), "chat-wake", *args]))

        class Worker:
            identity = "recorded-worker"

            def prepare(self):
                pass

            def turn(worker, prompt, **kwargs):
                data = json.JSONDecoder().raw_decode(prompt.split("\n", 1)[1])[0]
                if "roles" in data:
                    calls.append("plan")
                    answer = {"requirements": ["Compute integer amounts", "Display expenses"], "tasks": [
                        {"id": "api", "role": "backend", "scope": ["app.py"], "dependencies": [],
                         "instruction": "Implement the expense API"},
                        {"id": "view", "role": "frontend", "scope": ["index.html"], "dependencies": ["api"],
                         "instruction": "Implement the expense view"}]}
                elif data["scope"] == ["app.py"]:
                    calls.append("api")
                    answer = {"edits": {"app.py": "def cents(amount):\n    return int(amount)\n"}, "note": "Integer cents"}
                else:
                    self.assertEqual(data["dependencies"]["api"]["note"], "Integer cents")
                    calls.append("view")
                    answer = {"edits": {"index.html": "<!doctype html><html><head><title>Expenses</title></head>"
                                       "<body><main>Expenses</main></body></html>"}}
                return {"status": "completed", "tokens": 17, "message": json.dumps(answer)}

        @contextmanager
        def native(*args):
            yield Worker()

        def launch(root, identity):
            sessions.supervise(root, identity, native_factory=native, idle_seconds=0)

        with patch.object(sessions, "_launch", launch), patch.object(chat_wake, "_deliver") as delivery, \
                patch.object(chat_wake, "utc_now", side_effect=lambda: now.isoformat().replace("+00:00", "Z")):
            cli("start", "--session", chat, "--run", "expenses", "--host-scheduled", "--interval", "15", "--confirm-user-enabled")
            with patch.dict(os.environ, {host_key: str(uuid4())}), self.assertRaises(ValueError):
                cli("check")
            self.assertEqual(cli("status")["wakes"], 0)
            observed = []
            for _ in range(16):
                now += timedelta(seconds=16)
                status = cli("check")
                self.assertEqual((status["provider"], status["session"], status["run"]), (provider, chat, "expenses"))
                self.assertEqual(chat_wake._chat(goal.store, chat), (provider, reference))
                row = orchestrator.lookup(goal.store, "expenses")
                if row["tasks"]:
                    observed.append(tuple(row["tasks"][k]["status"] for k in ("api", "view")))
                if not status["enabled"]:
                    break
            self.assertEqual((status["state"], status["reason"]), ("completed", "verified_goal_qa"), status)
            self.assertIn(("running", "queued"), observed)
            self.assertIn(("completed", "running"), observed)
            self.assertEqual(calls, ["plan", "api", "view"])
            self.assertEqual(row["receipts"][-1]["type"], "merge")
            self.assertEqual(goal.git("rev-parse", "HEAD"), row["receipts"][-1]["commit"])
            gate = orchestrator.invoke_peer(goal.root, "quality.gate", {"run_id": row["quality"]["run_id"]})
            self.assertTrue(gate["passed"])
            self.assertEqual(gate["evidence_sha256"], row["quality"]["evidence_sha256"])
            now += timedelta(seconds=16)
            self.assertEqual(cli("check"), status)
            self.assertEqual(orchestrator.lookup(goal.store, "expenses"), row)
            delivery.assert_not_called()
