"""Both host creation receipts enter the same scoped Orbit assignment path."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from project_os import claude_wake, governance, sessions, team
from project_os.__main__ import parser, run
from project_os.store import Store


class VisibleWorkerTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        home = Path(fixture.name).resolve()
        self.start_patch(patch.dict("os.environ", {"HOME": str(home), "USERPROFILE": str(home)}, clear=True))
        self.root = home / "project"
        self.root.mkdir()
        self.store = Store(self.root)
        self.cli("init", "project")
        self.cli("task", "add", "work", "Build parser", "--scope", "parser.py")
        self.cli("task", "add", "other", "Other", "--scope", "other.py")
        self.current = str(uuid4())
        self.start_patch(patch.dict("os.environ", CODEX_THREAD_ID=self.current))
        self.coordinator = self.cli("team", "--track")["id"]
        self.native_id, self.project = str(uuid4()), str(uuid4())
        self.reader = self.start_patch(patch("project_os.team_queue.read_json"))
        self.launch = self.start_patch(patch.object(sessions, "_launch",
                                                    side_effect=AssertionError("hidden launch")))

    def start_patch(self, context):
        self.addCleanup(context.stop)
        return context.start()

    def cli(self, *parts):
        return run(parser().parse_args(["--root", str(self.root), *parts]))

    def plan(self, provider):
        source = {"coordinator": self.coordinator, "provider": provider, "brief": "Propose parser changes",
                  "model": "gpt-6.1" if provider == "codex" else "claude-sonnet-5-5"}
        if provider == "codex":
            source["host_project"] = self.project
        self.reader.return_value = source
        before, _ = self.store.replay()
        preview = self.cli("team", "--visible-plan", "work")
        self.assertEqual(self.store.replay()[0], before)
        self.assertEqual(preview["plan"]["scopes"], ["parser.py"])
        self.assertNotIn(source["brief"], preview["bootstrap"])
        self.assertEqual(preview["host_creation"], "codex_desktop_create_thread" if provider == "codex"
                         else "claude_code_interactive_session_id")
        return source, preview

    def attach(self, source, preview, observation):
        self.reader.return_value = {"request": source, "digest": preview["digest"], "reference": self.native_id,
                                    "observation": observation, "confirm_user_approved": True}
        return self.cli("team", "--visible-attach", "work")

    def assert_binding(self, result, provider):
        state = self.store.replay()[1]
        agent = state["agents"][result["agent"]]
        self.assertEqual((agent["provider"], agent["session_ref"], agent["scopes"]),
                         (provider, self.native_id, ["parser.py"]))
        self.assertEqual(result["status"], "awaiting_host_delivery")
        self.assertEqual(result["claim"], state["tasks"]["work"]["assignment"]["claim"])
        self.assertEqual(state["tasks"]["work"]["status"], "assigned")
        self.assertEqual(state["tasks"]["other"]["status"], "pending")
        self.assertFalse(governance._read(self.root)["grants"])
        self.launch.assert_not_called()
        self.assertEqual(self.cli("dispatch-request", "work", "--claim", result["claim"]), result)
        with patch.object(team.sys, "platform", "darwin"):
            self.assertEqual(self.cli("team", "--status")["visible_workers"][0]["reference"], self.native_id)

    def test_codex_requires_matching_fresh_native_thread_and_exact_preview(self):
        source, preview = self.plan("codex")
        row = {"id": self.native_id, "kind": "codex", "hostId": "local", "cwd": str(self.root)}
        receipt = {"before": [self.current], "sidebar": {"threads": [row | {"projectId": self.project}]},
                   "detail": {"thread": row}}
        self.reader.return_value = {"request": source, "digest": preview["digest"], "reference": self.native_id,
                                    "observation": receipt, "confirm_user_approved": False}
        with self.assertRaisesRegex(ValueError, "Explicit approval"):
            self.cli("team", "--visible-attach", "work")
        for bad in (receipt | {"before": [self.native_id]}, receipt | {"sidebar": {"threads": []}}):
            with self.assertRaisesRegex(ValueError, "visibility is unverified"):
                self.attach(source, preview, bad)
        with self.assertRaisesRegex(ValueError, "plan changed"):
            self.attach(source | {"brief": "Different prompt"}, preview, receipt)
        self.assertFalse(self.store.replay()[1]["agents"])
        result = self.attach(source, preview, receipt)
        self.assert_binding(result, "codex")
        before = self.store.replay()[0]
        self.assertEqual(self.attach(source, preview, receipt), result)
        original = self.native_id
        self.native_id = str(uuid4())
        sibling = row | {"id": self.native_id}
        with self.assertRaisesRegex(ValueError, "claimed"):
            self.attach(source, preview, {"before": [original],
                        "sidebar": {"threads": [sibling | {"projectId": self.project}]},
                        "detail": {"thread": sibling}})
        self.assertEqual(self.store.replay()[0], before)

        self.cli("requeue", "work", "--claim", result["claim"], "--reason", "Fixture recovery")
        state = self.store.replay()[1]
        selected, skipped = team.select(state, {}, {"work", "other"})
        self.assertEqual(selected, ["other"])
        self.assertIn("existing visible worker", skipped["work"])
        self.launch.assert_not_called()

    def test_claude_requires_local_session_and_exact_bootstrap(self):
        self.start_patch(patch.dict("os.environ", CODEX_THREAD_ID="", CLAUDE_CODE_SESSION_ID=self.current))
        self.coordinator = self.cli("team", "--track")["id"]
        source, preview = self.plan("claude")
        transcript = claude_wake._session(self.root, self.native_id)
        transcript.parent.mkdir(parents=True)
        user = {"type": "user", "sessionId": self.native_id, "cwd": str(self.root),
                "message": {"content": preview["bootstrap"] + "\nUnexpected launcher stdin"}}
        transcript.write_text(json.dumps(user) + "\n")
        with self.assertRaisesRegex(ValueError, "registration prompt"):
            self.attach(source, preview, {})
        user["message"]["content"] = preview["bootstrap"]
        transcript.write_text(json.dumps(user) + "\n")
        self.assert_binding(self.attach(source, preview, {}), "claude")

    def test_visible_plan_includes_only_accepted_prerequisite_evidence(self):
        self.cli("task", "add", "review", "Review parser", "--scope", "review.txt", "--depends-on", "work")
        source = {"coordinator": self.coordinator, "provider": "claude", "model": "claude-sonnet-5-5",
                  "brief": "Propose regression cases"}
        self.reader.return_value = source
        with self.assertRaisesRegex(ValueError, "waiting for dependencies"):
            self.cli("team", "--visible-plan", "review")

        self.cli("agent", "register", "fixture-reviewer", "--provider", "manual")
        claim = self.cli("assign", "work", "fixture-reviewer")["claim"]
        for name, content in (("parser.py", "ACCEPTED_OUTPUT"), ("unrelated.txt", "UNRELATED_OUTPUT")):
            (self.root / name).write_text(content)
            self.cli("evidence", "work", name, "--claim", claim)
        self.cli("complete", "work", "--claim", claim)
        instruction = self.cli("team", "--visible-plan", "review")["plan"]["instruction"]
        self.assertIn("ACCEPTED_OUTPUT", instruction)
        self.assertNotIn("UNRELATED_OUTPUT", instruction)
        self.launch.assert_not_called()
