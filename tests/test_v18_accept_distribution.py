"""Independent documentation and v1.7 workspace adoption checks from local ZIPs."""

from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import unittest
from zipfile import ZipFile

from test_candidate import CandidateFixture
import test_v18_accept_workspace as workspace_fixture


GUIDES = ("docs/browser-testing.md", "docs/ios-simulator-testing.md")


@unittest.skipUnless(workspace_fixture.ENABLED, "enable v1.8 installed distribution acceptance")
class V18GuideDistribution(CandidateFixture):
    def test_new_zip_installs_portable_testing_instructions(self):
        self.setup_project("--no-launch")
        installed, = self.install.glob("releases/*")
        for name in GUIDES:
            self.assertEqual((installed / name).read_bytes(), (self.extraction / name).read_bytes())
            text = (installed / name).read_text(encoding="utf-8")
            self.assertIn("Copy into Codex or Claude Code", text)
            self.assertIn("pass", text)
            self.assertIn("pending", text)
            for value in re.findall(r"\[[^\]\n]+\]\(([^()\s]+)\)", text):
                if ":" not in value and not value.startswith("#"):
                    self.assertTrue((installed / name).parent.joinpath(value.split("#", 1)[0]).is_file(), value)
        start = (installed / "START-HERE.md").read_text(encoding="utf-8")
        self.assertTrue(all(name in start for name in GUIDES))
        browser = (installed / GUIDES[0]).read_text(encoding="utf-8").casefold()
        simulator = (installed / GUIDES[1]).read_text(encoding="utf-8").casefold()
        for term in ("viewport", "reload", "screenshot", "orientation"):
            self.assertIn(term, browser)
        for term in ("xcrun simctl", "app window", "safe-area", "size class", "scale", "portrait", "landscape"):
            self.assertIn(term, simulator)
        self.assert_no_worker()

    @unittest.skipUnless(os.environ.get("PROJECT_OS_V18_BASELINE_ZIP"), "supply independently pinned v1.7 ZIP")
    def test_existing_v17_workspace_adopts_without_migrating_saved_conversation(self):
        old = Path(os.environ["PROJECT_OS_V18_BASELINE_ZIP"]).resolve(strict=True)
        pin = os.environ["PROJECT_OS_V18_BASELINE_SHA256"]
        self.assertEqual(sha256(old.read_bytes()).hexdigest(), pin)
        previous = self.base / "V17 Extracted"
        previous.mkdir()
        with ZipFile(old) as bundle:
            for member in bundle.infolist():
                name = PurePosixPath(member.filename)
                self.assertTrue(name.parts and not name.is_absolute())
                self.assertFalse(set(name.parts) & {"..", ".git", ".scratch", ".project-os"})
            self.assertIsNone(bundle.testzip())
            bundle.extractall(previous)
        old_install = self.base / "V17 Installed"
        self.json_cli(previous / "setup.py", "--workspace", self.workspace, "--project-id", "candidate",
                      "--install-dir", old_install, "--plans", "none", "--no-launch")
        before = {"action": "orchestrator.plan", "request_id": "old-project-goal", "payload": {
            "id": "from-v17", "goal": "Keep this prior synthetic goal", "repository_id": "root"}}
        old_result = self.json_cli(old_install / "project-os", "--root", self.workspace, "command", body=json.dumps(before))
        self.assertTrue(old_result["ok"], old_result)
        state, = (self.workspace / ".project-os/orchestrator").glob("from-v17.json")
        original = state.read_bytes()
        self.setup_project("--no-launch")
        fetch = {"action": "workspace.list", "request_id": "adopted-project-threads", "payload": {"kind": "orchestrator"}}
        reply = self.cli("command", body=json.dumps(fetch))
        self.assertTrue(reply["ok"], reply)
        item, = [row for row in reply["result"]["items"] if row["source_id"] == "from-v17"]
        self.assertEqual(item["project_id"] if "project_id" in item else reply["result"]["project_id"], "candidate")
        self.assertEqual(state.read_bytes(), original)
        self.assert_no_worker()
