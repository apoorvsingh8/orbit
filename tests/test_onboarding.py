"""Exercise onboarding through the extracted and installed launchers."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.request import ProxyHandler, build_opener

from project_os.onboarding import payload


ROOT = Path(__file__).resolve().parents[1]


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="project-os-onboarding-")
        self.addCleanup(temporary.cleanup)
        fixture = Path(temporary.name).resolve()
        self.fixture = fixture
        self.home = fixture / "User Home"
        fake_bin = fixture / "Program Bin"
        self.home.mkdir()
        fake_bin.mkdir()
        self.started_provider = fixture / "provider-started"
        for binary in ("codex", "claude", "ollama", "lms"):
            executable = fake_bin / binary
            executable.write_text(f'#!/bin/sh\n: > "{self.started_provider}"\nexit 90\n', encoding="utf-8")
            executable.chmod(0o700)
        self.env = {"HOME": str(self.home), "PATH": str(fake_bin)}
        self.extraction = fixture / "ZIP Extracted"
        self.extraction.mkdir()
        for name, content in payload(ROOT)[0].items():
            path = self.extraction / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.workspace = fixture / "Project Folder"
        self.install = self.home / ".local" / "share" / "project-os"

    def run_cli(self, script, *args, fail=False):
        run = subprocess.run([sys.executable, "-I", "-B", str(script), *map(str, args)],
                             cwd=self.fixture, env=self.env, text=True, capture_output=True, timeout=30)
        if fail:
            self.assertNotEqual(run.returncode, 0)
            return run.stderr
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def setup_project(self, *args):
        return self.run_cli(self.extraction / "setup.py", "--workspace", self.workspace, "--no-browser", *args)

    def test_shared_installation_discovery(self):
        self.setup_project("--project-id", "host", "--no-launch")
        def setup(name, *flags):
            return self.run_cli(self.install / "setup.py", "--workspace", self.fixture / name, "--no-launch",
                                "--no-browser", *flags)["discovery"]["status"]
        def projects(root, *args):
            return self.run_cli(self.install / "orbit", "--root", root, "projects", *args)
        child = self.fixture / "other"
        self.assertEqual(setup("other"), "listed")
        self.assertEqual(setup("private", "--standalone"), "standalone")
        self.assertEqual(setup("private"), "standalone")
        self.assertEqual(setup("duplicate", "--project-id", "other"), "conflict")
        self.assertEqual([p["id"] for p in projects(self.workspace, "list")], ["other"])
        self.assertEqual([p["id"] for p in projects(child, "list")], ["host"])
        self.assertEqual(projects(self.fixture / "private", "list"), [])
        self.assertEqual(projects(self.fixture / "duplicate", "list"), [])
        self.assertEqual(projects(self.workspace, "select", "other")["root"], str(child))
        projects(self.workspace, "remove", "other")
        self.assertEqual(setup("other"), "listed")
        self.assertEqual(projects(self.workspace, "list"), [])
        self.assertEqual(len(projects(child, "list")), 1)
        self.workspace.rename(self.fixture / "old-host")
        self.setup_project("--project-id", "host", "--no-launch")
        self.run_cli(self.install / "orbit", "--root", child, "projects", "select", "host", fail=True)

    def test_project_hub_keeps_work_separate(self):
        self.setup_project("--project-id", "host", "--no-launch")
        child = self.fixture / "other"
        for _ in range(2):
            self.run_cli(self.install / "setup.py", "--workspace", child, "--project-hub", self.workspace,
                         "--no-launch", "--no-browser")
        self.run_cli(self.install / "orbit", "--root", child, "task", "add", "one", "Child task", "--scope", "src")
        rows = self.run_cli(self.install / "orbit", "--root", self.workspace, "projects", "overview")
        self.assertEqual([(r["id"], r["total"]) for r in rows], [("host", 0), ("other", 1)])
        duplicate = self.fixture / "duplicate"
        self.run_cli(self.install / "setup.py", "--workspace", duplicate, "--project-hub", self.workspace,
                     "--project-id", "host", "--no-launch", fail=True)
        self.assertFalse(duplicate.exists())

    def test_adopt_reopen_and_route_without_the_extraction(self):
        self.workspace.mkdir()
        original = self.workspace / "AGENTS.md"
        original.write_text("Keep this authored instruction.\n", encoding="utf-8")
        first = self.setup_project("--plans", "codex,claude,local", "--preferred-worker", "claude",
                                   "--project-id", "sample", "--no-launch")
        self.assertEqual(first["project"]["mode"], "adopt")
        self.assertTrue(first["installation_changed"])
        self.assertEqual(original.read_text(encoding="utf-8"), "Keep this authored instruction.\n")
        self.assertTrue((self.workspace / ".agents/skills/project-orchestrator/SKILL.md").is_file())
        self.assertTrue((self.workspace / ".claude/skills/project-orchestrator/SKILL.md").is_file())
        self.assertEqual(first["settings"]["handoff"]["primary"]["plan"], "claude")
        self.assertEqual(first["settings"]["handoff"]["reviewer"]["plan"], "codex")
        state_dir = self.workspace / ".project-os"
        service = state_dir / "service"
        service.mkdir(exist_ok=True)
        saved_config = service / "config.json"
        saved_config.write_text('{"schema_version": 1, "allow_subscription": false}\n', encoding="utf-8")
        events_before = sorted((state_dir / "events").iterdir())
        shutil.rmtree(self.extraction)
        second = self.run_cli(self.install / "setup.py", "--workspace", self.workspace, "--no-launch")
        self.assertEqual(second["project"]["project_id"], "sample")
        self.assertEqual(second["project"]["mode"], "existing")
        self.assertFalse(second["installation_changed"])
        self.assertEqual(second["settings"]["preferred_worker"], "claude")
        self.assertEqual(events_before, sorted((state_dir / "events").iterdir()))
        self.assertEqual(saved_config.read_text(encoding="utf-8"), '{"schema_version": 1, "allow_subscription": false}\n')
        plan = self.run_cli(self.install / "setup.py", "plans", "--workspace", self.workspace)
        self.assertEqual(plan["handoff"]["authorization"], "separate_approval_required")
        ledger = self.run_cli(self.install / "project-os", "--root", self.workspace, "resume")
        self.assertEqual(ledger["agents"], {})
        self.assertFalse(self.started_provider.exists())

    def test_none_and_unowned_install_directory(self):
        unowned = self.fixture / "unowned folder"
        unowned.mkdir()
        unrelated = unowned / "setup.py"
        unrelated.write_text("existing file\n", encoding="utf-8")
        failure = self.run_cli(self.extraction / "setup.py", "--workspace", self.workspace,
                               "--install-dir", unowned, "--no-launch", fail=True)
        self.assertIn("empty or existing Orbit installation directory", failure)
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "existing file\n")
        self.assertFalse(self.workspace.exists())
        fresh = self.setup_project("--plans", "none", "--no-launch")
        self.assertEqual(fresh["project"]["mode"], "init")
        self.assertEqual(fresh["settings"]["plans"], ["none"])
        self.assertIsNone(fresh["settings"]["handoff"]["primary"])
        self.assertIsNone(fresh["settings"]["handoff"]["reviewer"])
        self.assertFalse(self.started_provider.exists())

    def test_loopback_ready_and_reopen_on_occupied_port(self):
        try:
            occupied = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.addCleanup(occupied.close)
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
        except PermissionError:
            self.skipTest("loopback sockets unavailable")
        taken = occupied.getsockname()[1]
        first = self.setup_project("--plans", "none", "--port", taken)
        launcher = self.install / "setup.py"
        self.addCleanup(lambda: self.run_cli(launcher, "dashboard", "stop", "--workspace", self.workspace))
        active = first["dashboard"]
        self.assertEqual(active["status"], "running")
        self.assertTrue(active["url"].startswith("http://127.0.0.1:"))
        self.assertNotEqual(active["url"], f"http://127.0.0.1:{taken}/")
        with build_opener(ProxyHandler({})).open(active["url"] + "api/v1/settings", timeout=3) as response:
            self.assertTrue(json.load(response)["writable"])
        shutil.rmtree(self.extraction)
        reused = self.run_cli(launcher, "dashboard", "open", "--workspace", self.workspace, "--no-browser")
        self.assertTrue(reused["reused"])
        self.assertEqual(reused["url"], active["url"])
        self.run_cli(launcher, "dashboard", "stop", "--workspace", self.workspace)
        self.assertEqual(self.run_cli(launcher, "dashboard", "status", "--workspace", self.workspace)["status"],
                         "stopped")
        self.assertFalse(self.started_provider.exists())

    def test_managed_dashboard_stops_when_worker_ignores_sigint(self):
        from project_os.dashboard_launcher import control, stop

        self.setup_project("--plans", "none", "--no-launch")
        runtime = self.fixture / "Dashboard runtime"
        runtime.mkdir()
        launcher = (
            "import signal,sys; from pathlib import Path; "
            "signal.signal(signal.SIGINT, signal.SIG_IGN); sys.path.insert(0, sys.argv[1]); "
            "from project_os.dashboard_launcher import worker; "
            "worker(Path(sys.argv[2]), Path(sys.argv[3]), 0, 'fixture-control-key')"
        )
        with subprocess.Popen([sys.executable, "-I", "-B", "-c", launcher,
                               str(ROOT), str(self.workspace), str(runtime)],
                              cwd=self.fixture, env=self.env, stdout=subprocess.DEVNULL) as child:
            try:
                path = runtime / "state.json"
                deadline = time.monotonic() + 10
                while not path.is_file() and child.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(path.is_file(), f"Dashboard worker did not start, exit status {child.poll()}")
                state = json.loads(path.read_text(encoding="utf-8"))
                self.assertTrue(control(state, "status"))
                stop(runtime, state)
                self.assertEqual(child.wait(timeout=3), 0)
            finally:
                if child.poll() is None:
                    child.kill()
