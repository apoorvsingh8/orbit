"""Operator-approved execution of individually pinned, bundled local tools."""

from hashlib import sha256
import json
import os
from pathlib import Path
from contextlib import contextmanager
from selectors import DefaultSelector, EVENT_READ, EVENT_WRITE
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from . import governance
from .model import identifier, require, utc_now
from .service_store import ServiceJournal, read, replace, safe_path
from .store import encode


SERVER = Path(__file__).resolve().parents[1] / "workstreams" / "OS03" / "bundled_tool_server.py"
SERVER_SHA256 = "a1e6fed91c78c3288b56a253fdd8bd7905d1bb4aaffb93e2c3a2932c94cbceb6"
PROTOCOL = "2025-11-25"
ESTIMATE = {"cost_microusd": 0, "tokens": 0, "wall_seconds": 5, "slots": 1}
STATES = ("ready", "open", "closed")
MCP_NAME = "inventory_counts"
MCP_INPUT = {
    "type": "object", "properties": {"states": {"type": "array", "minItems": 1, "maxItems": 64,
                                                "items": {"type": "string", "enum": list(STATES)}}},
    "required": ["states"], "additionalProperties": False,
}
MCP_OUTPUT = {
    "type": "object", "properties": {key: {"type": "integer", "minimum": 0} for key in (*STATES, "total")},
    "required": [*STATES, "total"], "additionalProperties": False,
}
MCP_TOOL = {
    "name": MCP_NAME, "description": "Count supplied inventory status labels.",
    "inputSchema": MCP_INPUT, "outputSchema": MCP_OUTPUT,
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}
PLUGIN_OUTPUT = {
    "type": "object", "properties": {name: {"type": "integer", "minimum": 0}
                                     for name in ("characters", "words", "lines")},
    "required": ["characters", "words", "lines"], "additionalProperties": False,
}
PLUGIN_INPUT = {
    "type": "object", "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 2048}},
    "required": ["text"], "additionalProperties": False,
}
CATALOG = {
    "inventory-counts": {"kind": "mcp-tool", "transport": "mcp-stdio-v1", "schema": MCP_INPUT,
                         "server_tool": MCP_NAME, "output_schema": MCP_OUTPUT, "description": MCP_TOOL["description"]},
    "text-metrics": {"kind": "plugin-tool", "transport": "plugin-json-v1", "schema": PLUGIN_INPUT,
                     "server_tool": "text_metrics", "output_schema": PLUGIN_OUTPUT,
                     "description": "Count characters, words and lines."},
}


def _digest(value):
    return sha256(encode(value).encode("utf-8")).hexdigest()


def _fields(payload, *names):
    require(isinstance(payload, dict) and set(payload) == set(names), "Invalid tool command fields")


def _catalog(tool_id):
    identifier(tool_id)
    require(tool_id in CATALOG, "Tool has no reviewed runtime route")
    return CATALOG[tool_id]


def _validate_arguments(tool_id, arguments):
    require(isinstance(arguments, dict), "Tool arguments must be an object")
    if tool_id == "inventory-counts":
        states = arguments.get("states")
        require(set(arguments) == {"states"} and isinstance(states, list) and 1 <= len(states) <= 64
                and all(isinstance(value, str) and value in STATES for value in states),
                "Supply one to 64 approved inventory status labels")
    else:
        text = arguments.get("text")
        require(set(arguments) == {"text"} and isinstance(text, str)
                and 1 <= len(text.encode("utf-8")) <= 2048, "Supply one to 2048 UTF-8 bytes of text")


def _runtime_supported():
    return sys.platform.startswith(("darwin", "linux")) and hasattr(os, "O_NOFOLLOW")


def _server_bytes():
    require(_runtime_supported(), "Bundled tools require the macOS or Linux subprocess boundary")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(SERVER, flags), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Bundled tool code is not a regular file")
        content = stream.read(65537)
    require(len(content) <= 65536 and sha256(content).hexdigest() == SERVER_SHA256,
            "Bundled tool implementation differs from its audited digest")
    return content


def _project(journal):
    journal.store.prepare(creating=False)
    project = journal.store.replay()[1]["project"]
    require(project is not None, "Tool actions require an initialized workspace")
    return project["id"]


def external_platform():
    from workstreams.OS03.integration_sandbox import platform
    return platform()


def _preview(journal, tool_id, arguments, external=None):
    project = _project(journal)
    if external is None:
        tool = _catalog(tool_id)
        _validate_arguments(tool_id, arguments)
        implementation = SERVER_SHA256
        schema_digest = _digest(MCP_TOOL if tool["kind"] == "mcp-tool" else
                                {"inputSchema": tool["schema"], "outputSchema": tool["output_schema"]})
        route = "tools/" + tool_id
    else:
        from workstreams.OS03.integration_contract import verify

        spec = external["manifest"]
        require(spec["kind"] != "skill", "A Markdown skill cannot be executed")
        verify(arguments, spec["tool"]["input_schema"])
        tool = {"kind": spec["kind"] + "-tool", "transport": "external-" + spec["kind"] + "-v1",
                "server_tool": spec["tool"]["name"]}
        implementation, schema_digest = spec["sha256"], _digest(spec["tool"])
        route = "tools/integrations/" + tool_id
    require(len(json.dumps(arguments, ensure_ascii=True, allow_nan=False).encode()) <= 7900,
            "Tool arguments exceed the transport limit")
    arguments_digest = _digest(arguments)
    binding = {
        "schema_version": 1, "project": project, "tool_id": tool_id,
        "arguments_sha256": arguments_digest, "implementation_sha256": implementation,
        "schema_sha256": schema_digest, "transport": tool["transport"], "server_tool": tool["server_tool"],
    }
    if external is not None:
        binding.update(integration_generation=external["generation"],
                       manifest_sha256=external["manifest_sha256"])
    fingerprint = _digest(binding)
    scope = {
        "plan": "localtool-" + fingerprint[:40], "digest": fingerprint,
        "worker": "bundled-tool-worker", "effect": "execute",
        "tool": tool["kind"], "provider": "local-tool", "model": tool["transport"], "target": route,
    }
    validate_grant_scope(scope)
    return {**binding, "scope": scope, "estimate": dict(ESTIMATE), "max_runs": 1}


def validate_grant_scope(scope, estimate=None):
    """Check the bundled-tool portion of a governance request and reservation."""
    _fields(scope, "plan", "digest", "worker", "effect", "tool", "provider", "model", "target")
    target, binding = scope["target"], scope["digest"]
    require(isinstance(target, str) and target.startswith("tools/") and isinstance(binding, str)
            and len(binding) == 64 and all(char in "0123456789abcdef" for char in binding),
            "Invalid bundled tool target or invocation digest")
    route = target.removeprefix("tools/")
    if route.startswith("integrations/"):
        identity = route.removeprefix("integrations/")
        identifier(identity)
        transport = scope["model"]
        require(transport in {"external-mcp-v1", "external-plugin-v1"}, "Unsupported integration route")
        tool = {"kind": transport.split("-")[1] + "-tool", "transport": transport}
    else:
        tool = _catalog(route)
    require(scope["plan"] == "localtool-" + binding[:40]
            and scope["worker"] == "bundled-tool-worker" and scope["effect"] == "execute"
            and scope["tool"] == tool["kind"] and scope["provider"] == "local-tool"
            and scope["model"] == tool["transport"], "Bundled tool scope differs from its reviewed route")
    if estimate is not None:
        require(estimate == ESTIMATE, "Bundled tool estimate differs from its approved runtime limits")



def _unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Duplicate tool response key")
    return result


class _Pipe:
    """Strict deadline and byte limits for newline-framed UTF-8."""

    def __init__(self, process, timeout):
        self.process = process
        self.deadline = monotonic() + timeout
        self.pending = bytearray()

    def remaining(self):
        value = self.deadline - monotonic()
        require(value > 0, "Tool exceeded its time limit")
        return value

    def send(self, message):
        packet = json.dumps(message, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()
        require(len(packet) < 8192, "Tool input frame exceeds its limit")
        descriptor = self.process.stdin.fileno()
        os.set_blocking(descriptor, False)
        pending = memoryview(packet + b"\n")
        with DefaultSelector() as selector:
            selector.register(descriptor, EVENT_WRITE)
            while pending:
                require(selector.select(self.remaining()), "Tool input timed out")
                try:
                    written = os.write(descriptor, pending)
                except BlockingIOError:
                    continue
                require(written > 0, "Tool input ended")
                pending = pending[written:]

    def recv(self):
        descriptor = self.process.stdout.fileno()
        with DefaultSelector() as selector:
            selector.register(descriptor, EVENT_READ)
            while (end := self.pending.find(b"\n")) < 0:
                require(selector.select(self.remaining()), "Tool response timed out")
                block = os.read(descriptor, 4096)
                require(block, "Tool response ended before a complete frame")
                self.pending.extend(block)
                require(len(self.pending) <= 8192, "Tool response exceeds its byte limit")
        line = bytes(self.pending[:end])
        del self.pending[:end + 1]
        response = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_object)
        require(isinstance(response, dict), "Invalid tool response frame")
        return response

    def rpc(self, identity, method, parameters):
        self.send({"jsonrpc": "2.0", "id": identity, "method": method, "params": parameters})
        response = self.recv()
        require(set(response) == {"jsonrpc", "id", "result"} and response["jsonrpc"] == "2.0"
                and type(response["id"]) is int and response["id"] == identity
                and isinstance(response["result"], dict), "MCP response does not match the outstanding call")
        return response["result"]

    def finish(self):
        self.process.stdin.close()
        require(self.process.wait(timeout=self.remaining()) == 0 and not self.pending,
                "Unexpected tool process output")
        descriptor = self.process.stdout.fileno()
        os.set_blocking(descriptor, False)
        try:
            additional = os.read(descriptor, 1)
        except BlockingIOError:
            raise ValueError("Tool subprocess left an output stream open") from None
        require(not additional, "Unexpected tool process output")


def _metrics(arguments):
    text = arguments["text"]
    return {"characters": len(text), "words": len(text.split()), "lines": len(text.splitlines())}


def _inventory(arguments):
    states = arguments["states"]
    return {**{state: states.count(state) for state in STATES}, "total": len(states)}


def _call_mcp(pipe, arguments):
    server = pipe.rpc(1, "initialize", {
        "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "project-os", "version": "1.0.0"},
    })
    require(server.get("protocolVersion") == PROTOCOL and server.get("capabilities") == {"tools": {}}
            and server.get("serverInfo", {}).get("name") == "project-os-inventory", "Unexpected MCP negotiation")
    pipe.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    listed = pipe.rpc(2, "tools/list", {})
    require(listed == {"tools": [MCP_TOOL]}, "MCP tool schema differs from its approved descriptor")
    outcome = pipe.rpc(3, "tools/call", {"name": MCP_NAME, "arguments": arguments})
    require(set(outcome) == {"structuredContent", "isError", "content"} and outcome["isError"] is False,
            "MCP tool did not return structured success")
    content = outcome["content"]
    require(isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
            and set(content[0]) == {"type", "text"} and content[0]["type"] == "text"
            and isinstance(content[0]["text"], str)
            and json.loads(content[0]["text"], object_pairs_hook=_unique_object) == outcome["structuredContent"],
            "MCP text and structured result differ")
    return outcome["structuredContent"]


def _invoke(journal, tool_id, arguments, pinned):
    kind = _catalog(tool_id)["kind"]
    with TemporaryDirectory(prefix="bundled-tool-", dir=journal.path) as directory:
        staged = Path(directory) / "server.py"
        staged.write_bytes(pinned)
        staged.chmod(0o400)
        mode = "mcp" if kind == "mcp-tool" else "plugin"
        process = subprocess.Popen([sys.executable, "-I", "-S", "-B", str(staged), mode],
                                   cwd=directory, env={"LC_ALL": "C"}, start_new_session=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        with process:
            try:
                pipe = _Pipe(process, ESTIMATE["wall_seconds"])
                if mode == "mcp":
                    result = _call_mcp(pipe, arguments)
                    expected = _inventory(arguments)
                else:
                    pipe.send(arguments)
                    result = pipe.recv()
                    expected = _metrics(arguments)
                require(isinstance(result, dict) and result.keys() == expected.keys()
                        and all(type(value) is int for value in result.values()) and result == expected,
                        "Bundled result does not match its verified computation")
                pipe.finish()
            finally:
                if process.poll() is None:
                    process.kill()
        return result


def _source(root, tool_id):
    identifier(tool_id)
    if tool_id in CATALOG:
        return None, _server_bytes()
    from .integrations import pinned

    require(external_platform() != "unavailable", "No verified isolation backend for third-party integrations")
    _project_id, record, content = pinned(root, tool_id)
    return record, content


@contextmanager
def _staged_external(journal, pinned):
    from workstreams.OS03 import integration_sandbox

    folder = safe_path(journal.path / "integration-workers")
    folder.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix="guard-", dir=folder) as directory:
        base = Path(directory).resolve()
        stage = base / "sandbox"
        stage.mkdir(mode=0o700)
        outside = base / "guard-sentinel"
        outside.write_bytes(b"isolated fixture marker")
        integration_sandbox.preflight(stage, outside)
        source = stage / "tool.py"
        source.write_bytes(pinned)
        source.chmod(0o400)
        yield stage, integration_sandbox.command(stage, source)


def _external_mcp(pipe, tool, arguments):
    server = pipe.rpc(1, "initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                      "clientInfo": {"name": "project-os", "version": "1.7"}})
    require(server.get("protocolVersion") == PROTOCOL and isinstance(server.get("capabilities"), dict)
            and isinstance(server["capabilities"].get("tools"), dict), "External MCP negotiation differs")
    pipe.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    listing = pipe.rpc(2, "tools/list", {})
    rows = listing.get("tools")
    require(isinstance(rows, list) and 1 <= len(rows) <= 32 and not listing.get("nextCursor"),
            "External MCP tool listing is unavailable")
    matches = [item for item in rows if isinstance(item, dict) and item.get("name") == tool["name"]]
    require(len(matches) == 1 and matches[0].get("inputSchema") == tool["input_schema"]
            and matches[0].get("outputSchema") == tool["output_schema"], "External MCP tool schema drifted")
    response = pipe.rpc(3, "tools/call", {"name": tool["name"], "arguments": arguments})
    require(response.get("isError", False) is False and "structuredContent" in response,
            "External MCP tool did not return structured success")
    return response["structuredContent"]


def _invoke_external(stage, command, row, arguments):
    from workstreams.OS03.integration_contract import public_result, verify

    spec = row["manifest"]
    tool = spec["tool"]
    with subprocess.Popen(command, cwd=stage, env={"LC_ALL": "C"}, start_new_session=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            pipe = _Pipe(process, ESTIMATE["wall_seconds"])
            if spec["kind"] == "mcp":
                result = _external_mcp(pipe, tool, arguments)
            else:
                pipe.send({"tool": tool["name"], "arguments": arguments})
                result = pipe.recv()
            verify(result, tool["output_schema"])
            pipe.finish()
        finally:
            if process.poll() is None:
                process.kill()
    return public_result(result, tool["output_schema"]), _digest(result)



def _receipt_path(journal, run_id):
    identifier(run_id)
    return safe_path(safe_path(journal.path / "tool-receipts") / (run_id + ".json"))


def _receipt(journal, preview, payload, **fields):
    receipt = {**{name: preview[name] for name in ("project", "tool_id", "implementation_sha256",
               "schema_sha256", "arguments_sha256", "server_tool", "transport")},
               "schema_version": 1, "run_id": payload["run_id"], "grant_id": payload["grant_id"], **fields}
    if "integration_generation" in preview:
        receipt["integration_generation"] = preview["integration_generation"]
        receipt["manifest_sha256"] = preview["manifest_sha256"]
    path = _receipt_path(journal, payload["run_id"])
    path.parent.mkdir(mode=0o700, exist_ok=True)
    replace(path, receipt)
    return receipt


def _execute(journal, payload):
    _fields(payload, "tool_id", "arguments", "grant_id", "run_id")
    identifier(payload["grant_id"])
    identifier(payload["run_id"])
    external, pinned = _source(journal.store.root, payload["tool_id"])
    preview = _preview(journal, payload["tool_id"], payload["arguments"], external)
    root, run_id = journal.store.root, payload["run_id"]
    grant = next((item for item in governance.handle(root, "governance.inbox", {})["approvals"]
                  if item["id"] == payload["grant_id"]), None)
    require(grant is not None and grant["status"] == "approved" and grant["max_runs"] == 1
            and grant["scope"] == preview["scope"] and grant["estimate"] == preview["estimate"],
            "Bundled tool requires its exact approved single-use grant")
    journal.prepare()
    if external is None:
        return _dispatch(journal, payload, preview, lambda: _invoke(
            journal, payload["tool_id"], payload["arguments"], pinned))
    with _staged_external(journal, pinned) as (stage, command):
        def run_external():
            current, source = _source(root, payload["tool_id"])
            require(current == external and source == pinned, "External integration changed before dispatch")
            return _invoke_external(stage, command, external, payload["arguments"])

        return _dispatch(journal, payload, preview, run_external, external=True)


def _dispatch(journal, payload, preview, invoke, *, external=False):
    root, run_id = journal.store.root, payload["run_id"]
    reservation = governance.reserve(root, grant_id=payload["grant_id"], run_id=run_id,
                                     scope=preview["scope"], estimate=preview["estimate"])
    require(reservation["new"], "Tool run was already reserved")
    zero = dict.fromkeys(ESTIMATE, 0)
    try:
        require(governance.check_dispatch(root, run_id)["new"], "Tool dispatch is unavailable")
    except (OSError, ValueError):
        governance.settle(root, run_id, zero, outcome="cancelled")
        raise

    clock = monotonic()
    try:
        outcome = invoke()
        result, observed_digest = outcome if external else (outcome, _digest(outcome))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        governance.mark_uncertain(root, run_id)
        _receipt(journal, preview, payload, status="uncertain")
        raise OSError("Tool outcome is held for reconciliation") from None
    result_digest = _digest(result)
    governance.settle(root, run_id, {**zero, "wall_seconds": max(1, int(monotonic() - clock + .999))},
                      outcome="completed", evidence_sha256=observed_digest)
    evidence = {"observed_result_sha256": observed_digest} if external else {}
    return _receipt(journal, preview, payload, status="completed", verified_at=utc_now(),
                    result_sha256=result_digest, result=result, **evidence)

def handle(root, action, payload):
    journal = ServiceJournal(root)
    if action == "tools.list":
        _fields(payload)
        from .capabilities import inventory

        project = _project(journal)
        observed = inventory(root)["providers"]
        try:
            _server_bytes()
            available = True
        except (OSError, ValueError):
            available = False
        unavailable = ("unsupported_platform" if not _runtime_supported()
                       else None if available else "implementation_unverified")
        return {"project": project,
                "bundled": [{"id": identity, **tool, "tier": "bundled_verified" if available else "bundled_unverified", "available": available,
                             "execution": "single_use_approval_required",
                             "unavailable_reason": unavailable} for identity, tool in CATALOG.items()],
                "discovered": [{"provider": provider, "id": item["id"], "kind": item["kind"],
                                "tier": item["evidence"], "execution": "unavailable",
                                "authentication": item.get("auth", "unknown"),
                                **({"server": item["server"]} if "server" in item else {})}
                               for provider, data in observed.items() for item in data["items"]
                               if item["kind"] in {"plugin", "mcp", "mcp_tool"}]}
    if action == "tools.preview":
        _fields(payload, "tool_id", "arguments")
        external, _pinned = _source(journal.store.root, payload["tool_id"])
        return _preview(journal, payload["tool_id"], payload["arguments"], external)
    if action == "tools.execute":
        return _execute(journal, payload)
    if action == "tools.status":
        _fields(payload, "run_id")
        project = _project(journal)
        receipt = read(_receipt_path(journal, payload["run_id"]), None)
        if receipt is None:
            return {"status": "unrecorded", "run_id": payload["run_id"]}
        require(receipt["run_id"] == payload["run_id"] and receipt["project"] == project
                and (receipt["status"] != "completed" or _digest(receipt["result"]) == receipt["result_sha256"]),
                "Tool receipt differs from its project or outcome")
        return receipt
    if action == "tools.revoke":
        _fields(payload, "id")
        identifier(payload["id"])
        grant = next((item for item in governance.handle(root, "governance.inbox", {})["approvals"]
                      if item["id"] == payload["id"]), None)
        require(grant is not None and grant["scope"]["provider"] == "local-tool"
                and grant["scope"]["tool"] in {"mcp-tool", "plugin-tool"}, "Unknown bundled tool grant")
        return governance.handle(root, "governance.revoke", payload)
    raise ValueError("Unknown bundled tool command")
