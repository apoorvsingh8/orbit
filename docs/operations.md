# Operating Orbit

Orbit runs from a checkout with Python 3.10 or newer. The core uses the Python standard library, including SQLite. Git is required when recording a release against a commit. The installed Codex CLI is required for the supported Codex execution and telemetry routes. The Claude Code route requires its own installed CLI and an existing first-party Claude Pro or Max login. Local model routes need a compatible model server and the exact selected model. The foreground service targets Unix-style process supervision and filesystem permissions. The bundled per-user LaunchAgent manager requires macOS and a logged-in GUI session.

## Which process to monitor

Run these commands after the installed launcher and `--root WORKSPACE`. Choose the control that owns the work.

| Work | Read first | What changes execution |
| --- | --- | --- |
| Task records | `resume` and `monitor` | An assignment grants a claim. Recording evidence and completing the task releases dependencies. |
| Native team workers | `team --status`, `team --queue-status`, `backlog status` | `backlog pause` and `team --queue-pause` hold new queue launches project-wide. Resume releases all staged items. `team --disable` revokes future automatic delegation without cancelling existing sessions. |
| Managed goal continuation | `goal-wake status` and the goal's events | A separately authorized wake advances eligible approved workflows. Pause or stop that wake separately from the team queue. |
| Service dispatch queue | `queue list` and `service status` | The dashboard's **Operations** section includes **Queue**. Service execution needs its own approved requests and execute mode. |
| Host observations | **Desktop sync** and **Agent activity** | Monitoring and stale host samples cannot authorize a run or prove completion. |

A project selector changes the dashboard's context. It does not redirect an existing terminal command or transfer worker permission. Confirm each root and project ID. See [team queue controls](everyday-work.md#control-the-team-queue) and [project discovery](onboarding.md#one-dashboard-for-several-projects).

## Initialize a workspace

Run the examples from the toolkit checkout. Use a distinct workspace for each project.

```sh
toolkit="$PWD"
workspace="$(mktemp -d)"
"$toolkit/orbit" --version
"$toolkit/orbit" --root "$workspace" init demo-project --scaffold
"$toolkit/orbit" --root "$workspace" resume
"$toolkit/orbit" --root "$workspace" service tick --mode monitor
"$toolkit/orbit" --root "$workspace" service status
```

For an existing workspace, use `adopt PROJECT_ID --scaffold` in place of `init`. Adoption adds missing scaffold files and reports collisions with existing files. Omit `--scaffold` when the project needs only the ledger. Each core command accepts `--root` before the command and otherwise uses the working directory. For a complete task and evidence example, follow the [Quickstart](quickstart.md). The same toolkit checkout can serve multiple workspace roots. Project IDs, tasks, claims, and budgets belong to their own workspace.

For local inspection, run `./orbit --root WORKSPACE dashboard` and open the localhost URL it prints. The default port is 8765. Add `--json` for a one-shot projection. For multiple projects, `projects add PROJECT_ID PATH` enrolls an initialized workspace under the current root's registry. `projects list` shows the registry, `projects tick PROJECT_ID` refreshes a selected entry, and `service run --mode monitor --fleet` supervises enrolled entries. A separately supervised workspace can report busy to the fleet monitor.

## Configure monitoring and execution

Put service settings in `.project-os/service/config.json` in the selected workspace. Start with the following monitor-only profile. The default configuration also has zero execution budgets.

```json
{
  "schema_version": 1,
  "allow_subscription": false,
  "isolate_subscription_home": false,
  "stale_after_seconds": 900,
  "observation_max_age_seconds": 300,
  "limits": {
    "cost_microusd": 0,
    "tokens": 0,
    "wall_seconds": 0,
    "slots": 0
  }
}
```

| Setting | Effect |
| --- | --- |
| `stale_after_seconds` | Age threshold for stale task-assignment heartbeats in the service. |
| `observation_max_age_seconds` | Maximum age for host observation freshness. |
| `limits` | Exact four-field resource limit object. Values are nonnegative integers. `cost_microusd` is in millionths of a US dollar. Tokens, wall seconds, and slots control workspace admission and accounting. |
| `allow_subscription` | Opt in to an explicitly approved `codex-subscription` or `claude-subscription` run. Each adapter checks its own allowed account route and exact model. See [Claude Code setup](claude-code.md) for subscription requirements. |
| `claude_usage_credits_disabled` | Confirm that the Claude account's Usage credits are disabled. Set this boolean only after verifying the account setting. The default is `false`, which blocks Claude dispatch before provider startup. |
| `isolate_subscription_home` | Request the Codex adapter's isolated subscription home. Claude Code uses its own native login and dispatch isolation. |
| `host_sync` | Optional runtime status poll through an existing supported app-server endpoint. Use an absolute `socket` where supplied and optionally an absolute `executable` for the proxy. `transport` accepts `proxy` or `unix_websocket`. Direct Unix socket transport requires a socket. The poll interval accepts 15–3600 seconds and the timeout accepts 1–10 seconds. Defaults are 60 and 8 seconds. |
| `host_activity` | Optional persisted activity source. Set `transport` to `stdio`, supply the absolute Codex `executable`, and choose `interval_seconds` between 15 and 3600 and `timeout_seconds` between 1 and 30. Defaults are 30 and 10 seconds. |

For example, merge the following member into the configuration object after authorizing the selected executable and its normal Codex home. Use the executable's actual absolute path.

```json
{
  "host_activity": {
    "transport": "stdio",
    "executable": "/absolute/path/to/codex",
    "interval_seconds": 30,
    "timeout_seconds": 10
  }
}
```

The monitor reads metadata only for registered Codex thread IDs. Review them with `host-sync targets`. To register an agent bound to a thread, use `agent register AGENT_ID --provider codex --session-ref THREAD_ID` with the actual authorized ID. Imported observations must come from the supported host tools and pass the workspace's registration checks.

### Service and LaunchAgent

A foreground monitor runs until Ctrl-C or SIGTERM. One service runner owns a workspace at a time. The service `--interval` accepts 1–300 seconds and defaults to 15 seconds. Host polling also follows its separate configured cadence.

```sh
"$toolkit/orbit" --root "$workspace" service run --mode monitor --interval 15
```

The macOS user agent starts the same monitor on a 15-second cadence. Run the following from the logged-in user session. The manager derives one stable label from the canonical workspace path and stores its private definition in the user's `Library/LaunchAgents` directory.

```sh
manager="$toolkit/workstreams/OS02/project-orchestrator/monitor_service.py"
python3 -B "$manager" --root "$workspace" status
python3 -B "$manager" --root "$workspace" install --binary "$toolkit/orbit"
"$toolkit/orbit" --root "$workspace" service status
"$toolkit/orbit" --root "$workspace" host-sync status
```

Use `install --fleet` to supervise enrolled projects as well. Use the same `--agents-dir PATH` before every subcommand if you chose a separate definition directory. An alternate directory requires explicit bootstrap after the login domain restarts. LaunchAgent persistence covers the monitor while the user session is available. The selected telemetry endpoint has its own availability and identity.

To verify the activity preview during startup, upgrade, or restart, add `--expect-activity-source codex_app_server_stdio --wait-seconds 120`. The manager waits for a new monitor tick and current scheduled samples. After a naturally occurring update on a registered thread, use the read-only verifier to require a source-time advance.

```sh
python3 -B "$manager" --root "$workspace" verify-host \
  --expect-activity-source codex_app_server_stdio \
  --require-activity-advance --wait-seconds 180
```

### Stop, upgrade, and roll back

```sh
python3 -B "$manager" --root "$workspace" stop
python3 -B "$manager" --root "$workspace" install --binary "$toolkit/orbit"
python3 -B "$manager" --root "$workspace" restart
```

`stop` unloads the service and parks its definition so it stays stopped at the next login. Reinstalling the same definition resumes it. `upgrade --binary CANDIDATE` retains the label and saves the previous definition. Keep the preceding executable and its checkout intact. Upgrade from a separate candidate executable when replacing code. Editing the old checkout in place leaves rollback with the edited code. A failed guarded upgrade restores the preceding definition.

```sh
python3 -B "$manager" --root "$workspace" upgrade --binary /absolute/path/to/candidate/orbit
python3 -B "$manager" --root "$workspace" rollback
python3 -B "$manager" --root "$workspace" status
```

Use `uninstall` to unload the job and remove its managed definitions. The project ledger, service journal, and evidence remain available. Rolling back a LaunchAgent definition switches executables and arguments. Preserve a stopped snapshot of your workspace before trying changes that affect runtime data.

## Distinguish runtime status from persisted activity

Claude Code hook observations appear in their own provider view. Set up only workspace-local hooks on authorized, registered interactive sessions. Dispatcher turns keep hooks disabled. See [Claude Code hook registration](claude-monitoring.md).

| Signal | How to read it |
| --- | --- |
| Service heartbeat | `service status` reports the read model and last tick. A loaded launchd job can exist before the service has published a fresh tick. |
| Desktop status and attention | `host-sync status` reports the source and age of actual Desktop observations. An unattended status or attention claim requires a supported endpoint that belongs to the existing Desktop runtime. |
| A separate app server | Status from this server describes its own runtime. A persisted ID can appear there even when Desktop owns the active session. |
| Persisted activity | `host-sync activity --cached` reads the activity projection. `observed_at` is the sample time and `updated_at` is the source's recorded activity time. Repeated reads can refresh the first timestamp while preserving the second. |
| Claude Code hook observations | Read the event and receipt age for the registered session. A fresh event records a hook delivery. It does not establish Desktop runtime state, permission state beyond that event, or job completion. |
| Source availability | A failed poll can leave the last sample intact. Freshness ages independently. A manual `host-sync activity` diagnostic does not establish unattended continuity. |

Orbit includes a persisted-activity preview. Treat native unattended Desktop sync as unverified unless you have independently established the endpoint identity and observed real unattended Desktop status and attention evidence. The manager supports `verify-host --expect-host-source codex_desktop --require-host-continuity` for a qualified source. The persisted-activity guard cannot satisfy that check.

## Approve work and recover safely

For a bounded read-only review, create a task with no write scopes, assign an eligible agent, and copy its claim from `assign TASK AGENT`. A queue specification binds the project task and active claim to an exact instruction, provider, model, timeout, and estimate. Eligible providers include `ollama`, `lmstudio`, `codex-subscription`, and `claude-subscription` when the selected adapter verifies the route. Estimates use the four resource fields above. A queue estimate has zero monetary cost, one slot, positive tokens, and enough wall seconds for the timeout. Configure sufficient resource limits in the workspace before dispatch.

```sh
"$toolkit/orbit" --root "$workspace" queue add /absolute/path/to/review-spec.json
"$toolkit/orbit" --root "$workspace" queue list
```

Use the displayed digest with `queue approve ID --digest SHA256 --expires UTC_TIMESTAMP` to approve the exact request. Supply an actual future UTC timestamp and check the approved scope before enabling execution. Stop any monitor holding that workspace before `service tick --mode execute` or a supervised `service run --mode execute`. Subscription quota is provider-managed. Zero monetary admission does not imply unlimited subscription usage. Use `queue result ID` for the local private result. Capture verified artifacts with `evidence TASK PATH --claim CLAIM` before `complete TASK --claim CLAIM`.

For a verified deliverable workflow, `mission policy add NAME POLICY.json` installs a named policy. `mission start ID --policy NAME 'Instruction'` compiles a proposal, and `mission show ID` displays the local result for review. Use `mission approve ID --digest SHA256 --expires UTC_TIMESTAMP` after reviewing the exact artifact targets, checks, worker, resource estimates, and repair allowance. The execute service schedules eligible approved jobs. Monitor mode only reports state. An approved repair applies to a verified content failure and is bounded by the approved count and budget. The [mission walkthrough](missions.md) includes a policy and an offline example.

After an interruption, inspect `resume`, `monitor`, `service status`, and `queue list` before dispatching more work. An uncertain run retains its reservation and must be reconciled against its existing run ID. When the outcome is independently verified, use `queue reconcile ID --outcome stopped|completed --evidence RELATIVE_PATH` with local evidence that identifies that run. Reconciliation records the outcome and retains its history. For a stale task claim, assess the original worker and its artifacts first, then use the proposed claim and expected heartbeat with `requeue` if a transfer is authorized.

To record a release, the workspace must be a Git repository root at the reviewed candidate commit. The approval JSON must contain `schema_version: 1`, the exact `candidate` commit, an independent `reviewer`, a sorted list of `tasks`, and `verdict: "pass"`. Repeat `--task TASK_ID` on `release RELEASE_ID --task TASK_ID --approval RELATIVE_PATH` for each approved task. The release checks artifact bytes against the candidate commit. It records provenance locally.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Workspace missing or already initialized | Confirm `--root`. Create the project once with `init` or `adopt`, then reopen it with `resume`. |
| Runner is already active | Check the foreground process or the LaunchAgent for that root. Use the lifecycle command to stop it before starting another. |
| launchd job loaded, service not current | Check `service status`, the launchd manager's state and exit code, the absolute executable, workstation login, and the workspace owner. Park the job and run the same monitor command in the foreground to see diagnostics. |
| Socket unavailable or metadata stale | Check `host-sync targets`, the configured endpoint, `poll_outcome`, and the age of the last observation. Preserve the prior sample while the source is unavailable. |
| Activity current, Desktop stale | Inspect the two channels separately. The persisted source can observe a recorded update without access to Desktop state or attention. |
| Work waiting despite an active service | Confirm explicit execute mode, approval expiry, current claim, dependency evidence, budget, provider capability, and any unresolved prior run. |
| Upgrade readiness fails | Inspect the restored version with the manager and `service status`. Check both source identity and sample freshness before retrying. |

## Local data and developer checks

The task ledger, service journal, observation caches, and private results can identify projects and workers. Keep them in the chosen workspace and out of public source exports. Use the loopback dashboard on the local machine. Its projections can still expose project identifiers, paths, and status. Workspace evidence and private results are reviewed locally. Polling uses metadata requests, while inference happens through a separately approved execution path.

Run the deterministic suite from the toolkit checkout. It uses synthetic workspaces and does not need a live provider.

```sh
python3 -B -m unittest discover -s tests -v
python3 -B -m unittest discover -s workstreams/OS02 -v
```

On macOS, these opt-in tests use temporary workspaces, labels and a synthetic metadata source. They exercise real launchd calls and may need your shell to run in the GUI user's normal launchd session.

```sh
PROJECT_OS_TEST_LAUNCHD=1 PROJECT_OS_TEST_INTEGRATED_LAUNCHD=1 \
  PROJECT_OS_TEST_V5_ACTIVITY=1 python3 -B -m unittest discover -s workstreams/OS02 -v
```

See [Architecture](architecture.md) for storage, trust boundaries, and recovery semantics.
