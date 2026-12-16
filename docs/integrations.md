# Register and run a reviewed local integration

Project OS inventories declared, installed, and host-reported integrations. These evidence tiers help you find candidates. A catalog listing, authenticated host session, or installed plugin does not authorize Project OS to run it. The executable path below supports one locally staged Python MCP stdio tool or JSON plugin operation at a time. Markdown skills are available as pinned guidance. [Discovery and evidence tiers](capability-discovery.md)

## Find a candidate and check its fit

Use the [commands/v1 envelope](v17-contract.md). Run commands through the checkout launcher or the workspace's local command console.

| Action | Payload | Result |
| --- | --- | --- |
| `integrations.list` | `{}` | Project registrations and discovery-only records. |
| `integrations.catalog` | `{}` | Curated local integration recipes and links to browse vendor catalogs. |
| `integrations.recommend` | `{"id":"local-mcp-stdio"}` | Staging and review steps for that recipe. Other IDs are `local-json-plugin` and `local-markdown-skill`. |
| `integrations.select` | `{"task_id":"report","provider":"claude","capabilities":["reporting"]}` | Best matching pinned integration and ranked alternatives. Existing task capabilities also apply. Selection does not grant execution. |

Use the external catalogs to identify the publisher, review the package, and choose a version. Project OS leaves installation under operator control. It does not fetch a remote package, execute its install script, enable ambient provider tools, or inherit configured connector credentials. Many marketplace entries depend on a remote service or external runtime. Those stay discovery-only. [MCP Registry](https://modelcontextprotocol.io/registry/about) · [Codex plugins](https://learn.chatgpt.com/docs/plugins) · [Claude Code plugins](https://code.claude.com/docs/en/plugins/install)

## Stage and pin exact source

Place reviewed UTF-8 source under `integrations/<id>/` in the selected workspace. Use one `.py` entrypoint for MCP or a plugin, or one `.md` file for a skill. Compare its SHA-256 with the copy you reviewed. Use `integrations.register` with a `manifest` object containing:

- `id`, `kind` (`mcp`, `plugin`, or `skill`), canonical workspace-relative `path` and lowercase `sha256`.
- `capabilities` such as `["reporting"]` and `providers` such as `["codex","claude","lmstudio"]`. Supported selector groups also include `ollama` and `manual`.
- For MCP or plugin, `tool` with its single approved `name`, `input_schema`, and `output_schema`. Use closed objects, bounded arrays and strings, bounded integers, boolean fields, and optional string enums. Name all required properties and set `additionalProperties` to false. An optional `source` is a short publisher or release label.

Use `integrations.validate {"id":"example"}` to check the current pin without running it. Source changes make the registration unavailable. To update, review the new source, revoke the old registration, and register the new bytes and contract. Re-registering advances the generation. Previous grants cannot authorize it.

## Approve one invocation

1. Call `integrations.preview` with `tool_id` and `arguments`. Review the workspace, source, manifest, schemas, generation, argument digest, effect, and resource limits.
2. Set a governance policy that permits the exact tool kind (`mcp-tool` or `plugin-tool`) and the preview's resource estimate. Call `integrations.request` with a fresh grant `id`, the same `tool_id`, and the same `arguments`.
3. Review the grant separately. Call `integrations.approve` with its `id`, exact `fingerprint`, and future UTC `expires`.
4. Call `integrations.execute` with the same `tool_id` and `arguments`, the approved `grant_id`, and a unique `run_id`. The grant can dispatch once. Check `integrations.receipt {"run_id":"example-run"}` for outcome and evidence.
5. Revoke a registration with `integrations.revoke {"id":"example"}` or revoke one grant with `tools.revoke {"id":"example-grant"}`. An uncertain outcome stays held. Revocation prevents future starts; an already started process has a bounded deadline.

The MCP worker negotiates the pinned protocol, reads the tool list, matches the exact named tool and its input/output schemas, and sends one call. A plugin receives a single newline-framed JSON object with the pinned `tool` name and `arguments`. It must return a single newline-framed JSON object matching the approved output schema. Project OS stores result digests and a schema-checked projection. Arbitrary result strings are represented by digest and character count. Use synthetic or explicitly approved inputs. [MCP tools protocol](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

## Platform and isolation

Execution requires the native isolation probe to pass before the grant is consumed. macOS uses a default-deny process sandbox. Linux requires a suitable unprivileged system-Python and bubblewrap configuration. Windows can browse the catalog and shows external execution as unavailable. A restricted parent on any platform may prevent native isolation and leave execution unavailable.

The subprocess gets its pinned source, the approved data and a minimal environment. It can read the Python runtime inside its isolation boundary. It cannot read the operator's workspace, change files there, or use the host network. CPU, wall time, request and response sizes are bounded. The public contract accepts no executable overrides, URLs, install commands, credentials, or paths outside the integration's staged directory. The guard is for this narrow local contract. Remote MCP, general provider plugins, app connectors and shell hooks require separate authority and isolation.

A checked Markdown skill can supply reviewed guidance through an authorized controller. Selection alone does not load it into a model or grant capabilities. The existing bundled tools continue to work through [scoped tools](scoped-tools.md).

## Verify with disposable fixtures

The test suite has its own independently authored MCP server and plugin. Run its metadata and denial cases without a native guard:

```sh
python3 -B -m unittest discover -s workstreams/OS03 -p test_integrations.py -v
```

To also exercise the real local subprocess boundary on a supported disposable host, run:

```sh
PROJECT_OS_TEST_EXTERNAL_TOOLS=1 python3 -B -m unittest discover -s workstreams/OS03 -p test_integrations.py -v
```

The opt-in tests verify a public CLI MCP call, exact grant replay prevention, plugin redaction, denied workspace reads and writes, and an MCP tool descriptor mismatch. They use no model, paid API or installed assistant.
