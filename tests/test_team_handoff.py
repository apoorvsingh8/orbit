"""Exercise shared queue, session, memory, and coordinator paths in a disposable workspace."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import backlog, chat_wake, memory, orchestrator, plan_settings, sessions, team, team_policy, team_queue
from project_os.__main__ import parser, run
from project_os.store import Store


@unittest.skipUnless(os.name == "posix", "Session and wake fixture requires POSIX")
class HandoffTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        context = patch.dict(os.environ, HOME=fixture.name, USERPROFILE=fixture.name,
                             CODEX_THREAD_ID="fixture-chat", CLAUDE_CODE_SESSION_ID="")
        context.start()
        self.addCleanup(context.stop)
        self.root = Path(fixture.name) / "project"
        self.root.mkdir()
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "fixture", "mode": "init"}), creating=True)
        plan_settings.save(self.root, plans=["codex", "claude"])
        self.routes = {"codex": "gpt-6.1", "claude": "claude-sonnet-5-5", "test@claude": "claude-sonnet-5-5"}
        team_policy.authorize(self.root, self.routes, 8)
        backlog.plan(self.root, {"tasks": [
            {"id": "build", "title": "Build", "role": "build", "brief": "Implement", "scopes": ["build"]},
            {"id": "qa", "title": "QA", "role": "test", "brief": "Verify", "scopes": ["qa.txt"],
             "dependencies": ["build"]},
            {"id": "other", "title": "Other", "role": "research", "brief": "Unrelated", "scopes": ["other.txt"]},
        ]})
        self.cli("agent", "register", "reviewer", "--provider", "manual")
        (self.root / "build").mkdir()

    def cli(self, *words):
        return run(parser().parse_args(["--root", str(self.root), *words]))

    def accept(self, task, files):
        claim = self.cli("assign", task, "reviewer")["claim"]
        for path, content in files.items():
            (self.root / path).write_text(content, encoding="utf-8")
            self.cli("evidence", task, path, "--claim", claim)
        self.cli("complete", task, "--claim", claim)

    def decision(self, name, text, *, task=None, path="build/result.txt", visibility="project",
                 approve=True, readers=()):
        scope = {"workstream_id": "fixture", "task_id": task} if task else {}
        memory.handle(self.root, "memory.add", {"id": name, "kind": "decision", "text": text,
                                               "scope": scope, "visibility": visibility, "evidence": [path],
                                               "readers": list(readers)})
        if approve:
            memory.handle(self.root, "memory.approve", {"id": name, "expected_revision": 1})

    def test_cross_provider_queue_and_scoped_qa_stop(self):
        chat = sessions.track_chat(self.root, "codex", "fixture-chat")["id"]
        delivered = []
        now = datetime.now(timezone.utc)

        class Worker:
            identity = "fixture-worker"

            def __init__(self, provider):
                self.provider = provider

            def prepare(self):
                pass

            def turn(self, prompt, **kwargs):
                delivered.append((self.provider, prompt))
                return {"status": "completed", "tokens": 5,
                        "message": "accepted implementation output" if len(delivered) == 1 else "fixture QA passed"}

        @contextmanager
        def native(root, path, record):
            yield Worker(record["provider"])

        def supervise(root, identity):
            sessions.supervise(root, identity, native_factory=native, idle_seconds=0)

        with patch.object(sessions, "_launch", supervise), patch.object(chat_wake, "_deliver") as transport, \
                patch.object(team_queue, "ensure_consumer") as restart, \
                patch.object(chat_wake, "utc_now", side_effect=lambda: now.isoformat().replace("+00:00", "Z")):
            self.cli("chat-wake", "start", "--session", chat, "--qa-task", "qa",
                     "--host-scheduled", "--interval", "15", "--confirm-user-enabled")
            team_queue.enqueue(self.root, {"tasks": {"build": "Implement", "qa": "Verify"},
                                           "roles": {"build": "build", "qa": "test"}})
            self.assertEqual(team_queue.tick(self.root)["launched"], 1)
            self.assertEqual(len(delivered), 1)
            self.assertEqual(team_queue.tick(self.root)["launched"], 0)
            self.assertEqual(self.cli("chat-wake", "check")["state"], "waiting")

            row = sessions._load(sessions._path(self.root, team.session_id("build")))
            output = sessions.result_bytes(self.root, row["id"], row["turns"][0]["run_id"]).decode()
            self.accept("build", {"build/result.txt": output, "build/transcript.txt": "TRANSCRIPT_MARKER",
                                  "unrelated.txt": "OUT_OF_SCOPE_MARKER"})
            restart.assert_not_called()
            self.accept("other", {"other.txt": "OTHER_TASK_MARKER"})
            self.decision("accepted", "Use the integer interface", task="build")
            self.decision("local", "LOCAL_MARKER", task="build", visibility="local")
            self.decision("restricted", "RESTRICTED_READER_MARKER", task="build", readers=["reviewer"])
            self.decision("proposed", "PROPOSED_MARKER", task="build", approve=False)
            self.decision("project", "PROJECT_MARKER")
            self.decision("unrelated", "UNRELATED_DECISION_MARKER", task="other", path="other.txt")
            self.decision("unaccepted", "UNACCEPTED_SOURCE_MARKER", task="build", path="unrelated.txt")

            self.assertEqual(team_queue.tick(self.root)["launched"], 1)
            provider, prompt = delivered[-1]
            self.assertEqual((delivered[0][0], provider), ("codex-subscription", "claude-subscription"))
            handoff = json.loads(prompt.rsplit("\n", 1)[-1])
            self.assertEqual({entry["task"] for entry in handoff}, {"build"})
            self.assertEqual({entry.get("decision") for entry in handoff if "decision" in entry},
                             {"Use the integer interface"})
            self.assertIn("accepted implementation output", prompt)
            self.assertNotIn("MARKER", prompt)
            self.assertNotIn("accepted implementation output", json.dumps(team_queue.status(self.root)))
            now += timedelta(seconds=16)
            self.assertTrue(self.cli("chat-wake", "check")["enabled"])
            self.accept("qa", {"qa.txt": "Independent fixture checks passed"})
            self.assertEqual(team_queue.tick(self.root)["launched"], 0)
            now += timedelta(seconds=16)
            completed = self.cli("chat-wake", "check")
            self.assertEqual((completed["state"], completed["reason"]), ("completed", "verified_task_evidence"))
            now += timedelta(seconds=16)
            self.assertEqual(self.cli("chat-wake", "check"), completed)
            self.assertEqual(len(delivered), 2)
            transport.assert_not_called()

    def test_accepted_dependency_wakes_only_an_armed_queue(self):
        team_queue.enqueue(self.root, {"tasks": {"qa": "Verify"}})
        with patch.object(team_queue, "ensure_consumer", return_value="started") as restart:
            self.assertEqual(team_queue.notify_completed(self.root), "skipped")
            restart.assert_not_called()
            team_queue.set_armed(self.root, True)
            self.accept("build", {"build/result.txt": "Accepted output"})
            restart.assert_called_once_with(str(self.root))

    def test_changed_evidence_invalidates_preview(self):
        self.accept("build", {"build/result.txt": "Approved output"})
        request = {"tasks": {"qa": "Verify"}, "routes": self.routes}
        preview = team.preview(self.root, request)
        self.assertIn("Approved output", preview["jobs"][0]["instruction"])
        (self.root / "build/result.txt").write_text("Unexpected replacement", encoding="utf-8")
        with patch.object(sessions, "_launch") as launch:
            with self.assertRaisesRegex(ValueError, "Team plan changed"):
                team.launch(self.root, request, preview["digest"], automatic=True)
            launch.assert_not_called()
        self.assertNotIn("Unexpected replacement", team.preview(self.root, request)["jobs"][0]["instruction"])

    def test_goal_worker_receives_only_direct_dependency_outputs(self):
        task = {"scope": ["qa.txt"], "instruction": "Verify the dependency", "dependencies": ["build"]}
        goal = {"goal": "Build and verify", "policy": {"scope": ["app.txt", "qa.txt", "other.txt"]},
                "messages": [{"author": "operator", "text": "Start"},
                             {"author": "operator", "text": "Use whole units"}],
                "requirements": ["Verify whole units"],
                "tasks": {"build": {"note": "Units are integers", "edits": {"app.txt": "approved output"}},
                          "other": {"note": "PRIVATE_NOTE", "edits": {"other.txt": "PRIVATE_OUTPUT"}}}}
        prompt = orchestrator.prompt(goal, task)
        self.assertIn("approved output", prompt)
        self.assertIn("Units are integers", prompt)
        self.assertIn("Use whole units", prompt)
        self.assertNotIn("PRIVATE_", prompt)
