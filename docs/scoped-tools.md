# Run a pinned MCP or plugin tool

Project OS can execute two bundled local operations. `inventory-counts` calls one MCP tool over a short-lived stdio server. `text-metrics` runs one bundled plugin operation. Both compute a small summary from supplied data and return verified counts. Neither route requires a model or account. The bundled runtime is available on macOS and Linux. Windows reports it as unavailable before a grant can be consumed.

The MCP client negotiates the pinned protocol, checks the tool descriptor, and issues exactly one `tools/call`. The bundled server uses the standard UTF-8 JSON-RPC stdio framing. [MCP transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

## Offline walkthrough

Run this from the toolkit checkout on macOS or Linux. It creates a disposable workspace, requests one grant, approves it, and calls the actual bundled MCP subprocess.

```sh
python3 -B - <<'PY'
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

with TemporaryDirectory(prefix="project-os-tool-demo-") as workspace:
    toolkit = Path.cwd() / "project-os"
    cli = [sys.executable, "-B", str(toolkit), "--root", workspace]
    subprocess.run([*cli, "init", "tool-demo"], check=True, stdout=subprocess.DEVNULL)

    def command(action, request_id, **payload):
        reply = subprocess.run(
            [*cli, "command"], input=json.dumps({"action": action, "request_id": request_id, "payload": payload}),
            text=True, capture_output=True,
        )
        value = json.loads(reply.stdout)
        if not value["ok"]:
            raise RuntimeError(value["error"])
        return value["result"]

    command("governance.policy", "demo-policy", mode="approved", tools=["mcp-tool"], max_dispatches=1,
            limits={"cost_microusd": 0, "tokens": 0, "wall_seconds": 5, "slots": 1})
    arguments = {"states": ["open", "open", "ready"]}
    preview = command("tools.preview", "demo-preview", tool_id="inventory-counts", arguments=arguments)
    grant = command("governance.request", "demo-request", id="demo-mcp", scope=preview["scope"],
                    estimate=preview["estimate"], max_runs=preview["max_runs"])
    expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
    command("governance.approve", "demo-approve", id=grant["id"], fingerprint=grant["fingerprint"],
            expires=expires)
    result = command("tools.execute", "demo-execute", run_id="demo-run", grant_id=grant["id"],
                     tool_id="inventory-counts", arguments=arguments)
    assert result["result"] == {"open": 2, "ready": 1, "closed": 0, "total": 3}
    print(json.dumps(result["result"], sort_keys=True))
PY
```

To use `text-metrics`, set the policy tool to `plugin-tool`, select `text-metrics`, and pass `{"text":"One two\nThree"}`. Expect 13 characters, three words, and two lines. Use `tools.status` with the run ID to inspect the receipt. Use `tools.revoke` or `governance.revoke` with the grant ID to prevent future dispatches. An already-started subprocess is bounded by its execution deadline. An uncertain run retains its reservation for reconciliation.

## Trust and scope

- **Bundled and verified** means the tool's code bytes match the reviewed hash in the installed toolkit. A preview includes the implementation, schema, and canonical argument digests. The approval binds these to the exact workspace, tool, and route, with expiry and one execution.
- **Workspace declared**, **workspace present**, **user present**, and **host reported** describe discovery evidence. Those entries have no executable route in this runtime. Host authentication metadata does not confer Project OS authority. [Integration discovery](capability-discovery.md)
- The worker runs the copied, pinned source in a fresh private directory with a minimal environment, isolated Python import settings, and bounded input, output and runtime. The reviewed code implements only pure computations over stdin. Python audit checks block its external resource paths. This boundary is for bundled reviewed code. Arbitrary third-party plugins, discovered MCP commands, ambient provider tools, and remote MCP transports require separate isolation and credential designs.
- Tool receipts store digests and verified numeric results. They omit raw arguments and subprocess output. The live command transports carry arguments locally. Keep these operations scoped to the workspace and data the operator intends to process. A receipt can support reviewed memory or planning evidence without supplying credentials or granting tool use to a model.
