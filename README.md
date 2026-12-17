<img src="workstreams/OS01/dashboard/orbit.svg" alt="Orbit by Keel Labs" width="88">

# Orbit by Keel Labs

**Keep working in your coding agent.** Orbit brings tasks, approvals, and evidence into one local workspace. Start from the project you already have open in Codex or Claude Code. Open the dashboard when you need to review a decision, inspect a run, or verify an artifact.

[Get started](START-HERE.md) · [First ten minutes](docs/quickstart.md) · [Everyday work](docs/everyday-work.md) · [Dashboard map](docs/v18-workspace.md#dashboard-map) · [MIT License](LICENSE)

## What you can do

| Workflow | What Orbit gives you |
| --- | --- |
| **Plan and delegate** | Turn a goal into deliverables, dependencies, and acceptance checks. Assign workers with a defined scope and review the exact plan before execution. |
| **Follow the work** | See workflow conversations, worker sessions, tasks, and approvals in one workspace. Switch among projects discovered through the same installation or linked explicitly. |
| **Continue across providers** | Preapprove an exact alternate subscription route. Orbit can switch eligible managed work when fresh quota evidence shows the primary route is blocked. |
| **Verify delivery** | Review candidates and independent checks, then trace the result back to its inputs, approvals, and artifact hashes. |

The CLI, loopback dashboard, and agent skills work against the same local records. Append-only JSON records keep durable project history, and SQLite supports local coordination and rebuildable state views.

## Set up your workspace

Use a supplied Orbit ZIP or download the toolkit from the public repository. The bundled `START-HERE.md` gives the setup instructions for that copy. Paste this prompt into Codex, Claude Code, or your coding agent.

> Set up Orbit for the project I already have open. Use the Orbit ZIP I provide, or download the default-branch ZIP from https://github.com/apoorvsingh8/orbit. Read START-HERE.md. Ask for my project folder and coding tools if you need them. Preserve existing project files and Orbit setup. Show me one safe next step and how to open my workspace locally. Pause before editing project files, signing in, or running a managed worker.

If your agent needs an extracted folder, extract the ZIP separately from your project and share that folder. Setup keeps the toolkit separate from your workspace. The local dashboard and manual workflow work without a model account.

For terminal setup, run the following from the extracted folder with your project's path. Use Python 3.10 or newer. Windows uses the foreground dashboard through the command printed by setup.

```sh
python3 setup.py --workspace "/absolute/path/to/project" --plans none
```

[Setup and upgrades](docs/onboarding.md) · [Supported platforms](workstreams/OS02/PORTABILITY.md)

## Run a project

Try this in the conversation where you set up Orbit.

> Resume this project. Plan a milestone for the parser and its tests. Show dependencies, acceptance checks and the models that would handle the work. Wait before launching anything.

1. **Check the project.** Use the project selector in the dashboard header or ask for the project ID and root in chat. [Connected projects](docs/onboarding.md#one-dashboard-for-several-projects) keep separate permissions.
2. **Review the plan.** Use [project intake](docs/everyday-work.md#route-the-request) to identify the pathway, artifact, acceptance checks and decisions. Ask for a [backlog](docs/everyday-work.md#backlog-and-milestones) for a series of tasks or [Goals](docs/everyday-work.md#goals-from-chat) for a repository workflow. Planning a backlog starts no workers.
3. **Choose how work runs.** With an eligible interactive host, use [fresh, visible workstream chats](docs/everyday-work.md#start-a-visible-worker-from-chat). Use manual tracking on supported platforms. On a Mac, review [exact routes and limits](docs/onboarding.md#automatic-workers-from-chat) before authorizing managed workers. Applying a candidate to a checkout requires authority for that operation and scope.
4. **Check the outcome.** Open **Kanban** for dependencies, **Sessions** for worker types and models, **Inbox** for decisions and **Results** for outputs. A returned candidate still needs review. Verify the evidence before completing a task.

Try the [offline workflow](docs/first-workflow.md#try-a-full-offline-run) to practice without an account.

From a checkout, run `./orbit --root WORKSPACE console`. For an installed copy, set `install_dir` and `workspace` from the setup receipt and use the launcher's full path.

```sh
python3 "$install_dir/orbit" --root "$workspace" console
```

Add `--project ID` to the `console` command to read an enrolled workspace. The CLI, dashboard, and agents use the same [versioned commands](docs/commands-v1.md).

## Upgrading from Project OS

To upgrade from Project OS once you have a reviewed Orbit ZIP, use the extracted copy's `setup.py installation update` with your existing `--install-dir`, the intact Orbit `--archive`, and its reviewed `--sha256`. Keep your workspace path, project identity, and installation directory. The default install directory remains `~/.local/share/project-os` on macOS and Linux and `%LOCALAPPDATA%\project-os` on Windows. Existing `.project-os` state, `PROJECT_OS_*` environment variables, the `project-orchestrator` skill ID, and the `project-os` launcher remain supported. [First upgrade commands](START-HERE.md#upgrade-an-existing-installation)

## Documentation

- [Architecture](docs/architecture.md) and [operations](docs/operations.md) for state, telemetry, service operation, and recovery.
- [Coding agents](docs/coding-agents.md), [privacy and limits](docs/privacy-and-limits.md), and the [glossary](docs/glossary.md) for choosing an agent and understanding what Orbit records or authorizes.
- [Unified workspace](docs/v18-workspace.md), [conversational orchestration](docs/v17-contract.md), and [missions](docs/missions.md) for planning, scoped approvals, and delivery.
- [Native worker sessions](docs/native-sessions.md), [integrations](docs/integrations.md), and [scoped tools](docs/scoped-tools.md) for supported execution routes.
- [Browser testing](docs/browser-testing.md), [iOS Simulator testing](docs/ios-simulator-testing.md), and [examples](examples/) for getting started with evidence.
- [Read-only mobile monitor](docs/remote-monitor.md) and [integration status](docs/roadmap-status.md) for availability and release checks.

Run the synthetic suite from a checkout with `sh scripts/test-offline.sh`. Provider execution requires a supported route, approval, and workspace resources. Ordinary monitoring starts with execution disabled, and live Desktop observations have separate freshness from persisted chat activity.

Orbit's original code is open source under the [MIT License](LICENSE). The bundled skill and Inter font carry their own [third-party notices](THIRD-PARTY-NOTICES.md).
