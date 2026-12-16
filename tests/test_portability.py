"""Native, offline ZIP-to-foreground acceptance for Linux, macOS and Windows."""

from contextlib import closing
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile

from project_os.portability import file_lock


ROOT = Path(__file__).resolve().parents[1]


class PortabilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="project-os-platform-")
        self.addCleanup(temp.cleanup)
        self.fixture = Path(temp.name).resolve()

    def cli(self, script, *args, input=None):
        return json.loads(subprocess.check_output(
            [sys.executable, "-X", "utf8", "-B", str(script), *map(str, args)], input=input, text=True,
            encoding="utf-8", cwd=self.fixture, timeout=30,
        ))

    def test_lock_busy_across_processes(self):
        path = self.fixture / "lock"
        code = (
            "import sys; sys.path.insert(0,sys.argv[1]); "
            "from project_os.portability import file_lock\n"
            "try:\n"
            " with file_lock(sys.argv[2],blocking=False): pass\n"
            "except BlockingIOError: sys.exit(42)\n"
        )
        with file_lock(path):
            child = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT), str(path)],
                                   cwd=self.fixture, timeout=15)
            self.assertEqual(child.returncode, 42)
        with file_lock(path, blocking=False):
            self.assertTrue(path.is_file())

    def test_generated_windows_route_uses_powershell_quoted_paths(self):
        from project_os import onboard_workspace

        workspace = self.fixture / "Operator's workspace"
        workspace.mkdir()
        launcher = self.fixture / "Toolkit's Copy" / "project-os"
        with patch.object(onboard_workspace, "WINDOWS", True):
            report = onboard_workspace._routing(workspace, launcher)
        self.assertEqual(report["status"], "created")
        text = (workspace / "PROJECT-OS.md").read_text(encoding="utf-8")
        self.assertIn("powershell", text)
        self.assertIn("Toolkit''s Copy", text)
        self.assertIn("Operator''s workspace", text)
        self.assertIn("python '", text)

    @unittest.skipUnless(os.name == "nt", "Service guard applies on Windows")
    def test_windows_rejects_background_service_tick(self):
        process = subprocess.run(
            [sys.executable, "-B", str(ROOT / "project-os"), "--root", str(self.fixture),
             "service", "tick"], cwd=self.fixture, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(process.returncode, 1)
        self.assertIn("background monitoring require a POSIX host", process.stderr)
        self.assertFalse((self.fixture / ".project-os").exists())

    def test_reproducible_zip_runs_installed_commands_and_foreground_dashboard(self):
        archive = self.fixture / "candidate.zip"
        self.cli(ROOT / "workstreams/OS02/distribution.py", "build", "--source", ROOT,
                 "--output", archive, "--release-manifest")
        source = self.fixture / "ZIP source"
        with ZipFile(archive) as package:
            package.extractall(source)
        workspace = self.fixture / "Démonstration's workspace"
        install = self.fixture / "Durable toolkit"
        launch = [] if os.name == "nt" else ["--no-launch"]
        receipt = self.cli(source / "setup.py", "--workspace", workspace, "--install-dir", install,
                           "--plans", "codex,claude", "--preferred-worker", "claude",
                           "--no-browser", *launch)
        if os.name == "nt":
            self.assertEqual(receipt["dashboard"]["status"], "foreground_required")
            self.assertIn("'foreground'", receipt["dashboard"]["command"])
            self.assertIn("powershell", (workspace / "PROJECT-OS.md").read_text(encoding="utf-8"))
        self.assertEqual(receipt["settings"]["preferred_worker"], "claude")
        self.assertEqual(receipt["skills"]["codex"]["status"], "installed")
        self.assertEqual(receipt["skills"]["claude"]["status"], "installed")
        setup = install / "setup.py"
        command = {"action": "lifecycle.templates.apply", "request_id": "platform-template",
                   "payload": {"template": "software"}}
        result = self.cli(install / "project-os", "--root", workspace, "command",
                          input=json.dumps(command))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["status"], "created")
        self.assertEqual(self.cli(install / "project-os", "--root", workspace, "command",
                                  input=json.dumps(command)), result)

        backup = {"action": "lifecycle.backup.create", "request_id": "platform-backup",
                  "payload": {"name": "portable"}}
        result = self.cli(install / "project-os", "--root", workspace, "command",
                          input=json.dumps(backup))
        self.assertTrue(result["ok"], result)
        restore = {"action": "lifecycle.backup.restore", "request_id": "platform-restore",
                   "payload": {"name": "portable", "destination": "fresh"}}
        result = self.cli(install / "project-os", "--root", workspace, "command",
                          input=json.dumps(restore))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["project_id"], receipt["project"]["project_id"])

        process = subprocess.Popen([sys.executable, "-B", str(setup), "dashboard", "foreground",
                                    "--workspace", str(workspace), "--port", "0"], cwd=self.fixture,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            ready = queue.Queue()
            threading.Thread(target=lambda: ready.put(process.stdout.readline()), daemon=True).start()
            url = ready.get(timeout=20).strip()
            self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/?$")
            opener = build_opener(ProxyHandler({}))
            with closing(opener.open(url.rstrip("/") + "/api/console", timeout=10)) as response:
                console = json.load(response)
            self.assertEqual(console["project_id"], receipt["project"]["project_id"])
            self.assertTrue(console["writable"])
            message = {"action": "lifecycle.diagnostics", "request_id": "platform-http", "payload": {}}
            request = Request(url.rstrip("/") + "/api/commands", json.dumps(message).encode(),
                              headers={"Content-Type": "application/json", "Origin": url.rstrip("/"),
                                       "X-Project-OS-CSRF": console["csrf_token"]})
            with closing(opener.open(request, timeout=10)) as response:
                self.assertTrue(json.load(response)["ok"])
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            process.stdout.close()


if __name__ == "__main__":
    unittest.main()
