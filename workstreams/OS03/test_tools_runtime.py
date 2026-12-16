from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import governance, tools_runtime
from project_os.service_store import ServiceJournal


class ToolsRuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="tools-test-", dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        journal = ServiceJournal(self.root)
        journal.store.transact(lambda _: ("project.created", {"id": "tools-fixture", "mode": "init"}),
                               creating=True)
        self.journal = journal

    def call(self, action, **payload):
        return tools_runtime.handle(self.root, "tools." + action, payload)

    def policy(self):
        return governance.handle(self.root, "governance.policy", {
            "mode": "approved", "tools": ["mcp-tool", "plugin-tool"], "max_dispatches": 8,
            "limits": {"cost_microusd": 0, "tokens": 0, "slots": 1, "wall_seconds": 40},
        })

    def grant(self, identity, tool, arguments, *, approves=True):
        preview = self.call("preview", tool_id=tool, arguments=arguments)
        grant = governance.handle(self.root, "governance.request", {
            "id": identity, "scope": preview["scope"], "estimate": preview["estimate"],
            "max_runs": preview["max_runs"],
        })
        if approves:
            expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
            governance.handle(self.root, "governance.approve", {
                "id": identity, "fingerprint": grant["fingerprint"], "expires": expires,
            })
        return preview, grant

    def test_real_pinned_mcp_and_plugin_with_exact_single_use_grants(self):
        self.policy()
        for identity, tool, arguments, expected in (
            ("counts", "inventory-counts", {"states": ["open", "open", "ready"]},
             {"open": 2, "ready": 1, "closed": 0, "total": 3}),
            ("metrics", "text-metrics", {"text": "One two\nThree"}, {"characters": 13, "words": 3, "lines": 2}),
        ):
            with self.subTest(tool=tool):
                preview, _ = self.grant(identity, tool, arguments)
                run_id = identity + "-first"
                request = {"tool_id": tool, "arguments": arguments, "grant_id": identity, "run_id": run_id}
                result = self.call("execute", **request)
                self.assertEqual(result["result"], expected)
                self.assertEqual(result["arguments_sha256"], preview["arguments_sha256"])
                self.assertEqual(self.call("status", run_id=run_id), result)
                with patch.object(tools_runtime, "_invoke") as call:
                    for repeat in (request, {**request, "run_id": identity + "-second"}):
                        with self.assertRaises(ValueError):
                            self.call("execute", **repeat)
                    call.assert_not_called()
                self.assertNotIn("One two", json.dumps(result))
                self.assertFalse(list(self.journal.path.glob("bundled-tool-*")))

    def test_revoked_pending_and_argument_drift_do_not_start_subprocess(self):
        self.policy()
        arguments = {"states": ["open"]}
        self.grant("revoked", "inventory-counts", arguments)
        self.grant("pending", "inventory-counts", arguments, approves=False)
        self.grant("active", "inventory-counts", arguments)
        self.call("revoke", id="revoked")
        with patch.object(tools_runtime, "_invoke") as call:
            for index, grant in enumerate(("revoked", "pending", "active")):
                with self.subTest(grant=grant), self.assertRaises(ValueError):
                    self.call("execute", tool_id="inventory-counts", grant_id=grant,
                              arguments={"states": ["ready"]} if grant == "active" else arguments,
                              run_id=f"blocked-{index}")
            with self.assertRaises(ValueError):
                self.call("execute", tool_id="text-metrics", grant_id="active",
                          arguments={"text": "test"}, run_id="wrong-tool")
            call.assert_not_called()

    def test_discovery_is_metadata_only_and_rejects_injected_fields(self):
        (self.root / ".mcp.json").write_text(json.dumps({"mcpServers": {
            "external": {"command": "/example/sensitive-path", "env": {"SECRET": "private"}},
        }}))
        with patch.object(tools_runtime, "_invoke") as call:
            view = self.call("list")
            call.assert_not_called()
        external = next(item for item in view["discovered"] if item["id"] == "external")
        self.assertEqual(external["tier"], "workspace_declared")
        self.assertEqual(external["execution"], "unavailable")
        rendered = json.dumps(view)
        self.assertNotIn("private", rendered)
        self.assertNotIn("sensitive-path", rendered)
        for tool, arguments in (("external", {}), ("inventory-counts", {"states": ["/etc/passwd"]}),
                                ("inventory-counts", {"states": ["ready"], "command": "/bin/sh"}),
                                ("text-metrics", {"text": "\x00" * 2048})):
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                self.call("preview", tool_id=tool, arguments=arguments)

    def test_revocation_between_reservation_and_dispatch_cancels_without_start(self):
        self.policy()
        arguments = {"states": ["ready"]}
        self.grant("revoking", "inventory-counts", arguments)
        dispatch = governance.check_dispatch

        def revoke_first(root, run_id):
            self.call("revoke", id="revoking")
            return dispatch(root, run_id)

        with patch.object(governance, "check_dispatch", side_effect=revoke_first):
            with patch.object(tools_runtime, "_invoke") as invoke:
                with self.assertRaises(ValueError):
                    self.call("execute", tool_id="inventory-counts", arguments=arguments,
                              grant_id="revoking", run_id="cancelled-before-start")
                invoke.assert_not_called()
        self.assertEqual(self.call("status", run_id="cancelled-before-start")["status"], "unrecorded")

    def test_competing_run_ids_consume_only_one_grant(self):
        self.policy()
        arguments = {"states": ["open", "closed"]}
        self.grant("single", "inventory-counts", arguments)

        def try_run(run_id):
            try:
                return self.call("execute", tool_id="inventory-counts", arguments=arguments,
                                 grant_id="single", run_id=run_id)["status"]
            except ValueError:
                return "blocked"

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(try_run, ("concurrent-one", "concurrent-two"))),
                             ["blocked", "completed"])

    def test_unsupported_subprocess_platform_cannot_consume_grant(self):
        with patch.object(tools_runtime, "_runtime_supported", return_value=False):
            with patch.object(governance, "reserve") as reserve:
                tool = self.call("list")["bundled"][0]
                self.assertEqual(tool["unavailable_reason"], "unsupported_platform")
                self.assertFalse(tool["available"])
                with self.assertRaisesRegex(ValueError, "macOS or Linux"):
                    self.call("execute", tool_id="inventory-counts", arguments={"states": ["open"]},
                              grant_id="unused", run_id="not-dispatched")
                reserve.assert_not_called()

    def test_code_drift_and_pinned_transport_failure_fail_closed(self):
        mismatch = self.root / "unexpected.py"
        mismatch.write_bytes(b"raise AssertionError('should not be executed')\n")
        with patch.object(tools_runtime, "SERVER", mismatch), patch.object(tools_runtime, "_invoke") as call:
            with self.assertRaises(ValueError):
                self.call("preview", tool_id="text-metrics", arguments={"text": "hello"})
            self.assertFalse(self.call("list")["bundled"][0]["available"])
            call.assert_not_called()
        self.policy()
        arguments = {"text": "hello"}
        self.grant("uncertain", "text-metrics", arguments)
        payload = {"tool_id": "text-metrics", "arguments": arguments,
                   "grant_id": "uncertain", "run_id": "held"}
        with patch.object(tools_runtime, "_invoke", side_effect=OSError("private diagnostic")) as call:
            with self.assertRaisesRegex(OSError, "held for reconciliation"):
                self.call("execute", **payload)
            with self.assertRaises(ValueError):
                self.call("execute", **payload)
            call.assert_called_once()
        self.assertEqual(self.call("status", run_id="held")["status"], "uncertain")
        self.assertNotIn("private diagnostic", json.dumps(self.call("status", run_id="held")))


if __name__ == "__main__":
    unittest.main()
