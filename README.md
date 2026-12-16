# Project OS

Project OS is a local control plane for multi-step AI projects. It records task dependencies, worker assignments, approvals, and artifact evidence in a workspace you control. A CLI and a loopback dashboard show what is ready, what is blocked, what ran, and which outputs passed their checks.

Use it when a project needs to survive a restart, pass between workers, or show exactly which inputs and approvals led to an artifact. The workspace keeps append-only JSON event records for task and queue history. SQLite supports local coordination and provides a rebuildable projection.

## What you can do

| Workflow | What Project OS records and enforces |
| --- | --- |
| Coordinate tasks | Dependency order, worker capabilities and write scope, one active claim per worker, heartbeats, and artifact digests. |
| Review or automate work | Exact request or plan approvals, expiry, workspace budgets, dispatch receipts, and explicit reconciliation of uncertain runs. |
| Run a mission | Combine a plain-text instruction with a named policy, review the resulting deliverable graph, and approve the exact plan digest. Approved execution can verify and publish artifacts at exact workspace-relative paths and repair a confirmed failure within the approved limit. |
| Follow work across agents | Open the unified workspace to follow workflow conversations, worker sessions, tasks, and attention items. Use approved continuity policies to hand a managed task to another eligible subscription when verified quota blocks its primary route. |
| Inspect multiple workspaces | Enroll projects explicitly and switch among them in the local dashboard. Tasks, queues, telemetry and budgets remain scoped to their workspace. |
| Record a local release | Bind an independent acceptance decision to a Git commit, tree, and the artifact digests that commit contains. |

## Get started

Give your coding agent the unopened Project OS ZIP and paste:

> Set up Project OS from this ZIP for my project.

If your agent cannot access ZIP files, extract the archive and open the extracted folder in the agent.

The agent will ask where your project lives, which coding tools you use, and which worker you prefer if you have one. Setup installs the toolkit separately from your workspace and opens a local Web UI. Installation needs Python 3.10 or newer on macOS or Linux. You can use the dashboard without a model account.

For terminal setup, run the following from the extracted folder with the path to your project.

```sh
python3 setup.py --workspace "/absolute/project folder" --plans none
```

[Start here](START-HERE.md) · [Install, reopen, and update](docs/onboarding.md) · [CLI quickstart](docs/quickstart.md)

## Run a project from the console

1. Open the URL shown by setup, select the workspace, and enter your goal. Review the proposed deliverables, dependencies, and acceptance checks. You can revise the proposal before approving its exact version.
2. Start with the offline fixture route to try the workflow without an account. For provider-backed work, select the exact registered worker and model, set an execution budget, and approve the requested job scopes. The command console keeps plan approval and execution authorization separate.
3. Run the approved work and verify its candidate. Open the artifact from the verified result. If a run stops after dispatch and its outcome is uncertain, inspect the run and its receipts before requesting another execution.

The browser, CLI, and coding agent use the same [versioned commands](docs/commands-v1.md). Saved setup preferences guide worker selection. Execution starts only after the relevant approvals and resource checks pass.

The [v1.7 command contract](docs/v17-contract.md) covers conversational workflows, provider sessions, workspace intelligence, repository proposals, independent checks, and portfolio controls. Use `project-os --root WORKSPACE console` for the current read model. Add `--project ID` to select an enrolled workspace. The installed browser console can reconnect to its event feed and refresh that same workspace view.

The [v1.8 workspace guide](docs/v18-workspace.md) covers the unified workspace catalog, subscription capacity, and approval-bound provider continuity. The dashboard shows the freshness and source of known quota data. The workspace and console read commands leave existing provider sessions and account settings alone.

## Runtime and provider availability

The Desktop sync view reports two signals with separate timestamps and freshness.

- **Persisted chat activity** uses the source-reported update time for registered thread IDs. Each accepted read has its own observation time. An unchanged source timestamp can have a fresh read. Failed and partial polls preserve the last accepted observations for missing threads, which age normally.
- **Desktop runtime observations** report observed state and attention from their recorded source. Stale samples and samples marked `notLoaded` stay visible outside the current attention count. Persisted update times and historical turn outcomes carry no live Desktop status.

The local Codex App Server activity reader is opt-in and requires a compatible installed Codex CLI and a supported runtime with appropriate local permissions. It reads metadata without inference. Unattended persisted activity and native Desktop status have separate release gates. Continuous observation depends on the configured source, supported host access, and fresh coverage of all registered threads.

The service defaults to monitor-only with zero execution budgets. Running a worker requires execute mode, a supported provider, an unexpired approval, and sufficient workspace resources. Setup and the quickstart leave provider configuration to the operator. Codex and supported local model routes remain available. The Claude Code route uses an existing first-party Claude Pro or Max login through the locally installed CLI.

## Documentation

- Use the [shared command console](docs/commands-v1.md) to draft a goal, review and approve the exact plan, authorize scoped jobs, and verify artifacts from the installed dashboard, CLI, or coding agent. The default mode proposes work and carries zero execution budget.
- See the [integration status](docs/roadmap-status.md) for tested workflows and outstanding gates.

- Start with the [quickstart](docs/quickstart.md).
- Read about durable state, claims, and evidence in [architecture](docs/architecture.md).
- Find service, recovery, and telemetry procedures in [operations](docs/operations.md).
- Run an individually approved bundled MCP or plugin tool with the [scoped tool commands](docs/scoped-tools.md).
- Set up a separate [read-only mobile monitor](docs/remote-monitor.md) on a private network.
- Configure policies, acceptance checks, and repairs in [missions](docs/missions.md).
- Set up the [Claude Code provider](docs/claude-code.md) and optional [workspace-local hook monitoring](docs/claude-monitoring.md).
- Browse small starting points in [examples](examples/).
- Run the offline suite from the checkout with `sh scripts/test-offline.sh`. See the [platform guide](workstreams/OS02/PORTABILITY.md) for the narrower Windows foreground workflow and the native test matrix.

Bundled material and its applicable terms are listed in [third-party notices](THIRD-PARTY-NOTICES.md).
