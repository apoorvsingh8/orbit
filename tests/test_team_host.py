"""Public dispatch checks consult durable coordinator tracking in every invocation."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import sessions, team_host, team_queue
from project_os.__main__ import parser, run


class TeamHostTests(unittest.TestCase):
    def setUp(self):
        self.fixture = TemporaryDirectory()
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name)
        self.env = {"HOME": self.fixture.name}
        self.enter(patch.dict(os.environ, self.env, clear=True))
        self.cli("init", "fixture")
        self.consumer = self.enter(patch.object(team_queue, "wake", side_effect=AssertionError("launch")))
        self.launch = self.enter(patch.object(sessions, "_launch", side_effect=AssertionError("launch")))

    def enter(self, context):
        self.addCleanup(context.stop)
        return context.start()

    def cli(self, *parts):
        return run(parser().parse_args(["--root", str(self.root), *parts]))

    def subprocess_cli(self, *parts, env):
        checkout = Path(__file__).resolve().parents[1]
        return subprocess.run([sys.executable, "-B", "-m", "project_os", "--root", str(self.root), *parts],
                              cwd=checkout, env=self.env | env, input="", capture_output=True, text=True, timeout=10)

    def test_fresh_invocations_hold_both_tracked_hosts_before_dispatch(self):
        for provider, key in team_host.HOST_IDS:
            with self.subTest(provider=provider):
                env = {key: f"fixture-{provider}"}
                tracked = self.subprocess_cli("team", "--track", env=env)
                self.assertEqual(tracked.returncode, 0, tracked.stderr)
                for args in (("team", "--approve", "fixture"), ("team", "--auto"), ("team", "--start-now"),
                             ("team", "--enqueue"), ("team", "--queue-resume"), ("backlog", "start"),
                             ("backlog", "resume")):
                    observed = self.subprocess_cli(*args, env=env)
                    self.assertNotEqual(observed.returncode, 0)
                    self.assertIn("Managed dispatch held", observed.stderr)
                    self.assertIn("--visible-plan", observed.stderr)
                self.assertFalse(team_queue.snapshot(self.root)["armed"])
                self.assertFalse(team_queue.snapshot(self.root)["items"])

    def test_opt_in_applies_per_invocation_and_legacy_shell_still_reaches_dispatch(self):
        arguments = ("team", "--start-now")
        with patch.object(team_queue, "run", return_value="reached existing dispatch") as dispatch:
            self.assertEqual(self.cli(*arguments), dispatch.return_value)
            for provider, key in team_host.HOST_IDS:
                with self.subTest(provider=provider), patch.dict(os.environ, {key: f"fixture-{provider}"}):
                    self.cli("team", "--track")
                    self.assertEqual(self.cli(*arguments, team_host.HEADLESS_FLAG), dispatch.return_value)
                    dispatch.reset_mock()
                    with self.assertRaisesRegex(ValueError, "Managed dispatch held"):
                        self.cli(*arguments)
                    dispatch.assert_not_called()

    def test_missing_mismatched_and_ambiguous_id_are_held_even_with_opt_in(self):
        self.cli("team", "--track", "codex=expected")
        for env in ({"CODEX_INTERNAL_ORIGINATOR_OVERRIDE": "Codex Desktop"}, {"CLAUDECODE": "1"},
                    {"CODEX_THREAD_ID": "another"}, {"CLAUDE_CODE_SESSION_ID": "expected"},
                    {"CODEX_THREAD_ID": "expected", "CLAUDE_CODE_SESSION_ID": "extra"}):
            with self.subTest(env=env), patch.dict(os.environ, env):
                with self.assertRaisesRegex(ValueError, "Interactive dispatch held"):
                    self.cli("team", "--start-now", team_host.HEADLESS_FLAG)
        self.consumer.assert_not_called()
        self.launch.assert_not_called()

    def test_steer_reuses_existing_queue_item_but_holds_new_followup(self):
        self.cli("task", "add", "work", "Build parser", "--scope", "parser.py")
        team_queue.enqueue(self.root, {"tasks": {"work": "Initial brief"}})
        with patch.dict(os.environ, CODEX_THREAD_ID="fixture-codex"), patch.object(
                team_queue, "read_json", return_value={"brief": "Replacement"}):
            self.cli("team", "--track")
            self.assertEqual(self.cli("team", "--steer", "work")["action"], "replaced_queued")
            with team_queue.locked(self.root) as queue:
                queue["items"][0]["state"] = "dispatched"
            with self.assertRaisesRegex(ValueError, "Managed dispatch held"):
                self.cli("team", "--steer", "work")
            self.assertEqual(len(team_queue.snapshot(self.root)["items"]), 1)
            result = self.cli("team", "--steer", "work", team_host.HEADLESS_FLAG)
            self.assertEqual(result["action"], "followup_queued")

    def test_visible_plan_uses_live_coordinator_not_another_tracked_chat(self):
        self.cli("task", "add", "work", "Build parser", "--scope", "parser.py")
        other = self.cli("team", "--track", "codex=other")["id"]
        request = {"coordinator": other, "provider": "codex", "model": "gpt-6.1",
                   "host_project": "fixture-project", "brief": "Build a parser"}
        with patch.dict(os.environ, CODEX_THREAD_ID="current"), patch.object(team_queue, "read_json", return_value=request):
            current = self.cli("team", "--track")["id"]
            with self.assertRaisesRegex(ValueError, "current tracked coordinator"):
                self.cli("team", "--visible-plan", "work")
            request["coordinator"] = current
            self.assertEqual(self.cli("team", "--visible-plan", "work")["status"], "awaiting_host_creation")
            with patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="other"):
                with self.assertRaisesRegex(ValueError, "exactly one"):
                    self.cli("team", "--visible-plan", "work")
        self.launch.assert_not_called()
