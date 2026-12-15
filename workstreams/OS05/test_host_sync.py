import json
import os
import selectors
import stat
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from workstreams.OS05.host_poll import poll
from workstreams.OS05.host_sync import host_status, ingest, targets


ROOT = Path(__file__).resolve().parents[2]
AT = "2026-12-15T20:00:00.123Z"
NOW = "2026-12-15T20:00:10Z"
THREAD = "thread-synthetic-one"
OTHER = "thread-synthetic-two"
SERVER = """
import json, sys
for line in sys.stdin:
    data = json.loads(line)
    method = data["method"]
    if method == "initialize":
        print(json.dumps({"id": data["id"], "result": {}}), flush=True)
    elif method == "thread/read":
        assert data["params"]["includeTurns"] is False
        key = data["params"]["threadId"]
        assert key in {"thread-synthetic-one", "thread-synthetic-two"}
        thread = {"id": key if key.endswith("one") else "wrong-project",
                  "status": {"type": "active", "activeFlags": ["waitingOnApproval", "discard me"]},
                  "private": "discard me"}
        print(json.dumps({"id": data["id"], "result": {"thread": thread}}), flush=True)
    else:
        assert method == "initialized"
"""


def cli(workspace, *args):
    subprocess.run([sys.executable, "-B", "-m", "project_os", "--root", str(workspace), *args],
                   cwd=ROOT, check=True, capture_output=True)


class HostTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="host-sync-fixture-", dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "first"
        cli(self.root, "init", "project-one")
        self.registry = self.root / "registry"
        self.registry.mkdir()
        self.registry_file = self.registry / "workstreams.yaml"
        self.registry_file.write_text(json.dumps({"workstreams": [{"thread_ref": THREAD}]}))
        self.cache = self.registry / "observations.local.yaml"

    def sample(self, thread=THREAD, at=AT, status="active"):
        return {"thread_id": thread, "observed_at": at, "status": status,
                "flags": ["waitingOnUserInput", "filter this"], "private": "filter this"}

    def send(self, *samples, project="project-one"):
        return ingest(self.root, {"schema_version": 1, "project_id": project,
                                  "source": "codex_desktop", "samples": list(samples)}, now=NOW)

    def test_source_time_scrubbing_and_stale(self):
        self.assertEqual(self.send(self.sample())["accepted"], 1)
        self.assertNotIn("filter this", self.cache.read_text())
        state = host_status(self.root, now=NOW, max_age_seconds=30)
        self.assertEqual(state["state"], "current")
        self.assertEqual(state["threads"][0]["observed_at"], AT)
        self.assertEqual(state["threads"][0]["flags"], ["waitingOnUserInput"])
        stale = host_status(self.root, now="2026-12-15T20:01:00Z", max_age_seconds=30)
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["last_observed_at"], state["last_observed_at"])

    def test_reject_cross_scope_and_future_atomically(self):
        for samples, project in (
            ([self.sample(), self.sample(OTHER)], "project-one"),
            ([self.sample()], "project-two"),
            ([self.sample(at="2026-12-15T20:01:00Z")], "project-one"),
            ([self.sample(), self.sample()], "project-one"),
        ):
            with self.subTest(samples=samples, project=project), self.assertRaises(ValueError):
                self.send(*samples, project=project)
            self.assertFalse(self.cache.exists())

    def test_older_or_empty_batch_does_not_refresh(self):
        self.send(self.sample())
        initial = self.cache.read_bytes()
        self.assertEqual(self.send(self.sample(at="2026-12-15T19:59:59Z"))["ignored"], 1)
        self.assertEqual(self.send(self.sample(status="idle"))["ignored"], 1)
        self.assertEqual(self.send()["accepted"], 0)
        self.assertEqual(initial, self.cache.read_bytes())

    def test_agent_targets_and_project_isolation(self):
        cli(self.root, "agent", "register", "second", "--session-ref", OTHER)
        self.assertEqual(targets(self.root)["thread_ids"], [THREAD, OTHER])
        second = self.base / "second"
        cli(second, "init", "project-two")
        cli(second, "agent", "register", "overlap", "--session-ref", THREAD)
        self.send(self.sample())
        self.assertEqual(host_status(second, now=NOW, max_age_seconds=30)["state"], "unobserved")
        self.assertEqual(host_status(self.root, now=NOW, max_age_seconds=30)["state"], "partial")
        self.registry_file.write_text('{"workstreams": []}')
        self.assertEqual(host_status(self.root, now=NOW, max_age_seconds=30)["state"], "unobserved")

    def test_proxy_registered_metadata_and_offline_preservation(self):
        cli(self.root, "agent", "register", "second", "--session-ref", OTHER)
        command = [sys.executable, "-u", "-c", SERVER]
        first = poll(self.root, command=command)
        self.assertEqual((first["host"], first["accepted"], first["unavailable"]), ("partial", 1, 1))
        previous = self.cache.read_bytes()
        self.assertNotIn(b"discard me", previous)
        self.assertNotIn(b"wrong-project", previous)
        second = poll(self.root, command=command)
        self.assertEqual(second["accepted"], 1)
        self.assertNotEqual(previous, self.cache.read_bytes())
        previous = self.cache.read_bytes()
        offline = poll(self.root, command=[sys.executable, "-c", "exit(1)"])
        self.assertEqual(offline["host"], "unavailable")
        self.assertEqual(previous, self.cache.read_bytes())

    def test_proxy_timeout_leaves_no_observation(self):
        result = poll(self.root, command=[sys.executable, "-c", "import time; time.sleep(4)"], timeout=1)
        self.assertEqual(result["host"], "unavailable")
        self.assertFalse(self.cache.exists())

    def test_watch_runs_multiple_automatic_cycles(self):
        executable = self.base / "codex"
        executable.write_text(f"#!{sys.executable}\n" + SERVER)
        executable.chmod(0o700)
        command = [sys.executable, "-B", "-m", "workstreams.OS05.host_sync", "--root",
                   str(self.root), "watch", "--interval", "1", "--timeout", "2"]
        env = dict(os.environ, PATH=f"{self.base}{os.pathsep}{os.environ['PATH']}")
        with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                              text=True) as process, selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            observations = []
            try:
                for _ in range(2):
                    self.assertTrue(selector.select(5), "no automatic poll output")
                    self.assertEqual(json.loads(process.stdout.readline())["accepted"], 1)
                    observations.append(json.loads(self.cache.read_text())[THREAD]["thread_observed_at"])
            finally:
                process.terminate()
        self.assertLess(observations[0], observations[1])

    def test_desktop_status_is_not_replaced_by_app_server(self):
        self.send(self.sample())
        original = self.cache.read_bytes()
        result = poll(self.root, command=[sys.executable, "-u", "-c", SERVER])
        self.assertEqual(result["ignored"], 1)
        self.assertEqual(self.cache.read_bytes(), original)

    def test_desktop_coverage_excludes_other_app_servers(self):
        cli(self.root, "agent", "register", "secondary", "--session-ref", OTHER)
        ingest(self.root, {"schema_version": 1, "project_id": "project-one",
                           "source": "codex_app_server", "samples": [self.sample(OTHER)]}, now=NOW)
        app_only = host_status(self.root, now=NOW, max_age_seconds=30)
        self.assertEqual(app_only["state"], "partial")
        self.assertEqual(app_only["desktop"]["state"], "unobserved")
        self.send(self.sample())
        mixed = host_status(self.root, now=NOW, max_age_seconds=30)
        self.assertEqual(mixed["source"], "mixed")
        self.assertEqual(mixed["state"], "current")
        self.assertEqual(mixed["desktop"]["state"], "partial")
        self.assertEqual(mixed["desktop"]["fresh"], 1)

    def test_transition_has_sample_times_and_survives_unchanged_poll(self):
        self.send(self.sample())
        self.send(self.sample(at="2026-12-15T20:00:02Z", status="idle"))
        self.send(self.sample(at="2026-12-15T20:00:05Z", status="idle"))
        self.send(self.sample(at="2026-12-15T20:00:01Z"))
        row = host_status(self.root, now=NOW, max_age_seconds=30)["threads"][0]
        self.assertEqual(row["observed_at"], "2026-12-15T20:00:05Z")
        self.assertEqual(row["last_transition"], {
            "before": {"observed_at": AT, "flags": ["waitingOnUserInput"], "status": "active"},
            "after": {"observed_at": "2026-12-15T20:00:02Z", "flags": [], "status": "idle"},
        })

    def test_status_switch_between_different_sources_is_not_a_transition(self):
        ingest(self.root, {"schema_version": 1, "project_id": "project-one",
                           "source": "codex_app_server", "samples": [self.sample(status="idle")]}, now=NOW)
        self.send(self.sample(at="2026-12-15T20:00:02Z"))
        row = host_status(self.root, now=NOW, max_age_seconds=30)["threads"][0]
        self.assertIsNone(row["last_transition"])

    def test_explicit_socket_uses_shared_native_transport(self):
        endpoint = self.base / "host.sock"
        with patch("project_os.host_socket.poll", return_value={"host": "current"}) as native:
            self.assertEqual(poll(self.root, socket=endpoint)["host"], "current")
            native.assert_called_once_with(self.root, endpoint, timeout=8)
        with self.assertRaisesRegex(ValueError, "absolute path"):
            poll(self.root, socket=Path("relative.sock"))
        with self.assertRaisesRegex(ValueError, "socket and no proxy command"):
            poll(self.root, transport="unix_websocket", command=[sys.executable])

    def test_socket_argument_keeps_custom_jsonl_recording_command(self):
        endpoint = self.base / "recording.sock"
        result = poll(self.root, socket=endpoint, command=[sys.executable, "-u", "-c", SERVER])
        self.assertEqual((result["host"], result["accepted"]), ("current", 1))

    def test_native_rejects_regular_file_and_symlink_without_refreshing(self):
        self.send(self.sample())
        before = self.cache.read_bytes()
        endpoint = self.base / "file.sock"
        endpoint.write_text("a regular file")
        link = self.base / "link.sock"
        link.symlink_to(endpoint)
        for path in (endpoint, link):
            with self.subTest(path=path):
                result = poll(self.root, socket=path)
                self.assertEqual(result["host"], "unavailable")
                self.assertEqual(result["accepted"], 0)
        self.assertEqual(self.cache.read_bytes(), before)

    def test_native_resolves_only_owned_links_to_owned_sockets(self):
        endpoint = self.base / "server.sock"
        endpoint.touch()
        published = self.base / "advertised.sock"
        published.symlink_to(endpoint)
        original = Path.lstat

        for uid, forwarded in ((os.geteuid(), endpoint), (os.geteuid() + 1, published)):
            def inspect(path):
                if path == endpoint:
                    return SimpleNamespace(st_mode=stat.S_IFSOCK, st_uid=uid)
                return original(path)

            with self.subTest(uid=uid), patch.object(Path, "lstat", inspect), \
                    patch("project_os.host_socket.poll") as native:
                poll(self.root, socket=published)
                native.assert_called_once_with(self.root, forwarded, timeout=8)
