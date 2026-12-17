# Run the Orbit monitor on macOS

The examples use the project-local Codex skill. Check the manager path first. If the skill is absent or preserved from another version, set `manager` to the reviewed toolkit’s `workstreams/OS02/project-orchestrator/monitor_service.py`. Use a user-wide skill path only when that installation was explicitly chosen.

Use an initialized workspace and a trusted local `orbit` executable. Existing definitions may continue to use the compatible `project-os` launcher. Start a background monitor only when the owner authorizes activation for that workspace. Run the manager as the logged-in user from their macOS GUI session. It uses that user's launchd domain and needs no sudo.

Set the workspace, executable, and manager paths for this installation.

```sh
workspace="/absolute/path/to/workspace"
binary="/absolute/path/to/orbit"
manager="$workspace/.agents/skills/project-orchestrator/monitor_service.py"
account="$(id -un)"
python3 -B "$manager" --root "$workspace" --user "$account" status
python3 -B "$manager" --root "$workspace" --user "$account" install --binary "$binary"
```

The installed service runs the same command as this foreground monitor. Use one at a time.

```sh
"$binary" --root "$workspace" service run --mode monitor --interval 15
```

The manager derives a stable label from the canonical workspace path. It installs a private plist under the selected user's `~/Library/LaunchAgents/`. The plist uses the absolute executable and argument vector, a workspace working directory, and a minimal PATH based on the Python 3.10+ interpreter available at install time. Repeating install with the same configuration reuses the loaded job. launchd supervises the process in the logged-in session.

Check both the launchd registration and the Orbit status. A loaded job may still be starting or restarting. Only the persisted Orbit status shows whether a monitor tick is current.

```sh
python3 -B "$manager" --root "$workspace" --user "$account" status
"$binary" --root "$workspace" service status
```

To pause the service, use `stop`. It unloads the job and parks its definition with a `.plist.stopped` suffix so it stays stopped across logins. Run the same install command to resume it. For a reversible binary change, use the upgrade procedure below.

```sh
python3 -B "$manager" --root "$workspace" --user "$account" stop
python3 -B "$manager" --root "$workspace" --user "$account" uninstall
```

Uninstall removes the manager's definition. Project events and service runtime records stay available. The manager always uses monitor mode. To diagnose a failed launch, inspect the manager's state and exit code, stop the job, and run the foreground command to see application diagnostics.

## Multiple projects

Keep the live Orbit monitor as one LaunchAgent. Use the v0.3 registry for additional initialized, user-owned workspaces. Register each explicit project root, then use a one-shot monitor tick on a selected entry.

```sh
"$binary" --root "$workspace" projects add PROJECT_ID /absolute/path/to/registered-project
"$binary" --root "$workspace" projects list
"$binary" --root "$workspace" projects tick PROJECT_ID
```

Each tick owns only the registered project's state. Skip a target already served by its own runner. If the owner explicitly wants continuous monitoring for another project, run the manager with that project's absolute root. Each root gets a separate stable label and services can be stopped independently. Registering a project and opening dashboard views leave its service activation under operator control.

## Upgrade or roll back a managed definition

Retain the earlier executable and its checkout until acceptance. Point the manager at a distinct, trusted candidate executable from another versioned checkout or installation. An in-place binary replacement through a mutable path gives the manager no prior version to restore. Run the following from the same account, using any existing `--agents-dir` value before the subcommand.

```sh
python3 -B "$manager" --root "$workspace" --user "$account" upgrade --binary /absolute/path/to/candidate/orbit
python3 -B "$manager" --root "$workspace" --user "$account" status
```

An upgrade retains the label, saves the prior definition, and waits for a fresh monitor tick from the replacement. If the candidate fails to start or produce that tick, the manager restores the previous definition and returns a failed upgrade result. A parked definition stays parked and reports that a runtime tick was not verified. Run the following to restore the saved definition after a successful upgrade or an interrupted attempt.

```sh
python3 -B "$manager" --root "$workspace" --user "$account" rollback
```

Verify the active monitor with `service status` using the executable for the active version. Uninstall removes both the managed definition and the saved previous definition. The project event stream, private service records, and execution approvals remain in their original workspace.

For v0.4 source-aware install, restart, and upgrade, see [background sync](v4-workflow.md).

For v0.5 activity and Desktop readiness checks, use [the host telemetry workflow](v5-workflow.md).
