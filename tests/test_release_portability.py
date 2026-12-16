"""Portable foreground installation and ledger smoke, including native Windows."""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import os
import shutil
import stat
import subprocess
import sys
import unittest

from test_release_receipts import file_sha256


@unittest.skipUnless(os.environ.get("PROJECT_OS_CANDIDATE_ZIP"),
                     "supply an exact candidate ZIP and checksum for portability")
class ReleasePortabilityTests(unittest.TestCase):
    def test_foreground_setup_and_ledger_without_git_or_provider_executables(self):
        archive = Path(os.environ["PROJECT_OS_CANDIDATE_ZIP"]).resolve(strict=True)
        self.assertEqual(file_sha256(archive), os.environ.get("PROJECT_OS_CANDIDATE_SHA256"),
                         "Unexpected candidate payload")
        with TemporaryDirectory(prefix="project-os-portable-release-") as temporary:
            base = Path(temporary).resolve()
            user = base / "Fixture home"
            extraction = base / "Extracted ZIP"
            workspace = base / "Workspace résumé"
            installed = base / "Installed toolkit"
            bin_directory = base / "Empty PATH"
            for path in (user, extraction, bin_directory):
                path.mkdir()
            env = {"HOME": str(user), "USERPROFILE": str(user), "PATH": str(bin_directory),
                   "TMPDIR": str(base), "TEMP": str(base), "TMP": str(base), "PYTHONDONTWRITEBYTECODE": "1"}
            for key in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT"):
                if os.name == "nt" and key in os.environ:
                    env[key] = os.environ[key]

            with ZipFile(archive) as bundle:
                names = set()
                for item in bundle.infolist():
                    parts = item.filename.split("/")
                    self.assertFalse(set(parts) & {"", ".", "..", ".git", ".project-os", ".scratch"})
                    self.assertNotIn("\\", item.filename)
                    self.assertNotIn(":", item.filename)
                    self.assertNotIn(item.filename.casefold(), names)
                    self.assertFalse(stat.S_ISLNK(item.external_attr >> 16))
                    names.add(item.filename.casefold())
                self.assertIsNone(bundle.testzip())
                bundle.extractall(extraction)

            def run(script, *args):
                process = subprocess.run([sys.executable, "-I", "-B", str(script), *map(str, args)],
                                         env=env, cwd=base, text=True, capture_output=True, timeout=25)
                self.assertEqual(process.returncode, 0, process.stderr)
                return json.loads(process.stdout)

            init = run(extraction / "setup.py", "--workspace", workspace, "--install-dir", installed,
                       "--project-id", "portable-release", "--plans", "none", "--no-launch")
            self.assertEqual(init["project"]["project_id"], "portable-release")
            shutil.rmtree(extraction)
            cli = installed / "project-os"
            run(cli, "--root", workspace, "task", "add", "portable-task", "Retain synthetic evidence")
            reopened = run(installed / "setup.py", "--workspace", workspace, "--no-launch")
            self.assertEqual(reopened["project"]["mode"], "existing")
            state = run(cli, "--root", workspace, "resume")
            self.assertEqual(state["project"]["id"], "portable-release")
            self.assertIn("portable-task", json.dumps(state))
