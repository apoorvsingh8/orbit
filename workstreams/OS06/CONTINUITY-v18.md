# Managed provider continuity

A workflow can authorize an exact alternate Codex or Claude subscription worker before it starts. A route binds the worker, provider, model, local subscription account, supported roles, and a zero-dollar execution estimate. Changing any binding after review changes the approval digest. The alternate still needs the normal exact, single-use grant and native provider checks.

## Enable it for a workflow

1. Record the workspace's local subscription accounts. Use **Subscriptions** to refresh backed quota and billing status. A manual observation is for planning.
2. In the goal's scope review, enable automatic continuity and choose the primary and alternate workers, models, and local accounts. Review the alternate's full role and resource scope before approving. A policy can set a work complexity and approximate quota percentages for headroom checks.
3. To let an authorized wait recover automatically after reset, enable automatic quota refresh in **Subscriptions**. Project OS checks for newly available capacity during execute-mode service ticks. A manual **Advance** also rechecks an authorized waiting workflow. If the workspace's local refresh is disabled, explicitly refresh the relevant subscription and then advance the run.

A switch is eligible before native input when trusted, fresh included-only evidence says the primary quota is exhausted and the approved alternate is available. Unknown account, freshness, billing, or usage keeps the work waiting. To also switch before exhaustion, explicitly enable near-limit switching on the alternate's binding before approving the workflow. That setting covers trusted observations of reserved headroom or insufficient estimated capacity. If the provider received a turn and its outcome cannot be established, the workflow holds that exact turn and does not try it on another provider.

## What a checkpoint shares

The alternate receives the reviewed goal, operator decisions, approved task scope, base revision, outstanding task IDs, verified dependency references and notes, and bounded generated context needed for a repair. The workflow's continuation view records the selected route and the SHA-256 of the checkpoint instruction. The workspace resumes from durable completed tasks without regenerating their outputs.

The current policy accepts portable generated workflows. A run using existing tracked-file contents, a separately shared reference pack, or pinned tool outputs cannot enable this checkpoint type. That keeps derived content from crossing providers without an applicable transfer scope. Approved earlier repository versions remain supported without the continuity option.

## Verification

```sh
python3 -B -m unittest -v workstreams.OS06.test_orchestrator
```

The synthetic tests use the real controller, subscription quota ledger, exact governance grants, recording native transports, disposable Git and independent quality checks. They exercise Codex planning and predecessor work followed by Claude continuation, waiting at reset, provider metadata refresh outside controller locks, a quota change before grant creation, and an uncertain turn that never reruns. No live provider credentials or calls are needed by these tests.
