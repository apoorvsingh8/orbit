<img src="workstreams/OS01/dashboard/orbit.svg" alt="Orbit by Keel Labs" width="88">

# Orbit by Keel Labs

**One workspace for your coding agents.** Plan work, approve what agents can do, and verify what they deliver. Orbit keeps tasks, approvals, and evidence together on your machine so you can resume after a restart or hand off a project.

[Get started](START-HERE.md) · [Workspace guide](docs/v18-workspace.md) · [CLI quickstart](docs/quickstart.md) · [MIT License](LICENSE)

## What you can do

| Workflow | What Orbit gives you |
| --- | --- |
| **Plan and delegate** | Turn a goal into deliverables, dependencies, and acceptance checks. Assign workers with a defined scope and review the exact plan before execution. |
| **Follow the work** | See workflow conversations, worker sessions, tasks, and approvals in one workspace. Switch among explicitly enrolled projects. |
| **Continue across providers** | Preapprove an exact alternate subscription route. Orbit can switch eligible managed work when fresh quota evidence shows the primary route is blocked. |
| **Verify delivery** | Review candidates and independent checks, then trace the result back to its inputs, approvals, and artifact hashes. |

The CLI, loopback dashboard, and agent skills work against the same local records. Append-only JSON records keep durable project history, and SQLite supports local coordination and rebuildable state views.

## Set up your workspace

Use a supplied Orbit ZIP or download the toolkit from the public repository. The bundled `START-HERE.md` gives the setup instructions for that copy. Paste this prompt into Codex, Claude Code, or your coding agent.

> Set up Orbit from https://github.com/apoorvsingh8/project-os. Use the ZIP I provide, or download the repository's default-branch ZIP. Ask for my project folder and which coding tools or plans I use. Follow START-HERE.md from that copy, preserve existing files and installations, and open the local dashboard. If you can't open it, give me the loopback URL or the exact launch command. Keep this to setup, without model calls or sign-ins.

If your agent needs an extracted folder, extract the ZIP separately from your project and share that folder. Setup keeps the toolkit separate from your workspace. The local dashboard and manual workflow work without a model account.

For terminal setup, run the following from the extracted folder with your project's path. Use Python 3.10 or newer. Windows uses the foreground dashboard through the command printed by setup.

```sh
python3 setup.py --workspace "/absolute/path/to/project" --plans none
```

[Setup and upgrades](docs/onboarding.md) · [Supported platforms](workstreams/OS02/PORTABILITY.md)

## Run a project

1. Open the dashboard URL from setup and select your workspace. Enter a goal, review the proposed deliverables and acceptance checks, and approve the exact version you want to run.
2. Use the documented offline fixture to try the workflow. For provider-backed work, register the exact worker and model, set a workspace budget, and authorize each job's scope. Managed continuity requires a reviewed fallback policy and fresh subscription evidence.
3. Check the candidate and its independent verification before publication. If a dispatched run stops with an uncertain outcome, review the existing run and receipts before requesting another execution.

From a checkout, run `./orbit --root WORKSPACE console`. For an installed copy, set `install_dir` and `workspace` from the setup receipt and use the launcher's full path.

```sh
python3 "$install_dir/orbit" --root "$workspace" console
```

Add `--project ID` to the `console` command to read an enrolled workspace. The CLI, dashboard, and agents use the same [versioned commands](docs/commands-v1.md).

## Upgrading from Project OS

To upgrade from Project OS once you have a reviewed Orbit ZIP, use the extracted copy's `setup.py installation update` with your existing `--install-dir`, the intact Orbit `--archive`, and its reviewed `--sha256`. Keep your workspace path, project identity, and installation directory. The default install directory remains `~/.local/share/project-os` on macOS and Linux and `%LOCALAPPDATA%\project-os` on Windows. Existing `.project-os` state, `PROJECT_OS_*` environment variables, the `project-orchestrator` skill ID, and the `project-os` launcher remain supported. [First upgrade commands](START-HERE.md#upgrade-an-existing-installation)

## Documentation

- [Architecture](docs/architecture.md) and [operations](docs/operations.md) for state, telemetry, service operation, and recovery.
- [Unified workspace](docs/v18-workspace.md), [conversational orchestration](docs/v17-contract.md), and [missions](docs/missions.md) for planning, scoped approvals, and delivery.
- [Native worker sessions](docs/native-sessions.md), [integrations](docs/integrations.md), and [scoped tools](docs/scoped-tools.md) for supported execution routes.
- [Browser testing](docs/browser-testing.md), [iOS Simulator testing](docs/ios-simulator-testing.md), and [examples](examples/) for getting started with evidence.
- [Read-only mobile monitor](docs/remote-monitor.md) and [integration status](docs/roadmap-status.md) for availability and release checks.

Run the synthetic suite from a checkout with `sh scripts/test-offline.sh`. Provider execution requires a supported route, approval, and workspace resources. Ordinary monitoring starts with execution disabled, and live Desktop observations have separate freshness from persisted chat activity.

Orbit's original code is open source under the [MIT License](LICENSE). The bundled skill and Inter font carry their own [third-party notices](THIRD-PARTY-NOTICES.md).
