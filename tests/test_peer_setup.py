"""Setup keeps independent projects as peers and refuses accidental nesting."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from project_os.onboarding import payload


ROOT = Path(__file__).resolve().parents[1]


def snapshot(directory):
    return {path.relative_to(directory).as_posix(): path.read_bytes()
            for path in sorted(directory.rglob("*")) if path.is_file()}


class PeerSetupTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="orbit-peer-setup-")
        self.addCleanup(temporary.cleanup)
        self.fixture = Path(temporary.name).resolve()
        self.home = self.fixture / "home"
        self.home.mkdir()
        self.env = {"HOME": str(self.home), "PATH": str(self.fixture / "no-tools")}
        self.extraction = self.fixture / "extracted"
        for name, content in payload(ROOT)[0].items():
            path = self.extraction / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.install = self.home / ".local" / "share" / "project-os"
        self.work = self.fixture / "work"
        self.work.mkdir()

    def run_cli(self, script, *args, fail=False):
        run = subprocess.run([sys.executable, "-I", "-B", str(script), *map(str, args)],
                             cwd=self.fixture, env=self.env, text=True, capture_output=True, timeout=60)
        if fail:
            self.assertNotEqual(run.returncode, 0, run.stdout)
            return run.stderr
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def setup(self, workspace, *flags, fail=False):
        script = (self.install if (self.install / "setup.py").exists() else self.extraction) / "setup.py"
        return self.run_cli(script, "--workspace", workspace, "--no-launch", "--no-browser", *flags, fail=fail)

    def projects(self, root, *args):
        return self.run_cli(self.install / "orbit", "--root", root, "projects", *args)

    def test_unrelated_siblings_discover_each_other_without_a_hub(self):
        first, second = self.work / "first", self.work / "second"
        self.setup(first, "--project-id", "first")
        before = snapshot(first)
        result = self.setup(second, "--project-id", "second")
        self.assertEqual(result["discovery"]["status"], "listed")
        self.assertNotIn("project_hub", result)
        self.assertEqual(snapshot(first), before)
        self.assertEqual(result["project"]["project_id"], "second")
        self.assertEqual([p["id"] for p in self.projects(first, "list")], ["second"])
        self.assertEqual([p["id"] for p in self.projects(second, "list")], ["first"])
        # No state is inherited: the second ledger names only itself.
        state = self.run_cli(self.install / "orbit", "--root", second, "resume")
        self.assertEqual(state["project"]["id"], "second")

    def test_nested_setup_is_rejected_before_any_write(self):
        outer = self.work / "outer"
        self.setup(outer, "--project-id", "outer")
        before = snapshot(outer)
        catalog = (self.install / "workspace-catalog.json").read_bytes()
        message = self.setup(outer / "inner", fail=True)
        self.assertIn("--standalone", message)
        self.assertIn(str(outer), message)
        self.assertFalse((outer / "inner").exists())
        self.assertEqual(snapshot(outer), before)
        self.assertEqual((self.install / "workspace-catalog.json").read_bytes(), catalog)

    def test_symlinked_route_into_a_project_is_rejected(self):
        outer = self.work / "outer"
        self.setup(outer, "--project-id", "outer")
        alias = self.work / "alias"
        os.symlink(outer, alias)
        self.assertIn("--standalone", self.setup(alias / "inner", fail=True))
        self.assertFalse((outer / "inner").exists())

    def test_enclosing_a_registered_project_is_rejected(self):
        group = self.work / "group"
        self.setup(group / "member", "--project-id", "member")
        message = self.setup(group, fail=True)
        self.assertIn("member", message)
        self.assertFalse((group / ".project-os").exists())
        self.assertEqual([p["id"] for p in self.projects(group / "member", "list")], [])

    def test_explicit_standalone_nesting_and_repeat_setup_still_work(self):
        outer = self.work / "outer"
        self.setup(outer, "--project-id", "outer")
        self.assertEqual(self.setup(outer / "inner", "--standalone")["discovery"]["status"], "standalone")
        # Repeat setup of an initialized nested workspace is preserved, with or without the flag.
        self.assertEqual(self.setup(outer / "inner")["discovery"]["status"], "standalone")
        self.assertEqual(self.setup(outer)["discovery"]["status"], "listed")


if __name__ == "__main__":
    unittest.main()
