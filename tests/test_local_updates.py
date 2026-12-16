"""Local update checks and explicit activation through the installed setup entry."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from project_os import onboarding
from project_os.portability import WINDOWS


ROOT = Path(__file__).resolve().parents[1]


class LocalUpdateTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(prefix="project-os-local-update-")
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.installed = self.root / "installed"
        self.channel = self.root / "local channel"
        self.workspace = self.root / "project"
        self.channel.mkdir()
        with onboarding.installation_lock(self.installed):
            initial, _ = onboarding.install(ROOT, self.installed)
        self.original = initial.name

    def call(self, *args, success=True):
        result = subprocess.run([sys.executable, "-B", str(self.installed / "setup.py"), *args],
                                capture_output=True, text=True, cwd=self.root)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return json.loads(result.stdout) if success else result.stderr

    def installation(self, *args, success=True):
        return self.call("installation", *args, success=success)

    def candidate(self, *, broken_dashboard=False):
        source = self.root / "candidate"
        files, _ = onboarding.payload(ROOT)
        for name, data in files.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (source / "README.md").write_text("# Reviewed candidate\n")
        if broken_dashboard:
            (source / "project_os/dashboard_launcher.py").write_text("raise SystemExit(42)\n", encoding="utf-8")
        result = subprocess.check_output(
            [sys.executable, "-B", str(ROOT / "workstreams/OS02/distribution.py"), "build",
             "--source", str(source), "--output", str(self.channel / "candidate.zip"), "--release-manifest"],
            text=True,
        )
        return json.loads(result)

    def test_explicit_archive_update_does_not_require_a_channel(self):
        candidate = self.candidate()
        archive = self.channel / "candidate.zip"
        preserved_alias = (self.installed / "project-os").read_bytes()
        self.assertIn("approved SHA-256", self.installation(
            "update", "--archive", str(archive), "--sha256", "f" * 64, success=False,
        ))
        self.assertEqual(onboarding.verify_release(self.installed), self.original)
        result = self.installation("update", "--archive", str(archive), "--sha256", candidate["sha256"])
        self.assertEqual(result["previous"], self.original)
        self.assertEqual(result["release"], candidate["release"])
        self.assertEqual(self.installation("check")["status"], "disabled")
        self.assertEqual((self.installed / "project-os").read_bytes(), preserved_alias)
        self.assertEqual(onboarding.preferred_launcher(self.installed, durable=True), self.installed / "orbit")

    def test_opt_in_verify_activate_preserve_on_repeat_and_rollback(self):
        self.assertEqual(self.installation("check")["status"], "disabled")
        candidate = self.candidate()
        with ZipFile(self.channel / "candidate.zip") as package:
            self.assertIn("workstreams/OS05/MEMORY-v1.md", package.namelist())
            self.assertIn("workstreams/OS02/LIFECYCLE.md", package.namelist())
            self.assertIn("workstreams/OS02/CLAUDE-CODE.md", package.namelist())
            self.assertFalse(any("HANDOFF" in path for path in package.namelist()))
        self.installation("source", "--directory", str(self.channel))
        check = self.installation("check")
        self.assertEqual(check["status"], "available")
        self.assertEqual(check["sha256"], candidate["sha256"])
        self.assertEqual(onboarding.verify_release(self.installed), self.original)

        guided = self.call("--workspace", str(self.workspace), "--no-launch", "--no-browser")
        self.assertEqual(guided["update"]["status"], "available")
        self.assertEqual(guided["release"], self.original)
        if not WINDOWS:
            dashboard = self.call("dashboard", "status", "--workspace", str(self.workspace))
            self.assertEqual(dashboard["update"]["sha256"], candidate["sha256"])
        self.assertIn("approved SHA-256", self.installation("update", "--sha256", "f" * 64, success=False))
        self.assertEqual(onboarding.verify_release(self.installed), self.original)

        selected = self.installation("update", "--sha256", check["sha256"])
        self.assertEqual(selected["previous"], self.original)
        self.assertEqual(selected["release"], candidate["release"])
        self.assertEqual(self.installation("check")["status"], "current")
        old_extraction = subprocess.check_output(
            [sys.executable, "-B", str(ROOT / "setup.py"), "--workspace", str(self.workspace),
             "--install-dir", str(self.installed), "--no-launch", "--no-browser"], text=True,
        )
        self.assertEqual(json.loads(old_extraction)["release"], candidate["release"])
        self.installation("rollback", "--release", self.original)
        self.assertEqual(onboarding.verify_release(self.installed), self.original)
        self.installation("source", "--disable")
        self.assertEqual(self.installation("check")["status"], "disabled")

    def test_tampering_and_unsafe_archive_never_select_candidate(self):
        self.candidate()
        archive = self.channel / "candidate.zip"
        self.installation("source", "--directory", str(self.channel))
        expected = self.installation("check")["sha256"]
        manifest = self.channel / "release.json"
        record = json.loads(manifest.read_text())
        manifest.write_text(json.dumps({**record, "release": "b" * 64}))
        self.assertIn("declared release", self.installation("update", "--sha256", expected, success=False))
        self.assertEqual(onboarding.verify_release(self.installed), self.original)
        manifest.write_text(json.dumps(record))
        with archive.open("ab") as stream:
            stream.write(b"tampering")
        self.assertIn("checksum differs", self.installation("check", success=False))
        self.assertIn("approved SHA-256", self.installation("update", "--sha256", expected, success=False))
        self.assertEqual(onboarding.verify_release(self.installed), self.original)

        with ZipFile(archive, "w") as package:
            package.writestr("../outside", "synthetic")
        forged = sha256_file(archive)
        (self.channel / "release.json").write_text(json.dumps({
            "schema_version": 1, "archive": archive.name, "sha256": forged, "release": "a" * 64,
        }))
        self.assertIn("Unsafe archive path", self.installation("update", "--sha256", forged, success=False))
        self.assertEqual(onboarding.verify_release(self.installed), self.original)
        self.assertFalse((self.root / "outside").exists())

    def test_auto_selects_only_the_pinned_archive_and_rollback_disarms(self):
        candidate = self.candidate()
        self.installation("source", "--directory", str(self.channel))
        args = ("--workspace", str(self.workspace), "--no-launch", "--no-browser")
        self.assertEqual(self.installation("auto")["status"], "disabled")
        self.installation("auto", "--sha256", "1" * 64)
        initial = self.call(*args, "--template", "team")
        self.assertEqual(initial["automatic_update"]["status"], "waiting")
        self.assertEqual(initial["template"]["roles"]["status"], "created")
        self.assertEqual(onboarding.verify_release(self.installed), self.original)

        self.assertEqual(self.installation("auto", "--sha256", candidate["sha256"])["status"], "armed")
        archive = self.channel / "candidate.zip"
        reviewed = archive.read_bytes()
        archive.write_bytes(reviewed + b"corruption")
        self.assertEqual(self.call(*args)["automatic_update"]["status"], "held")
        self.assertEqual(onboarding.verify_release(self.installed), self.original)

        archive.write_bytes(reviewed)
        self.assertIn("workspace already belongs", self.call(*args, "--project-id", "other", success=False))
        self.assertEqual(onboarding.verify_release(self.installed), self.original)
        report = self.call(*args)
        self.assertEqual(report["automatic_update"]["previous"], self.original)
        self.assertEqual(report["automatic_update"]["status"], "selected")
        self.assertEqual(report["release"], candidate["release"])
        self.assertEqual(self.call(*args)["automatic_update"]["status"], "inactive")
        self.installation("rollback", "--release", self.original)
        self.assertEqual(self.call(*args)["automatic_update"]["status"], "disabled")
        self.assertEqual(onboarding.verify_release(self.installed), self.original)

    @unittest.skipIf(WINDOWS, "Managed dashboard restart uses POSIX")
    def test_unhealthy_auto_release_restores_previous_managed_dashboard(self):
        candidate = self.candidate(broken_dashboard=True)
        self.call("--workspace", str(self.workspace), "--no-launch", "--no-browser")
        self.installation("source", "--directory", str(self.channel))
        self.installation("auto", "--sha256", candidate["sha256"])
        self.addCleanup(self.call, "dashboard", "stop", "--workspace", str(self.workspace))
        opened = self.call("dashboard", "open", "--workspace", str(self.workspace), "--port", "0", "--no-browser")
        self.assertEqual(opened["status"], "running")
        self.assertEqual(opened["automatic_update"]["status"], "rolled_back")
        self.assertEqual(opened["automatic_update"]["rejected_release"], candidate["release"])
        self.assertEqual(onboarding.verify_release(self.installed), self.original)
        self.assertEqual(self.installation("auto")["status"], "disabled")


def sha256_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    unittest.main()
