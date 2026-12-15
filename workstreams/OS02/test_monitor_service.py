"""Tests that confine LaunchAgent labels, definitions, and writes to temporary fixtures."""

from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
MANAGER = HERE / "project-orchestrator/monitor_service.py"
SPEC = importlib.util.spec_from_file_location("monitor_service", MANAGER)
service = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(service)


@unittest.skipUnless(sys.platform == "darwin", "requires macOS")
class MonitorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix=".launchd-test-", dir=HERE)
        self.addCleanup(temp.cleanup)
        self.fixture = Path(temp.name)
        self.root = self.fixture / "project's workspace"
        self.root.mkdir()
        self.directory = self.fixture / "agents"
        self.directory.mkdir(mode=0o700)
        self.binary = self.fixture / "fixture-project-os"
        self.binary.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, signal, sys, time\n"
            "expected = ['--root', str(pathlib.Path.cwd()), 'service', 'run', "
            "'--mode', 'monitor', '--interval', '15']\n"
            "assert sys.argv[1:] == expected, sys.argv\n"
            "def stop(*_):\n"
            "    pathlib.Path('stopped').write_text(str(os.getpid()))\n"
            "    sys.exit(0)\n"
            "signal.signal(signal.SIGTERM, stop)\n"
            "pathlib.Path('started').write_text(json.dumps({'pid': os.getpid(), 'argv': sys.argv[1:]}))\n"
            "while True: time.sleep(0.1)\n"
        )
        self.binary.chmod(0o700)
        self.agent = service.MonitorAgent(self.root, None, self.directory)

    def test_scope_label_and_monitor_arguments(self):
        second = service.MonitorAgent(self.root, None, self.fixture / "alternate")
        other = service.MonitorAgent(self.fixture, None, self.directory)
        self.assertEqual(self.agent.label, second.label)
        self.assertNotEqual(self.agent.label, other.label)
        with self.assertRaises(service.ServiceError):
            service.MonitorAgent(self.root, "root", self.directory)
        spec = self.agent.spec(self.binary, "/opt/homebrew/bin")
        self.assertEqual(spec["ProgramArguments"],
                         [str(self.binary), "--root", str(self.root), "service", "run",
                          "--mode", "monitor", "--interval", "15"])
        self.assertNotIn("UserName", spec)

    def test_fleet_definition_and_source_identity_guard(self):
        definition = self.agent.spec(self.binary, "/opt/homebrew/bin", fleet=True)
        self.agent.write_definition(self.agent.plist, definition, replace=False)
        self.assertEqual(self.agent.installed_file()[1]["ProgramArguments"][-1], "--fleet")
        boundary = datetime(2026, 1, 1, tzinfo=timezone.utc)
        row = {"source": "codex_app_server", "state": "current", "observed_at": "2026-01-01T00:00:01Z"}
        snapshot = {"state": "current", "threads": [row]}
        self.assertTrue(service._fresh_host(snapshot, "codex_app_server", boundary))
        self.assertFalse(service._fresh_host(snapshot, "codex_desktop", boundary))
        snapshot["threads"].append({**row, "observed_at": "2025-12-31T23:59:59Z"})
        self.assertFalse(service._fresh_host(snapshot, "codex_app_server", boundary))


    def test_persisted_activity_cannot_prove_desktop_or_advance_on_repeated_poll(self):
        desktop = service.HostReadiness({}, service.HostRequirement("codex_desktop", continuous=True), {})
        activity = service.HostReadiness(
            {}, service.HostRequirement("codex_app_server_stdio", activity=True, advance=True), {},
        )
        desktop.started_at = activity.started_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        updated = "2026-01-01T00:00:01Z"
        sample = {"thread_id": "fixture-thread", "state": "current",
                  "observed_at": "2026-01-01T00:00:05Z", "updated_at": updated}
        projection = {
            "source": "codex_app_server_stdio", "state": "current", "poll_outcome": "current",
            "sample_mode": "scheduled", "continuous": True, "registered": 1,
            "last_poll_at": "2026-01-01T00:00:04Z", "threads": [sample],
        }
        self.assertIsNone(desktop.check({"activity": projection}))
        self.assertIsNone(activity.check({"activity": projection}))
        sample["observed_at"] = "2026-01-01T00:00:06Z"
        self.assertIsNone(activity.check({"activity": projection}))
        sample["updated_at"] = "2026-01-01T00:00:02Z"
        self.assertIsNone(activity.check({"activity": {**projection, "sample_mode": "manual"}}))
        self.assertIsNone(activity.check({"activity": {**projection, "poll_outcome": "unavailable"}}))
        proof = activity.check({"activity": projection})
        self.assertEqual(proof["advanced_count"], 1)
        self.assertEqual(proof["signal"], "persisted_activity")
        self.assertNotIn("thread_id", json.dumps(proof))
        runtime = {"state": "current", "source": "codex_desktop", "last_poll_at": projection["last_poll_at"],
                   "threads": [{**sample, "source": "codex_desktop"}]}
        self.assertIsNone(desktop.check(runtime))
        self.assertTrue(desktop.check({**runtime, "continuous": True,
                                       "continuous_source": "codex_desktop"})["continuity_verified"])

    def test_foreign_definition_and_foreign_loaded_path_are_preserved(self):
        self.agent.plist.write_text("foreign plist")
        self.agent.plist.chmod(0o600)
        with self.assertRaises(service.ServiceError):
            self.agent.remove(uninstall=True)
        self.assertEqual(self.agent.plist.read_text(), "foreign plist")
        with patch.object(self.agent, "launchctl", return_value=subprocess.CompletedProcess(
                [], 0, stdout="service = {\n\tpath = /unrelated.plist\n\tstate = running\n}\n", stderr="")):
            with self.assertRaises(service.ServiceError):
                self.agent.loaded(self.agent.plist)

    def test_directory_and_symlink_obstructions(self):
        self.directory.chmod(0o777)
        with self.assertRaises(service.ServiceError):
            with self.agent.management_lock(create=False):
                self.fail("shared directory must not be used")
        self.directory.chmod(0o700)
        self.agent.plist.symlink_to(self.binary)
        with self.assertRaises(service.ServiceError):
            self.agent.installed_file()
        self.assertTrue(self.agent.plist.is_symlink())

    def test_bootstrap_failure_rolls_back_definition(self):
        def launchctl(verb, *args):
            if verb == "bootstrap":
                return subprocess.CompletedProcess([], 5, stdout="", stderr="fixture bootstrap failure")
            if args == (self.agent.target,):
                return subprocess.CompletedProcess([], 113, stdout="", stderr="Could not find service")
            return subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.object(self.agent, "launchctl", side_effect=launchctl):
            with self.assertRaisesRegex(service.ServiceError, "fixture bootstrap failure"):
                self.agent.install(self.binary)
        self.assertFalse(self.agent.plist.exists())

    def test_parked_upgrade_and_rollback_preserve_stopped_state(self):
        previous = self.agent.requested_spec(self.binary)
        self.agent.write_definition(self.agent.parked, previous, replace=False)
        candidate = self.fixture / "next-project-os"
        candidate.write_bytes(self.binary.read_bytes())
        candidate.chmod(0o700)
        with patch.object(self.agent, "loaded", return_value={"loaded": False}):
            result = self.agent.upgrade(candidate, timeout=1)
            self.assertTrue(result["changed"])
            self.assertTrue(result["stopped"])
            self.assertFalse(result["verified_tick"])
            self.assertEqual(self.agent.read_definition(self.agent.previous), previous)
            restored = self.agent.rollback(timeout=1)
            self.assertTrue(restored["stopped"])
            self.assertEqual(self.agent.read_definition(self.agent.parked), previous)
            self.assertFalse(self.agent.rollback(timeout=1)["changed"])
            self.agent.remove(uninstall=True)
        self.assertEqual(list(self.directory.iterdir()), [])

    def manager(self, action, *args, script=MANAGER, root=None, expected_code=0):
        completed = subprocess.run(
            [sys.executable, "-B", str(script), "--root", str(root or self.root),
             "--agents-dir", str(self.directory), action, *map(str, args)],
            cwd=HERE, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(completed.returncode, expected_code, completed.stdout + completed.stderr)
        return json.loads(completed.stdout)

    def await_file(self, path):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if path.exists() and (text := path.read_text()):
                return text
            time.sleep(0.05)
        report = self.agent.launchctl("print", self.agent.target)
        self.fail(f"worker did not write {path.name}\n{report.stdout}{report.stderr}")

    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_LAUNCHD") == "1", "isolated launchd test is opt-in")
    def test_real_launchd_lifecycle(self):
        command = self.manager
        self.addCleanup(command, "uninstall")
        self.assertFalse(command("status")["loaded"])
        command("install", "--binary", self.binary)
        started = json.loads(self.await_file(self.root / "started"))
        self.assertEqual(command("status")["pid"], started["pid"])
        self.assertEqual(command("install", "--binary", self.binary)["pid"], started["pid"])
        self.assertEqual(self.agent.plist.stat().st_mode & 0o777, 0o600)
        self.assertTrue(command("stop")["stopped"])
        self.assertEqual(self.await_file(self.root / "stopped"), str(started["pid"]))
        self.assertFalse(command("status")["loaded"])
        self.assertTrue(command("stop")["stopped"])

        (self.root / "started").unlink()
        (self.root / "stopped").unlink()
        command("install", "--binary", self.binary)
        restarted = json.loads(self.await_file(self.root / "started"))
        self.assertNotEqual(restarted["pid"], started["pid"])
        final = command("uninstall")
        self.assertFalse(final["loaded"])
        self.assertIsNone(final["definition"])
        self.assertEqual(self.await_file(self.root / "stopped"), str(restarted["pid"]))
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertIsNone(command("uninstall")["definition"])


    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_INTEGRATED_LAUNCHD") == "1",
                         "checkout runtime integration test is opt-in")
    def test_installed_manager_runs_real_monitor_in_fixture(self):
        skills = self.fixture / "installed-skills"
        skills.mkdir()
        subprocess.run(
            [sys.executable, "-IB", str(HERE / "install_skill.py"), "--skills-dir", str(skills)],
            cwd=HERE, check=True, capture_output=True, timeout=10,
        )
        installed = skills / "project-orchestrator/monitor_service.py"
        self.assertEqual(installed.read_bytes(), MANAGER.read_bytes())
        project_os = HERE.parents[1] / "project-os"
        environment = os.environ.copy()
        environment["PYTHONDONTWRITEBYTECODE"] = "1"

        def cli(*arguments):
            return subprocess.run([str(project_os), "--root", str(self.root), *arguments],
                                  cwd=HERE, env=environment, capture_output=True, text=True, timeout=10)

        init = cli("init", "launchd-fixture")
        self.assertEqual(init.returncode, 0, init.stderr)
        events = self.root / ".project-os/events"
        before = {record.name: record.read_bytes() for record in events.glob("*.json")}
        self.assertTrue(before)

        self.addCleanup(self.manager, "uninstall", script=installed)
        self.manager("install", "--binary", project_os, script=installed)
        status_path = self.root / ".project-os/service/status.json"
        status = json.loads(self.await_file(status_path))["service"]
        self.assertEqual(status["mode"], "monitor")
        self.assertEqual(status["status"], "current")
        self.assertEqual(status["interval_seconds"], 15)
        self.assertFalse(status["execution_available"])
        contender = cli("service", "tick")
        self.assertNotEqual(contender.returncode, 0)
        self.assertIn("already", contender.stderr.lower())

        self.assertTrue(self.manager("stop", script=installed)["stopped"])
        self.assertEqual(json.loads(status_path.read_text())["service"]["status"], "stopped")
        self.assertFalse(self.manager("uninstall", script=installed)["loaded"])
        self.assertEqual({record.name: record.read_bytes() for record in events.glob("*.json")}, before)


    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_INTEGRATED_LAUNCHD") == "1",
                         "checkout runtime integration test is opt-in")
    def test_two_projects_and_verified_upgrade_rollback(self):
        project_os = HERE.parents[1] / "project-os"
        peer = self.fixture / "peer workspace"
        peer.mkdir()
        environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        original_events = {}
        for project_id, root in (("upgrade-fixture", self.root), ("peer-fixture", peer)):
            subprocess.run([str(project_os), "--root", str(root), "init", project_id],
                           cwd=HERE, env=environment, check=True, capture_output=True, timeout=10)
            original_events[root] = {
                path.name: path.read_bytes() for path in (root / ".project-os/events").glob("*.json")
            }
            self.assertTrue(original_events[root])
            self.addCleanup(self.manager, "uninstall", root=root)
            self.manager("install", "--binary", project_os, root=root)
            status_path = root / ".project-os/service/status.json"
            self.assertEqual(json.loads(self.await_file(status_path))["service"]["mode"], "monitor")

        previous = self.manager("status")
        peer_before = self.manager("status", root=peer)
        self.assertNotEqual(previous["label"], peer_before["label"])
        self.assertNotEqual(previous["pid"], peer_before["pid"])

        replacement = self.fixture / "candidate-launcher"
        replacement.write_text(
            f"#!{sys.executable}\nimport os, sys\n"
            f"os.execv({str(project_os)!r}, [{str(project_os)!r}, *sys.argv[1:]])\n"
        )
        replacement.chmod(0o700)
        upgraded = self.manager("upgrade", "--binary", replacement, "--wait-seconds", 10)
        self.assertEqual(upgraded["label"], previous["label"])
        self.assertTrue(upgraded["verified_tick"])
        self.assertNotEqual(upgraded["pid"], previous["pid"])
        self.assertEqual(self.agent.read_definition(self.agent.plist)["ProgramArguments"][0], str(replacement))
        failed = self.manager("upgrade", "--binary", "/usr/bin/false", "--wait-seconds", 5, expected_code=1)
        self.assertIn("previous definition was restored", failed["error"])
        self.assertEqual(self.agent.read_definition(self.agent.plist)["ProgramArguments"][0], str(replacement))
        rolled_back = self.manager("rollback", "--wait-seconds", 10)
        self.assertTrue(rolled_back["verified_tick"])
        self.assertEqual(self.agent.read_definition(self.agent.plist)["ProgramArguments"][0], str(project_os))
        self.assertEqual(self.manager("status", root=peer)["pid"], peer_before["pid"])
        self.assertFalse(self.manager("uninstall")["loaded"])
        self.assertEqual(self.manager("status", root=peer)["pid"], peer_before["pid"])

        for root, before in original_events.items():
            self.assertEqual({
                path.name: path.read_bytes() for path in (root / ".project-os/events").glob("*.json")
            }, before)


    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_INTEGRATED_LAUNCHD") == "1",
                         "checkout runtime integration test is opt-in")
    def test_background_source_transition_restart_and_guarded_rollback(self):
        project_os = HERE.parents[1] / "project-os"
        environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

        def cli(*args):
            completed = subprocess.run(
                [str(project_os), "--root", str(self.root), *args],
                env=environment, cwd=HERE, capture_output=True, text=True, timeout=10, check=True,
            )
            return json.loads(completed.stdout)

        cli("init", "host-fixture")
        cli("agent", "register", "fixture-observer", "--session-ref", "fixture-host-thread")
        fixture_state = self.fixture / "fixture-state"
        fixture_state.write_text("active")
        proxy = self.fixture / "fixture-proxy"
        proxy.write_text(
            f"#!{sys.executable}\n"
            "import json, pathlib, sys\n"
            "assert sys.argv[1:] == ['app-server', 'proxy']\n"
            "for line in sys.stdin:\n"
            "    message = json.loads(line)\n"
            "    if message['method'] == 'initialize':\n"
            "        result = {}\n"
            "    elif message['method'] == 'thread/read':\n"
            "        assert message['params'] == {'threadId': 'fixture-host-thread', 'includeTurns': False}\n"
            f"        state = pathlib.Path({str(fixture_state)!r}).read_text().strip()\n"
            "        flags = ['waitingOnApproval'] if state == 'active' else []\n"
            "        result = {'thread': {'id': 'fixture-host-thread', 'status': "
            "{'type': state, 'activeFlags': flags}}}\n"
            "    else:\n"
            "        continue\n"
            "    print(json.dumps({'id': message['id'], 'result': result}), flush=True)\n"
        )
        proxy.chmod(0o700)
        config = self.root / ".project-os/service/config.json"
        config.parent.mkdir(exist_ok=True)
        config.write_text(json.dumps({"schema_version": 1, "host_sync": {
            "executable": str(proxy), "interval_seconds": 15, "timeout_seconds": 2,
        }}))
        self.addCleanup(self.manager, "uninstall")
        running = self.manager(
            "install", "--binary", project_os, "--fleet", "--expect-host-source", "codex_app_server",
            "--wait-seconds", 20,
        )
        self.assertTrue(running["fleet"])
        initial = cli("host-sync", "status")["threads"][0]
        self.assertEqual(initial["status"], "active")
        self.assertTrue(initial["needs_attention"])
        fixture_state.write_text("idle")

        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            latest = cli("host-sync", "status")["threads"][0]
            if latest["status"] == "idle":
                break
            time.sleep(0.5)
        else:
            self.fail("background monitor did not publish the second fixture source state")
        self.assertGreater(latest["observed_at"], initial["observed_at"])
        self.assertFalse(latest["needs_attention"])
        restarted = self.manager("restart", "--wait-seconds", 20)
        self.assertNotEqual(restarted["pid"], running["pid"])
        self.assertTrue(restarted["fleet"])
        failure = self.manager(
            "upgrade", "--binary", project_os, "--no-fleet", "--expect-host-source", "codex_desktop",
            "--wait-seconds", 3, expected_code=1,
        )
        self.assertIn("previous definition was restored", failure["error"])
        self.assertTrue(self.manager("status")["fleet"])
        self.assertEqual(cli("host-sync", "status")["source"], "codex_app_server")
        self.assertTrue(self.manager("stop")["stopped"])
        self.assertFalse(self.manager("uninstall")["loaded"])


    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_V5_ACTIVITY") == "1",
                         "v0.5 runtime activity lifecycle test is opt-in")
    def test_persisted_activity_source_supervised_restart_outage_and_rollback(self):
        project_os = HERE.parents[1] / "project-os"
        environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

        def cli(*args):
            completed = subprocess.run(
                [str(project_os), "--root", str(self.root), *args],
                env=environment, cwd=HERE, capture_output=True, text=True, timeout=10, check=True,
            )
            return json.loads(completed.stdout)

        def await_activity(predicate):
            until = time.monotonic() + 40
            while time.monotonic() < until:
                state = cli("host-sync", "status")["activity"]
                if predicate(state):
                    return state
                time.sleep(0.5)
            self.fail("no matching scheduled activity observation")

        cli("init", "activity-fixture")
        cli("agent", "register", "fixture-observer", "--session-ref", "fixture-activity-thread")
        fixture_state = self.fixture / "source-timestamp"
        initial_update = int(time.time()) - 120
        fixture_state.write_text(str(initial_update))
        app_server = self.fixture / "fixture-app-server"
        app_server.write_text(
            f"#!{sys.executable}\n"
            "import json, pathlib, sys\n"
            "assert sys.argv[1:4] == ['app-server', '--listen', 'stdio://']\n"
            "for line in sys.stdin:\n"
            "    message = json.loads(line)\n"
            "    method = message['method']\n"
            "    if method == 'initialize':\n"
            "        result = {}\n"
            "    elif method == 'thread/read':\n"
            "        assert message['params'] == {'threadId': 'fixture-activity-thread', 'includeTurns': False}\n"
            f"        value = pathlib.Path({str(fixture_state)!r}).read_text().strip()\n"
            "        if value == 'unavailable':\n"
            "            sys.exit(0)\n"
            "        result = {'thread': {'id': 'fixture-activity-thread', 'updatedAt': int(value)}}\n"
            "    elif method == 'thread/turns/list':\n"
            "        assert message['params']['itemsView'] == 'notLoaded'\n"
            "        result = {'data': []}\n"
            "    else:\n"
            "        assert method == 'initialized'\n"
            "        continue\n"
            "    print(json.dumps({'id': message['id'], 'result': result}), flush=True)\n"
        )
        app_server.chmod(0o700)
        config = self.root / ".project-os/service/config.json"
        config.parent.mkdir(exist_ok=True)
        config.write_text(json.dumps({"schema_version": 1, "host_activity": {
            "transport": "stdio", "executable": str(app_server), "interval_seconds": 15,
            "timeout_seconds": 2,
        }}))
        self.addCleanup(self.manager, "uninstall")
        source = ("--expect-activity-source", "codex_app_server_stdio")
        try:
            first = self.manager("install", "--binary", project_os, *source, "--wait-seconds", 20)
        except AssertionError as error:
            activity = cli("host-sync", "status")["activity"]
            diagnostics = {key: activity.get(key) for key in ("state", "sample_mode", "poll_outcome", "fresh")}
            self.fail(f"{error}\nActivity readiness: {diagnostics}")
        initial = first["host_verification"]
        self.assertEqual(initial["signal"], "persisted_activity")
        self.assertEqual(initial["registered"], 1)
        self.assertEqual(initial["advanced_count"], 0)

        fixture_state.write_text(str(initial_update + 60))
        result = self.manager("verify-host", *source, "--require-activity-advance", "--wait-seconds", 40)
        proof = result["host_verification"]
        self.assertEqual(proof["advanced_count"], 1)
        self.assertGreater(proof["last_updated_at"], initial["last_updated_at"])
        self.assertEqual(result["pid"], first["pid"])
        health = cli("host-sync", "status")
        self.assertEqual(health["state"], "unobserved")

        restarted = self.manager("restart", *source, "--wait-seconds", 35)
        self.assertNotEqual(restarted["pid"], first["pid"])
        restored_activity = cli("host-sync", "status")["activity"]
        self.assertEqual(restored_activity["last_updated_at"], proof["last_updated_at"])
        self.assertGreater(restored_activity["last_observed_at"], proof["last_observed_at"])

        fixture_state.write_text("unavailable")
        unavailable = await_activity(lambda status: status["poll_outcome"] == "unavailable")
        self.assertEqual(unavailable["last_updated_at"], restored_activity["last_updated_at"])
        self.assertEqual(unavailable["last_observed_at"], restored_activity["last_observed_at"])
        failure = self.manager(
            "upgrade", "--binary", project_os, "--fleet", *source, "--wait-seconds", 3, expected_code=1,
        )
        self.assertIn("previous definition was restored", failure["error"])
        restored = self.manager("status")
        self.assertTrue(restored["loaded"])
        self.assertFalse(restored["fleet"])
        self.assertTrue(self.manager("stop")["stopped"])
        self.assertFalse(self.manager("uninstall")["loaded"])


if __name__ == "__main__":
    unittest.main()
