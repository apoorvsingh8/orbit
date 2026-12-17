# Orbit missions and background sync

The examples use the project-local Codex skill. Check the manager path first. If the skill is absent or preserved from another version, set `manager` to the reviewed toolkit’s `workstreams/OS02/project-orchestrator/monitor_service.py`. Use a user-wide skill path only when that installation was explicitly chosen.

## Start a mission from one instruction

Use a workspace with an approved scope, exact artifact paths and acceptance checks, eligible workers, and existing provider authorization. Use a named policy to reuse those constraints across requests.

```sh
orbit --root WORKSPACE mission policy add POLICY POLICY.json
orbit --root WORKSPACE mission start MISSION --policy POLICY 'Founder instruction'
orbit --root WORKSPACE mission show MISSION
```

Check the generated requirements, job dependencies, authorized paths, expected artifacts, acceptance tests, provider and model, worker grants, budget, and finite repair allowance. If using a fully specified request, run `mission add SPEC.json` in that workspace. Either intake path returns the proposal for approval.

When authorized to approve its exact digest, use `mission approve MISSION --digest SHA256 --expires UTC`. In the selected workspace use `service tick --mode execute` for one dispatch opportunity or `service run --mode execute` for supervised execution. Stop a runner already holding that workspace before using another execution mode. Keep the production monitor in monitor mode. Use `mission list` and the artifact receipts to verify completed work and its checks. A confirmed failed check can trigger repair within the frozen policy. An uncertain provider outcome needs reconciliation under its original run ID.

## Keep the monitor and its observation source running

The per-user macOS service owns the timed Orbit monitor. Configure an explicitly authorized, verified metadata source in the selected workspace according to the checkout's host-sync contract. Use the trusted absolute provider executable and socket when the verified source requires them. The monitor inherits this workspace configuration on a cold start. Read `host-sync targets` and `host-sync status` before activation to inspect which threads are registered and how old their last samples are. A provider with its own app-server runtime stays identified as that source.

For a verified Desktop endpoint, require a fresh monitor tick and a new Desktop sample for every registered thread during activation. Keep the previous executable and its checkout until acceptance. For the existing project, preserve any alternate definition directory by passing the same `--agents-dir` before the subcommand.

```sh
manager="$workspace/.agents/skills/project-orchestrator/monitor_service.py"
python3 -B "$manager" --root "$workspace" upgrade --binary "$candidate" \
  --expect-host-source codex_desktop --wait-seconds 120
"$candidate" --root "$workspace" service status
"$candidate" --root "$workspace" host-sync status
```

Use `install` for a new definition, `restart` for the existing definition, and `rollback` to restore the prior definition and arguments. A failed checked cold install unloads its new job. A failed checked upgrade restores the previous one. A failed checked restart leaves the existing monitor running and reports the failed readiness check. To run fleet polling on enrolled projects, opt in with `--fleet`. The readiness check above covers registered threads in the selected root. Review other roots using their own `host-sync status`.

If the default control socket is unavailable, continue local monitor-only operation and verify the selected project's source freshness separately. An explicit socket qualifies once registered thread IDs and real unattended transitions have been verified against the runtime that owns them. Keep Desktop tool samples and separate app-server samples labeled by their actual source. Scheduled metadata must use an observation-only host path.

[Monitor lifecycle](monitor-service.md) · [Codex app-server protocol](https://developers.openai.com/codex/app-server/)
