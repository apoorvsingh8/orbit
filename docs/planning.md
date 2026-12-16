# Draft, verify, and revise a goal

Use the command envelope from [commands v1](commands-v1.md). A goal draft proposes work from natural language without calling a model. Separate explicit deliverables into sentences. Name a prerequisite before its consumer, then use wording such as “Use reports/counts.json to draft reports/summary.md.”

```json
{
  "action": "planning.draft",
  "request_id": "example-draft",
  "payload": {
    "id": "inventory",
    "goal": "Create reports/counts.json. Use reports/counts.json to draft reports/summary.md with three bullet points."
  }
}
```

Review the source excerpts, output paths, verification tasks, and dependency graph. A lack of explicit target can produce a proposed document path or a clarification. Format checks, required quoted text, and exact bullet counts are mechanically verifiable. Review factual and editorial requirements separately. The offline fixture is synthetic.

## Select and authorize execution

Set `provider`, `model`, and optionally `worker` when drafting for a real provider. To route different outputs to different specialists, use `routes` with exact artifact paths as keys and the same provider, model, and worker fields for each override. Register a worker with the matching provider, the `document-specialist` or `data-specialist` capability, and a scope covering the artifact. The draft selects only eligible workers and surfaces a clarification when a route has no match. Model choice and plan approval remain explicit.

1. Send `planning.approve` with the plan's `id`, exact `digest`, and a future UTC `expires`.
2. Use `parallel.preview` and the [governance workflow](commands-v1.md) to review and approve the exact execution grant separately. Only an explicitly authorized worker can run.
3. After execution stages a private candidate, use the independent `parallel.verify` action to check it. A failure keeps the artifact unpublished. A confirmed failure can use the bounded repair policy and a fresh authorized attempt. An uncertain outcome holds for reconciliation.
4. Read `planning.trace` for requirement, check, task, and verification links. Read `planning.artifact` with a plan ID and job ID for the receipt and a bounded preview of verified bytes.

## Use a provider to refine requirements

After approving an unused, grounded draft, optionally request one tool-free provider planning turn. Register a worker with the `planning-specialist` capability and a scope covering `planning/<plan-id>.json`. The exact governance scope must use the current plan ID and digest, that worker, `tool: "goal-planner"`, `effect: "execute"`, a concrete provider and model, and the target `planning/<plan-id>.json`. Grant a single run with explicit resource limits, then call `planning.expand` with `id`, `digest`, `grant_id`, and a unique `run_id`.

The planner's output must reference the existing job IDs and checks, and each proposed requirement must quote its source in the authored goal. Valid output becomes a new draft for review. The provider planning grant cannot authorize artifact production. Existing approved artifact paths, evidence checks, and provider restrictions stay in the output contract.

## Revise a plan

Use `planning.replan` with `id`, current `expected_digest`, and a revised `goal`. Review added, removed, changed, and preserved jobs. A changed upstream job invalidates its dependents. Exact unchanged, hash-confirmed outputs can carry their prior receipts into the revision. Publish revised artifacts at unused paths. In-flight or uncertain work must be reconciled before creating a successor. The revised work requires a new digest approval and matching execution grants.

Run component checks with:

```sh
python3 -B -m unittest discover -s workstreams/OS03 -p test_goal_planning.py -v
python3 -B -m unittest discover -s workstreams/OS06 -p test_parallel_console.py -v
```

The provider paths in these tests use recording transports and synthetic outputs.
