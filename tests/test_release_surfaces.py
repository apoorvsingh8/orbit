"""Installed ZIP release gates for authority, privacy and local operator surfaces."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import selectors
import shutil
import ssl
import subprocess
import sys
from threading import Thread
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

import test_candidate_commands as candidate
from test_candidate import CandidateFixture


def future():
    return (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")


@unittest.skipUnless(os.environ.get("PROJECT_OS_RELEASE_SURFACES") == "1",
                     "opt in to installed release command and loopback tests")
class ReleaseSurfaceTests(CandidateFixture):
    # Reuse the exact same installed transport and cleanup as candidate acceptance.
    dashboard_action = candidate.CandidateCommandTests.dashboard_action
    request = candidate.CandidateCommandTests.request
    read_console = candidate.CandidateCommandTests.read_console
    post = candidate.CandidateCommandTests.post
    command = candidate.CandidateCommandTests.command
    result = candidate.CandidateCommandTests.result

    def setUp(self):
        super().setUp()
        started = self.setup_project("--port", "0")
        self.addCleanup(self.dashboard_action, "stop")
        self.origin = started["dashboard"]["url"].rstrip("/")
        self.assertRegex(self.origin, r"^http://127\.0\.0\.1:[1-9][0-9]*$")
        self.token = self.read_console()["csrf_token"]
        self.assertTrue(self.token)

    def invoke_action(self, route, request_id, **body):
        message = candidate.envelope(route, request_id, **body)
        return self.result(self.post(message)[1], message)

    def deny(self, route, request_id, **body):
        status, reply = self.post(candidate.envelope(route, request_id, **body), code=None)
        self.assertGreaterEqual(status, 400, reply)
        self.assertFalse(reply["ok"])
        return reply

    def test_remote_bearer_is_read_only_local_and_revocable(self):
        token = "synthetic-release-monitor-token-not-an-account-secret"
        bearer = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.request("GET", "/api/monitor", headers=bearer)[0], 403)
        self.invoke_action("governance.monitor", "enable-monitor", enabled=True,
                           token_digest=sha256(token.encode("ascii")).hexdigest(), expires=future())
        self.assertEqual(self.request("GET", "/api/monitor")[0], 403)
        self.assertEqual(self.request("GET", "/api/monitor", headers={
            "Authorization": "Bearer " + "x" * 40,
        })[0], 403)
        self.assertEqual(self.request("GET", "/api/monitor", headers={
            **bearer, "Origin": "https://foreign.invalid",
        })[0], 403)
        status, headers, snapshot = self.request("GET", "/api/monitor", headers=bearer)
        self.assertEqual(status, 200)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        self.assertEqual(snapshot["project_id"], "candidate")
        self.assertLessEqual({"project_id", "mode", "usage", "counts"}, snapshot.keys())
        self.assertFalse({"csrf_token", "commands", "messages", "plans", "prompt"} & snapshot.keys())
        self.assertNotIn(token, json.dumps(snapshot))
        self.assertNotIn(token, json.dumps(self.read_console()))

        command = candidate.envelope("governance.question", "bearer-cannot-write",
                                     id="unexpected-question", question="Fixture only.")
        self.assertEqual(self.request("POST", "/api/commands", body=command, headers={
            **bearer, "Origin": self.origin, "Content-Type": "application/json",
        })[0], 403)
        self.invoke_action("governance.monitor", "disable-monitor", enabled=False)
        self.assertEqual(self.request("GET", "/api/monitor", headers=bearer)[0], 403)
        self.assert_no_worker()

    def test_memory_enforces_evidence_visibility_and_revision_bound_export(self):
        self.cli("agent", "register", "eligible-reader")
        self.cli("agent", "register", "another-reader")
        note = "Synthetic workspace practice about reviewing fixture counts."
        private = "synthetic reader-only phrase"
        source = self.workspace / "source.txt"
        source.write_text("Synthetic decision evidence.", encoding="utf-8")
        self.invoke_action("memory.add", "create-public-note", id="shared-note",
                           kind="knowledge", text=note, visibility="project")
        self.invoke_action("memory.add", "create-reader-note", id="reader-note",
                           kind="knowledge", text=private, visibility="project",
                           readers=["eligible-reader"])
        self.invoke_action("memory.add", "create-decision", id="pending-decision",
                           kind="decision", text="Use the synthetic fixture totals.",
                           visibility="project", evidence=["source.txt"])
        source.write_text("Replaced decision evidence.", encoding="utf-8")
        self.deny("memory.approve", "reject-stale-evidence", id="pending-decision", expected_revision=1)

        public = self.invoke_action("memory.search", "search-reader-only", query=private)
        self.assertNotIn(private, json.dumps(public))
        self.assertNotIn("reader-note", json.dumps(public))
        self.deny("memory.export-preview", "reject-reader-export", ids=["reader-note"])
        selection = self.invoke_action("memory.export-preview", "preview-allowed-export", ids=["shared-note"])
        self.assertEqual(selection["mode"], "metadata_only")
        self.assertNotIn(note, json.dumps(selection))
        allowed = self.invoke_action("memory.export", "confirm-allowed-export", ids=["shared-note"],
                                     digest=selection["digest"])
        self.assertEqual(allowed["digest"], selection["digest"])
        self.invoke_action("memory.revoke", "revoke-public-note", id="shared-note", expected_revision=1)
        self.deny("memory.export", "reject-revoked-export", ids=["shared-note"], digest=selection["digest"])
        self.assert_no_worker()

    def verified_fixture_runs(self, count):
        limit = {"cost_microusd": 0, "tokens": 0, "wall_seconds": 30 * count, "slots": 1}
        self.invoke_action("governance.policy", "notification-fixture-policy", mode="approved",
                           limits=limit, tools=["fixture"], max_dispatches=count)
        for i in range(1, count + 1):
            target = f"reports/notification-{i}.md"
            plan = self.invoke_action("planning.draft", f"notify-draft-{i}", id=f"notify-plan-{i}",
                                      goal=f"Write a Markdown report at {target}.",
                                      artifact=target, provider="fixture")
            self.invoke_action("planning.approve", f"notify-approval-{i}", id=plan["id"],
                               digest=plan["digest"], expires=future())
            job, = self.invoke_action("parallel.preview", f"notify-preview-{i}", plan_id=plan["id"])["jobs"]
            grant = self.invoke_action("governance.request", f"notify-grant-request-{i}",
                                       id=f"notify-grant-{i}", scope=job["scope"], estimate=job["estimate"],
                                       max_runs=1)
            self.invoke_action("governance.approve", f"notify-grant-approval-{i}", id=grant["id"],
                               fingerprint=grant["fingerprint"], expires=future())
            self.invoke_action("parallel.execute", f"notify-run-{i}", plan_id=plan["id"],
                               grants={job["id"]: grant["id"]}, workers=1, wait=True)
            self.invoke_action("parallel.verify", f"notify-verify-{i}", plan_id=plan["id"], job_id=job["id"])
            self.assertTrue((self.workspace / target).is_file())

    def test_notification_outbox_cursor_survives_restart_without_duplicates(self):
        self.verified_fixture_runs(2)
        original = self.invoke_action("parallel.notifications", "read-full-outbox", limit=20)
        self.assertGreaterEqual(len(original["notifications"]), 2)
        first = self.invoke_action("parallel.notifications", "read-first-notification", limit=1)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["notifications"], original["notifications"][:1])
        self.dashboard_action("stop")
        reopened = self.dashboard_action("open")
        self.origin = reopened["url"].rstrip("/")
        self.token = self.read_console()["csrf_token"]
        rest = self.invoke_action("parallel.notifications", "resume-notifications", limit=20,
                                  after=first["cursor"])
        consumed = first["notifications"] + rest["notifications"]
        self.assertEqual(consumed, original["notifications"])
        self.assertEqual(len({row["id"] for row in consumed}), len(consumed))
        self.assertFalse(rest["has_more"])
        for row in consumed:
            self.assertFalse({"text", "output", "prompt", "content", "credential"} & row.keys())
        self.deny("parallel.notifications", "reject-invalid-cursor", limit=1, after="unknown")
        self.assert_no_worker()

    def test_bundled_tool_grants_pin_arguments_and_consume_one_dispatch(self):
        tool = "inventory-counts"
        valid = {"states": ["open", "closed", "open"]}
        changed = {"states": ["open"]}
        tools = self.invoke_action("tools.list", "list-reviewed-tools")
        descriptor = next(row for row in tools["bundled"] if row["id"] == tool)
        self.assertTrue(descriptor["available"])
        self.assertEqual(descriptor["execution"], "single_use_approval_required")
        preview = self.invoke_action("tools.preview", "preview-pinned-tool", tool_id=tool, arguments=valid)
        self.assertNotIn("arguments", preview)
        policy = {"mode": "approved", "limits": preview["estimate"],
                  "tools": ["mcp-tool"], "max_dispatches": 1}
        self.invoke_action("governance.policy", "fixture-tool-policy", **policy)
        self.deny("tools.execute", "reject-ungranted-tool", tool_id=tool, arguments=valid,
                  grant_id="absent", run_id="ungranted-worker")
        grant = self.invoke_action("governance.request", "request-pinned-tool", id="exact-tool-grant",
                                   scope=preview["scope"], estimate=preview["estimate"], max_runs=1)
        self.invoke_action("governance.approve", "approve-pinned-tool", id=grant["id"],
                           fingerprint=grant["fingerprint"], expires=future())
        self.deny("tools.execute", "reject-changed-tool", tool_id=tool, arguments=changed,
                  grant_id=grant["id"], run_id="changed-worker")
        self.deny("tools.execute", "reject-custom-tool-command", tool_id=tool, arguments=valid,
                  grant_id=grant["id"], run_id="invalid-command", command="synthetic-not-allowed")
        exact = candidate.envelope("tools.execute", "execute-exact-tool", tool_id=tool, arguments=valid,
                                   grant_id=grant["id"], run_id="exact-run")
        response = self.post(exact)[1]
        result = self.result(response, exact)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"], {"ready": 0, "open": 2, "closed": 1, "total": 3})
        self.assertEqual(result["arguments_sha256"], preview["arguments_sha256"])
        self.assertEqual(result["implementation_sha256"], preview["implementation_sha256"])
        self.assertEqual(result["schema_sha256"], preview["schema_sha256"])
        self.assertEqual(self.post(exact)[1], response)
        self.deny("tools.execute", "reject-second-tool-dispatch", tool_id=tool, arguments=valid,
                  grant_id=grant["id"], run_id="second-run")
        self.assertEqual(self.invoke_action("tools.status", "no-receipt-for-denied-tool",
                                            run_id="changed-worker")["status"], "unrecorded")
        self.invoke_action("tools.revoke", "revoke-pinned-tool", id=grant["id"])
        self.deny("tools.execute", "reject-revoked-tool", tool_id=tool, arguments=valid,
                  grant_id=grant["id"], run_id="revoked-run")
        self.assert_no_worker()

    def test_notification_delivery_retries_with_the_same_key_and_body(self):
        self.verified_fixture_runs(1)
        received = []

        class Receiver(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                received.append((self.path, self.headers["Idempotency-Key"], data))
                self.send_response(503 if len(received) == 1 else 204)
                self.end_headers()

        with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as endpoint:
            thread = Thread(target=endpoint.serve_forever, daemon=True)
            thread.start()
            try:
                now = datetime.now(timezone.utc)
                service_config = self.workspace / ".project-os/service/config.json"
                release = self.install / "releases" / (self.install / "current").read_text().strip()
                program = ("import sys,json; from pathlib import Path;"
                           "sys.path.insert(0,sys.argv[1]);"
                           "from project_os.notifications import flush_one;"
                           "from project_os.service_store import ServiceJournal;"
                           "print(json.dumps(flush_one(ServiceJournal(Path(sys.argv[2])),now=sys.argv[3])))")

                def flush(time):
                    process = subprocess.run(
                        [sys.executable, "-I", "-B", "-c", program, str(release), str(self.workspace),
                         time.isoformat().replace("+00:00", "Z")], env=self.env, cwd=self.base,
                        text=True, capture_output=True, timeout=8,
                    )
                    self.assertEqual(process.returncode, 0, process.stderr)
                    return json.loads(process.stdout)

                self.assertEqual(flush(now)["state"], "disabled")
                self.assertEqual(received, [], "Unconfigured notification delivery reached the receiver")
                service_config.write_text(json.dumps({"schema_version": 1, "notification_delivery": {
                    "enabled": True, "endpoint": f"http://127.0.0.1:{endpoint.server_port}/fixture-receiver",
                    "start_at": (now - timedelta(minutes=1)).isoformat().replace("+00:00", "Z"),
                    "kinds": ["execution"], "max_attempts": 2,
                }}), encoding="utf-8")
                self.assertEqual(flush(now)["pending"], 1)
                self.assertEqual(len(received), 1)
                self.assertEqual(flush(now + timedelta(seconds=5))["pending"], 1)
                self.assertEqual(len(received), 1, "Receiver was called during retry backoff")
                final = flush(now + timedelta(seconds=31))
                self.assertEqual(final["delivered"], 1)
                self.assertEqual(len(received), 2)
                self.assertEqual(received[0], received[1], "Retry changed the idempotency key or body")
                path, key, body = received[0]
                self.assertEqual(path, "/fixture-receiver")
                packet = json.loads(body)
                self.assertEqual(packet["id"], key)
                self.assertLessEqual(set(packet["data"]), {"plan_id", "job", "status", "at", "sequence"})
                self.assertNotIn("fixture-receiver", json.dumps(final))
                self.assert_no_worker()
            finally:
                endpoint.shutdown()
                thread.join(timeout=5)

    def test_dedicated_https_monitor_accepts_only_verified_peer_and_bearer(self):
        openssl = shutil.which("openssl")
        self.assertTrue(openssl, "Install OpenSSL for the opt-in TLS transport gate")
        key, cert, conf = (self.base / name for name in ("fixture-key.pem", "fixture-cert.pem", "x509.conf"))
        conf.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                        "[dn]\nCN=127.0.0.1\n[ext]\nsubjectAltName=IP:127.0.0.1\n"
                        "basicConstraints=critical,CA:TRUE\n", encoding="ascii")
        created = subprocess.run(
            [openssl, "req", "-newkey", "rsa:2048", "-x509", "-sha256", "-nodes",
             "-days", "1", "-config", str(conf), "-keyout", str(key), "-out", str(cert)],
            env=self.env, cwd=self.base, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
        )
        self.assertEqual(created.returncode, 0, "Could not generate a synthetic TLS certificate")
        key.chmod(0o600)
        token = "synthetic-only-https-monitor-bearer-example"
        self.invoke_action("governance.monitor", "enable-tls-monitor", enabled=True,
                           token_digest=sha256(token.encode("ascii")).hexdigest(), expires=future())
        release = self.install / "releases" / (self.install / "current").read_text().strip()
        entry = ("import runpy,sys;"
                 "sys.path.insert(0,sys.argv.pop(1));"
                 "runpy.run_module('project_os.remote_monitor',run_name='__main__')")
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context(cafile=str(cert))))
        authorization = {"Authorization": f"Bearer {token}"}

        def start(peer):
            child = subprocess.Popen(
                [sys.executable, "-I", "-B", "-c", entry, str(release), "serve", "--root", str(self.workspace),
                 "--bind", "127.0.0.1", "--peer", peer, "--port", "0", "--cert", str(cert), "--key", str(key)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, env=self.env, cwd=self.base,
            )
            self.addCleanup(stop, child)
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                self.assertTrue(selector.select(timeout=6), "TLS monitor did not start")
                url = child.stdout.readline().strip().rstrip("/")
            self.assertRegex(url, r"^https://127\.0\.0\.1:[1-9][0-9]*$")
            return child, url

        def stop(child):
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=8)
            child.stdout.close()

        def call(origin, path, *, headers=None, method="GET"):
            try:
                with opener.open(Request(origin + path, headers=headers or {}, method=method), timeout=4) as response:
                    return response.status, response.read(12000)
            except HTTPError as response:
                with response:
                    return response.code, response.read(12000)

        child, origin = start("127.0.0.1")
        self.assertEqual(call(origin, "/")[0], 200)
        self.assertEqual(call(origin, "/api/monitor")[0], 403)
        status, raw = call(origin, "/api/monitor", headers=authorization)
        self.assertEqual(status, 200)
        self.assertEqual(set(json.loads(raw)), {"project_id", "mode", "usage", "counts"})
        self.assertNotIn(token.encode(), raw)
        self.assertEqual(call(origin, "/api/monitor", headers={**authorization, "Host": "foreign.invalid"})[0],
                         403)
        self.assertEqual(call(origin, "/api/commands", headers=authorization)[0], 404)
        self.assertEqual(call(origin, "/api/commands", headers=authorization, method="POST")[0], 405)
        denied_peer, other = start("127.0.0.2")
        with self.assertRaises((URLError, OSError)):
            call(other, "/api/monitor", headers=authorization)
        stop(denied_peer)
        self.invoke_action("governance.monitor", "revoke-tls-monitor", enabled=False)
        self.assertEqual(call(origin, "/api/monitor", headers=authorization)[0], 403)
        stop(child)
        self.assert_no_worker()

    def test_plugin_receipt_omits_raw_arguments_and_rejects_broadened_grants(self):
        text = "fixture private argument\nsecond line"
        arguments = {"text": text}
        tool = "text-metrics"
        preview = self.invoke_action("tools.preview", "preview-plugin", tool_id=tool, arguments=arguments)
        self.assertNotIn(text, json.dumps(preview))
        self.invoke_action("governance.policy", "plugin-policy", mode="approved",
                           limits=preview["estimate"], tools=["plugin-tool"], max_dispatches=1)
        for name, scope, max_runs in (
            ("multiple", preview["scope"], 2),
            ("changed-target", {**preview["scope"], "target": "tools/unreviewed"}, 1),
            ("changed-provider", {**preview["scope"], "provider": "codex-subscription"}, 1),
        ):
            with self.subTest(name=name):
                self.deny("governance.request", f"reject-{name}", id=f"grant-{name}",
                          scope=scope, estimate=preview["estimate"], max_runs=max_runs)
        grant = self.invoke_action("governance.request", "request-plugin", id="grant-plugin",
                                   scope=preview["scope"], estimate=preview["estimate"], max_runs=1)
        self.invoke_action("governance.approve", "approve-plugin", id=grant["id"],
                           fingerprint=grant["fingerprint"], expires=future())
        receipt = self.invoke_action("tools.execute", "execute-plugin", tool_id=tool, arguments=arguments,
                                     grant_id=grant["id"], run_id="plugin-run")
        self.assertEqual(receipt["result"], {"characters": len(text), "words": 5, "lines": 2})
        self.assertNotIn(text, json.dumps(receipt))
        status = self.invoke_action("console.receipt", "inspect-plugin-command", id="execute-plugin")
        self.assertNotIn(text, json.dumps(status))
        self.assert_no_worker()
