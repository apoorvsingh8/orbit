"""Offline session authority, recovery and transport fixtures."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from project_os import governance, sessions
from project_os.service_store import ServiceJournal, replace
from project_os.store import Store
from workstreams.OS04 import session_transport


ESTIMATE = {"cost_microusd": 0, "slots": 1, "tokens": 120, "wall_seconds": 3}


class RecordedNative:
    def __init__(self, provider, release=None):
        self.identity = f"recorded-{provider}"
        self.provider = provider
        self.calls = []
        self.release = Event() if release is None else release
        if release is None:
            self.release.set()
        self.steers = []

    def prepare(self):
        pass

    def turn(self, prompt, *, timeout, cancelled, steer=None):
        self.calls.append(prompt)
        limit = monotonic() + timeout
        while not self.release.wait(.01):
            if cancelled():
                return {"status": "interrupted", "tokens": 1}
            if steer is not None:
                steer(self.steers.append)
            if monotonic() > limit:
                raise TimeoutError
        if "uncertain case" in prompt:
            raise OSError("private native error")
        return {"status": "completed", "tokens": 9, "message": f"synthetic-{self.provider}-{len(self.calls)}"}


class SessionTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        store = Store(self.root)
        store.transact(lambda _: ("project.created", {"id": "synthetic"}), creating=True)
        for provider in ("codex", "claude"):
            store.transact(lambda _, name=provider: ("agent.registered", {
                "id": name, "provider": name, "scopes": ["sessions"], "capabilities": ["session-worker"],
            }))
        journal = ServiceJournal(self.root)
        journal.prepare()
        replace(journal.path / "config.json", {"schema_version": 1, "allow_subscription": True,
                                               "claude_usage_credits_disabled": True})
        governance.handle(self.root, "governance.policy", {"mode": "approved", "tools": ["session-turn"],
                              "max_dispatches": 8, "limits": {**ESTIMATE, "tokens": 2000, "wall_seconds": 90}})
        self.native = {}
        self.blocked = {}
        self.threads = []

        @contextmanager
        def factory(_root, _path, state):
            native = RecordedNative(state["provider"], self.blocked.get(state["id"]))
            self.native[state["id"]] = native
            yield native

        def launch(root, identity):
            thread = Thread(target=sessions.supervise, args=(root, identity),
                            kwargs={"native_factory": factory, "idle_seconds": .6}, daemon=True)
            thread.start()
            self.threads.append(thread)

        self.launch = launch
        self.addCleanup(lambda: [thread.join(3) for thread in self.threads])

    def permit(self, operation, payload, key):
        preview = self.command("preview", operation=operation, **payload)
        grant = governance.handle(self.root, "governance.request", {"id": key, "scope": preview["scope"],
                                                                  "estimate": preview["estimate"]})
        expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        governance.handle(self.root, "governance.approve", {"id": key, "expires": expires,
                                                          "fingerprint": grant["fingerprint"]})
        return preview["run_id"]

    def command(self, action, **data):
        return sessions.handle(self.root, f"sessions.{action}", data)

    def wait(self, identity, expected):
        stop = monotonic() + 5
        while monotonic() < stop:
            row = self.command("status", id=identity)
            if (row["turns"][-1] if row.get("turns") else row)["status"] == expected:
                return row
            sleep(.02)
        self.fail(str(row))

    def start(self, **fields):
        return {"id": "source", "provider": "codex-subscription", "model": "gpt-test",
                "worker": "codex", "instruction": "synthetic source request", "estimate": ESTIMATE, **fields}

    def submit(self, action, payload, grant, launch=None):
        with patch.object(sessions, "_launch", side_effect=launch or self.launch):
            return self.command(action, grant_id=grant, **payload)

    def test_grants_native_continuity_and_cross_provider_candidate(self):
        start = self.start()
        first_run = self.permit("start", start, "start")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.submit("start", {**start, "instruction": "unapproved"}, "start")
        self.submit("start", start, "start")
        self.wait("source", "completed")
        self.submit("start", start, "start")
        self.assertEqual(len(self.native["source"].calls), 1)
        follow = {"id": "source", "turn_id": "follow", "estimate": ESTIMATE, "instruction": "continue"}
        second_run = self.permit("resume", follow, "follow")
        self.submit("resume", follow, "follow")
        self.wait("source", "completed")
        candidate = sessions.result_bytes(self.root, "source", second_run)
        self.assertEqual(self.native["source"].calls, [start["instruction"], "continue"])
        self.assertEqual(self.command("result", id="source", run_id=first_run)["bytes"], len(b"synthetic-codex-subscription-1"))
        handoff = {"id": "source", "target": "next", "source_run_id": second_run, "candidate_sha256": sha256(candidate).hexdigest(),
                   "provider": "claude-subscription", "model": "claude-haiku-5-5", "worker": "claude",
                   "estimate": ESTIMATE, "instruction": "review the approved candidate"}
        final_run = self.permit("handoff", handoff, "handoff")
        self.submit("handoff", handoff, "handoff")
        view = self.wait("next", "completed")
        self.assertIn(candidate.decode(), self.native["next"].calls[0])
        self.assertNotIn(start["instruction"], self.native["next"].calls[0])
        self.assertNotIn("review the approved candidate", json.dumps(view))
        self.assertEqual(sessions.result_bytes(self.root, "next", final_run), b"synthetic-claude-subscription-1")

    def test_active_steering_is_bound_and_usage_settles_once(self):
        start = self.start()
        self.blocked["source"] = Event()
        self.addCleanup(self.blocked["source"].set)
        governance.handle(self.root, "governance.policy", {
            "mode": "approved", "tools": ["session-turn"], "max_dispatches": 4,
            "limits": {**ESTIMATE, "tokens": 500, "wall_seconds": 30, "slots": 2},
        })
        first = self.permit("start", start, "grant")
        self.submit("start", start, "grant")
        self.wait("source", "dispatching")
        amend = {"id": "source", "turn_id": "steer1", "estimate": ESTIMATE, "instruction": "adjust focus"}
        second = self.permit("steer", amend, "amend")
        row = self.submit("steer", amend, "amend")
        self.assertEqual(row["turns"][1]["active_run"], first)
        self.wait("source", "acknowledged")
        self.blocked["source"].set()
        limit = monotonic() + 3
        while monotonic() < limit:
            row = self.command("status", id="source")
            if row["turns"][0]["status"] == "completed":
                break
            sleep(.02)
        self.assertEqual(self.native["source"].steers, ["adjust focus"])
        self.assertEqual(self.native["source"].calls, [start["instruction"]])
        runs = governance._read(self.root)["runs"]
        self.assertEqual((runs[first]["actual"]["tokens"], runs[second]["actual"]["tokens"]), (9, 0))
        self.assertEqual(sessions.result_bytes(self.root, "source", first), b"synthetic-codex-subscription-1")

    def test_cancel_interrupts_native_runtime_and_stages_no_result(self):
        start = self.start()
        self.blocked["source"] = Event()
        self.addCleanup(self.blocked["source"].set)
        run = self.permit("start", start, "grant")
        self.submit("start", start, "grant")
        self.wait("source", "dispatching")
        self.command("cancel", id="source")
        row = self.wait("source", "cancelled")
        self.assertEqual(row["turns"][0]["reason"], "native_interrupt_confirmed")
        self.assertEqual(governance._read(self.root)["runs"][run]["status"], "stopped")
        with self.assertRaises(ValueError):
            sessions.result_bytes(self.root, "source", run)

    def test_uncertain_is_held_and_replay_does_not_dispatch(self):
        start = self.start(instruction="uncertain case")
        run = self.permit("start", start, "grant")
        self.submit("start", start, "grant")
        row = self.wait("source", "uncertain")
        self.assertNotIn("private native error", json.dumps(row))
        self.assertEqual(governance._read(self.root)["runs"][run]["status"], "uncertain")
        self.submit("start", start, "grant")
        self.assertEqual(len(self.native["source"].calls), 1)
        with self.assertRaises(ValueError):
            sessions.result_bytes(self.root, "source", run)

    def test_unlaunched_turn_recovered_without_inference(self):
        data = self.start()
        run = self.permit("start", data, "grant")
        self.submit("start", data, "grant", lambda *_: None)
        result = self.command("recover", id="source")
        self.assertEqual(result["turns"][0]["status"], "blocked")
        self.assertNotIn(run, governance._read(self.root)["runs"])

    def test_adopted_reference_carries_no_worker_authority(self):
        view = self.command("adopt", id="external", provider="claude-subscription", reference="observed-host")
        self.assertFalse(view["managed"])
        self.assertNotIn("observed-host", json.dumps(view))
        with self.assertRaises(ValueError):
            self.command("cancel", id="external")


class FakePipe:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.sent = []

    def send(self, row):
        self.sent.append(row)

    def receive(self, _timeout):
        return next(self.rows, None)


class ProtocolTests(unittest.TestCase):
    def test_claude_binds_native_session_and_exact_model(self):
        model = "claude-haiku-5-5"
        init = {"type": "system", "subtype": "init", "session_id": "synthetic"}
        result = {"type": "result", "subtype": "success", "session_id": "synthetic", "is_error": False,
                  "modelUsage": {model: {}}, "result": "first", "usage": {"input_tokens": 2, "output_tokens": 3}}
        pipe = FakePipe([init, result, {**result, "result": "second"}])
        native = session_transport.Claude(pipe, model)
        self.assertEqual(native.turn("first prompt", timeout=1, cancelled=lambda: False)["tokens"], 5)
        self.assertEqual(native.turn("follow-up prompt", timeout=1, cancelled=lambda: False)["message"], "second")
        self.assertEqual(pipe.sent[1]["session_id"], "synthetic")
        changed = FakePipe([{**result, "modelUsage": {"unexpected": {}}}])
        with self.assertRaisesRegex(ValueError, "exact model"):
            session_transport.Claude(changed, model).turn("no fallback", timeout=1, cancelled=lambda: False)

    def test_codex_inherits_guarded_thread_policy_and_checks_reroutes(self):
        setup = [
            {"id": 1, "result": {}},
            {"id": 2, "result": {"account": {"type": "chatgpt", "planType": "prolite"}}},
            {"id": 3, "result": {"rateLimits": {"primary": {"usedPercent": 10},
                                                "credits": {"hasCredits": False, "unlimited": False}}}},
            {"id": 4, "result": {"data": [{"model": "gpt-test"}]}},
            {"id": 5, "result": {"model": "gpt-test", "modelProvider": "openai", "approvalPolicy": "never",
                                 "sandbox": {"type": "readOnly"}, "thread": {"id": "thread-a"}}},
            {"id": 6, "result": {"turn": {"id": "turn-a"}}},
        ]
        function = {"method": "item/completed", "params": {"threadId": "thread-a", "turnId": "turn-a",
                                                          "item": {"type": "agentMessage", "text": "candidate"}}}
        usage = {"method": "thread/tokenUsage/updated",
                 "params": {"threadId": "thread-a", "turnId": "turn-a",
                            "tokenUsage": {"last": {"inputTokens": 3, "outputTokens": 2}}}}
        end = {"method": "turn/completed", "params": {"threadId": "thread-a",
                                                     "turn": {"id": "turn-a", "status": "completed"}}}
        stream = FakePipe([*setup, function, usage, end])
        native = session_transport.Codex(stream, "gpt-test", Path("/isolated"))
        native.prepare()
        result = native.turn("approved", timeout=1, cancelled=lambda: False)
        self.assertEqual(result, {"message": "candidate", "tokens": 5, "status": "completed", "observed_model": None})
        self.assertEqual(stream.sent[-1]["params"]["input"], [{"type": "text", "text": "approved"}])
        self.assertNotIn("sandboxPolicy", stream.sent[-1]["params"])
        reroute = {"method": "model/rerouted", "params": {"threadId": "thread-a", "turnId": "turn-a",
                                                         "toModel": "unapproved"}}
        native = session_transport.Codex(FakePipe([*setup, reroute, function, usage, end]),
                                         "gpt-test", Path("/isolated"))
        native.prepare()
        with self.assertRaisesRegex(ValueError, "model route changed"):
            native.turn("approved", timeout=1, cancelled=lambda: False)
