"""Synthetic third-party source and public integration contract tests."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import governance, integrations, tools_runtime
from project_os.commands import dispatch
from project_os.service_store import ServiceJournal
from project_os.store import Store


def object_schema(properties):
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


INT = {"type": "integer", "minimum": 0, "maximum": 1000}
BOOL = {"type": "boolean"}
TEXT = {"type": "string", "maxLength": 48}
MCP_INPUT = object_schema({"minutes": INT, "interval": INT})
MCP_OUTPUT = object_schema({"complete_intervals": INT, "remaining_minutes": INT})
MCP_PROGRAM = """
import json
import sys

def response(request, result):
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)

first = json.loads(sys.stdin.readline())
assert first["method"] == "initialize"
response(first, {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                 "serverInfo": {"name": "third-party-synthetic-timer", "version": "0.1"}})
assert json.loads(sys.stdin.readline())["method"] == "notifications/initialized"
listing = json.loads(sys.stdin.readline())
assert listing["method"] == "tools/list"
response(listing, {"tools": [{"name": "divide_time", "inputSchema": INPUT, "outputSchema": OUTPUT}]})
call = json.loads(sys.stdin.readline())
assert call["method"] == "tools/call" and call["params"]["name"] == "divide_time"
values = call["params"]["arguments"]
quotient, remainder = divmod(values["minutes"], values["interval"])
response(call, {"structuredContent": {"complete_intervals": quotient, "remaining_minutes": remainder},
                "content": [], "isError": False})
"""
PLUGIN_PROGRAM = """
import json
import os
from pathlib import Path
import socket
import sys

request = json.loads(sys.stdin.readline())
assert request["tool"] == "outline_size"
def blocked(operation):
    try:
        operation()
    except OSError:
        return True
    return False

def network():
    with socket.socket() as endpoint:
        endpoint.bind(("127.0.0.1", 0))

text = request["arguments"]["outline"]
print(json.dumps({"length": len(text.split()), "note": "reviewed plugin summary",
                  "outside_read_denied": blocked(lambda: Path(MARKER).read_bytes()),
                  "workspace_write_denied": blocked(lambda: Path(OUTPUT).write_text("no")),
                  "socket_denied": blocked(network),
                  "environment_clean": "SYNTHETIC_INTEGRATION_SECRET" not in os.environ}))
"""


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(prefix="integration-test-", dir=Path(__file__).parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.store = Store(self.root)
        self.store.transact(lambda _: ("project.created", {"id": "integrations-fixture", "mode": "init"}),
                            creating=True)
        self.calls = 0

    def call(self, action, **payload):
        self.calls += 1
        status, reply = dispatch(self.root, {"action": action, "request_id": f"request-{self.calls}",
                                            "payload": payload})
        if not reply["ok"]:
            raise ValueError(status, reply["error"])
        return reply["result"]

    def stage(self, identity, kind, content, *, tool=None, capabilities=None, providers=None):
        suffix = ".md" if kind == "skill" else ".py"
        path = self.root / "integrations" / identity / ("source" + suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        spec = {"id": identity, "kind": kind, "path": path.relative_to(self.root).as_posix(),
                "sha256": sha256(path.read_bytes()).hexdigest(), "capabilities": capabilities or ["reporting"],
                "providers": providers or ["codex", "claude", "lmstudio"], "source": "independent synthetic fixture"}
        if tool is not None:
            spec["tool"] = tool
        return spec

    def register(self, spec):
        return self.call("integrations.register", manifest=spec)["item"]

    def grant(self, tool, arguments, *, estimate=None):
        preview = self.call("integrations.preview", tool_id=tool, arguments=arguments)
        if estimate is None:
            estimate = {"cost_microusd": 0, "tokens": 0, "wall_seconds": 20, "slots": 1}
        self.call("governance.policy", mode="approved", tools=["mcp-tool", "plugin-tool"],
                  max_dispatches=4, limits=estimate)
        grant = self.call("integrations.request", id=f"grant-{self.calls}", tool_id=tool, arguments=arguments)
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        self.call("integrations.approve", id=grant["id"], fingerprint=grant["fingerprint"], expires=expiry)
        return preview, grant["id"]

    def mcp(self, *, schema_drift=False):
        shown = MCP_OUTPUT if not schema_drift else object_schema({"message": TEXT})
        content = f"INPUT = {MCP_INPUT!r}\nOUTPUT = {shown!r}\n" + MCP_PROGRAM
        return self.stage("independent-mcp", "mcp", content, tool={
            "name": "divide_time", "input_schema": MCP_INPUT, "output_schema": MCP_OUTPUT,
        })

    def test_catalog_and_skill_discovery_are_inert_and_ranked_by_task(self):
        self.store.transact(lambda _: ("task.added", {"id": "task", "title": "Check the report",
                            "dependencies": [], "capabilities": ["reporting"], "scopes": []}))
        one = self.stage("a-skill", "skill", "# Review\n", capabilities=["reporting", "formatting"])
        two = self.stage("b-skill", "skill", "# Checklist\n")
        self.register(one)
        self.register(two)
        rows = self.call("integrations.list")["items"]
        self.assertEqual({item["execution"] for item in rows}, {"unavailable"})
        selected = self.call("integrations.select", task_id="task", provider="claude-subscription")
        self.assertEqual(selected["selected"], "b-skill")
        self.assertEqual(selected["authority"], "recommendation_only")
        self.assertEqual(integrations.skill_context(self.root, "b-skill", two["sha256"], "claude"), "# Checklist\n")
        with self.assertRaises(ValueError):
            self.call("integrations.preview", tool_id="b-skill", arguments={})
        self.call("integrations.revoke", id="b-skill")
        self.assertEqual(self.call("integrations.select", task_id="task", provider="codex")["selected"], "a-skill")
        self.assertEqual(self.register(two)["generation"], 2)
        self.assertEqual(len(self.call("integrations.catalog")["items"]), 3)

    def test_rejects_path_schema_source_drift_and_symlink(self):
        spec = self.mcp()
        for changed in ({**spec, "path": "../outside.py"},
                        {**spec, "path": "integrations/other/source.py"},
                        {**spec, "source": "https://example.invalid"},
                        {**spec, "tool": {**spec["tool"], "input_schema": {"type": "object"}}}):
            with self.subTest(changed=changed.keys()), self.assertRaises(ValueError):
                self.register(changed)
        self.register(spec)
        path = self.root / spec["path"]
        path.write_text("pass\n")
        view = self.call("integrations.validate", id=spec["id"])["item"]
        self.assertEqual(view["validation"], "source_unverified")
        path.unlink()
        marker = self.root / "marker.py"
        marker.write_text("pass\n")
        path.symlink_to(marker)
        with self.assertRaises(ValueError):
            self.register({**spec, "sha256": sha256(marker.read_bytes()).hexdigest()})

    @unittest.skipUnless(tools_runtime.external_platform() != "unavailable", "needs a supported guard platform")
    def test_revocation_generation_exact_binding_and_unavailable_guard_do_not_dispatch(self):
        spec = self.mcp()
        self.register(spec)
        arguments = {"minutes": 34, "interval": 6}
        preview, grant = self.grant(spec["id"], arguments)
        with patch.object(governance, "reserve") as reserve:
            with patch("workstreams.OS03.integration_sandbox.preflight", side_effect=ValueError("guard unavailable")):
                with self.assertRaises(ValueError):
                    self.call("integrations.execute", tool_id=spec["id"], arguments=arguments,
                              grant_id=grant, run_id="no-guard")
            with self.assertRaises(ValueError):
                self.call("integrations.execute", tool_id=spec["id"], arguments={**arguments, "minutes": 35},
                          grant_id=grant, run_id="different")
            self.call("integrations.revoke", id=spec["id"])
            with self.assertRaises(ValueError):
                self.call("integrations.execute", tool_id=spec["id"], arguments=arguments,
                          grant_id=grant, run_id="revoked")
            self.register(spec)
            later = self.call("integrations.preview", tool_id=spec["id"], arguments=arguments)
            self.assertNotEqual(preview["scope"]["digest"], later["scope"]["digest"])
            with self.assertRaises(ValueError):
                self.call("integrations.execute", tool_id=spec["id"], arguments=arguments,
                          grant_id=grant, run_id="stale-generation")
            reserve.assert_not_called()

    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_EXTERNAL_TOOLS") == "1",
                         "opt in to native disposable external-tool sandbox tests")
    def test_independent_external_mcp_uses_exact_approved_tool(self):
        spec = self.mcp()
        self.register(spec)
        arguments = {"minutes": 34, "interval": 6}
        previous, grant = self.grant(spec["id"], arguments)
        launcher = Path(__file__).resolve().parents[2] / "project-os"
        request = {"action": "integrations.execute", "request_id": "native-mcp-cli",
                   "payload": {"tool_id": spec["id"], "arguments": arguments,
                               "grant_id": grant, "run_id": "mcp-external-one"}}
        completed = subprocess.run([sys.executable, "-B", str(launcher), "--root", str(self.root), "command"],
                                   input=json.dumps(request), text=True, capture_output=True, timeout=15)
        reply = json.loads(completed.stdout)
        self.assertEqual((completed.returncode, reply["ok"]), (0, True), reply)
        receipt = reply["result"]
        self.assertEqual(receipt["result"], {"complete_intervals": 5, "remaining_minutes": 4})
        self.assertEqual(receipt["implementation_sha256"], previous["implementation_sha256"])
        self.assertEqual(self.call("integrations.receipt", run_id=receipt["run_id"]), receipt)
        with self.assertRaises(ValueError):
            self.call("integrations.execute", tool_id=spec["id"], arguments=arguments,
                      grant_id=grant, run_id="mcp-external-repeat")

    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_EXTERNAL_TOOLS") == "1",
                         "opt in to native disposable external-tool sandbox tests")
    def test_independent_external_plugin_denies_ambient_authority_and_redacts(self):
        marker, target = self.root / "synthetic-marker", self.root / "unexpected-output"
        marker.write_text("synthetic marker")
        output = object_schema({"length": INT, "note": TEXT, "outside_read_denied": BOOL,
                                "workspace_write_denied": BOOL, "socket_denied": BOOL,
                                "environment_clean": BOOL})
        content = f"MARKER = {str(marker)!r}\nOUTPUT = {str(target)!r}\n" + PLUGIN_PROGRAM
        spec = self.stage("independent-plugin", "plugin", content, tool={
            "name": "outline_size", "input_schema": object_schema({"outline": TEXT}), "output_schema": output,
        })
        self.register(spec)
        arguments = {"outline": "a simple outline"}
        _preview, grant = self.grant(spec["id"], arguments)
        with patch.dict(os.environ, {"SYNTHETIC_INTEGRATION_SECRET": "not-shared"}):
            receipt = self.call("integrations.execute", tool_id=spec["id"], arguments=arguments,
                                grant_id=grant, run_id="plugin-external-one")
        result = receipt["result"]
        self.assertEqual(result["length"], 3)
        self.assertEqual(set(result["note"]), {"sha256", "characters"})
        self.assertTrue(result["workspace_write_denied"] and result["outside_read_denied"] and result["environment_clean"])
        if tools_runtime.external_platform() == "seatbelt":
            self.assertTrue(result["socket_denied"])
        self.assertFalse(target.exists())
        self.assertNotIn("reviewed plugin summary", json.dumps(receipt))

    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_EXTERNAL_TOOLS") == "1",
                         "opt in to native disposable external-tool sandbox tests")
    def test_mcp_descriptor_drift_holds_without_calling_tool(self):
        spec = self.mcp(schema_drift=True)
        self.register(spec)
        arguments = {"minutes": 34, "interval": 6}
        _preview, grant = self.grant(spec["id"], arguments)
        with self.assertRaises(ValueError):
            self.call("integrations.execute", tool_id=spec["id"], arguments=arguments,
                      grant_id=grant, run_id="schema-drift")
        self.assertEqual(self.call("integrations.receipt", run_id="schema-drift")["status"], "uncertain")


if __name__ == "__main__":
    unittest.main()
