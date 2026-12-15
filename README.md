# Project OS

Project OS is a local control plane for multi-step AI projects. It records task dependencies, worker assignments, approvals, and artifact evidence in a workspace you control. A CLI and a loopback dashboard show what is ready, what is blocked, what ran, and which outputs passed their checks.

Use it when a project needs to survive a restart, pass between workers, or show exactly which inputs and approvals led to an artifact. The workspace keeps append-only JSON event records for task and queue history. SQLite supports local coordination and provides a rebuildable projection.

## What you can do

| Workflow | What Project OS records and enforces |
| --- | --- |
| Coordinate tasks | Dependency order, worker capabilities and write scope, one active claim per worker, heartbeats, and artifact digests. |
| Review or automate work | Exact request or plan approvals, expiry, workspace budgets, dispatch receipts, and explicit reconciliation of uncertain runs. |
| Run a mission | Combine a plain-text instruction with a named policy, review the resulting deliverable graph, and approve the exact plan digest. Approved execution can verify and publish artifacts at exact workspace-relative paths and repair a confirmed failure within the approved limit. |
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

## v0.5 development preview

The Desktop sync view reports two signals with separate timestamps and freshness.

- **Persisted chat activity** uses the source-reported update time for registered thread IDs. Each accepted read has its own observation time. An unchanged source timestamp can have a fresh read. Failed and partial polls preserve the last accepted observations for missing threads, which age normally.
- **Desktop runtime observations** report observed state and attention from their recorded source. Stale samples and samples marked `notLoaded` stay visible outside the current attention count. Persisted update times and historical turn outcomes carry no live Desktop status.

The local Codex App Server activity reader is opt-in and requires a compatible installed Codex CLI and a supported runtime with appropriate local permissions. It reads metadata without inference. The v0.5 unattended persisted-activity release gate and the separate native Desktop status gate remain open. Continuous observation depends on the configured source, supported host access, and fresh coverage of all registered threads.

The service defaults to monitor-only with zero execution budgets. Running a worker requires execute mode, a supported provider, an unexpired approval, and sufficient workspace resources. Setup and the quickstart leave provider configuration to the operator. Codex and supported local model routes remain available. The Claude Code route uses an existing first-party Claude Max login through the locally installed CLI.

## Documentation

- Start with the [quickstart](docs/quickstart.md).
- Read about durable state, claims, and evidence in [architecture](docs/architecture.md).
- Find service, recovery, and telemetry procedures in [operations](docs/operations.md).
- Configure policies, acceptance checks, and repairs in [missions](docs/missions.md).
- Set up the [Claude Code provider](docs/claude-code.md) and optional [workspace-local hook monitoring](docs/claude-monitoring.md).
- Browse small starting points in [examples](examples/).
- Run the offline suite with `sh scripts/test-offline.sh`. The [GitHub Actions example](docs/ci-example.yml) is an inactive reference configuration.

Bundled material and its applicable terms are listed in [third-party notices](THIRD-PARTY-NOTICES.md).
