# Project OS v0.3 operations

## Register and monitor

1. Confirm the absolute primary workspace and its project ID with `project-os --root ROOT resume`. Initialize or adopt each additional authorized, user-owned workspace before registering it.
2. Use `project-os --root ROOT projects add ID PATH` for an explicit root, then use `projects list` to confirm the mapping. Select a registered ID with `projects tick ID` for a one-shot monitor tick. A recurring host action can iterate the operator's approved IDs while the host remains available.
3. For a continuous macOS monitor, follow the [service workflow](monitor-service.md). Keep the Project OS instance monitor-only and use its existing label. Execution in another workspace requires that workspace's separate authorization.

## Opt in to host observations

1. Bind project and thread IDs in the workspace's coordination registry. Use the supported Codex Desktop list and wait tools described in the [execution playbook](codex-playbook.md). Validate each returned thread ID against that project's registry. Transfer only known IDs, the observed status and attention flags, and the actual observation time supported by the host bridge.
2. Run the checkout's observation bridge against the selected absolute project root. For the legacy observation endpoint use `project-os --root ROOT observe-threads` with a minimal list or wait payload on stdin. For the timestamped v0.3 bridge, pass a metadata-only JSON object with `schema_version: 1`, `project_id`, `source: "codex_desktop"`, and `samples` containing `thread_id`, `observed_at`, `status`, and `flags`. Submit it on stdin to `project-os --root ROOT observe-threads` once the checkout supports timestamped v0.3 input. Follow the checkout's host instructions if it exposes an opt-in direct Desktop poll. Keep thread text, raw session logs, credentials, and unrelated project metadata out of the transferred payload.
3. Verify the project dashboard shows the resulting source observation and freshness. Any recurring poll requires an explicitly approved, available host scheduler. When an observation is unavailable, preserve the prior sample and let its freshness age. Idle status, missing results, and stale samples are separate from task outcomes.

## Opt in to automation execution

1. In an explicitly authorized project, describe each bounded read-only job in a plan with its exact existing task, dependencies, designated worker, provider and model, timeout, estimated resources, and approved result SHA-256. Use the project ID from `resume`. Check the project-local budget and the intended provider route before approving any spend or subscription use.
2. Run `project-os --root ROOT automation add PLAN.json`. Review the returned plan and digest against the exact requested scope. Use `automation approve PLAN --digest SHA256 --expires UTC` only with specific authority to approve that plan. Inspect readiness with `automation list`. The plan approval covers its enumerated jobs, worker, provider, result, resource bounds, and expiry.
3. Keep monitor mode for ordinary supervision. Where execution was explicitly approved, use `project-os --root ROOT service tick --mode execute` or an explicitly supervised execute runner for that workspace. Stop any existing runner for the selected root before starting the execute runner. Isolate the first provider probe in its designated test workspace and confirm the verified provider route.
4. Verify outcomes through the automation and queue commands. A private review advances a task only when it matches the approved digest. A held, failed, expired, uncertain, or mismatched job holds dependent work. Reconcile uncertain invocations with their existing run IDs and permitted evidence. The prior v0.2 uncertain invocation stays held for operator reconciliation.

For v0.1 or v0.2 checkouts, use the existing monitor and queue interfaces. Verify that the checkout exposes the v0.3 project, automation, and host commands before running the corresponding workflow.
