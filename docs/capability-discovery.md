# Discover user integrations

Project OS shows workspace integration declarations by default. Each project can separately opt in to local user discovery and host metadata imports for Codex and Claude Code. Use the local command interface with an initialized workspace.

## Inventory local skills and plugins

Set `WORKSPACE` to the project folder and run these commands from the Project OS checkout. Use `claude` in both requests to inventory Claude Code.

```sh
./project-os --root "$WORKSPACE" command <<'JSON'
{"action":"capabilities.configure","request_id":"discover-user-codex-1","payload":{"source":"user","provider":"codex","enabled":true}}
JSON
./project-os --root "$WORKSPACE" command <<'JSON'
{"action":"capabilities.refresh","request_id":"refresh-user-codex-1","payload":{"provider":"codex"}}
JSON
./project-os --root "$WORKSPACE" command <<'JSON'
{"action":"capabilities.list","request_id":"list-capabilities","payload":{}}
JSON
```

Use a fresh request ID for each change or refresh. The scan uses the home directory of the process handling the request. Codex discovery checks `~/.agents/skills`, `~/.codex/skills` and `~/.codex/plugins/cache`. Claude Code discovery checks `~/.claude/skills` and `~/.claude/plugins/cache`. These default layouts support regular local manifests and bundled skills in recognized cached plugin packages. A cached package can remain after a plugin is disabled or removed. An inventory entry records file presence only. Custom install roots and symlink targets are outside the scan. The scan reads directory names and manifest file types. [Codex skills](https://learn.chatgpt.com/docs/build-skills) [Codex plugin cache](https://developers.openai.com/plugins/build/plugins) [Claude Code skills](https://code.claude.com/docs/en/skills) [Claude Code plugins](https://code.claude.com/docs/en/plugins/install)

A user snapshot stays fresh for 24 hours. Refresh after changing installations. Expired entries disappear from the inventory. Set `enabled` to `false` for that source and provider to clear the saved snapshot.

## Import app and MCP metadata from a host

Enable the `host` source for the provider using `capabilities.configure`. Copy `discovery.project_id` from `capabilities.list`. Prepare a small list of app IDs, MCP server IDs and MCP tool IDs observed for that project in a host you trust. For example, an authorized Codex App Server client can inspect installed-app metadata or MCP status for an in-scope context. Project OS reads the projected JSON you submit. [Codex App Server](https://learn.chatgpt.com/docs/app-server)

Send a `capabilities.import` command with a new request ID and this payload shape. Replace the example project ID and timestamp with the target ID and actual UTC observation time.

```json
{
  "project_id": "example-project",
  "provider": "codex",
  "observed_at": "2026-12-15T18:00:00Z",
  "items": [
    {"kind": "app", "id": "example-app", "auth": "unknown"},
    {"kind": "mcp", "id": "example-server", "auth": "authenticated"},
    {"kind": "mcp_tool", "id": "search", "server": "example-server"}
  ]
}
```

Use `authenticated`, `unauthenticated`, `not_required`, or `unknown` for each app or server. Use `unknown` if the source only supplies installation, reachability, or enabled status. A tool inherits the reported authentication state of its listed server. Provide only the fields shown in the example. Each import accepts up to 200 items and replaces the prior snapshot for that provider. An empty list clears the reported items. Observations expire 15 minutes after their timestamp. Import again with a new observation to refresh them, or disable `host` to erase the saved snapshot.

The Capabilities view labels these observations `host_reported`. The operator or importer supplies this evidence. Every entry retains `execution: unapproved`, and the provider worker’s existing grant and tool restrictions apply. Snapshots live in the selected project's private service runtime. The local workspace operator can see the reported IDs and authentication states.
