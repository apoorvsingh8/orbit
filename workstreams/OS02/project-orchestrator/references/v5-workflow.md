# Orbit host telemetry and service lifecycle

The examples use the project-local Codex skill. Check the manager path first. If the skill is absent or preserved from another version, set `manager` to the reviewed toolkit’s `workstreams/OS02/project-orchestrator/monitor_service.py`. Use a user-wide skill path only when that installation was explicitly chosen.

The monitor can report two independent signals. Desktop state and attention come from an approved endpoint that owns the existing Desktop threads. Persisted activity comes from the latest reported source update time read over the selected metadata transport. One signal can be available while the other is stale or unavailable.

## Persisted activity preview

1. Use an explicitly authorized, initialized workspace and an approved absolute Codex executable. Check the registered IDs with `orbit --root WORKSPACE host-sync targets`. Keep that set scoped to the project.
2. Merge the `host_activity` section into the workspace's service configuration after approval. Preserve its existing limits and unrelated settings.

   ```json
   {
     "host_activity": {
       "transport": "stdio",
       "executable": "/absolute/path/to/codex",
       "interval_seconds": 30,
       "timeout_seconds": 8
     }
   }
   ```

3. Use the existing per-user LaunchAgent and retain the known-good executable and checkout for rollback. From the logged-in user's session, use a distinct verified candidate executable for an upgrade. Pass any existing alternate definition directory with `--agents-dir` before the subcommand.

   ```sh
   manager="$workspace/.agents/skills/project-orchestrator/monitor_service.py"
   python3 -B "$manager" --root "$workspace" upgrade --binary "$candidate" \
     --expect-activity-source codex_app_server_stdio --wait-seconds 120
   "$candidate" --root "$workspace" host-sync status
   ```

4. For preview proof, wait for a naturally occurring update to a registered thread and verify its source timestamp advanced through scheduled polling. The read-only verifier waits for the running monitor. It does not force a sample or interact with the chat.

   ```sh
   python3 -B "$manager" --root "$workspace" verify-host \
     --expect-activity-source codex_app_server_stdio --require-activity-advance --wait-seconds 180
   ```

Keep the resulting aggregate verification alongside authorized release evidence. A scheduled poll can refresh `observed_at` while `updated_at` stays fixed. A failed or partial poll cannot establish a source-time advance or certify Desktop state.

## Native Desktop continuity

Use this check only when OS05 and the operator have verified a supported observation-only endpoint attached to the existing Desktop runtime. Require both a new poll attributed to that source and fresh records for the project’s registered threads.

```sh
python3 -B "$manager" --root "$workspace" verify-host \
  --expect-host-source codex_desktop --require-host-continuity --wait-seconds 180
```

If the endpoint is unavailable, keep the monitor and report the Desktop signal as unavailable or stale. Historical activity, manually imported snapshots, and a session-bound watcher remain distinct evidence. A real unattended Desktop state and attention transition is a separate release check beyond the manager's startup verification.

## Restart and recovery

Run `restart` with the same source check used at activation. A checked upgrade that misses readiness restores its prior definition. Run `rollback` to restore the saved version on demand, including when the telemetry source is offline. Review the root CLI's `service status` and `host-sync status` after rollback. `stop` and `uninstall` retain existing project state and evidence.

For isolated verification of the installed workflow, run the Orbit skill installer with `--skills-dir PATH` pointing to a private test directory, then invoke its `project-orchestrator/monitor_service.py` with that fixture workspace and label directory. Keep live activation and a user-wide skill upgrade with the authorized operator.
