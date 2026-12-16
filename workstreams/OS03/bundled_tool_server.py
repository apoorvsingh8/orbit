"""Reviewed local compute only. Invoked by tools_runtime from pinned bytes."""

import json
import resource
import sys


PROTOCOL = "2025-11-25"
MCP_NAME = "inventory_counts"
STATES = ("ready", "open", "closed")
MCP_INPUT = {
    "type": "object",
    "properties": {"states": {"type": "array", "minItems": 1, "maxItems": 64,
                              "items": {"type": "string", "enum": list(STATES)}}},
    "required": ["states"],
    "additionalProperties": False,
}
MCP_OUTPUT = {
    "type": "object",
    "properties": {key: {"type": "integer", "minimum": 0} for key in (*STATES, "total")},
    "required": [*STATES, "total"],
    "additionalProperties": False,
}
MCP_TOOL = {
    "name": MCP_NAME,
    "description": "Count supplied inventory status labels.",
    "inputSchema": MCP_INPUT,
    "outputSchema": MCP_OUTPUT,
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}


def read_message():
    line = sys.stdin.buffer.readline(8193)
    if not line:
        return None
    if len(line) > 8192 or not line.endswith(b"\n"):
        raise ValueError("Invalid frame")
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ValueError("Invalid frame")
    return value


def send(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def response(identity, value):
    send({"jsonrpc": "2.0", "id": identity, "result": value})


def mcp():
    initial = read_message()
    if initial is None or initial.get("method") != "initialize" or initial.get("jsonrpc") != "2.0":
        raise ValueError("MCP initialization required")
    if initial.get("params", {}).get("protocolVersion") != PROTOCOL:
        raise ValueError("Unsupported protocol")
    response(initial["id"], {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                             "serverInfo": {"name": "project-os-inventory", "version": "1.0.0"}})
    notification = read_message()
    if notification != {"jsonrpc": "2.0", "method": "notifications/initialized"}:
        raise ValueError("MCP initialization incomplete")
    inquiry = read_message()
    if inquiry is None or inquiry.get("method") != "tools/list" or inquiry.get("jsonrpc") != "2.0":
        raise ValueError("Expected tool inventory request")
    response(inquiry["id"], {"tools": [MCP_TOOL]})
    call = read_message()
    if call is None or call.get("method") != "tools/call" or call.get("jsonrpc") != "2.0":
        raise ValueError("Expected a single tool call")
    if call["params"]["name"] != MCP_NAME:
        raise ValueError("Unknown tool")
    arguments = call["params"]["arguments"]
    states = arguments.get("states")
    if (set(arguments) != {"states"} or not isinstance(states, list)
            or not 1 <= len(states) <= 64 or any(state not in STATES for state in states)):
        raise ValueError("Invalid inventory states")
    counts = {state: states.count(state) for state in STATES}
    counts["total"] = len(states)
    response(call["id"], {"content": [{"type": "text", "text": json.dumps(counts, sort_keys=True)}],
                          "structuredContent": counts, "isError": False})


def plugin():
    packet = read_message()
    if not isinstance(packet, dict) or set(packet) != {"text"}:
        raise ValueError("Invalid text metrics arguments")
    text = packet["text"]
    if not isinstance(text, str) or not 1 <= len(text.encode("utf-8")) <= 2048:
        raise ValueError("Invalid text metrics input")
    send({"characters": len(text), "words": len(text.split()), "lines": len(text.splitlines())})


def _no_external_resources(event, _args):
    if event == "open" or event.startswith(("socket.", "subprocess.", "os.", "ctypes.")):
        raise PermissionError("Tool processes only supplied data")


def main():
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    sys.addaudithook(_no_external_resources)
    if sys.argv[1:] == ["mcp"]:
        mcp()
    elif sys.argv[1:] == ["plugin"]:
        plugin()
    else:
        raise ValueError("Unsupported bundled mode")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TypeError, ValueError):
        raise SystemExit(2) from None
