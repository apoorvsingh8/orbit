"""Isolated policy checks and opt-in HTTPS integration tests."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection, RemoteDisconnected
from ipaddress import ip_address
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import shutil
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from project_os import governance, portfolio, remote_monitor
from project_os.onboarding import bundle_path
from project_os.store import Store


ROOT = Path(__file__).resolve().parent


def expiry():
    return (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")


class RemotePolicyTests(unittest.TestCase):
    def test_only_explicit_private_addresses_and_hostnames(self):
        for accepted in ("127.0.0.1", "10.2.0.7", "172.16.1.10", "192.168.1.2", "100.64.0.4", "fd00::6"):
            with self.subTest(accepted=accepted):
                self.assertEqual(remote_monitor.private_address(accepted), ip_address(accepted))
        for rejected in ("0.0.0.0", "::", "1.2.3.4", "203.0.113.1", "224.0.0.7", "169.254.4.5",
                         "127.0.0.1/32", "::ffff:127.0.0.1", "fe80::4%en0", "localhost"):
            with self.subTest(rejected=rejected), self.assertRaises(ValueError):
                remote_monitor.private_address(rejected)
        address = ip_address("fd00::6")
        self.assertEqual(remote_monitor.certificate_host(None, address), "[fd00::6]")
        self.assertEqual(remote_monitor.certificate_host("Device.Internal", address), "device.internal")
        for bad in ("https://device.internal", "device.internal:443", "device.internal/path", "fd00::7", "*.internal"):
            with self.subTest(host=bad), self.assertRaises(ValueError):
                remote_monitor.certificate_host(bad, address)

    def test_modules_are_in_the_portable_bundle(self):
        self.assertTrue(bundle_path("project_os/remote_monitor.py"))
        self.assertTrue(bundle_path("project_os/remote_monitor_page.py"))
        self.assertTrue(bundle_path("docs/remote-monitor.md"))


@unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_REMOTE_TLS") == "1", "Opt in to disposable TLS sockets")
class RemoteTLSIntegration(unittest.TestCase):
    def setUp(self):
        openssl = shutil.which("openssl")
        if openssl is None:
            self.skipTest("Temporary fixture certificate requires openssl")
        directory = TemporaryDirectory(dir=ROOT)
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.openssl = openssl
        self.root = self.workspace("alpha")
        self.other = self.workspace("beta")
        self.token = token_urlsafe(32)
        self.cert, self.key = self.certificates("127.0.0.1")

    def workspace(self, name):
        path = self.base / name
        path.mkdir()
        Store(path).transact(lambda _: ("project.created", {"id": name}), creating=True)
        governance.handle(path, "governance.question", {"id": "q", "question": "Synthetic private question."})
        return path

    def certificates(self, ip):
        cert, key = self.base / f"fixture-{ip}.pem", self.base / f"fixture-{ip}.key"
        conf = self.base / f"fixture-{ip}.conf"
        conf.write_text(
            "[ req ]\nprompt = no\ndistinguished_name = dn\nx509_extensions = ext\n"
            "[ dn ]\nCN = isolated-monitor\n[ ext ]\nbasicConstraints = critical, CA:TRUE\n"
            f"subjectAltName = @names\n[ names ]\nIP.1 = {ip}\nDNS.1 = monitor.fixture\n",
            encoding="utf-8",
        )
        subprocess.run([self.openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-config", str(conf), "-out", str(cert), "-keyout", str(key)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        key.chmod(0o600)
        return cert, key

    def enable(self, root=None, token=None):
        governance.handle(root or self.root, "governance.monitor", {
            "enabled": True, "token_digest": sha256((token or self.token).encode()).hexdigest(), "expires": expiry(),
        })

    def make_server(self, **changes):
        defaults = {"bind": "127.0.0.1", "peers": ["127.0.0.1"], "cert": self.cert, "key": self.key, "port": 0}
        return remote_monitor.create_server(changes.pop("root", self.root), **(defaults | changes))

    @contextmanager
    def serve(self, **changes):
        with self.make_server(**changes) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            thread.start()
            try:
                yield server
            finally:
                server.shutdown()
                thread.join(3)

    def call(self, server, path="/api/monitor", *, method="GET", token=None, headers=None, context=None, body=None):
        context = context or ssl.create_default_context(cafile=str(self.cert))
        address = server.server_address[0]
        conn = HTTPSConnection(address, server.server_port, context=context, timeout=3)
        request_headers = dict(headers or {})
        if token is not None:
            request_headers["Authorization"] = "Bearer " + token
        try:
            conn.request(method, path, body=body, headers=request_headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_start_requires_opt_in_peer_and_private_key(self):
        with self.assertRaisesRegex(ValueError, "unexpired monitoring"):
            self.make_server()
        self.enable()
        with self.assertRaisesRegex(ValueError, "explicit peer"):
            self.make_server(peers=[])
        with self.assertRaisesRegex(ValueError, "private"):
            self.make_server(bind="0.0.0.0")
        self.key.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "private TLS key"):
            self.make_server()

    def test_portfolio_actions_on_separate_listener_require_exact_scope(self):
        self.enable()
        management_token = token_urlsafe(32)
        portfolio.handle(self.root, "portfolio.remote", {
            "enabled": True, "token_digest": sha256(management_token.encode()).hexdigest(),
            "expires": expiry(), "projects": ["alpha"], "actions": ["answer"],
        })
        with self.serve() as monitor:
            self.assertEqual(self.call(monitor, "/api/portfolio", token=management_token)[0], 404)
            self.assertEqual(self.call(monitor, "/api/portfolio/answer", method="POST", token=self.token)[0], 405)
        with self.serve(portfolio_actions=True) as server:
            self.assertEqual(self.call(server, token=self.token)[0], 404)
            self.assertEqual(self.call(server, "/api/portfolio", token=self.token)[0], 403)
            status, _, snapshot = self.call(server, "/api/portfolio", token=management_token)
            self.assertEqual(status, 200)
            self.assertNotIn(b"Synthetic private question", snapshot)
            question, = json.loads(snapshot)["items"][0]["questions"]
            body = {"project": "alpha", "request_id": "private-answer", "payload": {
                **question, "answer": "Proceed with the synthetic review."}}
            headers = {"Content-Type": "application/json"}

            def send(p, *, path="/api/portfolio/answer", origin=None, token=management_token):
                return self.call(server, path, method="POST", token=token,
                                 headers=headers | ({"Origin": origin} if origin else {}), body=json.dumps(p))

            self.assertEqual(send(body, origin="https://unauthorized.example")[0], 403)
            self.assertEqual(send(body, path="/api/commands")[0], 404)
            self.assertEqual(send({**body, "project": "beta"})[0], 403)
            self.assertEqual(send(body, token=self.token)[0], 403)
            status, _, result = send(body)
            self.assertEqual(status, 200, result)
            self.assertEqual(json.loads(result)["status"], "completed")
            self.assertEqual(send(body)[2], result)
            changed = {**body, "payload": {**body["payload"], "answer": "Different answer."}}
            self.assertEqual(send(changed)[0], 403)
        actual, = governance.handle(self.root, "governance.inbox", {})["questions"]
        self.assertEqual(actual["answer"], "Proceed with the synthetic review.")

    def test_verified_tls_authentication_and_read_only_surface(self):
        self.enable()
        before = Store(self.root).replay()
        authority = self.root / ".project-os/governance.json"
        before_authority = authority.read_bytes()
        with self.serve() as server:
            self.assertTrue(server.url.startswith("https://"))
            status, headers, page = self.call(server, "/")
            self.assertEqual(status, 200)
            self.assertNotIn(self.token.encode(), page)
            self.assertIn(b"Monitoring token", page)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertEqual(self.call(server, "/monitor.js")[0], 200)
            self.assertEqual(self.call(server)[0], 403)
            self.assertEqual(self.call(server, token=token_urlsafe(32))[0], 403)
            status, headers, body = self.call(server, token=self.token)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            data = json.loads(body)
            self.assertEqual(set(data), {"project_id", "mode", "usage", "counts"})
            self.assertEqual(data["project_id"], "alpha")
            self.assertNotIn("Synthetic private question", body.decode())
            for path in ("/api/commands", "/api/console", "/api/v1/status", "/api/monitor?project=beta"):
                self.assertEqual(self.call(server, path, token=self.token)[0], 404)
            for method in ("POST", "PUT", "DELETE", "OPTIONS"):
                self.assertEqual(self.call(server, method=method, token=self.token)[0], 405)
            self.assertEqual(self.call(server, token=self.token, headers={"Host": "wrong.fixture"})[0], 403)
            self.assertEqual(self.call(server, token=self.token, headers={"Origin": "https://wrong.fixture"})[0], 403)
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.call(server, token=self.token, context=ssl.create_default_context())
            plaintext = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                plaintext.request("GET", "/api/monitor")
                with self.assertRaises((RemoteDisconnected, ConnectionResetError)):
                    plaintext.getresponse()
            finally:
                plaintext.close()
        self.assertEqual(before, Store(self.root).replay())
        self.assertEqual(before_authority, authority.read_bytes())

    def test_real_peer_filter_and_workspace_token_isolation(self):
        self.enable()
        other_token = token_urlsafe(32)
        self.enable(root=self.other, token=other_token)
        with self.serve(peers=["127.0.0.2"]) as denied:
            with self.assertRaises((RemoteDisconnected, ConnectionResetError, ssl.SSLError)):
                self.call(denied, token=self.token, headers={"X-Forwarded-For": "127.0.0.2"})
        with self.serve(root=self.other) as other:
            self.assertEqual(self.call(other, token=self.token)[0], 403)
            self.assertEqual(json.loads(self.call(other, token=other_token)[2])["project_id"], "beta")
            rotated = token_urlsafe(32)
            self.enable(root=self.other, token=rotated)
            self.assertEqual(self.call(other, token=other_token)[0], 403)
            self.assertEqual(self.call(other, token=rotated)[0], 200)
            with patch.object(governance, "utc_now", return_value="2099-01-01T00:00:00Z"):
                self.assertEqual(self.call(other, token=rotated)[0], 403)
            governance.handle(self.other, "governance.monitor", {"enabled": False})
            self.assertEqual(self.call(other, token=rotated)[0], 403)

    def test_private_interface_with_a_certificate_for_that_ip(self):
        address = os.environ.get("PROJECT_OS_TEST_REMOTE_PRIVATE_BIND")
        if not address:
            self.skipTest("Optional synthetic private-interface test needs a local private IP")
        self.assertFalse(remote_monitor.private_address(address).is_loopback)
        self.cert, self.key = self.certificates(address)
        self.enable()
        with self.serve(bind=address, peers=[address], cert=self.cert, key=self.key) as server:
            self.assertEqual(self.call(server, token=self.token)[0], 200)
