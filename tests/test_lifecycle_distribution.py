"""Disposable lifecycle, recovery package and installation tests."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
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


if __name__ == "__main__":
    unittest.main()
