# Everyday work from your coding agent

Stay in the conversation already open for your project. Use the dashboard for decisions, evidence, and views you want to inspect directly. Start with the `workspace` and `install_dir` from setup so the agent uses the correct project and local launcher.

| Job | What to ask the agent | What to expect |
| --- | --- | --- |
| Resume after a break | “Resume this Orbit workspace. Tell me what's ready, what's blocked, and the one decision I should make next.” | Current task and workflow IDs, latest evidence, and any gate still pending. |
| Plan a bounded change | “Propose the smallest change to fix [problem]. Limit edits to [scope]. Name the test and wait for review.” | A proposed scope and acceptance check. |
| Review a decision | “Show the pending approval for [item]. What worker, model, files, output, and limits would I authorize?” | The exact revision and scope, plus the local review link if available. |
| Check a result | “Show the verification for [artifact]. If it failed, explain the check and propose a bounded repair.” | The observed test result, evidence path or receipt, and the need for any renewed approval. |
| Hand off | “Write a handoff for [item] with its workspace ID, verified evidence, and next authorized action.” | A short note with exact IDs or paths another agent can reopen. |
| Find work later | “Pin [item]” or “Snooze [item] until [date and time].” | Organization in the current workspace. Execution authority stays with the reviewed action. |

## Read status from the installed CLI

From a POSIX shell, set `orbit_cli` and `workspace` to the paths from setup. These are workspace reads. If you use a checkout, use `./orbit`. In Windows PowerShell call the full launcher path with `python`.

```sh
python3 "$orbit_cli" --root "$workspace" resume
python3 "$orbit_cli" --root "$workspace" monitor
printf '%s\n' '{"action":"workspace.list","request_id":"attention-example","payload":{"filter":"attention"}}' \
  | python3 "$orbit_cli" --root "$workspace" command
```

Open **Workspace** for the cross-item view, **Tasks** for status and evidence, and **Orchestrator** for the current workflow plan. The installed dashboard reports the project in its header. Check it after switching projects, especially when two have similarly named tasks. A reported active provider session may have no verified task result yet. Use the result or evidence view to confirm delivery.

## Handoff and links

For any link the agent provides, verify that it opens the expected local dashboard project and item. Use item links to inspect work and approval links to review the exact request. Opening a link gives you a place to inspect the record. Use the separate approval control to authorize it. Read the actual scope, worker, budget and expiry before deciding.

See [ask the CLI for a task, approval, or result link](dashboard-links.md) for copyable commands, supported IDs, and the already-running dashboard option.

If the link is stale or the dashboard has stopped, reopen the same workspace and ask the agent to locate the exact item ID or regenerate the link. If an approval has changed, inspect the current revision before authorizing anything. Share a workspace ID, item ID, and short evidence summary when the recipient uses a different machine. A loopback URL only works against that machine's own dashboard. Keep personal files, tokens, and provider transcripts out of handoffs.

> Resume [workspace ID] at [item ID or supported local link]. Check [verification or evidence path]. Continue within [scope] and ask before crossing [approval boundary].

If work is currently running, use the scope and lifecycle controls shown for that item. After an uncertain interruption, locate its receipt and verify whether the action took effect before sending another run. See [recovery and operations](operations.md#approve-work-and-recover-safely).
