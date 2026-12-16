"""Pinned Orbit v1.9 setup, returning-workspace and v1.8 upgrade acceptance."""

from hashlib import sha256
import json
import os
from pathlib import Path
import unittest
from zipfile import ZipFile

from test_candidate import CandidateFixture


ENABLED = os.environ.get("PROJECT_OS_V19_ACCEPT") == "1"
PREVIOUS_SHA = "b28eb39ebbb58fa075e9df147ffd8a0edb09cbc53894abfd2379209554f12d7c"
PROJECT = "sample-orbit-v19"
TASK = "review-harbor-plan"
TITLE = "Review the fictional Harbor plan"
BODY = b"Keep this operator-owned requirements file.\n"


@unittest.skipUnless(ENABLED, "set PROJECT_OS_V19_ACCEPT=1 for installed release acceptance")
class V19Installation(CandidateFixture):
    def configure_workspace(self, launcher, *args):
        return self.json_cli(launcher, "--workspace", self.workspace, "--install-dir", self.install,
                             "--no-launch", "--no-browser", *args)

    def tool(self, *args, launcher="orbit", body=None):
        return self.json_cli(self.install / launcher, "--root", self.workspace, *args, body=body)

    def command(self, action, request_id, **payload):
        envelope = {"action": action, "request_id": request_id, "payload": payload}
        reply = self.tool("command", body=json.dumps(envelope))
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    def ledger(self):
        path = self.workspace / ".project-os/events"
        return {event.name: event.read_bytes() for event in path.glob("*.json")}

    def initialize_existing(self, launcher):
        self.workspace.mkdir()
        self.workspace.joinpath("Requirements.md").write_bytes(BODY)
        return self.configure_workspace(launcher, "--project-id", PROJECT, "--plans", "codex,claude")

    def test_zip_adopts_existing_workspace_and_returning_setup_retains_state(self):
        setup = self.extraction / "setup.py"
        first = self.initialize_existing(setup)
        self.assertEqual(first["project"]["mode"], "adopt")
        self.assertEqual(first["project"]["project_id"], PROJECT)
        self.assertEqual(first["project"]["launcher"], str(self.install / "orbit"))
        self.assertEqual(set(first["settings"]["plans"]), {"codex", "claude"})
        self.assertEqual(first["dashboard"]["status"], "not_started")
        version = self.invoke(self.install / "orbit", "--version")
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertRegex(version.stdout.strip(), r"^1\.9(?:[.\w-]*)$")
        self.assertEqual(version.stdout, self.invoke(self.install / "project-os", "--version").stdout)
        self.tool("task", "add", TASK, TITLE, "--scope", "reports")
        self.command("orchestrator.plan", "create-fixture-workflow", id="fixture-workflow",
                     goal="Write an outline from the fictional Harbor plan", repository_id="root")
        before = self.ledger()
        self.workspace.joinpath("PROJECT-OS.md").write_bytes(
            self.workspace.joinpath("PROJECT-OS.md").read_bytes() + b"\nOriginal operator routing note.\n")
        routing = self.workspace.joinpath("PROJECT-OS.md").read_bytes()
        installed = self.install / "setup.py"
        returning = self.configure_workspace(installed)
        self.assertEqual(returning["project"]["mode"], "existing")
        self.assertEqual(returning["project"]["project_id"], PROJECT)
        self.assertEqual(returning["release"], first["release"])
        self.assertEqual(returning["settings"]["plans"], first["settings"]["plans"])
        self.assertIn(TASK, self.tool("resume")["tasks"])
        self.assertEqual(self.tool("resume"), self.tool("resume", launcher="project-os"))
        self.assertIn("fixture-workflow", self.command("orchestrator.show", "read-existing", id="fixture-workflow")["id"])
        self.assertEqual(self.ledger(), before)
        self.assertEqual(self.workspace.joinpath("Requirements.md").read_bytes(), BODY)
        self.assertEqual(self.workspace.joinpath("PROJECT-OS.md").read_bytes(), routing)
        self.assert_no_worker()

    @unittest.skipUnless(os.environ.get("PROJECT_OS_V19_BASELINE_ZIP"), "supply the verified polished v1.8 ZIP")
    def test_v18_upgrade_and_rollback_keep_scoped_tasks_and_saved_agent_work(self):
        prior_zip = Path(os.environ["PROJECT_OS_V19_BASELINE_ZIP"]).resolve(strict=True)
        self.assertEqual(sha256(prior_zip.read_bytes()).hexdigest(), PREVIOUS_SHA)
        old_source = self.base / "Published Orbit v1.8"
        old_source.mkdir()
        with ZipFile(prior_zip) as package:
            self.assertIsNone(package.testzip())
            package.extractall(old_source)  # Entire archive hash was verified before extraction.
        former = self.initialize_existing(old_source / "setup.py")
        self.tool("task", "add", TASK, TITLE, "--capability", "review", "--scope", "reports")
        self.tool("agent", "register", "fixture-reviewer", "--capability", "review", "--scope", "reports")
        claim = self.tool("assign", TASK, "fixture-reviewer")["claim"]
        self.command("orchestrator.plan", "create-v18-fixture", id="v18-fixture", goal=TITLE, repository_id="root")
        before = self.ledger()
        conversation = self.workspace / ".project-os/orchestrator/v18-fixture.json"
        conversation_bytes = conversation.read_bytes()
        marker_bytes = (self.install / "installation.json").read_bytes()

        setup = self.extraction / "setup.py"
        self.assertEqual(self.configure_workspace(setup)["release"], former["release"])
        archive = Path(os.environ.get("PROJECT_OS_CANDIDATE_ZIP", self.base / "candidate.zip"))
        pin = sha256(archive.read_bytes()).hexdigest()
        update = ("installation", "update", "--install-dir", self.install, "--archive", archive)
        denied = self.invoke(setup, *update, "--sha256", "0" * 64)
        self.assertNotEqual(denied.returncode, 0)
        self.assertEqual((self.install / "current").read_text().strip(), former["release"])
        upgraded = self.json_cli(setup, *update, "--sha256", pin)
        self.assertNotEqual(upgraded["release"], former["release"])
        self.assertEqual(self.tool("resume")["tasks"][TASK]["assignment"]["claim"], claim)
        self.assertEqual(self.tool("resume"), self.tool("resume", launcher="project-os"))
        self.assertEqual(self.ledger(), before)
        self.assertEqual(conversation.read_bytes(), conversation_bytes)
        self.assertEqual((self.install / "installation.json").read_bytes(), marker_bytes)
        self.assertEqual(self.workspace.joinpath("Requirements.md").read_bytes(), BODY)

        installed_setup = self.install / "setup.py"
        self.json_cli(installed_setup, "installation", "rollback", "--release", former["release"])
        self.assertEqual(self.tool("resume")["tasks"][TASK]["assignment"]["claim"], claim)
        self.assertEqual(self.ledger(), before)
        self.assert_no_worker()
