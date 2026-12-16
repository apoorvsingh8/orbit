"""Verify resumable setup through the durable Orbit launcher and command envelope."""

from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from project_os import onboarding_guide, plan_settings
from project_os.store import Store


ROOT = Path(__file__).resolve().parents[1]


class GuidedSetupTests(TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(prefix="orbit-guide-")
        self.addCleanup(fixture.cleanup)
        self.fixture = Path(fixture.name).resolve()
        self.workspace = self.fixture / "Selected Project"
        self.install = self.fixture / "Orbit Install"
        self.home = self.fixture / "Private Home"
        self.bin = self.fixture / "Fake Providers"
        self.home.mkdir()
        self.bin.mkdir()
        self.marker = self.fixture / "inference-attempted"
        for provider in ("codex", "claude"):
            path = self.bin / provider
            path.write_text(f'#!/bin/sh\n: > "{self.marker}"\nexit 1\n')
            path.chmod(0o700)
        self.env = {**os.environ, "HOME": str(self.home), "PATH": str(self.bin)}
        self.counter = 0

    def cli(self, script, *args, body=None):
        reply = subprocess.run([sys.executable, "-B", str(script), *map(str, args)],
                               cwd=self.fixture, env=self.env, input=body,
                               text=True, capture_output=True, timeout=25)
        self.assertEqual(reply.returncode, 0, reply.stderr)
        return json.loads(reply.stdout)

    def setup(self, *extra):
        return self.cli(ROOT / "setup.py", "--workspace", self.workspace, "--install-dir", self.install,
                        "--no-launch", "--no-browser", "--guided", *extra)

    def command(self, action, expected=True, **payload):
        self.counter += 1
        message = {"schema_version": 1, "action": action, "request_id": f"guide-fixture-{self.counter}",
                   "payload": payload}
        reply = self.cli(self.install / "orbit", "--root", self.workspace, "command",
                         body=json.dumps(message))
        self.assertEqual(reply["ok"], expected, reply)
        return reply.get("result")

    def advance(self, revision=0, **fields):
        return self.command("lifecycle.guide.update", operation="next", revision=revision, **fields)

    def test_agent_setup_and_existing_workspace_resume_with_one_read_only_goal(self):
        self.workspace.mkdir()
        original = self.workspace / "AGENTS.md"
        original.write_bytes(b"Keep the authored project guidance.\n")
        setup = self.setup("--project-id", "guided-project")
        self.assertEqual(setup["project"]["mode"], "adopt")
        self.assertEqual(setup["onboarding"], {"project_id": "guided-project", "step": "project", "status": "new",
                                               "recommended": True, "href": "#onboarding"})
        self.assertFalse((self.workspace / ".project-os" / "onboarding-guide.json").exists())
        status = self.command("lifecycle.guide.status")
        self.assertEqual(status["step"], "project")
        self.assertFalse((self.workspace / ".project-os" / "commands").exists())
        tools = self.advance()
        check = self.advance(tools["revision"], plans=["codex", "claude"], preferred_worker="claude")
        self.assertEqual(check["step"], "check")
        self.assertEqual(plan_settings.load(self.workspace)["plans"], ["none"])
        ready = self.advance(check["revision"])
        goal = "Write an offline project inventory."
        backed = self.command("lifecycle.guide.update", operation="back", revision=ready["revision"],
                              goal=goal, walkthrough=True)
        self.assertEqual(backed["step"], "check")
        ready = self.advance(backed["revision"])
        self.assertEqual(ready["goal"], goal)
        self.assertEqual(self.command("lifecycle.guide.status"), ready)
        complete = self.advance(ready["revision"], walkthrough=True)
        self.assertEqual(complete["status"], "completed")
        self.assertEqual(complete["skills"], {"codex": "installed", "claude": "installed"})
        self.assertTrue(complete["walkthrough"])
        self.assertEqual(complete["links"]["goal"], "#orchestrator/" + complete["goal_id"])
        self.assertEqual(self.command("sessions.list")["items"], [])
        self.assertEqual(self.command("governance.inbox")["approvals"], [])
        self.assertEqual(plan_settings.load(self.workspace)["plans"], ["codex", "claude"])
        self.assertEqual(original.read_bytes(), b"Keep the authored project guidance.\n")

        again = self.setup()
        self.assertEqual(again["project"]["mode"], "existing")
        self.assertEqual(again["project"]["project_id"], "guided-project")
        self.assertEqual(again["onboarding"]["status"], "completed")
        edited = self.command("lifecycle.guide.update", operation="reopen", revision=complete["revision"])
        check = self.advance(edited["revision"], plans=["claude"])
        ready = self.advance(check["revision"])
        saved = self.advance(ready["revision"])
        self.assertEqual(saved["goal_id"], complete["goal_id"])
        self.assertEqual(len(self.command("orchestrator.list")["items"]), 1)
        self.assertEqual(self.command("orchestrator.show", id=complete["goal_id"])["status"], "clarifying")
        self.assertFalse(self.marker.exists())

    def test_skip_conflict_and_finish_retry_reuse_the_durable_goal_id(self):
        self.workspace.mkdir()
        Store(self.workspace).transact(
            lambda _: ("project.created", {"id": "fresh"}), creating=True)
        update = lambda revision, operation="next", **fields: onboarding_guide.update(
            self.workspace, {"operation": operation, "revision": revision, **fields})
        skipped = update(0, "skip")
        self.assertEqual(skipped["status"], "skipped")
        self.assertFalse(skipped["recommended"])
        reopened = update(skipped["revision"], "reopen")
        self.assertEqual(reopened["step"], "project")
        with self.assertRaisesRegex(ValueError, "guide changed"):
            update(skipped["revision"])
        tools = update(reopened["revision"])
        check = update(tools["revision"], plans=["none"])
        ready = update(check["revision"])
        original = onboarding_guide.orchestrator.handle

        def interrupt_after_creation(*args):
            original(*args)
            raise OSError("simulated interruption after draft creation")

        with patch.object(onboarding_guide.orchestrator, "handle", side_effect=interrupt_after_creation):
            with self.assertRaisesRegex(OSError, "simulated interruption"):
                update(ready["revision"], goal="Prepare the synthetic release notes.")
        pending = onboarding_guide.status(self.workspace)
        self.assertEqual(pending["status"], "finishing")
        recovered = update(pending["revision"])
        self.assertEqual(recovered["goal_id"], pending["goal_id"])
        self.assertEqual(recovered["status"], "completed")
        self.assertEqual(len(original(self.workspace, "orchestrator.list", {})["items"]), 1)
