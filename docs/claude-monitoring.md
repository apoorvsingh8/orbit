# Claude Code lifecycle monitoring

Project OS can record event-driven hints from a registered Claude Code CLI session. This is an opt-in observation path for a single workspace. It uses a Claude Code project-local command hook, and it runs no model calls or provider actions. Claude monitoring uses its own source. The existing Codex views remain available.

## Enable a workspace

1. Start with an initialized Project OS workspace and its canonical absolute path. Register the exact Claude session ID as a Project OS agent using `--provider claude`. Each session can have one unambiguous binding in the workspace. For a new Claude session, choose its UUID ahead of time and pass that same ID through Claude Code's documented `--session-id` flag when starting the authorized session. Monitoring will never create or resume the session itself. [Claude Code CLI options](https://code.claude.com/docs/en/cli-reference)
2. Review the example [local settings](../examples/claude-hooks/settings.local.json.example). Replace the three absolute-path placeholders with the trusted Project OS checkout, the Python 3.10+ executable, and the approved workspace. Preserve shell quoting if a path contains special characters. Merge only the intended entries into that workspace's `.claude/settings.local.json`, preserving any existing hooks. Keep the local settings file out of version control. The checkout example does not enable hooks by itself. [Claude Code hook settings](https://code.claude.com/docs/en/hooks)
3. Start a session in the approved workspace and inspect the read-only projection. The workspace root and its descendants are eligible, with symlink escapes rejected. Worktrees outside the approved root require their own Project OS setup and session registration.

```sh
./project-os --root "$WORKSPACE" agent register claude-work --provider claude --session-ref "$CLAUDE_SESSION_ID"

./project-os --root "$WORKSPACE" host-sync claude
```

Use the CLI from the trusted Project OS checkout. The read-only hook view is also available under `host_sync.claude` in the workspace dashboard. Remove the five Project OS command entries from that workspace's local Claude settings to disable collection. Previously observed signals will age to stale under the configured freshness threshold.

## Interpret signals

| Hook | Observed signal | What the event establishes |
| --- | --- | --- |
| `SessionStart` | `session_start_observed` | A session start hook ran, which can include resume and context compaction. |
| `UserPromptSubmit` | `prompt_submitted` | Claude Code reached the prompt submission hook. Another hook may still block it. |
| `Stop` | `stop_observed` | The response reached the stop hook. Another hook or later user input may continue work. |
| `SessionEnd` | `session_ended` | Claude Code delivered a session-end hook. A crash or forced stop may deliver no event. |
| `Notification` | `permission_prompt_observed` or `idle_prompt_observed` | Claude Code delivered the corresponding notification. Timing and availability depend on the host and interaction. |

The cache keeps the latest accepted signal by local receipt time. A fresh permission notification provides an attention hint that clears when replaced or expired. A delayed callback can arrive after its initiating action. Freshness describes when the hook was received. These hooks cannot prove current active or idle state, ongoing permission, task completion, or a live heartbeat. [Claude Code hook events and timing](https://code.claude.com/docs/en/hooks#hook-events)

## Data and scope

The hook command reads a bounded JSON payload from stdin. It validates the event and workspace scope and checks the session against the project's Claude provider registration. Prompt text, assistant text, tool inputs, transcript paths, and diagnostics are discarded. No payload field is executed or used as a destination. Cwd is used only for scope, and transcript paths are never opened. The hook exits without output or Claude decisions, including when input is rejected.

The workspace-local cache stores the project ID, registered session and agent IDs, the allowlisted signal, and a UTC receipt timestamp. A sender with local access and knowledge of an eligible session ID could forge a hint. These hints carry no authority to take action or approve, claim, or complete Project OS tasks. No global settings or credentials are involved in collecting hooks.

Run the synthetic component checks from the checkout root.

```sh
python3 -B -m unittest discover -s workstreams/OS05 -p 'test_claude_events.py' -v
```
