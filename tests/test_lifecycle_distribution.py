"""Disposable lifecycle, recovery package and installation tests."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from project_os import lifecycle, onboarding
from project_os.lifecycle_archive import restore, write_zip
from project_os.store import Store


ROOT = Path(__file__).resolve().parents[1]


class DistributionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="project-os-lifecycle-")
        self.addCleanup(directory.cleanup)
        self.fixture = Path(directory.name)
        self.workspace = self.fixture / "workspace"
        self.workspace.mkdir()
        self.cli("init", "fixture")

    def cli(self, *arguments):
        return json.loads(subprocess.check_output(
            [sys.executable, "-B", str(ROOT / "project-os"), "--root", str(self.workspace), *arguments],
            text=True,
        ))

    def handle(self, action, **payload):
        return lifecycle.handle(self.workspace, "lifecycle." + action, payload)

    def test_template_is_additive_and_handoff_excludes_private_fields(self):
        self.cli("task", "add", "fixture-task", "Private fixture title")
        self.assertIn("general", self.handle("templates.list")["templates"])
        created = self.handle("templates.apply", template="software")
        content = (self.workspace / created["path"]).read_bytes()
        self.assertEqual(self.handle("templates.apply", template="research")["status"], "preserved")
        self.assertEqual((self.workspace / created["path"]).read_bytes(), content)
        result = self.handle("handoff.export", name="transfer")
        summary = (self.workspace / result["path"]).read_text()
        self.assertIn("pending", summary)
        self.assertNotIn("Private fixture title", summary)
        self.assertNotIn(str(self.workspace), summary)
        with self.assertRaises(ValueError):
            self.handle("handoff.export", name="../elsewhere")

    def test_backup_roundtrip_replays_durable_state_in_a_new_root(self):
        self.cli("task", "add", "fixture-task", "Test durable state")
        (self.workspace / ".env").write_text("SYNTHETIC_SECRET=1")
        self.handle("backup.create", name="recovery")
        package = self.workspace / ".project-os/lifecycle/recovery.backup.zip"
        with ZipFile(package) as archive:
            self.assertNotIn(".env", archive.namelist())
            self.assertNotIn(".project-os/cache.sqlite3", archive.namelist())
        result = self.handle("backup.restore", name="recovery", destination="copy")
        restored = self.workspace / result["path"]
        self.assertEqual(Store(self.workspace).replay(), Store(restored).replay())
        with self.assertRaises(FileExistsError):
            self.handle("backup.restore", name="recovery", destination="copy")

    def test_custom_team_template_is_reusable_and_does_not_register_agents(self):
        template = {"template": "team-review", "title": "Team review", "brief": "# Review\n",
                    "roles": [{"id": "reviewer", "responsibilities": "Check the evidence", "capabilities": ["qa"]}]}
        self.assertEqual(self.handle("templates.save", **template)["status"], "saved")
        self.assertEqual(self.handle("templates.save", **template)["status"], "preserved")
        with self.assertRaises(ValueError):
            self.handle("templates.save", **{**template, "title": "Replacement"})
        with self.assertRaises(ValueError):
            self.handle("templates.save", **{**template, "template": "../outside"})
        self.assertEqual(self.handle("templates.show", template="team-review"), template)
        listing = self.handle("templates.list")
        self.assertEqual(listing["items"][-1]["role_count"], 1)
        result = self.handle("templates.apply", template="team-review")
        role_path = self.workspace / result["roles"]["path"]
        self.assertEqual(json.loads(role_path.read_text())["roles"], template["roles"])
        self.assertEqual(Store(self.workspace).replay()[1]["agents"], {})
        role_path.write_text("Operator-edited roles")
        self.assertEqual(self.handle("templates.apply", template="team-review")["roles"]["status"], "preserved")
        self.assertEqual(role_path.read_text(), "Operator-edited roles")
        self.handle("backup.create", name="with-team")
        restored = self.handle("backup.restore", name="with-team", destination="second")
        other = self.workspace / restored["path"]
        self.assertEqual(lifecycle.handle(other, "lifecycle.templates.show", {"template": "team-review"}), template)

    def test_existing_brief_is_preserved_without_unrelated_team_roles(self):
        frame = self.workspace / "stages" / "01_frame"
        frame.mkdir(parents=True)
        (frame / "brief.md").write_bytes(b"Original operator brief\n")
        self.assertEqual(self.handle("templates.apply", template="team")["status"], "preserved")
        self.assertFalse((frame / "team-template.json").exists())
        self.assertEqual((frame / "brief.md").read_bytes(), b"Original operator brief\n")

    def test_deterministic_zip_and_invalid_restore(self):
        first, second = (self.fixture / name for name in ("first.zip", "second.zip"))
        files = {"setup.py": b"fixture", "docs/example.md": b"doc"}
        self.assertEqual(write_zip(first, files), write_zip(second, dict(reversed(list(files.items())))))
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with self.assertRaises(FileExistsError):
            write_zip(first, files)
        bad = self.fixture / "bad.zip"
        with ZipFile(bad, "w") as archive:
            archive.writestr("../outside", "fixture")
        with self.assertRaises(ValueError):
            restore(bad, self.fixture / "untouched")
        self.assertFalse((self.fixture / "untouched").exists())

    def test_distribution_walk_ignores_transient_workspaces(self):
        source = self.fixture / "source"
        for name in ("setup.py", "project-os", "project_os/onboarding.py", "project_os/dashboard.py",
                     "workstreams/OS01/dashboard/index.html", "workstreams/OS01/dashboard/inter-latin.woff2",
                     "workstreams/OS01/dashboard/Inter-OFL.txt", "workstreams/OS01/dashboard/other.woff2",
                     "workstreams/OS01/dashboard/private-notes.txt",
                     "workstreams/OS05/INTELLIGENCE-v17.md"):
            item = source / name
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_bytes(b"Fixture\n")
        transient = source / "workstreams/OS05/temporary-workspace"
        transient.mkdir()
        scandir = os.scandir

        def scan(path):
            if Path(path) == transient:
                raise FileNotFoundError("Disposable workstream fixture finished")
            return scandir(path)

        with patch.object(os, "scandir", side_effect=scan):
            files, _ = onboarding.payload(source)
        self.assertIn("workstreams/OS05/INTELLIGENCE-v17.md", files)
        self.assertIn("workstreams/OS01/dashboard/inter-latin.woff2", files)
        self.assertIn("workstreams/OS01/dashboard/Inter-OFL.txt", files)
        self.assertNotIn("workstreams/OS01/dashboard/other.woff2", files)
        self.assertNotIn("workstreams/OS01/dashboard/private-notes.txt", files)
        self.assertFalse(any("temporary-workspace" in name for name in files))

    def test_explicit_install_rollback_and_checksum_refusal(self):
        install = self.fixture / "install"
        with onboarding.installation_lock(install):
            _, _ = onboarding.install(ROOT, install)
        first = onboarding.verify_release(install)
        source = self.fixture / "candidate"
        source.mkdir()
        files, _ = onboarding.payload(ROOT)
        for name, data in files.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (source / "README.md").write_text("# Isolated candidate")
        with onboarding.installation_lock(install):
            target, _ = onboarding.install(source, install)
        self.assertNotEqual(target.name, first)
        result = onboarding.installation_action(install, "rollback", first)
        self.assertEqual(result["previous"], target.name)
        self.assertEqual(onboarding.verify_release(install), first)
        untracked = target / "extra.pyc"
        untracked.write_bytes(b"Unexpected bytecode")
        with self.assertRaisesRegex(ValueError, "checksum"):
            onboarding.installation_action(install, "rollback", target.name)
        untracked.unlink()
        (target / "README.md").write_text("Corrupted")
        with self.assertRaisesRegex(ValueError, "checksum"):
            onboarding.installation_action(install, "rollback", target.name)
        self.assertEqual(onboarding.verify_release(install), first)

    def test_orbit_wrapper_conflicts_preserve_existing_executables_and_release(self):
        install = self.fixture / "install"
        with onboarding.installation_lock(install):
            _, _ = onboarding.install(ROOT, install)
        pointer = (install / "current").read_bytes()
        old_alias = (install / "project-os").read_bytes()
        orbit = install / "orbit"
        orbit.unlink()
        orbit.write_bytes(b"unrelated executable bytes")
        with onboarding.installation_lock(install), self.assertRaisesRegex(ValueError, "unsafe launcher: orbit"):
            onboarding.install(ROOT, install)
        self.assertEqual(orbit.read_bytes(), b"unrelated executable bytes")
        self.assertEqual(onboarding.preferred_launcher(install, durable=True), install / "project-os")
        orbit.unlink()
        if os.name != "nt":
            outside = self.fixture / "unrelated-orbit"
            outside.write_bytes(b"unrelated executable target")
            orbit.symlink_to(outside)
            with onboarding.installation_lock(install), self.assertRaisesRegex(ValueError, "unsafe launcher: orbit"):
                onboarding.install(ROOT, install)
            self.assertTrue(orbit.is_symlink())
            self.assertEqual(outside.read_bytes(), b"unrelated executable target")
        self.assertEqual((install / "current").read_bytes(), pointer)
        self.assertEqual((install / "project-os").read_bytes(), old_alias)


if __name__ == "__main__":
    unittest.main()
