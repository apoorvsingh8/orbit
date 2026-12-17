"""Synthetic checks only. No Codex process, user records or network access."""
from contextlib import nullcontext
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from project_os import codex_wake as wake


class CodexWakeTests(TestCase):
    def setUp(self):
        self.root = Path.cwd().resolve()
        self.ref = str(uuid4())
        self.thread = {"id": self.ref, "cwd": str(self.root), "status": {"type": "idle"},
                       "modelProvider": "openai", "updatedAt": 10}
        self.account = {"type": "chatgpt", "planType": "pro"}
        self.limits = {"primary": {"usedPercent": 12}, "secondary": {"usedPercent": 99},
                       "credits": {"hasCredits": False, "unlimited": False}}
        self.replies = [
            {"thread": self.thread}, {"account": self.account}, {"rateLimits": self.limits},
            {"thread": self.thread.copy(), "modelProvider": "openai"}, {"thread": self.thread.copy()},
            {"turn": {"id": str(uuid4()), "status": "inProgress"}},
        ]
        self.calls = []

    def deliver(self):
        def send(client, number, method, params):
            self.calls.append((method, params))
            reply = self.replies[number - 1]
            if isinstance(reply, Exception):
                raise reply
            return reply
        with patch.object(wake, "_connect", return_value=nullcontext(None)), patch.object(wake, "_rpc", send):
            return wake.deliver(self.root, self.ref, "Synthetic check")

    def test_only_existing_matching_idle_thread_receives_input(self):
        self.assertEqual(self.deliver(), {"status": "delivered", "reason": "turn_accepted",
                                          "turn_id": self.replies[-1]["turn"]["id"]})
        self.assertEqual([m for m, _ in self.calls], [
            "thread/read", "account/read", "account/rateLimits/read", "thread/resume", "thread/read", "turn/start"])
        self.assertEqual(self.calls[0][1], {"threadId": self.ref, "includeTurns": False})
        self.assertEqual(self.calls[3][1], {"threadId": self.ref, "excludeTurns": True})
        self.assertEqual(self.calls[-1][1], {"threadId": self.ref, "input": [
            {"type": "text", "text": "Synthetic check", "text_elements": []}]})

    def test_recheck_after_attach_prevents_steering(self):
        for position in (0, 3, 4):
            for field, expected in [({"id": str(uuid4())}, "blocked"), ({"cwd": "/" + str(uuid4())}, "blocked"),
                                    ({"parentThreadId": str(uuid4())}, "blocked"), ({"modelProvider": "other"}, "blocked"),
                                    ({"status": {"type": "active"}}, "busy"),
                                    ({"status": {"type": "notLoaded"}}, "blocked"),
                                    ({"updatedAt": None}, "blocked"),
                                    ({"status": {"type": "systemError"}}, "blocked")]:
                with self.subTest(position=position, field=field):
                    previous = self.replies[position]
                    self.replies[position] = {"thread": self.thread | field}
                    self.assertEqual(self.deliver()["status"], expected)
                    self.replies[position] = previous
        self.replies[3]["modelProvider"] = "other"
        self.assertEqual(self.deliver()["status"], "blocked")
        self.replies[3]["modelProvider"] = "openai"
        self.replies[3]["thread"]["updatedAt"] += 1
        self.assertEqual(self.deliver()["status"], "busy")
        self.replies[3]["thread"]["updatedAt"] -= 1
        self.replies[4]["thread"]["updatedAt"] += 1
        self.assertEqual(self.deliver()["status"], "busy")
        self.assertNotIn("turn/start", [m for m, _ in self.calls])

    def test_no_api_key_credits_exhausted_or_unknown_usage(self):
        for data in [{"planType": "enterprise"}, {"credits": None}, {"credits": {"hasCredits": True, "unlimited": False}},
                     {"credits": {"hasCredits": False, "unlimited": True}},
                     {"primary": {"usedPercent": 100}}, {"secondary": {"usedPercent": -1}},
                     {"primary": None, "secondary": None}, {"spendControlReached": True}]:
            self.replies[2] = {"rateLimits": self.limits | data}
            self.assertEqual(self.deliver()["status"], "blocked")
        self.replies[2] = {"rateLimits": self.limits}
        self.account["type"] = "apiKey"
        self.assertEqual(self.deliver()["status"], "blocked")
        self.assertNotIn("thread/resume", [m for m, _ in self.calls])

    def test_unknown_turn_response_held_and_sanitized(self):
        for result in [TimeoutError("private"), ValueError("private"), {}, {"turn": {"id": "x", "status": "failed"}}]:
            self.replies[-1] = result
            self.assertEqual(self.deliver(), {"status": "uncertain", "reason": "turn_unconfirmed"})
        self.replies[0] = OSError("private")
        self.assertEqual(self.deliver(), {"status": "blocked", "reason": "codex_host_unavailable"})

    def test_invalid_thread_or_unavailable_endpoint(self):
        with patch.object(wake, "_connect") as connect:
            for ref in ("", None, "--last", "non-uuid", "x" * 36):
                self.assertEqual(wake.deliver(self.root, ref, "test")["status"], "blocked")
            connect.assert_not_called()
        for path in (Path(__file__).resolve(), Path("relative.sock")):
            with self.assertRaises(OSError), wake._connect(path):
                self.fail("unexpected connection")
