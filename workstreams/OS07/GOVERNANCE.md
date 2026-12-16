# Workspace governance

Run governance actions through the standard Project OS command envelope. `governance.status` shows the current policy and distinguishes measured, estimated, operator-reported, and unknown settlement counters. The workspace starts in propose mode with zero execution budget. The command policy governs new command workflows. Existing mission and queue controls retain their own compatibility paths.

Use `governance.policy` to choose observe, propose, approved, or unattended mode and configure a tool allowlist, resource limits, and a cumulative dispatch limit. Approved mode requires single-use grants. Unattended mode accepts explicit bounded grants for compatible local operations and blocks remote writes. Changing the policy revision supersedes prior approvals. Uncertain work continues holding its reservation until reconciliation.

Read the exact job scope and estimate from `parallel.preview`. Send them to `governance.request` with a unique grant ID. Approve the resulting fingerprint and an explicit UTC expiry with `governance.approve`. Use `governance.revoke` to prevent future starts. The approval binds the named workspace, plan revision, worker, tool, provider, model, target, effect, estimate, and run allowance. A changed plan requires fresh approval.

For provider-backed goal expansion, approve the source plan and a separate grant with the `goal-planner` tool, exact provider and model, selected planning worker, and `planning/PLAN_ID.json` target. The expanded result is a new draft. Review and approve it before issuing worker grants. The offline fixture is selected explicitly and runs without a provider.

The inbox contains approval requests and explicit questions. Audit entries identify state transitions without raw prompt, result, or token material. Credential references identify an adapter-owned alias. Remote write approval must bind a preview digest and expected revision. A remote adapter is responsible for enforcing a conditional write at the target boundary.

Remote monitoring is opt-in through `governance.monitor`. Configure the SHA-256 digest of a freshly generated bearer and a UTC expiry. Present the bearer only in an `Authorization: Bearer …` header to the dedicated `GET /api/monitor` endpoint. The projection includes project ID, mode, usage and counts. The dashboard binds loopback. Any transport beyond loopback requires a separately managed authenticated tunnel.

Use `governance.reconcile` after independently observing the outcome of an uncertain run. Supply the run ID and a workspace-relative JSON evidence file with the same `run_id`, an `outcome` of `stopped` or `completed`, and the observed resource counters in `actual`. The receipt records the evidence digest and classifies usage as operator-reported. A reconciled result does not authorize artifact verification.
