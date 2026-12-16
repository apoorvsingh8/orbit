"""Explicitly opted-in live smoke test. Uses two included subscription turns on macOS."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == "darwin" and os.getenv("ORBIT_TEST_TEAM_LIVE") == "verified",
                     "Requires operator-confirmed included quota and disabled Claude Usage credits")
class InstalledTeam(unittest.TestCase):
    def test_installed_parallel_turns(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            workspace = root / "existing project"
            workspace.mkdir()
            notes = workspace / "notes.md"
            notes.write_text("Keep this file.")
            install = root / "toolkit"

            def call(*args, body=None):
                result = subprocess.run([sys.executable, "-B", *args], input=json.dumps(body),
                                        text=True, capture_output=True, check=True, timeout=180)
                return json.loads(result.stdout)

            def cli(*args, body=None):
                return call(install / "orbit", "--root", workspace, *args, body=body)

            call(source / "setup.py", "--workspace", workspace, "--install-dir", install,
                 "--plans", "codex,claude", "--team-route", "codex=" + os.environ["ORBIT_TEST_CODEX_MODEL"],
                 "--team-route", "claude=" + os.environ["ORBIT_TEST_CLAUDE_MODEL"], "--team-turns", "8",
                 "--claude-credits-off", "--no-browser", "--no-launch")
            for host in (".claude", ".agents"):
                skill = workspace / host / "skills/project-orchestrator/SKILL.md"
                self.assertIn("team --approve DIGEST --follow", skill.read_text())
            request = {"routes": {"codex": os.environ["ORBIT_TEST_CODEX_MODEL"],
                                  "claude": os.environ["ORBIT_TEST_CLAUDE_MODEL"]},
                       "tasks": {"a": "Return a Python function def add(x,y) adding x and y.",
                                 "b": "Return Python asserts for add(x,y) including zero and negative integers."}}
            for key in request["tasks"]:
                request["tasks"][key] += " Return only plain Python source, no markdown."
                cli("task", "add", key, "Arithmetic " + key, "--scope", key + ".py")
            self.assertEqual(cli("monitor")["parallel_suggestion"]["tasks"], ["a", "b"])
            self.assertTrue(cli("team", "--status")["authorization"]["enabled"])
            try:
                batch = cli("team", "--auto", "--results", body={"tasks": request["tasks"], "roles": {"b": "test"}})["batches"][0]
            finally:
                cli("team", "--disable")
            self.assertEqual([a["role"] for a in batch["assignments"]], ["build", "test"])
            outcome = batch["outcome"]
            self.assertTrue(outcome["completed"])
            self.assertEqual(len(batch["sessions"]), 2)
            self.assertEqual({r["provider"] for r in outcome["sessions"]},
                             {"codex-subscription", "claude-subscription"})
            for sid, expected in zip(batch["sessions"], [ast.FunctionDef, ast.Assert]):
                parsed = ast.parse(outcome["candidates"][sid].strip().removeprefix("```python").removesuffix("```"))
                self.assertTrue(any(isinstance(node, expected) for node in parsed.body))
                cli("command", body={"action": "sessions.cancel", "request_id": "close-" + sid,
                                     "payload": {"id": sid}})
            self.assertFalse(cli("team", body=request)["jobs"])
            self.assertEqual(notes.read_text(), "Keep this file.")
