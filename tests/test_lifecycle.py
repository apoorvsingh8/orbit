"""Subprocess smoke tests for the command-line entry point."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=ROOT)
        self.addCleanup(temporary.cleanup)
        self.fixture = temporary.name
        self.workspace = Path(self.fixture) / "fixture"
        self.environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")

    def command(self, *args, ok=True):
        invocation = subprocess.run([sys.executable, "-m", "project_os", "--root",
                                     str(self.workspace), *args], cwd=ROOT, env=self.environment,
                                    capture_output=True, text=True)
        if not ok:
            self.assertNotEqual(invocation.returncode, 0, invocation.stdout)
            return invocation.stderr
        self.assertEqual(invocation.returncode, 0, invocation.stderr)
        return json.loads(invocation.stdout)

    def git(self, *args):
        invocation = subprocess.run(["git", "-C", str(self.workspace), *args], check=True,
                                    capture_output=True, text=True)
        return invocation.stdout.strip()

    def test_existing_project_lifecycle(self):
        self.workspace.mkdir()
        self.git("init", "-b", "main")
        artifact = self.workspace / "original.md"
        artifact.write_text("Original content\n", encoding="utf-8")
        self.command("adopt", "fixture")
        self.assertEqual(artifact.read_text(), "Original content\n")
        self.command("task", "add", "first", "First task", "--capability", "writing")
        self.command("task", "add", "second", "Second task", "--depends-on", "first")
        self.command("agent", "register", "writer", "--capability", "writing")
        self.command("assign", "second", "writer", ok=False)
        claim = self.command("assign", "first", "writer")["claim"]
        self.command("heartbeat", "first", "--claim", claim)
        self.assertFalse(self.command("monitor")["tasks"][0]["stale"])
        self.command("complete", "first", "--claim", claim, ok=False)
        self.command("evidence", "first", "original.md", "--claim", claim)
        self.command("complete", "first", "--claim", claim)
        self.assertTrue(self.command("monitor")["tasks"][1]["ready"])
        self.git("add", "original.md")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                 "commit", "-m", "Fixture")
        commit = self.git("rev-parse", "HEAD")
        approval = self.workspace / "approval.json"
        record = {"schema_version": 1, "candidate": commit, "reviewer": "writer",
                  "verdict": "pass", "tasks": ["first"]}
        approval.write_text(json.dumps(record))
        self.command("release", "r1", "--task", "first", "--approval", "approval.json", ok=False)
        record["reviewer"] = "independent"
        approval.write_text(json.dumps(record))
        self.command("release", "r1", "--task", "first", "--approval", "approval.json")
        state = self.command("resume")
        (self.workspace / ".project-os/cache.sqlite3").unlink()
        self.assertEqual(state, self.command("resume"))
        self.assertEqual(state["releases"]["r1"]["commit"], commit)

    def test_scope_collision_and_recovery(self):
        self.command("init", "fixture")
        self.command("agent", "register", "one")
        self.command("agent", "register", "two")
        self.command("task", "add", "first", "First", "--scope", "docs/")
        self.command("task", "add", "second", "Second", "--scope", "DOCS/new.md")
        first = self.command("assign", "first", "one")["claim"]
        self.command("assign", "second", "two", ok=False)
        before = self.command("monitor")["tasks"][0]["heartbeat_at"]
        self.command("heartbeat", "first", "--claim", first)
        reason = ("--reason", "Worker stopped")
        refusal = self.command("requeue", "first", "--claim", first,
                               "--expected-heartbeat", before, *reason, ok=False)
        self.assertIn("heartbeat changed", refusal)
        after = self.command("monitor")["tasks"][0]["heartbeat_at"]
        refusal = self.command("requeue", "first", "--claim", "invalid",
                               "--expected-heartbeat", after, *reason, ok=False)
        self.assertIn("claim does not match", refusal)
        self.command("requeue", "first", "--claim", first, "--expected-heartbeat", after, *reason)
        self.command("heartbeat", "first", "--claim", first, ok=False)
        self.command("assign", "second", "two")


if __name__ == "__main__":
    unittest.main()
