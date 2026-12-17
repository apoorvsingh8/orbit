"""Private temporary workspace, fake provider, no paid or live sessions."""
from datetime import datetime, timedelta, timezone
import json
import subprocess
import sys
import time
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from project_os import backlog, chat_wake as wake, orchestrator, sessions, team_queue
from project_os.__main__ import parser, run
from project_os.portability import file_lock
from project_os.store import Store


@unittest.skipUnless(os.name == "posix", "POSIX wake runner")
class WakeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "project"
        self.root.mkdir()
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "demo", "mode": "init"}), creating=True)
        self.now = datetime.now(timezone.utc)
        home = mock.patch.dict(os.environ, HOME=temp.name, USERPROFILE=temp.name)
        clock = mock.patch.object(wake, "utc_now", side_effect=lambda: self.now.isoformat().replace("+00:00", "Z"))
        for patch in (home, clock):
            patch.start()
            self.addCleanup(patch.stop)
        self.chat = sessions.track_chat(self.root, "codex", "private-ref")["id"]
        backlog.plan(self.root, {"tasks": [
            {"id": "a", "title": "A", "brief": "PRIVATE", "role": "build", "scopes": ["a.txt"]},
            {"id": "qa", "title": "QA", "brief": "Verify", "role": "review",
             "dependencies": ["a"], "scopes": ["qa.txt"]}]})
        adapter = mock.patch.object(wake, "_deliver", return_value={"status": "delivered", "reason": "accepted"})
        self.deliver = adapter.start()
        self.addCleanup(adapter.stop)

    def cli(self, *words):
        return run(parser().parse_args(["--root", str(self.root), *words]))

    def enable(self, **kwargs):
        return wake.start(self.store, session=self.chat, qa_task="qa", confirm=True, **kwargs)

    def later(self, seconds=60):
        self.now += timedelta(seconds=seconds)
        return wake.tick(self.store)

    def finish(self, key):
        claim = self.cli("assign", key, "checker")["claim"]
        path = key + ".txt"
        (self.root / path).write_text("accepted")
        self.cli("evidence", key, path, "--claim", claim)
        self.cli("complete", key, "--claim", claim)

    def test_consent_tracking_pin_and_idempotency(self):
        self.assertFalse(self.cli("chat-wake", "status")["enabled"])
        command = ("chat-wake", "start", "--session", self.chat, "--qa-task", "qa")
        with self.assertRaises(ValueError):
            self.cli(*command)
        sessions.handle(self.root, "sessions.adopt", {"id": "other", "provider": "codex-subscription", "reference": "other"})
        with self.assertRaises(ValueError):
            wake.start(self.store, session="other", qa_task="qa", confirm=True)
        with self.assertRaises(ValueError):
            wake.start(self.store, session=self.chat, qa_task="a", confirm=True)
        first = self.cli(*command, "--confirm-user-enabled")
        self.now += timedelta(seconds=1)
        self.assertEqual(first, self.enable())
        with self.assertRaises(ValueError):
            self.enable(interval=180)
        path = sessions._path(self.root, self.chat)
        sessions._save(path, {**sessions._load(path), "reference": "new"})
        self.assertEqual(wake.tick(self.store)["state"], "blocked")
        self.deliver.assert_not_called()

    def test_evidence_required_and_no_repeat(self):
        self.enable()
        self.assertEqual(wake.tick(self.store)["reason"], "accepted")
        self.assertEqual(self.later(59)["wakes"], 1)
        self.assertEqual(self.later(1)["reason"], "no_new_progress")
        self.cli("agent", "register", "checker", "--provider", "manual")
        self.finish("a")
        self.assertEqual(self.later()["wakes"], 2)
        self.finish("qa")
        self.assertEqual(self.later()["state"], "completed")
        self.assertFalse(self.later()["enabled"])
        self.assertEqual(self.deliver.call_count, 2)
        self.assertNotIn("PRIVATE", self.deliver.call_args.args[-1])
        self.assertNotIn("private-ref", wake._path(self.store).read_text())
        with self.assertRaises(ValueError):
            self.enable()

    def test_stale_dependency_evidence(self):
        self.enable()
        self.cli("agent", "register", "checker", "--provider", "manual")
        self.finish("a")
        self.finish("qa")
        (self.root / "a.txt").write_text("different")
        self.assertEqual(self.later()["state"], "blocked")
        self.deliver.assert_not_called()

    def test_busy_blocked_pause_resume_limit(self):
        self.enable(max_wakes=3)
        with file_lock(wake._path(self.store, "tick")):
            self.assertEqual(self.later()["reason"], "wake_in_progress")
        team_queue.pause(self.root, True)
        self.assertEqual(self.later()["reason"], "queue_paused")
        with team_queue.locked(self.root) as queue:
            queue["paused"] = False
        self.deliver.side_effect = [{"status": "busy"}, {"status": "blocked"}, {"status": "delivered"}]
        self.assertEqual(self.later()["reason"], "busy")
        self.assertEqual(self.later()["state"], "blocked")
        self.assertEqual(self.later()["wakes"], 2)
        wake.control(self.store, "resume")
        self.assertEqual(wake.tick(self.store)["last_delivery"], "delivered")
        self.assertEqual(self.later()["state"], "exhausted")

    def test_pause_during_delivery_wins(self):
        self.enable()
        def pause(*args):
            self.assertTrue(wake._load(self.store)["inflight"])
            wake.control(self.store, "pause")
            return {"status": "delivered"}
        self.deliver.side_effect = pause
        self.assertEqual(self.later()["state"], "paused")
        self.assertEqual(self.later()["wakes"], 1)
        wake.control(self.store, "resume")
        self.assertEqual(self.later()["reason"], "no_new_progress")
        wake.control(self.store, "stop")
        self.assertEqual(self.later()["state"], "stopped")

    def test_interrupted_after_send_does_not_replay(self):
        self.enable()
        self.deliver.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            wake.tick(self.store)
        self.assertEqual(self.later()["state"], "uncertain")
        with self.assertRaises(ValueError):
            wake.control(self.store, "resume")
        wake.control(self.store, "resume", confirm_reconciled=True)
        self.assertEqual(self.later()["reason"], "no_new_progress")
        self.assertEqual(self.deliver.call_count, 1)
        self.assertEqual(self.later(43200)["state"], "expired")

    def goal(self, *, pending=None, host=False):
        row = {"schema_version": 1, "id": "g", "project": "demo", "revision": 1, "repository_id": "root",
               "goal": "secret", "policy": {"scope": ["a"], "profile": "python-build", "assertions": []},
               "messages": [], "tasks": {}, "receipts": [], "phase": "planning", "status": "ready",
               "repair_count": 0, "pending": pending}
        row["approval"] = {"digest": orchestrator.approval_digest(row),
                           "expires": (self.now + timedelta(hours=1)).isoformat().replace("+00:00", "Z")}
        orchestrator.mutate(self.store, "g", lambda _: row)
        wake.start(self.store, session=self.chat, run="g", confirm=True, host_scheduled=host)
        return row

    def test_goal_requires_same_current_proposal_and_final_merge(self):
        row = self.goal()
        proposal = {"id": orchestrator.key("candidate", "g", 1, 0), "digest": "1"*64}
        row.update(phase="quality", tasks={"t": {"status": "completed"}}, proposal={**proposal, "paths": ["a"]})
        proof = {"run_id": orchestrator.next_step(row)["id"], "revision": "2"*64, "evidence_sha256": "3"*64}
        row.update(phase="finished", status="completed", quality=proof, receipts=[
            {"type": "quality", "outcome": "passed", "id": proof["run_id"], **proof},
            {"type": "merge", "id": proposal["id"], "commit": "f"*40}])
        orchestrator.mutate(self.store, "g", lambda _: row)
        gate = {**proof, "passed": True, "proposal": {"id": "other"}, "files": ["a"]}
        with mock.patch.object(orchestrator, "invoke_peer", return_value=gate):
            self.assertEqual(self.later()["state"], "blocked")
            gate.update(proposal=proposal)
            wake.control(self.store, "resume")
            self.assertEqual(self.later()["state"], "completed")
        self.deliver.assert_not_called()

    def test_changed_goal_does_not_wake(self):
        row = self.goal()
        row["revision"] += 1
        row["approval"]["digest"] = orchestrator.approval_digest(row)
        orchestrator.mutate(self.store, "g", lambda _: row)
        self.assertEqual(self.later()["state"], "blocked")
        self.deliver.assert_not_called()

    def test_mid_operation_can_arm_and_wait_for_worker(self):
        row = self.goal(pending={"id": "effect"})
        self.assertEqual(self.later()["reason"], "goal_operation_pending")
        row.update(pending=None, planner_session="worker")
        orchestrator.mutate(self.store, "g", lambda _: row)
        with mock.patch.object(wake, "_turn", return_value=["job", "dispatching"]) as turn:
            self.assertEqual(self.later()["reason"], "planner_active")
            self.deliver.assert_not_called()
            turn.return_value = ["job", "completed"]
            self.assertEqual(self.later()["reason"], "accepted")
            self.assertEqual(self.later()["reason"], "no_new_progress")

    def test_host_check_verifies_caller_and_cannot_spawn_another_turn(self):
        with mock.patch.dict(os.environ, CODEX_THREAD_ID="private-ref", CLAUDE_CODE_SESSION_ID=""):
            row = self.goal(host=True)
            with mock.patch.object(orchestrator, "tick") as advance:
                for wrong in ("other", ""):
                    with mock.patch.dict(os.environ, CODEX_THREAD_ID=wrong), self.assertRaises(ValueError):
                        self.cli("chat-wake", "check")
                with self.assertRaises(ValueError):
                    self.cli("chat-wake", "tick")
                with self.assertRaises(ValueError):
                    self.cli("chat-wake", "resume", "--background")
                advance.assert_not_called()
                self.assertEqual(wake.status(self.store)["wakes"], 0)
                def verify(store, run_id, **kwargs):
                    self.assertEqual(run_id, "g")
                    self.assertTrue(kwargs["guard"](row))
                advance.side_effect = verify
                self.assertEqual(self.cli("chat-wake", "check")["reason"], "goal_step_requested")
                self.now += timedelta(seconds=61)
                self.assertEqual(self.cli("chat-wake", "check")["reason"], "no_new_progress")
                advance.assert_called_once()
                self.deliver.assert_not_called()

    def test_host_start_requires_unique_current_chat(self):
        with mock.patch.dict(os.environ, CODEX_THREAD_ID="private-ref", CLAUDE_CODE_SESSION_ID="extra"):
            with self.assertRaises(ValueError):
                self.enable(host_scheduled=True)
        self.assertEqual(wake.status(self.store)["state"], "never_enabled")
        with mock.patch.dict(os.environ, CODEX_THREAD_ID="private-ref", CLAUDE_CODE_SESSION_ID=""):
            self.cli("chat-wake", "start", "--session", self.chat, "--qa-task", "qa",
                     "--confirm-user-enabled", "--host-scheduled")
            self.assertEqual(self.cli("chat-wake", "check")["reason"], "host_progress")
            self.deliver.assert_not_called()

    def test_claude_action_only_advances_pinned_goal(self):
        self.chat = sessions.track_chat(self.root, "claude", "private-claude")["id"]
        self.goal()
        self.deliver.return_value = {"status": "delivered", "action": "advance_goal", "run": "unrelated"}
        with mock.patch.object(orchestrator, "tick", wraps=orchestrator.tick) as advance, \
                mock.patch.object(orchestrator, "next_step", return_value=None) as operation:
            self.assertEqual(self.later()["reason"], "goal_step_requested")
            self.assertEqual(advance.call_args.args[1], "g")
            operation.assert_called_once()
            self.assertNotIn("secret", self.deliver.call_args.args[-1])
            self.assertIn("ADVANCE_GOAL", self.deliver.call_args.args[-1])

    def test_no_action_on_changed_approval_during_claude_delivery(self):
        self.chat = sessions.track_chat(self.root, "claude", "private-claude")["id"]
        self.goal()
        def change(*args):
            orchestrator.mutate(self.store, "g", lambda row: {**row, "revision": 2})
            return {"status": "delivered", "action": "advance_goal"}
        self.deliver.side_effect = change
        with mock.patch.object(orchestrator, "tick") as advance:
            self.assertEqual(self.later()["state"], "blocked")
            advance.assert_not_called()

    def test_detached_reuse_and_stop_no_host(self):
        team_queue.pause(self.root, True)
        command = [sys.executable, "-B", "-m", "project_os", "--root", str(self.root), "chat-wake", "start",
                   "--session", self.chat, "--qa-task", "qa", "--confirm-user-enabled", "--background"]
        try:
            first, second = [json.loads(subprocess.check_output(command, timeout=20)) for _ in range(2)]
            self.assertEqual(first["enabled_at"], second["enabled_at"])
            self.assertTrue(second["runner_active"])
            self.assertEqual(second["reason"], "queue_paused")
        finally:
            if wake._load(self.store):
                wake.control(self.store, "stop")
        for _ in range(100):
            if not wake.status(self.store)["runner_active"]:
                break
            time.sleep(.05)
        self.assertFalse(wake.status(self.store)["runner_active"])
