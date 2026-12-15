"""Loopback onboarding settings, persistence and request boundaries."""

from contextlib import contextmanager, redirect_stdout
from http.client import HTTPConnection
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from project_os.dashboard import create_server, serve
from project_os.settings_api import CSRF_HEADER, MAX_BODY, PATH
from project_os.store import Store


ROOT = Path(__file__).resolve().parents[1]


class SettingsHTTPTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=ROOT)
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.root = self.make_workspace("one")

    def make_workspace(self, name):
        root = self.home / name
        root.mkdir()
        Store(root).transact(
            lambda _: ("project.created", {"id": name, "mode": "init"}), creating=True,
        )
        return root

    @contextmanager
    def server(self, *, writable=True, root=None):
        with create_server(root or self.root, 0, settings_writes=writable) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            try:
                yield server.server_port
            finally:
                server.shutdown()
                thread.join(5)

    def call(self, port, method="GET", path=PATH, *, body=None, headers=None):
        connection = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            raw = response.read()
            data = json.loads(raw) if response.getheader("Content-Type", "").startswith("application/json") else raw
            return response.status, data, response.headers
        finally:
            connection.close()

    def settings(self, port):
        code, data, headers = self.call(port)
        self.assertEqual(code, 200, data)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        return data

    def write(self, port, token, data=None, *, path=PATH, headers=None, raw=None):
        request_headers = {
            "Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json", CSRF_HEADER: token,
        }
        return self.call(port, "PUT", path, headers=request_headers | (headers or {}),
                         body=json.dumps(data if data is not None else {"plans": ["codex"]}) if raw is None else raw)

    def test_serve_prints_bound_url_before_callback_and_serving(self):
        output = StringIO()
        phases = []

        def ready(url):
            phases.append("ready")
            self.assertRegex(url, r"^http://127\.0\.0\.1:[1-9][0-9]+$")
            self.assertEqual(output.getvalue(), url + "\n")

        with redirect_stdout(output), patch("project_os.dashboard.ThreadingHTTPServer.serve_forever",
                                           side_effect=lambda: phases.append("serve")):
            serve(self.root, 0, settings_writes=True, on_ready=ready)
        self.assertEqual(phases, ["ready", "serve"])

    def test_persists_preferences_across_restart_without_mutating_project_state(self):
        _, original = Store(self.root).replay()
        with self.server() as port:
            state = self.settings(port)
            self.assertEqual(state["schema_version"], 1)
            self.assertEqual(state["plans"], ["none"])
            self.assertTrue(state["writable"])
            prior_token = state["csrf_token"]
            code, updated, _ = self.write(
                port, prior_token, {"plans": ["codex", "claude"], "preferred_worker": "claude"},
            )
            self.assertEqual(code, 200, updated)
            self.assertEqual(set(updated["plans"]), {"codex", "claude"})
            self.assertEqual(updated["preferred_worker"], "claude")
            self.assertIn("routes", updated)
            self.assertEqual(Store(self.root).replay()[1], original)
            self.assertFalse((self.root / ".project-os/service/config.json").exists())

        with self.server() as port:
            after = self.settings(port)
            self.assertEqual(set(after["plans"]), {"codex", "claude"})
            self.assertEqual(after["preferred_worker"], "claude")
            self.assertNotEqual(after["csrf_token"], prior_token)
            self.assertEqual(self.write(port, prior_token)[0], 403)
            code, cleared, _ = self.write(port, after["csrf_token"], {"plans": ["manual"]})
            self.assertEqual(code, 200, cleared)
            self.assertIsNone(cleared["preferred_worker"])

    def test_legacy_dashboard_reads_without_enabling_writes(self):
        with self.server(writable=False) as port:
            code, status, _ = self.call(port, path="/api/v1/status")
            self.assertEqual(code, 200)
            self.assertEqual(status["project"]["id"], "one")
            self.assertEqual(self.call(port, path="/")[0], 200)
            self.assertEqual(self.call(port, path="/api/v1/projects")[0], 200)
            state = self.settings(port)
            self.assertFalse(state["writable"])
            self.assertIsNone(state["csrf_token"])
            self.assertEqual(self.write(port, "a-token")[0], 403)
            self.assertEqual(self.settings(port)["plans"], ["none"])

    def test_host_origin_fetch_metadata_and_csrf_are_enforced(self):
        with self.server() as port:
            token = self.settings(port)["csrf_token"]
            for headers in (
                {"Host": f"evil.example:{port}"},
                {"Host": "127.0.0.1:1"},
                {"Origin": f"http://evil.example:{port}"},
                {"Origin": "null"},
                {"Origin": f"http://localhost:{port}"},
                {"Sec-Fetch-Site": "cross-site"},
                {"Sec-Fetch-Site": "none"},
                {CSRF_HEADER: "same-length-" + token},
                {CSRF_HEADER: "é"},
            ):
                with self.subTest(headers=headers):
                    self.assertEqual(self.write(port, token, headers=headers)[0], 403)
            self.assertEqual(self.call(port, "PUT", body='{"plans":["codex"]}', headers={
                CSRF_HEADER: token, "Content-Type": "application/json",
            })[0], 403)
            self.assertEqual(self.call(port, headers={"Host": f"evil.example:{port}"})[0], 403)
            self.assertEqual(self.call(port, headers={"Origin": "https://evil.example"})[0], 403)
            self.assertEqual(self.call(port, headers={"Sec-Fetch-Site": "none"})[0], 200)
            self.assertEqual(self.call(port, "OPTIONS", headers={"Origin": "https://evil.example"})[0], 501)
            self.assertEqual(self.settings(port)["plans"], ["none"])

    def test_duplicate_headers_and_payload_encoding_are_rejected(self):
        with self.server() as port:
            token = self.settings(port)["csrf_token"]
            headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json", CSRF_HEADER: token}
            for duplicate, expected in (("Host", 403), ("Origin", 403), (CSRF_HEADER, 403), ("Content-Length", 400)):
                with self.subTest(duplicate=duplicate):
                    request = HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        request.putrequest("PUT", PATH, skip_host=True)
                        fields = headers | {"Host": f"127.0.0.1:{port}", "Content-Length": "2"}
                        for name, content in fields.items():
                            request.putheader(name, content)
                        request.putheader(duplicate, fields[duplicate])
                        request.endheaders(b"{}")
                        response = request.getresponse()
                        self.assertEqual(response.status, expected)
                        response.read()
                    finally:
                        request.close()
            self.assertEqual(self.write(port, token, headers={"Content-Type": "text/plain"})[0], 415)
            self.assertEqual(self.write(port, token, headers={"Transfer-Encoding": "chunked"})[0], 400)
            self.assertEqual(self.write(port, token, raw=b"x" * (MAX_BODY + 1))[0], 413)
            self.assertEqual(self.write(port, token, raw=b'{"plans":["codex"],"plans":["claude"]}')[0], 400)

    def test_path_and_payload_cannot_select_another_workspace(self):
        other = self.make_workspace("two")
        with self.server() as port:
            token = self.settings(port)["csrf_token"]
            for path in (
                "/api/v1/projects/two/settings", "//api/v1/settings",
                "/api/v1/settings?project=two", "http://127.0.0.1/api/v1/settings",
            ):
                with self.subTest(path=path):
                    self.assertEqual(self.write(
                        port, token, path=path, headers={"Host": f"127.0.0.1:{port}"},
                    )[0], 404)
            for data in (
                {"plans": ["manual"], "root": str(other)},
                {"plans": ["manual"], "credential": "synthetic"},
                {"plans": ["none", "codex"]},
                {"plans": ["push-to-remote"]},
                {"plans": ["local"], "preferred_worker": "claude"},
                {"plans": "manual"},
                {"plans": [{"route": "local"}]},
            ):
                with self.subTest(data=data):
                    self.assertEqual(self.write(port, token, data)[0], 400)
            self.assertEqual(self.settings(port)["plans"], ["none"])
            self.assertEqual(self.write(port, token, {"plans": ["local"]})[0], 200)
        with self.server(root=other) as port:
            self.assertEqual(self.settings(port)["plans"], ["none"])


    def test_settings_symlink_never_writes_to_another_workspace(self):
        from project_os import plan_settings

        other = self.make_workspace("other")
        plan_settings.save(other, plans=["manual"], preferred_worker="manual")
        other_record = other / ".project-os/plan-settings.json"
        own_record = self.root / ".project-os/plan-settings.json"
        own_record.symlink_to(other_record)
        before = other_record.read_bytes()
        with self.server() as port:
            self.assertEqual(self.call(port)[0], 500)
            # A writable server still requires a valid token before storage is touched.
            self.assertEqual(self.write(port, "invalid")[0], 403)
            own_record.unlink()
            token = self.settings(port)["csrf_token"]
            own_record.symlink_to(other_record)
            self.assertEqual(self.write(port, token, {"plans": ["codex"]})[0], 400)
        self.assertEqual(other_record.read_bytes(), before)
        self.assertTrue(own_record.is_symlink())
