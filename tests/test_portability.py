"""Native, offline ZIP-to-foreground acceptance for Linux, macOS and Windows."""

from contextlib import closing
import json
from hashlib import sha256
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
from textwrap import dedent
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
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

    def test_console_reads_without_posix_fcntl_or_pwd(self):
        self.cli(ROOT / "project-os", "--root", self.fixture, "init", "portable-imports")
        code = dedent("""\
            import sys
            from threading import Thread
            from urllib.request import ProxyHandler, build_opener

            sys.modules['fcntl'] = sys.modules['pwd'] = None
            sys.path.insert(0, sys.argv[1])
            from project_os.dashboard import create_server

            with create_server(sys.argv[2], 0) as server:
                server.timeout = 5
                request_thread = Thread(target=server.handle_request)
                request_thread.start()
                opener = build_opener(ProxyHandler({}))
                with opener.open(f'http://127.0.0.1:{server.server_port}/api/console', timeout=5) as result:
                    sys.stdout.buffer.write(result.read())
                request_thread.join()
            """)
        process = subprocess.run(
            [sys.executable, "-B", "-c", code, str(ROOT), str(self.fixture)],
            cwd=self.fixture, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        console = json.loads(process.stdout)
        self.assertEqual(console["project_id"], "portable-imports")
        self.assertEqual(console["status"]["host_sync"]["threads"], [])

    def test_dashboard_listener_starts_without_reverse_dns(self):
        from project_os.dashboard import create_server

        with patch("socket.getfqdn", side_effect=AssertionError("Unexpected reverse DNS lookup")):
            with create_server(self.fixture, 0) as server:
                self.assertEqual(server.server_name, "127.0.0.1")
                self.assertGreater(server.server_port, 0)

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
            self.assertTrue({"docs/first-workflow.md", "docs/integrations.md", "docs/native-sessions.md",
                             "docs/v17-repository.md", "docs/v17-quality.md", "workstreams/OS05/INTELLIGENCE-v17.md"}
                            .issubset(package.namelist()))
            self.assertTrue({"orbit", "project-os", "orbit.cmd", "project-os.cmd"}.issubset(package.namelist()))
            self.assertTrue(package.getinfo("orbit").external_attr >> 16 & 0o100)
            package.extractall(source)
        workspace = self.fixture / "Démonstration's workspace"
        workspace.mkdir()
        original = workspace / "README.md"
        original.write_text("An existing project\n", encoding="utf-8")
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
        self.assertEqual(original.read_text(encoding="utf-8"), "An existing project\n")
        self.assertEqual(receipt["first_workflow"]["guide"], "docs/first-workflow.md")
        setup = install / "setup.py"
        launcher = install / "orbit"
        if os.name == "nt":
            self.assertIn(b'python "%~dp0orbit"', (install / "orbit.cmd").read_bytes())
            self.assertIn(b'python "%~dp0project-os"', (install / "project-os.cmd").read_bytes())
        command = {"action": "lifecycle.templates.apply", "request_id": "platform-template",
                   "payload": {"template": "software"}}
        result = self.cli(launcher, "--root", workspace, "command",
                          input=json.dumps(command))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["result"]["status"], "created")
        self.assertEqual(self.cli(install / "project-os", "--root", workspace, "command",
                                  input=json.dumps(command)), result)

        status = self.cli(launcher, "--root", workspace, "command", input=json.dumps({
            "action": "lifecycle.onboarding.status", "request_id": "first-workflow-status", "payload": {},
        }))
        self.assertTrue(status["ok"], status)
        self.assertEqual(status["result"]["platform"]["managed_dashboard"], os.name == "posix")
        self.assertEqual(status["result"]["routing"], "PROJECT-OS.md")

        self.cli(launcher, "--root", workspace, "task", "add", "first-task", "Verify existing project adoption")
        self.cli(launcher, "--root", workspace, "agent", "register", "author", "--provider", "manual")
        claim = self.cli(launcher, "--root", workspace, "assign", "first-task", "author")["claim"]
        record = workspace / "review.md"
        record.write_text("Verified retained project file SHA-256: " + sha256(original.read_bytes()).hexdigest(),
                          encoding="utf-8")
        self.cli(launcher, "--root", workspace, "evidence", "first-task", record.name, "--claim", claim)
        self.cli(launcher, "--root", workspace, "complete", "first-task", "--claim", claim)
        ledger = self.cli(launcher, "--root", workspace, "resume")
        self.assertEqual(ledger["tasks"]["first-task"]["status"], "completed")
        evidence, = ledger["tasks"]["first-task"]["evidence"]
        self.assertEqual(evidence["sha256"], sha256(record.read_bytes()).hexdigest())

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

        diagnostics = self.fixture / "foreground.stderr"
        with diagnostics.open("wb") as stderr:
            process = subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(setup), "dashboard",
                                        "foreground", "--workspace", str(workspace), "--port", "0"],
                                       cwd=self.fixture, stdout=subprocess.PIPE, stderr=stderr, text=True)
        try:
            ready = queue.Queue()
            threading.Thread(target=lambda: ready.put(process.stdout.readline()), daemon=True).start()
            try:
                url = ready.get(timeout=20).strip()
            except queue.Empty:
                self.fail(f"Foreground dashboard did not announce readiness: {diagnostics.read_text(errors='replace')}")
            self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/?$", diagnostics.read_text(errors="replace"))
            opener = build_opener(ProxyHandler({}))
            console_url = url.rstrip("/") + "/api/console"
            with closing(opener.open(console_url, timeout=10)) as response:
                console = json.load(response)
            self.assertEqual(console["project_id"], receipt["project"]["project_id"])
            self.assertTrue(console["writable"])
            with self.assertRaises(HTTPError) as invalid_query:
                opener.open(console_url + "?project", timeout=10)
            with closing(invalid_query.exception) as error:
                self.assertEqual(error.code, 400)
            message = {"action": "lifecycle.diagnostics", "request_id": "platform-http", "payload": {}}
            request = Request(url.rstrip("/") + "/api/commands", json.dumps(message).encode(),
                              headers={"Content-Type": "application/json", "Origin": url.rstrip("/"),
                                       "X-Project-OS-CSRF": console["csrf_token"]})
            with closing(opener.open(request, timeout=10)) as response:
                self.assertTrue(json.load(response)["ok"])
        except HTTPError as error:
            with closing(error):
                self.fail(f"Foreground dashboard returned HTTP {error.code}: {error.read(4096)!r}")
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
